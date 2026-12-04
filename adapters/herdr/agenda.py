#!/usr/bin/env python3
"""Agenda Herdr adapter (INC-004): a thin host glue layer, stdlib only, Python 3.10+.

Herdr is only the host. Every Agenda operation goes through the canonical Agenda CLI and its
standalone TUI (`agenda tui ...`): one core, one store, HermesAlarms as the sole reminder
scheduler. This script never reads or writes the task storage files, never re-implements project
resolution (a workspace path is passed verbatim to `--project` and the core resolves it), and
never modifies Herdr configuration.

Modes (declared in herdr-plugin.toml):
  action <panel|dashboard|capture|workspace|close|doctor>
      Detached action: open-or-focus a pane, close the plugin's panes, or run read-only
      diagnostics. Prints one JSON report (doctor prints a human-readable report); the output
      lands in `herdr plugin log list --plugin agenda`. Exit 0 success, 1 failure.
  pane <panel|dashboard|workspace|capture>
      Runs inside the Herdr pane/popup: resolves the canonical CLI and execs `agenda tui ...`
      so the TUI owns the terminal. Exit codes are the TUI's (0 normal, 1 error, 2 usage,
      3 missing textual).

Context comes from Herdr's injected environment (HERDR_PLUGIN_CONTEXT_JSON, HERDR_PLUGIN_ROOT,
HERDR_PLUGIN_CONFIG_DIR, HERDR_PLUGIN_STATE_DIR, HERDR_BIN_PATH). User config lives in
HERDR_PLUGIN_CONFIG_DIR/config.json; adapter-only runtime state in HERDR_PLUGIN_STATE_DIR/panes.json.
See docs/herdr.md for install/update/uninstall, keybindings and limitations.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PLUGIN_ID = "agenda"
ACTIONS = ("panel", "dashboard", "capture", "workspace", "close", "doctor")
PANES = ("panel", "dashboard", "workspace", "capture")
# Manifest pane titles; used (with a foreground-process check) to recover owned panes after a
# pane move or state loss. Keep in sync with herdr-plugin.toml.
PANE_TITLES = {"panel": "Agenda", "dashboard": "Agenda dashboard",
               "capture": "Agenda capture", "workspace": "Agenda (workspace)"}
PLACEMENTS = ("overlay", "popup", "split", "tab", "zoomed")
DIRECTIONS = ("right", "down")

CONFIG_DEFAULTS = {
    "cli_path": "",               # empty: auto-resolve the canonical agenda executable
    "global_project": "all",      # scope of the global panel/dashboard (name, path, personal or all)
    "panel_placement": "split",
    "dashboard_placement": "tab",
    "split_direction": "right",
    "capture_width": "70%",
    "capture_height": "60%",
}

HERDR_TIMEOUT = 15.0
CLI_TIMEOUT = 20.0


# ---------------------------------------------------------------- environment / context

def plugin_root(env):
    return Path(env.get("HERDR_PLUGIN_ROOT") or Path(__file__).resolve().parent)


def config_dir(env):
    if env.get("HERDR_PLUGIN_CONFIG_DIR"):
        return Path(env["HERDR_PLUGIN_CONFIG_DIR"])
    return Path(env.get("XDG_CONFIG_HOME") or Path(env.get("HOME", "~")).expanduser() / ".config") / "agenda-herdr"


def state_dir(env):
    if env.get("HERDR_PLUGIN_STATE_DIR"):
        return Path(env["HERDR_PLUGIN_STATE_DIR"])
    base = env.get("XDG_STATE_HOME") or Path(env.get("HOME", "~")).expanduser() / ".local" / "state"
    return Path(base) / "agenda-herdr"


def load_context(env):
    """Herdr's invocation context; missing or corrupt JSON degrades to an empty context."""
    try:
        ctx = json.loads(env.get("HERDR_PLUGIN_CONTEXT_JSON") or "{}")
        return ctx if isinstance(ctx, dict) else {}
    except (ValueError, TypeError):
        return {}


