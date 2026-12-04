"""Herdr adapter integration tests — the adapter against the REAL canonical CLI with an explicit
temporary AGENDA_DIR (never personal data), and pane-exec delegation against a recording fake CLI.
Herdr itself is faked (argv recorded); no real Herdr session, no Textual needed. Stdlib only.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ADAPTER = ROOT / "adapters" / "herdr" / "agenda.py"
BIN = ROOT / "bin" / "agenda"

sys.path.insert(0, str(ROOT))
from tests.herdr.test_adapter import FAKE_HERDR  # noqa: E402  (same fake herdr as the unit tests)

FAKE_CLI = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
rec = {"argv": sys.argv, "executable": sys.executable,
       "env": {k: os.environ.get(k) for k in ("PATH", "AGENDA_PROJECT", "AGENDA_DIR",
                                              "AGENDA_HERDR_PROJECT", "HERMES_HOME")}}
Path(os.environ["FAKE_CLI_RECORD"]).write_text(json.dumps(rec))
sys.exit(int(os.environ.get("FAKE_CLI_EXIT", "0")))
'''


class IntegrationBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.store = self.base / "store"
        self.fake = self.base / "fake-herdr"
        self.fake.write_text(FAKE_HERDR)
        self.fake.chmod(0o755)
        self.calls_path = self.base / "calls.jsonl"
        self.hstate = self.base / "herdr-state.json"
        self.env = {
            **os.environ,
            "HERDR_BIN_PATH": str(self.fake),
            "HERDR_PLUGIN_ROOT": str(ROOT / "adapters" / "herdr"),
            "HERDR_PLUGIN_CONFIG_DIR": str(self.base / "config"),
            "HERDR_PLUGIN_STATE_DIR": str(self.base / "state"),
            "FAKE_HERDR_STATE": str(self.hstate),
            "FAKE_HERDR_CALLS": str(self.calls_path),
            "AGENDA_DIR": str(self.store),
            "HERMES_HOME": str(self.base / "hermes"),
            "AGENDA_TUI_CONFIG": str(self.base / "tui.json"),
        }
        self.env.pop("AGENDA_PROJECT", None)
        self.env.pop("AGENDA_CLI", None)
        self.env.pop("HERDR_PLUGIN_CONTEXT_JSON", None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_adapter(self, *args, env=None):
        return subprocess.run([sys.executable, str(ADAPTER), *args], capture_output=True,
                              text=True, env=env or self.env, timeout=60)

    def calls(self):
        if not self.calls_path.exists():
            return []
        return [json.loads(line) for line in self.calls_path.read_text().splitlines()]


class RealCliDoctorTest(IntegrationBase):
    def test_doctor_reads_real_cli_with_temp_store_and_creates_nothing(self):
        self.env["AGENDA_CLI"] = str(BIN)
        proc = self.run_adapter("action", "doctor")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("doctor: PASS", proc.stdout)
        self.assertIn(f"store (via AGENDA_DIR): {self.store}", proc.stdout)
        self.assertIn("schema 2", proc.stdout)
        self.assertFalse(self.store.exists())          # info is read-only: no store created
        self.assertFalse((self.base / "hermes" / "agenda").exists())

    def test_doctor_reflects_seeded_temp_store(self):
        add = subprocess.run([str(BIN), "add", "integration seed", "--project", "personal"],
                             capture_output=True, text=True,
                             env={**self.env, "AGENDA_PROJECT": "personal"}, timeout=60)
        self.assertEqual(add.returncode, 0, add.stderr)
        self.assertTrue(self.store.exists())
        self.env["AGENDA_CLI"] = str(BIN)
        proc = self.run_adapter("action", "doctor")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("storage=ok", proc.stdout)
        # the seed lives only in the temp store
        listing = subprocess.run([str(BIN), "items", "--project", "all"], capture_output=True,
                                 text=True, env=self.env, timeout=60)
        self.assertIn("integration seed", listing.stdout)


class PaneExecDelegationTest(IntegrationBase):
    def setUp(self):
        super().setUp()
        # a fake plugin tree whose repo sibling bin/agenda is a recording fake CLI
        self.plugin_root = self.base / "repo" / "adapters" / "herdr"
        self.plugin_root.mkdir(parents=True)
        (self.base / "repo" / "bin").mkdir()
        self.fake_cli = self.base / "repo" / "bin" / "agenda"
        self.fake_cli.write_text(FAKE_CLI)
        self.fake_cli.chmod(0o755)
        self.record = self.base / "cli-record.json"
        self.env["HERDR_PLUGIN_ROOT"] = str(self.plugin_root)
        self.env["FAKE_CLI_RECORD"] = str(self.record)
        # Hermetic PATH: a python3 for the fake CLI's `env python3` shebang, but no `agenda`
        # launcher and no dependence on a real venv or the system PATH (CI stdlib-only job).
        pybin = self.base / "pybin"
        pybin.mkdir()
        (pybin / "python3").symlink_to(sys.executable)
        self.env["PATH"] = str(pybin)

    def recorded(self):
        return json.loads(self.record.read_text())

    def test_panel_execs_canonical_cli_with_compact_global_scope(self):
        proc = self.run_adapter("pane", "panel")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rec = self.recorded()
        self.assertEqual(rec["argv"], [str(self.fake_cli), "tui", "--compact", "--project", "all"])
        self.assertEqual(rec["env"]["AGENDA_DIR"], str(self.store))
        self.assertIsNone(rec["env"]["AGENDA_PROJECT"])

    def test_dashboard_execs_full_tui(self):
        proc = self.run_adapter("pane", "dashboard")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.recorded()["argv"][1:], ["tui", "--project", "all"])

    def test_workspace_pane_uses_action_env_project(self):
        self.env["AGENDA_HERDR_PROJECT"] = "/repo/ws"
        proc = self.run_adapter("pane", "workspace")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.recorded()["argv"][1:], ["tui", "--compact", "--project", "/repo/ws"])

    def test_workspace_pane_context_fallback(self):
        self.env["HERDR_PLUGIN_CONTEXT_JSON"] = json.dumps({"workspace_cwd": "/repo/ctx"})
        proc = self.run_adapter("pane", "workspace")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.recorded()["argv"][1:], ["tui", "--compact", "--project", "/repo/ctx"])

    def test_capture_pane_prefill(self):
        self.env["AGENDA_HERDR_PROJECT"] = "/repo/ws"
        proc = self.run_adapter("pane", "capture")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.recorded()["argv"][1:], ["tui", "--capture", "--project", "/repo/ws"])

    def test_venv_prepended_to_path_for_exec(self):
        venv = self.base / "venv"
        (venv / "bin").mkdir(parents=True)
        self.env["AGENDA_VENV"] = str(venv)
        self.env["PATH"] = "/usr/bin"
        proc = self.run_adapter("pane", "panel")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(self.recorded()["env"]["PATH"].startswith(str(venv / "bin") + os.pathsep))

    def test_non_executable_cli_uses_venv_interpreter(self):
        self.fake_cli.chmod(0o644)
        venv = self.base / "venv"
        (venv / "bin").mkdir(parents=True)
        marker = self.base / "interpreter-used.txt"
        wrapper = venv / "bin" / "python3"
        wrapper.write_text(f'#!/bin/sh\necho "$0" > "{marker}"\nexec "{sys.executable}" "$@"\n')
        wrapper.chmod(0o755)
        self.env["AGENDA_VENV"] = str(venv)
        proc = self.run_adapter("pane", "panel")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(marker.read_text().strip(), str(wrapper))  # the venv interpreter was chosen
        rec = self.recorded()
        self.assertEqual(rec["argv"][0], str(self.fake_cli))
        self.assertEqual(rec["argv"][1:], ["tui", "--compact", "--project", "all"])

    def test_cli_exit_code_propagates(self):
        self.env["FAKE_CLI_EXIT"] = "3"
        proc = self.run_adapter("pane", "panel")
        self.assertEqual(proc.returncode, 3)

    def test_missing_cli_diagnostic_exit_1(self):
        self.fake_cli.unlink()
        self.env["HERMES_HOME"] = str(self.base / "absent-hermes")
        proc = self.run_adapter("pane", "panel")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no canonical agenda CLI", proc.stderr)

    def test_manifest_command_works_from_foreign_cwd(self):
        # Regression: `plugin pane open --cwd` overrides the plugin-root cwd; the manifest
        # command must still find agenda.py via HERDR_PLUGIN_ROOT (found live in the lab).
        try:
            import tomllib
        except ImportError:
            self.skipTest("tomllib needs Python 3.11+")
        manifest = tomllib.loads((ROOT / "adapters" / "herdr" / "herdr-plugin.toml").read_text())
        cmd = next(p["command"] for p in manifest["panes"] if p["id"] == "panel")
        env = {**self.env, "HERDR_PLUGIN_ROOT": str(ROOT / "adapters" / "herdr"),
               "AGENDA_CLI": str(self.fake_cli), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        proc = subprocess.run(cmd, cwd=str(self.base), capture_output=True, text=True,
                              env=env, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.recorded()["argv"][1:], ["tui", "--compact", "--project", "all"])


class ActionLifecycleTest(IntegrationBase):
    def test_open_focus_close_lifecycle(self):
        self.env["HERDR_PLUGIN_CONTEXT_JSON"] = json.dumps(
            {"workspace_id": "w1", "focused_pane_id": "w1:p1", "workspace_cwd": "/repo/ws"})
        p1 = self.run_adapter("action", "panel")
        self.assertEqual(p1.returncode, 0, p1.stderr)
        self.assertEqual(json.loads(p1.stdout)["result"], "opened")
        p2 = self.run_adapter("action", "panel")
        self.assertEqual(json.loads(p2.stdout)["result"], "focused")
        p3 = self.run_adapter("action", "close")
        self.assertEqual(p3.returncode, 0, p3.stderr)
        self.assertEqual(json.loads(p3.stdout)["closed"], ["w1:p9"])
        opens = [c for c in self.calls() if c[:3] == ["plugin", "pane", "open"]]
        self.assertEqual(len(opens), 1)
        state = json.loads((self.base / "state" / "panes.json").read_text())
        self.assertEqual(state["panes"], {})

    def test_capture_action_then_pane_prefill_chain(self):
        self.env["HERDR_PLUGIN_CONTEXT_JSON"] = json.dumps({"workspace_cwd": "/repo/ws"})
        proc = self.run_adapter("action", "capture")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        opened = [c for c in self.calls() if c[:3] == ["plugin", "pane", "open"]][0]
        self.assertIn("AGENDA_HERDR_PROJECT=/repo/ws", opened)
        self.assertEqual(opened[opened.index("--placement") + 1], "popup")

    def test_workspace_action_passes_path_verbatim_to_core(self):
        # a real git repo path: the core (not the adapter) resolves the project key
        repo = self.base / "wsrepo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin",
                        "git@github.com:example/wsrepo.git"], check=True, capture_output=True)
        self.env["HERDR_PLUGIN_CONTEXT_JSON"] = json.dumps(
            {"workspace_id": "w1", "workspace_cwd": str(repo)})
        proc = self.run_adapter("action", "workspace")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        opened = [c for c in self.calls() if c[:3] == ["plugin", "pane", "open"]][0]
        self.assertIn(f"AGENDA_HERDR_PROJECT={repo}", opened)
        self.assertEqual(opened[opened.index("--cwd") + 1], str(repo))


if __name__ == "__main__":
    unittest.main()
