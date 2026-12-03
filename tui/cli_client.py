"""The TUI's only door to the Agenda core: the canonical CLI's structured JSON interface.

Every read and write is one CLI subprocess (argv list, never a shell string, so user input is
never interpolated into a command). Calls are async so they never block rendering. Nothing here
touches the task storage files: the core owns them.
"""
import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

MIN_CORE_VERSION = (1, 3, 0)   # the structured interface + revision guards the TUI needs
SUPPORTED_SCHEMA = 2


class CliError(Exception):
    """kind: missing | timeout | protocol | usage | tool | conflict | store | incompatible"""

    def __init__(self, kind, message):
        self.kind, self.message = kind, message
        super().__init__(message)


def resolve_cli(configured="", sibling=None, env=None):
    """The canonical executable: explicit config, else $AGENDA_CLI, else the bin/agenda next to
    this TUI (the same installation the plugin uses), else `agenda` on PATH."""
    env = os.environ if env is None else env
    candidates = [configured, env.get("AGENDA_CLI"), str(sibling) if sibling else None, shutil.which("agenda", path=env.get("PATH"))]
    for c in candidates:
        if c and os.path.isfile(os.path.expanduser(c)):
            return Path(os.path.expanduser(c))
    raise CliError("missing", "can't find the agenda executable; set cli_path in the TUI settings or $AGENDA_CLI")


def _version_tuple(text):
    try:
        return tuple(int(p) for p in str(text).split(".")[:3])
    except (TypeError, ValueError):
        return (0,)


def check_compatibility(info):
    """Startup validation (FR-003-035): core present, version compatible, storage readable through
    the core. Raises CliError with a diagnostic; never repairs or converts the store."""
    if info.get("schema") != SUPPORTED_SCHEMA:
        raise CliError("incompatible", f"unsupported agenda storage schema {info.get('schema')!r} (this TUI supports {SUPPORTED_SCHEMA}); "
                                       "update the agenda plugin from the fork, or move the store aside — the TUI will not convert it")
    if _version_tuple(info.get("version")) < MIN_CORE_VERSION:
        raise CliError("incompatible", f"agenda core {info.get('version')} is too old for the TUI (needs >= {'.'.join(map(str, MIN_CORE_VERSION))}); "
                                       "update the plugin from the fork: https://github.com/oureyes/hermes-agenda")
    if info.get("storage") != "ok":
        raise CliError("store", f"the agenda store at {info.get('store')} is not readable ({info.get('storage')}); try again shortly")
    return info


class AgendaClient:
    def __init__(self, cli_path, env=None, timeout=20.0):
        self.cli_path = Path(cli_path)
        # The TUI is a personal agenda manager: it always names its project scope explicitly, so
        # the agent-oriented cwd default must not leak in from the launching shell.
        base = dict(os.environ if env is None else env)
        base["AGENDA_PROJECT"] = "personal"
        self.env = base
        self.timeout = timeout

    def _argv(self, args):
        if os.access(self.cli_path, os.X_OK):
            return [str(self.cli_path), *args]
        return [sys.executable, str(self.cli_path), *args]

    async def run(self, *args, timeout=None):
        """One CLI call -> its parsed JSON envelope. Raises CliError on any failure."""
        if not self.cli_path.is_file():
            raise CliError("missing", f"agenda executable not found: {self.cli_path}")
        try:
            proc = await asyncio.create_subprocess_exec(
                *self._argv(args), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=self.env)
        except FileNotFoundError as e:
            raise CliError("missing", f"can't run {self.cli_path}: {e}")
        except OSError as e:
            raise CliError("missing", f"can't run {self.cli_path}: {e}")
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout if timeout is not None else self.timeout)
        except asyncio.TimeoutError:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
            raise CliError("timeout", f"agenda {' '.join(args[:1])} timed out after {timeout if timeout is not None else self.timeout}s")
        except asyncio.CancelledError:
            # the worker was cancelled (app exit, exclusive refresh): never leave an orphaned CLI child
            if proc.returncode is None:
                proc.kill()
            raise
        text = out.decode("utf-8", "replace").strip()
        try:
            body = json.loads(text)
        except ValueError:
            snippet = (text or err.decode("utf-8", "replace").strip())[:200]
            raise CliError("protocol", f"agenda returned no JSON (exit {proc.returncode}): {snippet}")
        if not isinstance(body, dict) or "ok" not in body:
            raise CliError("protocol", f"unexpected agenda response: {text[:200]}")
        if not body["ok"]:
            message = str(body.get("error", "unknown error"))
            if message.startswith("error: conflict"):
                kind = "conflict"
            elif proc.returncode == 2:
                kind = "usage"
            elif "schema" in message or "not valid JSON" in message or "malformed" in message:
                kind = "store"
            else:
                kind = "tool"
            raise CliError(kind, message)
        return body

    async def info(self, timeout=8.0):
        return await self.run("info", timeout=timeout)

    async def items(self, timeout=None, **filters):
        args = ["items"]
        for key, value in filters.items():
            if value in (None, "", False):
                continue
            if key == "desc":
                args.append("--desc")
            else:
                args += [f"--{key.replace('_', '-')}", str(value)]
        return (await self.run(*args, timeout=timeout))["items"]

    async def records(self, timeout=None, **filters):
        args = ["records"]
        for key, value in filters.items():
            if value in (None, "", False):
                continue
            args += [f"--{key.replace('_', '-')}", str(value)]
        return (await self.run(*args, timeout=timeout))["records"]

    async def counts(self, project=None, timeout=None):
        args = ["counts"] + (["--project", project] if project else [])
        return (await self.run(*args, timeout=timeout))["counts"]

    async def call(self, arguments, timeout=None):
        """One tool call (add/edit/done/drop/snooze/state/reopen/move) as a JSON argument object.

        The JSON travels as a single argv element — no shell, no interpolation of user input.
        Returns the envelope; a successful write carries the committed `item` with its new rev.
        """
        return await self.run("--json", "call", json.dumps(arguments, ensure_ascii=False), timeout=timeout)