def workspace_path(ctx):
    """The workspace's project path, most specific first. Passed verbatim to the CLI's --project;
    the core (not this adapter) resolves git remote / folder / personal."""
    wt = ctx.get("worktree")
    if isinstance(wt, dict) and isinstance(wt.get("checkout_path"), str) and wt["checkout_path"]:
        return wt["checkout_path"]
    for key in ("workspace_cwd", "focused_pane_cwd"):
        v = ctx.get(key)
        if isinstance(v, str) and v:
            return v
    return None


# ---------------------------------------------------------------- user config (validated)

def _validated_config(values):
    out = dict(CONFIG_DEFAULTS)
    for key in CONFIG_DEFAULTS:
        if key not in values:
            continue
        v = values[key]
        if key in ("cli_path", "global_project"):
            if isinstance(v, str) and v.strip():
                out[key] = v.strip()
        elif key in ("panel_placement", "dashboard_placement"):
            if isinstance(v, str) and v in PLACEMENTS and v != "popup":
                out[key] = v
        elif key == "split_direction":
            if v in DIRECTIONS:
                out[key] = v
        elif key in ("capture_width", "capture_height"):
            if isinstance(v, int) and v > 0:
                out[key] = v
            elif isinstance(v, str) and v.strip():
                out[key] = v.strip()
    return out


def load_config(env):
    """Loading never creates or repairs the file; a corrupt file warns and falls back to defaults."""
    path = config_dir(env) / "config.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return dict(CONFIG_DEFAULTS), None
    except OSError as e:
        return dict(CONFIG_DEFAULTS), f"can't read {path}: {e}; using defaults"
    try:
        values = json.loads(raw)
        if not isinstance(values, dict):
            raise ValueError("not a JSON object")
    except ValueError as e:
        return dict(CONFIG_DEFAULTS), f"corrupt config {path}: {e}; using defaults (file left untouched)"
    return _validated_config(values), None


# ---------------------------------------------------------------- adapter-only runtime state

def load_state(env):
    path = state_dir(env) / "panes.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("panes"), dict):
            return {"version": 1, "panes": data["panes"]}, None
        raise ValueError("unexpected shape")
    except FileNotFoundError:
        return {"version": 1, "panes": {}}, None
    except (OSError, ValueError) as e:
        return {"version": 1, "panes": {}}, f"state file {path} unreadable ({e}); starting empty"


def save_state(env, state):
    """Atomic tmp+replace; the state dir is adapter-owned (Herdr creates it)."""
    directory = state_dir(env)
    directory.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".panes-", suffix=".tmp", dir=str(directory))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, str(directory / "panes.json"))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------- canonical CLI resolution

def venv_bin(env):
    """The permanent Textual venv the persistent launcher uses (overridable with $AGENDA_VENV)."""
    override = env.get("AGENDA_VENV")
    base = Path(override).expanduser() if override else Path(env.get("HOME", "~")).expanduser() / ".local" / "share" / "agenda" / "venv"
    candidate = base / "bin"
    return candidate if candidate.is_dir() else None


def resolve_cli(cfg, env, root):
    """Same chain as the TUI (docs/tui.md §6) plus the persistent launcher and the Hermes install:
    config cli_path -> $AGENDA_CLI -> the repo's bin/agenda next to this adapter -> `agenda` on
    PATH -> ${HERMES_HOME:-~/.hermes}/plugins/agenda/bin/agenda. Returns (path|None, tried)."""
    import shutil
    hermes_home = Path(env.get("HERMES_HOME") or Path(env.get("HOME", "~")).expanduser() / ".hermes")
    candidates = [
        ("config cli_path", cfg.get("cli_path") or None),
        ("$AGENDA_CLI", env.get("AGENDA_CLI")),
        ("repo bin/agenda", str(root.parent.parent / "bin" / "agenda")),
        ("agenda on PATH", shutil.which("agenda", path=env.get("PATH"))),
        ("Hermes-installed plugin", str(hermes_home / "plugins" / "agenda" / "bin" / "agenda")),
    ]
    tried = []
    for label, c in candidates:
        if not c:
            continue
        p = Path(os.path.expanduser(c))
        tried.append(f"{label}: {p}")
        if p.is_file():
            return p, tried
    return None, tried


def tui_exec_env(env):
    """Environment for the TUI exec: prepend the permanent Textual venv to PATH (the launcher's
    convention) so `env python3` shebangs find textual; drop the agent-oriented AGENDA_PROJECT
    because the adapter always names the TUI's scope explicitly with --project."""
    out = dict(env)
    out.pop("AGENDA_PROJECT", None)
    vb = venv_bin(env)
    if vb:
        out["PATH"] = str(vb) + os.pathsep + out.get("PATH", "")
    return out


# ---------------------------------------------------------------- herdr CLI (argv, never shell)

def herdr_bin(env):
    return env.get("HERDR_BIN_PATH") or "herdr"


def herdr(args, env, timeout=HERDR_TIMEOUT):
    """One Herdr CLI call -> {"ok", "result"|"error", "rc", "raw"}. JSON when the command emits it."""
    argv = [herdr_bin(env), *args]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              env={k: v for k, v in env.items() if isinstance(v, str)})
    except FileNotFoundError:
        return {"ok": False, "error": f"herdr executable not found: {argv[0]}", "rc": None, "raw": ""}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"herdr {' '.join(args[:2])} timed out after {timeout}s", "rc": None, "raw": ""}
    raw = (proc.stdout or "").strip()
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    if isinstance(body, dict):
        if proc.returncode == 0 and "result" in body:
            return {"ok": True, "result": body["result"], "rc": proc.returncode, "raw": raw}
        if proc.returncode == 0 and "error" not in body:
            # some commands (e.g. `status server --json`) print a bare JSON object
            return {"ok": True, "result": body, "rc": proc.returncode, "raw": raw}
        err = body.get("error") or {}
        msg = err.get("message") if isinstance(err, dict) else str(err)
        code = err.get("code") if isinstance(err, dict) else None
        return {"ok": False, "error": msg or raw or f"exit {proc.returncode}", "code": code,
                "rc": proc.returncode, "raw": raw}
    ok = proc.returncode == 0
    return {"ok": ok, "result": raw if ok else None,
            "error": None if ok else (raw or (proc.stderr or "").strip() or f"exit {proc.returncode}"),
            "rc": proc.returncode, "raw": raw}


def pane_alive(pane_id, env):
    return bool(pane_id) and herdr(["pane", "get", pane_id], env)["ok"]


def _foreground_argv(pane_id, env):
    r = herdr(["pane", "process-info", "--pane", pane_id], env)
    if not r["ok"]:
        return []
    result = r["result"] or {}
    info = result.get("process_info") or result
    argv = []
    for proc in info.get("foreground_processes") or []:
        if isinstance(proc.get("argv"), list) and proc["argv"]:
            argv.append([str(a) for a in proc["argv"]])
        elif proc.get("cmdline"):
            argv.append(str(proc["cmdline"]).split())
    return argv


def _is_agenda_tui(argv):
    """Foreground process is the canonical Agenda CLI running its TUI."""
    return any("tui" in a and any(Path(x).name == "agenda" or x == "agenda" for x in a) for a in argv)


def _project_arg(argv):
    """The --project value of one argv list (None when absent)."""
    if "--project" in argv:
        i = argv.index("--project")
        if i + 1 < len(argv):
            return argv[i + 1]
    return None


def _matches_entrypoint(argv, entrypoint, project, cfg):
    """Best-effort view match so recovery adopts the right Agenda view, not just any Agenda pane.
    project=None means 'any project' (used by close)."""
    for a in argv:
        if not _is_agenda_tui([a]):
            continue
        compact, capture = "--compact" in a, "--capture" in a
        proj = _project_arg(a)
        if entrypoint == "capture":
            return capture
        if entrypoint == "dashboard":
            return not compact and not capture
        if entrypoint == "panel":
            return compact and not capture and proj in (None, cfg["global_project"])
        if entrypoint == "workspace":
            if not compact or capture:
                return False
            return proj == project if project else proj not in (None, cfg["global_project"])
    return False


def find_owned_panes(cfg, env):
    """Recover live panes this plugin opened after a pane move (new pane id) or state loss:
    candidates by pane/terminal title, then verify the foreground process really is `agenda tui`
    with a matching view. One snapshot; never returns an unverified pane. -> [(pane_id, entrypoint)]."""
    snap = herdr(["api", "snapshot"], env)
    if not snap["ok"]:
        return []
    found = []
    for pane in (snap["result"] or {}).get("panes") or []:
        title = pane.get("label") or pane.get("title") or ""
        term = pane.get("terminal_title") or pane.get("terminal_title_stripped") or ""
        pid = pane.get("pane_id")
        if not pid or (title not in PANE_TITLES.values() and not term.startswith("AGENDA")):
            continue
        argv = _foreground_argv(pid, env)
        for entrypoint in ("panel", "dashboard", "workspace"):
            if _matches_entrypoint(argv, entrypoint, None, cfg):
                found.append((pid, entrypoint))
                break
    return found


def find_owned_pane(entrypoint, project, cfg, env):
    """First verified owned pane for one entrypoint/project (open-or-focus recovery)."""
    snap = herdr(["api", "snapshot"], env)
    if not snap["ok"]:
        return None
    for pane in (snap["result"] or {}).get("panes") or []:
        title = pane.get("label") or pane.get("title") or ""
        term = pane.get("terminal_title") or pane.get("terminal_title_stripped") or ""
        if title != PANE_TITLES.get(entrypoint) and not term.startswith("AGENDA"):
            continue
        pid = pane.get("pane_id")
        if pid and _matches_entrypoint(_foreground_argv(pid, env), entrypoint, project, cfg):
            return pid
    return None


# ---------------------------------------------------------------- open-or-focus

def _open_args(entrypoint, placement, cfg, ctx, project, env):
    args = ["plugin", "pane", "open", "--plugin", PLUGIN_ID, "--entrypoint", entrypoint,
            "--placement", placement]
    ws = ctx.get("workspace_id")
    focused = ctx.get("focused_pane_id")
    if placement in ("split", "zoomed", "overlay"):
        if focused:
            args += ["--target-pane", focused]
        if placement == "split":
            args += ["--direction", cfg["split_direction"]]
    elif placement == "tab" and ws:
        args += ["--workspace", ws]
    path = workspace_path(ctx)
    if path:
        args += ["--cwd", path]
    if project:
        args += ["--env", f"AGENDA_HERDR_PROJECT={project}"]
    args.append("--focus")
    return args


def open_or_focus(scope_key, entrypoint, placement, cfg, ctx, env, project=None):
    """Duplicate-safe: focus the tracked live pane, else recover a verified owned pane, else open
    one new pane and record it. Returns a JSON-able report dict."""
    state, warn = load_state(env)
    rec = state["panes"].get(scope_key)
    if rec and pane_alive(rec.get("pane_id"), env):
        r = herdr(["plugin", "pane", "focus", rec["pane_id"]], env)
        if r["ok"]:
            return {"ok": True, "action": scope_key, "result": "focused", "pane_id": rec["pane_id"],
                    **({"warning": warn} if warn else {})}
    owned = find_owned_pane(entrypoint, project, cfg, env)
    if owned:
        state["panes"][scope_key] = {"pane_id": owned, "entrypoint": entrypoint,
                                     "workspace_id": ctx.get("workspace_id"), "project": project,
                                     "opened_unix_ms": int(time.time() * 1000)}
        save_state(env, state)
        r = herdr(["plugin", "pane", "focus", owned], env)
        return {"ok": bool(r["ok"]), "action": scope_key, "result": "focused" if r["ok"] else "error",
                "pane_id": owned, "recovered": True, **({} if r["ok"] else {"error": r["error"]})}
    args = _open_args(entrypoint, placement, cfg, ctx, project, env)
    r = herdr(args, env)
    if not r["ok"]:
        return {"ok": False, "action": scope_key, "result": "error", "error": r["error"],
                **({"code": r["code"]} if r.get("code") else {})}
    result = r["result"] or {}
    plugin_pane = result.get("plugin_pane") or {}
    pane = plugin_pane.get("pane") or result.get("pane") or plugin_pane
    pane_id = pane.get("pane_id")
    if pane_id:
        state["panes"][scope_key] = {"pane_id": pane_id, "entrypoint": entrypoint,
                                     "workspace_id": ctx.get("workspace_id"), "project": project,
                                     "opened_unix_ms": int(time.time() * 1000)}
        save_state(env, state)
    return {"ok": True, "action": scope_key, "result": "opened", "pane_id": pane_id,
            **({"warning": warn} if warn else {})}


# ---------------------------------------------------------------- actions

def action_panel(cfg, ctx, env):
    return open_or_focus("panel", "panel", cfg["panel_placement"], cfg, ctx, env,
                         project=cfg["global_project"])


def action_dashboard(cfg, ctx, env):
    return open_or_focus("dashboard", "dashboard", cfg["dashboard_placement"], cfg, ctx, env,
                         project=cfg["global_project"])


def action_workspace(cfg, ctx, env):
    path = workspace_path(ctx)
    if not path:
        return {"ok": False, "action": "workspace", "result": "error",
                "error": "no workspace context (workspace_cwd/worktree/focused pane); "
                         "invoke from a workspace, or use agenda.panel for the global list"}
    ws = ctx.get("workspace_id") or path
    return open_or_focus(f"workspace:{ws}", "workspace", cfg["panel_placement"], cfg, ctx, env,
                         project=path)


def action_capture(cfg, ctx, env):
    args = ["plugin", "pane", "open", "--plugin", PLUGIN_ID, "--entrypoint", "capture",
            "--placement", "popup", "--width", str(cfg["capture_width"]),
            "--height", str(cfg["capture_height"])]
    path = workspace_path(ctx)
    if path:
        args += ["--env", f"AGENDA_HERDR_PROJECT={path}"]
    r = herdr(args, env)
    if not r["ok"]:
        hint = " (another Herdr modal is open; close it and retry)" if r.get("code") == "ui_busy" else ""
        return {"ok": False, "action": "capture", "result": "error", "error": f"{r['error']}{hint}"}
    return {"ok": True, "action": "capture", "result": "opened",
            "project": path or "personal", "note": "popup closes when the capture form exits"}


def action_close(cfg, ctx, env):
    state, warn = load_state(env)
    closed, failed = [], []
    targets = {}
    for key, rec in state["panes"].items():
        if rec.get("pane_id"):
            targets[rec["pane_id"]] = key
    # Also recover moved/untracked panes of this plugin (verified by foreground process), so close
    # really closes the plugin's panes; unverified panes are never touched.
    for pid, entrypoint in find_owned_panes(cfg, env):
        targets.setdefault(pid, f"recovered:{entrypoint}")
    for pid, key in targets.items():
        if not pane_alive(pid, env):
            state["panes"].pop(key, None)
            continue
        r = herdr(["plugin", "pane", "close", pid], env)
        if r["ok"]:
            closed.append(pid)
            state["panes"].pop(key, None)
        else:
            failed.append({"pane_id": pid, "error": r["error"]})
    save_state(env, state)
    out = {"ok": not failed, "action": "close", "result": "closed", "closed": closed}
    if failed:
        out["failed"] = failed
    if warn:
        out["warning"] = warn
    if not closed and not failed:
        out["note"] = "no live Agenda panes were open"
    return out


# ---------------------------------------------------------------- doctor (read-only)

def doctor(cfg, cfg_warning, env):
    """Non-destructive diagnostics. Never writes the store, the user config or Herdr config."""
    lines, critical = [], False

    def ok(msg):
        lines.append(f"ok: {msg}")

    def warn(msg):
        lines.append(f"warn: {msg}")

    def fail(msg):
        nonlocal critical
        critical = True
        lines.append(f"FAIL: {msg}")

    root = plugin_root(env)
    ok(f"adapter root: {root}")
    hb = herdr_bin(env)
    ver = herdr(["--version"], env)
    if ver["ok"]:
        ok(f"herdr: {ver['raw']} ({hb})")
    else:
        fail(f"herdr binary not usable: {ver['error']} ({hb})")
    status = herdr(["status", "server", "--json"], env)
    if status["ok"]:
        ok("herdr server reachable")
    else:
        fail(f"herdr server not reachable: {status['error']}")
    reg = herdr(["plugin", "list", "--plugin", PLUGIN_ID, "--json"], env)
    if reg["ok"]:
        plugins = (reg["result"] or {}).get("plugins") or []
        mine = [p for p in plugins if p.get("id") == PLUGIN_ID or p.get("plugin_id") == PLUGIN_ID]
        if mine:
            p = mine[0]
            state_word = "enabled" if p.get("enabled", True) else "DISABLED"
            ok(f"plugin registered ({state_word})")
            for w in p.get("warnings") or []:
                warn(f"plugin warning: {w}")
        else:
            fail(f"plugin '{PLUGIN_ID}' not registered; link or install it (docs/herdr.md)")
    else:
        fail(f"can't list plugins: {reg['error']}")
    ok(f"python: {sys.version.split()[0]} ({sys.executable})")
    if sys.version_info < (3, 10):
        fail("Python 3.10+ is required")
    cli, tried = resolve_cli(cfg, env, root)
    if cli:
        ok(f"canonical CLI: {cli}")
        try:
            proc = subprocess.run([str(cli), "info"], capture_output=True, text=True,
                                  timeout=CLI_TIMEOUT, env={k: v for k, v in env.items() if isinstance(v, str)})
            body = json.loads(proc.stdout)
            if proc.returncode == 0 and body.get("ok"):
                ok(f"core {body.get('version')} schema {body.get('schema')} storage={body.get('storage')}")
                ok(f"store (via AGENDA_DIR): {body.get('store')}")
                if body.get("storage") != "ok":
                    warn(f"store not readable: {body.get('storage')}")
                if tuple(int(x) for x in str(body.get("version", "0")).split(".")[:3]) < (1, 3, 0):
                    fail("core older than 1.3.0: update the Agenda plugin from oureyes/hermes-agenda")
            else:
                fail(f"agenda info failed: {(proc.stdout or proc.stderr).strip()[:200]}")
        except FileNotFoundError:
            fail(f"can't execute {cli}")
        except subprocess.TimeoutExpired:
            fail(f"agenda info timed out after {CLI_TIMEOUT}s")
        except (ValueError, OSError) as e:
            fail(f"agenda info unreadable: {e}")
    else:
        fail("no canonical agenda CLI found; tried:\n  " + "\n  ".join(tried))
    vb = venv_bin(env)
    if vb:
        probe = subprocess.run([str(vb / "python3"), "-c", "import textual; print(textual.__version__)"],
                               capture_output=True, text=True, timeout=CLI_TIMEOUT)
        if probe.returncode == 0:
            ok(f"textual {probe.stdout.strip()} in permanent venv {vb.parent}")
        else:
            fail(f"textual missing in {vb.parent}: python3 -m pip install textual (into that venv)")
    else:
        probe = subprocess.run([sys.executable, "-c", "import textual"], capture_output=True, text=True)
        if probe.returncode == 0:
            ok("textual importable by the current python")
        else:
            warn("no permanent venv (~/.local/share/agenda/venv) and textual not importable; "
                 "the TUI will exit 3 until textual is installed")
    cd, sd = config_dir(env), state_dir(env)
    ok(f"config dir: {cd}" + ("" if cd.is_dir() else " (not created yet)"))
    if cfg_warning:
        warn(cfg_warning)
    ok(f"state dir: {sd}" + ("" if sd.is_dir() else " (not created yet)"))
    for label, d in (("config", cd), ("state", sd)):
        if d.is_dir() and not os.access(d, os.W_OK):
            fail(f"{label} dir not writable: {d}")
    state, swarn = load_state(env)
    if swarn:
        warn(swarn)
    live = 0
    for key, rec in state["panes"].items():
        if pane_alive(rec.get("pane_id"), env):
            live += 1
            ok(f"tracked pane {key}: {rec['pane_id']} (live)")
        else:
            warn(f"tracked pane {key}: {rec.get('pane_id')} (stale; will be replaced on next open)")
    ok(f"tracked live panes: {live}")
    lines.append("doctor: " + ("FAIL" if critical else "PASS") + " (read-only; nothing was modified)")
    return "\n".join(lines), (1 if critical else 0)


# ---------------------------------------------------------------- pane mode (exec the TUI)

def pane_argv(entrypoint, cfg, ctx, env):
    project = env.get("AGENDA_HERDR_PROJECT") or None
    if entrypoint == "workspace":
        project = project or workspace_path(ctx)
        if not project:
            print("agenda-herdr: no workspace context; falling back to the personal list", file=sys.stderr)
            project = "personal"
        return ["tui", "--compact", "--project", project]
    if entrypoint == "capture":
        return ["tui", "--capture"] + (["--project", project] if project else [])
    scope = project or cfg["global_project"]
    if entrypoint == "panel":
        return ["tui", "--compact", "--project", scope]
    return ["tui", "--project", scope]  # dashboard


def run_pane(entrypoint, env):
    cfg, warn = load_config(env)
    if warn:
        print(f"agenda-herdr: {warn}", file=sys.stderr)
    root = plugin_root(env)
    cli, tried = resolve_cli(cfg, env, root)
    if not cli:
        print("agenda-herdr: no canonical agenda CLI found; tried:\n  " + "\n  ".join(tried), file=sys.stderr)
        return 1
    args = pane_argv(entrypoint, cfg, load_context(env), env)
    exec_env = tui_exec_env(env)
    if os.access(cli, os.X_OK):
        argv = [str(cli), *args]
    else:
        vb = venv_bin(env)
        interpreter = str(vb / "python3") if vb and (vb / "python3").is_file() else sys.executable
        argv = [interpreter, str(cli), *args]
    try:
        os.execve(argv[0], argv, exec_env)
    except OSError as e:
        print(f"agenda-herdr: can't exec {argv[0]}: {e}", file=sys.stderr)
        return 1
    return 1  # unreachable


# ---------------------------------------------------------------- entry

def main(argv, env=None):
    env = os.environ if env is None else env
    if len(argv) >= 2 and argv[0] == "action" and argv[1] in ACTIONS:
        cfg, warn = load_config(env)
        ctx = load_context(env)
        name = argv[1]
        if name == "doctor":
            report, rc = doctor(cfg, warn, env)
            print(report)
            return rc
        handler = {"panel": action_panel, "dashboard": action_dashboard, "workspace": action_workspace,
                   "capture": action_capture, "close": action_close}[name]
        try:
            report = handler(cfg, ctx, env)
        except OSError as e:
            report = {"ok": False, "action": name, "result": "error", "error": str(e)}
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report.get("ok") else 1
    if len(argv) >= 2 and argv[0] == "pane" and argv[1] in PANES:
        return run_pane(argv[1], env)
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
