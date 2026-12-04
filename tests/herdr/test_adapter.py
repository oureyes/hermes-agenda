"""Herdr adapter unit tests — stdlib only, no Textual, no real Herdr, no personal data.

The adapter is exercised against a fake `herdr` executable (argv recorded, scripted responses)
and temporary config/state dirs. Every Agenda CLI contact in these tests uses an explicit
temporary AGENDA_DIR or a fake executable; the real personal store is never touched.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ADAPTER = ROOT / "adapters" / "herdr" / "agenda.py"

spec = importlib.util.spec_from_file_location("herdr_agenda_adapter", ADAPTER)
ad = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ad)

FAKE_HERDR = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
argv = sys.argv[1:]
state_path = Path(os.environ["FAKE_HERDR_STATE"])
state = json.loads(state_path.read_text()) if state_path.exists() else {}
state.setdefault("live", [])
state.setdefault("processes", {})
calls = Path(os.environ["FAKE_HERDR_CALLS"])
with calls.open("a") as f:
    f.write(json.dumps(argv) + "\n")
def out(body, rc=0):
    print(json.dumps(body)); sys.exit(rc)
if argv[:1] == ["--version"]:
    print("herdr 0.9.5-fake"); sys.exit(0)
if argv[:2] == ["status", "server"]:
    print(json.dumps({"running": True, "version": "0.9.5-fake"})); sys.exit(0)   # bare object, no envelope
if argv[:2] == ["plugin", "list"]:
    out({"result": {"plugins": state.get("plugins", [{"id": "agenda", "enabled": True}])}})
if argv[:2] == ["pane", "get"]:
    pid = argv[2]
    if pid in state["live"]:
        out({"result": {"pane_id": pid, "workspace_id": "w1", "tab_id": "w1:t1"}})
    out({"error": {"code": "pane_not_found", "message": f"pane {pid} not found"}}, 1)
if argv[:2] == ["api", "snapshot"]:
    panes = [{"pane_id": p, "label": state.get("titles", {}).get(p), "title": None,
              "terminal_title": state.get("term_titles", {}).get(p)} for p in state["live"]]
    out({"result": {"panes": panes}})
if argv[:2] == ["pane", "process-info"]:
    pid = argv[argv.index("--pane") + 1]
    out({"result": {"process_info": {"foreground_processes": state["processes"].get(pid, [])}}})
if argv[:3] == ["plugin", "pane", "open"]:
    if state.get("open_error"):
        out({"error": state["open_error"]}, 1)
    entry = argv[argv.index("--entrypoint") + 1]
    pid = state.get("next_pane_id", "w1:p9")
    state["live"].append(pid)
    state.setdefault("titles", {})[pid] = {"panel": "Agenda", "dashboard": "Agenda dashboard",
                                           "workspace": "Agenda (workspace)", "capture": "Agenda capture"}[entry]
    state.setdefault("processes", {})[pid] = [{"argv": ["/fake/bin/agenda", "tui"] + state.get("open_argv_tail", [])}]
    state_path.write_text(json.dumps(state))
    out({"result": {"plugin_id": "agenda", "entrypoint": entry,
                    "plugin_pane": {"plugin_id": "agenda", "entrypoint": entry,
                                    "pane": {"pane_id": pid, "label": state["titles"][pid]}},
                    "type": "plugin_pane_opened"}})
if argv[:3] == ["plugin", "pane", "focus"]:
    out({"result": {"pane_id": argv[3]}})
if argv[:3] == ["plugin", "pane", "close"]:
    pid = argv[3]
    if pid in state["live"]:
        state["live"].remove(pid)
        state_path.write_text(json.dumps(state))
    out({"result": {"pane_id": pid}})
out({"error": {"code": "unknown", "message": "fake herdr: unhandled " + " ".join(argv)}}, 1)
'''


class AdapterTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.cfgdir = self.base / "config"
        self.statedir = self.base / "state"
        self.cfgdir.mkdir()
        self.statedir.mkdir()
        self.fake = self.base / "fake-herdr"
        self.fake.write_text(FAKE_HERDR)
        self.fake.chmod(0o755)
        self.calls_path = self.base / "calls.jsonl"
        self.hstate = self.base / "herdr-state.json"
        self.env = {
            **os.environ,
            "HERDR_BIN_PATH": str(self.fake),
            "HERDR_PLUGIN_ROOT": str(ROOT / "adapters" / "herdr"),
            "HERDR_PLUGIN_CONFIG_DIR": str(self.cfgdir),
            "HERDR_PLUGIN_STATE_DIR": str(self.statedir),
            "FAKE_HERDR_STATE": str(self.hstate),
            "FAKE_HERDR_CALLS": str(self.calls_path),
            "AGENDA_DIR": str(self.base / "store"),
            "HERMES_HOME": str(self.base / "hermes"),
            "AGENDA_TUI_CONFIG": str(self.base / "tui.json"),
        }
        self.env.pop("AGENDA_PROJECT", None)
        self.env.pop("AGENDA_CLI", None)
        self.env.pop("HERDR_PLUGIN_CONTEXT_JSON", None)

    def tearDown(self):
        self.tmp.cleanup()

    def set_herdr(self, **kw):
        state = json.loads(self.hstate.read_text()) if self.hstate.exists() else {}
        state.update(kw)
        self.hstate.write_text(json.dumps(state))

    def calls(self):
        if not self.calls_path.exists():
            return []
        return [json.loads(line) for line in self.calls_path.read_text().splitlines()]

    def ctx(self, **kw):
        self.env["HERDR_PLUGIN_CONTEXT_JSON"] = json.dumps(kw)

    def run_action(self, name):
        cfg, warn = ad.load_config(self.env)
        handler = {"panel": ad.action_panel, "dashboard": ad.action_dashboard,
                   "workspace": ad.action_workspace, "capture": ad.action_capture,
                   "close": ad.action_close}[name]
        return handler(cfg, ad.load_context(self.env), self.env)


class ContextTest(AdapterTestBase):
    def test_missing_and_corrupt_context_degrade_to_empty(self):
        self.assertEqual(ad.load_context({}), {})
        self.assertEqual(ad.load_context({"HERDR_PLUGIN_CONTEXT_JSON": "{bad"}), {})
        self.assertEqual(ad.load_context({"HERDR_PLUGIN_CONTEXT_JSON": "[1]"}), {})

    def test_workspace_path_priority(self):
        self.assertEqual(ad.workspace_path({"worktree": {"checkout_path": "/wt"},
                                            "workspace_cwd": "/ws", "focused_pane_cwd": "/fp"}), "/wt")
        self.assertEqual(ad.workspace_path({"workspace_cwd": "/ws", "focused_pane_cwd": "/fp"}), "/ws")
        self.assertEqual(ad.workspace_path({"focused_pane_cwd": "/fp"}), "/fp")
        self.assertIsNone(ad.workspace_path({}))
        self.assertIsNone(ad.workspace_path({"worktree": {"checkout_path": ""}, "workspace_cwd": ""}))


class ConfigTest(AdapterTestBase):
    def test_defaults_and_no_file_created(self):
        cfg, warn = ad.load_config(self.env)
        self.assertEqual(cfg, ad.CONFIG_DEFAULTS)
        self.assertIsNone(warn)
        self.assertFalse((self.cfgdir / "config.json").exists())

    def test_invalid_values_fall_back(self):
        (self.cfgdir / "config.json").write_text(json.dumps({
            "panel_placement": "popup", "dashboard_placement": "bogus", "split_direction": "up",
            "capture_width": "", "global_project": "  ", "cli_path": 5}))
        cfg, warn = ad.load_config(self.env)
        self.assertEqual(cfg, ad.CONFIG_DEFAULTS)
        self.assertIsNone(warn)

    def test_valid_overrides(self):
        (self.cfgdir / "config.json").write_text(json.dumps({
            "panel_placement": "zoomed", "dashboard_placement": "split", "split_direction": "down",
            "capture_width": 80, "capture_height": "50%", "global_project": "personal"}))
        cfg, _ = ad.load_config(self.env)
        self.assertEqual(cfg["panel_placement"], "zoomed")
        self.assertEqual(cfg["dashboard_placement"], "split")
        self.assertEqual(cfg["split_direction"], "down")
        self.assertEqual(cfg["capture_width"], 80)
        self.assertEqual(cfg["capture_height"], "50%")
        self.assertEqual(cfg["global_project"], "personal")

    def test_corrupt_file_warns_and_is_left_untouched(self):
        p = self.cfgdir / "config.json"
        p.write_text("{corrupt")
        cfg, warn = ad.load_config(self.env)
        self.assertEqual(cfg, ad.CONFIG_DEFAULTS)
        self.assertIn("corrupt", warn)
        self.assertEqual(p.read_text(), "{corrupt")


class StateTest(AdapterTestBase):
    def test_roundtrip_and_corrupt_degrades(self):
        state = {"version": 1, "panes": {"panel": {"pane_id": "w1:p1"}}}
        ad.save_state(self.env, state)
        loaded, warn = ad.load_state(self.env)
        self.assertEqual(loaded, state)
        self.assertIsNone(warn)
        self.assertEqual(list(self.statedir.glob(".panes-*")), [])  # no tmp residue
        (self.statedir / "panes.json").write_text("{bad")
        loaded, warn = ad.load_state(self.env)
        self.assertEqual(loaded["panes"], {})
        self.assertIn("unreadable", warn)

    def test_load_missing_is_empty(self):
        loaded, warn = ad.load_state(self.env)
        self.assertEqual(loaded, {"version": 1, "panes": {}})
        self.assertIsNone(warn)


class CliResolutionTest(AdapterTestBase):
    def test_config_path_wins(self):
        target = self.base / "my-agenda"
        target.write_text("#!/bin/sh\n")
        cfg = {**ad.CONFIG_DEFAULTS, "cli_path": str(target)}
        cli, _ = ad.resolve_cli(cfg, self.env, self.base / "adapters" / "herdr")
        self.assertEqual(cli, target)

    def test_env_agenda_cli_second(self):
        target = self.base / "env-agenda"
        target.write_text("#!/bin/sh\n")
        self.env["AGENDA_CLI"] = str(target)
        cli, _ = ad.resolve_cli(ad.CONFIG_DEFAULTS, self.env, self.base / "adapters" / "herdr")
        self.assertEqual(cli, target)

    def test_repo_sibling_third(self):
        root = self.base / "repo" / "adapters" / "herdr"
        root.mkdir(parents=True)
        (self.base / "repo" / "bin").mkdir()
        sibling = self.base / "repo" / "bin" / "agenda"
        sibling.write_text("#!/bin/sh\n")
        cli, _ = ad.resolve_cli(ad.CONFIG_DEFAULTS, self.env, root)
        self.assertEqual(cli, sibling)

    def test_path_launcher_fourth(self):
        bindir = self.base / "bin"
        bindir.mkdir()
        launcher = bindir / "agenda"
        launcher.write_text("#!/bin/sh\n")
        launcher.chmod(0o755)
        self.env["PATH"] = str(bindir)
        cli, _ = ad.resolve_cli(ad.CONFIG_DEFAULTS, self.env, self.base / "adapters" / "herdr")
        self.assertEqual(cli, launcher)

    def test_hermes_installed_fifth(self):
        self.env["PATH"] = str(self.base / "empty")   # no launcher on PATH
        plugin = self.base / "hermes" / "plugins" / "agenda" / "bin"
        plugin.mkdir(parents=True)
        installed = plugin / "agenda"
        installed.write_text("#!/bin/sh\n")
        cli, _ = ad.resolve_cli(ad.CONFIG_DEFAULTS, self.env, self.base / "adapters" / "herdr")
        self.assertEqual(cli, installed)

    def test_none_found_reports_tried(self):
        self.env["PATH"] = str(self.base / "empty")
        cli, tried = ad.resolve_cli(ad.CONFIG_DEFAULTS, self.env, self.base / "adapters" / "herdr")
        self.assertIsNone(cli)
        self.assertTrue(any("Hermes-installed" in t for t in tried))

    def test_venv_path_prepend_and_project_drop(self):
        venv = self.base / "venv"
        (venv / "bin").mkdir(parents=True)
        self.env["AGENDA_VENV"] = str(venv)
        self.env["AGENDA_PROJECT"] = "/some/repo"
        self.env["PATH"] = "/usr/bin"
        out = ad.tui_exec_env(self.env)
        self.assertEqual(out["PATH"], str(venv / "bin") + os.pathsep + "/usr/bin")
        self.assertNotIn("AGENDA_PROJECT", out)

    def test_no_venv_leaves_path(self):
        self.env["AGENDA_VENV"] = str(self.base / "absent")
        self.env["PATH"] = "/usr/bin"
        self.assertEqual(ad.tui_exec_env(self.env)["PATH"], "/usr/bin")


class PaneArgvTest(AdapterTestBase):
    def test_panel_and_dashboard_global(self):
        self.assertEqual(ad.pane_argv("panel", ad.CONFIG_DEFAULTS, {}, self.env),
                         ["tui", "--compact", "--project", "all"])
        self.assertEqual(ad.pane_argv("dashboard", ad.CONFIG_DEFAULTS, {}, self.env),
                         ["tui", "--project", "all"])

    def test_env_project_override(self):
        self.env["AGENDA_HERDR_PROJECT"] = "/repo/x"
        self.assertEqual(ad.pane_argv("panel", ad.CONFIG_DEFAULTS, {}, self.env),
                         ["tui", "--compact", "--project", "/repo/x"])
        self.assertEqual(ad.pane_argv("capture", ad.CONFIG_DEFAULTS, {}, self.env),
                         ["tui", "--capture", "--project", "/repo/x"])

    def test_capture_without_project(self):
        self.assertEqual(ad.pane_argv("capture", ad.CONFIG_DEFAULTS, {}, self.env), ["tui", "--capture"])

    def test_workspace_from_context_and_fallback(self):
        ctx = {"workspace_cwd": "/repo/ws"}
        self.assertEqual(ad.pane_argv("workspace", ad.CONFIG_DEFAULTS, ctx, self.env),
                         ["tui", "--compact", "--project", "/repo/ws"])
        self.assertEqual(ad.pane_argv("workspace", ad.CONFIG_DEFAULTS, {}, self.env),
                         ["tui", "--compact", "--project", "personal"])

    def test_config_global_project(self):
        cfg = {**ad.CONFIG_DEFAULTS, "global_project": "personal"}
        self.assertEqual(ad.pane_argv("dashboard", cfg, {}, self.env), ["tui", "--project", "personal"])


class OwnershipMatchTest(unittest.TestCase):
    CFG = ad.CONFIG_DEFAULTS

    def test_is_agenda_tui(self):
        self.assertTrue(ad._is_agenda_tui([["/x/bin/agenda", "tui", "--compact"]]))
        self.assertTrue(ad._is_agenda_tui([["python3", "/x/bin/agenda", "tui"]]))
        self.assertFalse(ad._is_agenda_tui([["vim", "agenda.txt"]]))
        self.assertFalse(ad._is_agenda_tui([["/x/bin/agenda", "list"]]))

    def test_entrypoint_matching(self):
        panel = [["/x/bin/agenda", "tui", "--compact", "--project", "all"]]
        dash = [["/x/bin/agenda", "tui", "--project", "all"]]
        ws = [["/x/bin/agenda", "tui", "--compact", "--project", "/repo/ws"]]
        cap = [["/x/bin/agenda", "tui", "--capture"]]
        self.assertTrue(ad._matches_entrypoint(panel, "panel", None, self.CFG))
        self.assertFalse(ad._matches_entrypoint(panel, "dashboard", None, self.CFG))
        self.assertTrue(ad._matches_entrypoint(dash, "dashboard", None, self.CFG))
        self.assertTrue(ad._matches_entrypoint(ws, "workspace", "/repo/ws", self.CFG))
        self.assertFalse(ad._matches_entrypoint(ws, "workspace", "/other", self.CFG))
        self.assertTrue(ad._matches_entrypoint(ws, "workspace", None, self.CFG))   # close: any project
        self.assertFalse(ad._matches_entrypoint(panel, "workspace", None, self.CFG))
        self.assertTrue(ad._matches_entrypoint(cap, "capture", None, self.CFG))


class HerdrWrapperTest(AdapterTestBase):
    def test_json_result_and_error(self):
        self.set_herdr(live=["w1:p1"])
        r = ad.herdr(["pane", "get", "w1:p1"], self.env)
        self.assertTrue(r["ok"])
        self.assertEqual(r["result"]["pane_id"], "w1:p1")
        r = ad.herdr(["pane", "get", "w1:pX"], self.env)
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "pane_not_found")

    def test_plain_text_version(self):
        r = ad.herdr(["--version"], self.env)
        self.assertTrue(r["ok"])
        self.assertIn("fake", r["raw"])

    def test_bare_json_object_is_ok(self):
        r = ad.herdr(["status", "server", "--json"], self.env)
        self.assertTrue(r["ok"])
        self.assertTrue(r["result"]["running"])

    def test_missing_binary(self):
        self.env["HERDR_BIN_PATH"] = str(self.base / "absent-herdr")
        r = ad.herdr(["--version"], self.env)
        self.assertFalse(r["ok"])
        self.assertIn("not found", r["error"])


class OpenOrFocusTest(AdapterTestBase):
    def test_open_records_state_and_args(self):
        self.ctx(workspace_id="w1", focused_pane_id="w1:p1", workspace_cwd="/repo/ws")
        report = self.run_action("panel")
        self.assertTrue(report["ok"])
        self.assertEqual(report["result"], "opened")
        self.assertEqual(report["pane_id"], "w1:p9")
        opened = [c for c in self.calls() if c[:3] == ["plugin", "pane", "open"]][0]
        self.assertIn("--placement", opened)
        self.assertEqual(opened[opened.index("--placement") + 1], "split")
        self.assertEqual(opened[opened.index("--target-pane") + 1], "w1:p1")
        self.assertEqual(opened[opened.index("--direction") + 1], "right")
        self.assertEqual(opened[opened.index("--cwd") + 1], "/repo/ws")
        self.assertIn("--focus", opened)
        state, _ = ad.load_state(self.env)
        self.assertEqual(state["panes"]["panel"]["pane_id"], "w1:p9")

    def test_second_invoke_focuses_not_duplicates(self):
        self.run_action("panel")
        report = self.run_action("panel")
        self.assertEqual(report["result"], "focused")
        opens = [c for c in self.calls() if c[:3] == ["plugin", "pane", "open"]]
        focuses = [c for c in self.calls() if c[:3] == ["plugin", "pane", "focus"]]
        self.assertEqual(len(opens), 1)
        self.assertEqual(len(focuses), 1)
        self.assertEqual(focuses[0][3], "w1:p9")

    def test_stale_tracked_pane_reopens(self):
        ad.save_state(self.env, {"version": 1, "panes": {"panel": {"pane_id": "w1:pOLD"}}})
        report = self.run_action("panel")
        self.assertEqual(report["result"], "opened")
        state, _ = ad.load_state(self.env)
        self.assertEqual(state["panes"]["panel"]["pane_id"], "w1:p9")

    def test_recovery_after_pane_move(self):
        # tracked id is dead; a live pane with the manifest title and a verified agenda process
        # exists under a new id (pane move) -> adopt + focus, no new open.
        self.set_herdr(live=["w2:p7"], titles={"w2:p7": "Agenda"},
                       processes={"w2:p7": [{"argv": ["/x/bin/agenda", "tui", "--compact", "--project", "all"]}]})
        ad.save_state(self.env, {"version": 1, "panes": {"panel": {"pane_id": "w1:pOLD"}}})
        report = self.run_action("panel")
        self.assertEqual(report["result"], "focused")
        self.assertTrue(report["recovered"])
        self.assertEqual(report["pane_id"], "w2:p7")
        self.assertEqual([c for c in self.calls() if c[:3] == ["plugin", "pane", "open"]], [])
        state, _ = ad.load_state(self.env)
        self.assertEqual(state["panes"]["panel"]["pane_id"], "w2:p7")

    def test_unverified_lookalike_pane_not_adopted(self):
        self.set_herdr(live=["w1:p3"], titles={"w1:p3": "Agenda"},
                       processes={"w1:p3": [{"argv": ["vim", "notes.txt"]}]})
        report = self.run_action("panel")
        self.assertEqual(report["result"], "opened")  # opened a new pane, did not adopt the fake

    def test_open_error_reported(self):
        self.set_herdr(open_error={"code": "ui_busy", "message": "modal open"})
        report = self.run_action("panel")
        self.assertFalse(report["ok"])
        self.assertEqual(report["code"], "ui_busy")

    def test_dashboard_tab_targets_workspace(self):
        self.ctx(workspace_id="w7", focused_pane_id="w7:p1")
        report = self.run_action("dashboard")
        self.assertTrue(report["ok"])
        opened = [c for c in self.calls() if c[:3] == ["plugin", "pane", "open"]][0]
        self.assertEqual(opened[opened.index("--placement") + 1], "tab")
        self.assertEqual(opened[opened.index("--workspace") + 1], "w7")
        self.assertNotIn("--target-pane", opened)

    def test_workspace_scopes_per_workspace(self):
        self.ctx(workspace_id="w1", workspace_cwd="/repo/a")
        r1 = self.run_action("workspace")
        self.ctx(workspace_id="w2", workspace_cwd="/repo/b")
        self.set_herdr(next_pane_id="w2:p9")
        r2 = self.run_action("workspace")
        self.assertEqual(r1["result"], "opened")
        self.assertEqual(r2["result"], "opened")
        state, _ = ad.load_state(self.env)
        self.assertEqual(set(state["panes"]), {"workspace:w1", "workspace:w2"})
        opens = [c for c in self.calls() if c[:3] == ["plugin", "pane", "open"]]
        self.assertIn("AGENDA_HERDR_PROJECT=/repo/a", opens[0])
        self.assertIn("AGENDA_HERDR_PROJECT=/repo/b", opens[1])

    def test_workspace_without_context_errors(self):
        report = self.run_action("workspace")
        self.assertFalse(report["ok"])
        self.assertIn("no workspace context", report["error"])


class CaptureTest(AdapterTestBase):
    def test_popup_args_and_prefill(self):
        self.ctx(workspace_cwd="/repo/ws")
        report = self.run_action("capture")
        self.assertTrue(report["ok"])
        opened = [c for c in self.calls() if c[:3] == ["plugin", "pane", "open"]][0]
        self.assertEqual(opened[opened.index("--placement") + 1], "popup")
        self.assertEqual(opened[opened.index("--width") + 1], "70%")
        self.assertEqual(opened[opened.index("--height") + 1], "60%")
        self.assertIn("AGENDA_HERDR_PROJECT=/repo/ws", opened)
        state, _ = ad.load_state(self.env)
        self.assertEqual(state["panes"], {})  # popup is transient, nothing tracked

    def test_ui_busy_hint(self):
        self.set_herdr(open_error={"code": "ui_busy", "message": "another modal is active"})
        report = self.run_action("capture")
        self.assertFalse(report["ok"])
        self.assertIn("modal", report["error"])


class CloseTest(AdapterTestBase):
    def test_closes_tracked_and_prunes_state(self):
        self.run_action("panel")
        report = self.run_action("close")
        self.assertTrue(report["ok"])
        self.assertEqual(report["closed"], ["w1:p9"])
        closes = [c for c in self.calls() if c[:3] == ["plugin", "pane", "close"]]
        self.assertEqual(closes, [["plugin", "pane", "close", "w1:p9"]])
        state, _ = ad.load_state(self.env)
        self.assertEqual(state["panes"], {})

    def test_stale_entry_pruned_without_close(self):
        ad.save_state(self.env, {"version": 1, "panes": {"panel": {"pane_id": "w1:pDEAD"}}})
        report = self.run_action("close")
        self.assertTrue(report["ok"])
        self.assertEqual(report["closed"], [])
        self.assertEqual([c for c in self.calls() if c[:3] == ["plugin", "pane", "close"]], [])
        state, _ = ad.load_state(self.env)
        self.assertEqual(state["panes"], {})

    def test_never_closes_unverified_pane(self):
        self.set_herdr(live=["w1:p5"], titles={"w1:p5": "Agenda"},
                       processes={"w1:p5": [{"argv": ["bash"]}]})
        report = self.run_action("close")
        self.assertEqual(report["closed"], [])
        self.assertEqual([c for c in self.calls() if c[:3] == ["plugin", "pane", "close"]], [])

    def test_recovers_moved_pane_for_close(self):
        self.set_herdr(live=["w3:p2"], titles={"w3:p2": "Agenda dashboard"},
                       processes={"w3:p2": [{"argv": ["/x/bin/agenda", "tui", "--project", "all"]}]})
        report = self.run_action("close")
        self.assertEqual(report["closed"], ["w3:p2"])


class DoctorTest(AdapterTestBase):
    def test_pass_with_fake_cli(self):
        fakecli = self.base / "agenda"
        fakecli.write_text('#!/usr/bin/env python3\nimport json\nprint(json.dumps({"ok": True, "action": "info", '
                           '"version": "1.4.0", "schema": 2, "storage": "ok", "store": "/tmp/x/store"}))\n')
        fakecli.chmod(0o755)
        self.env["AGENDA_CLI"] = str(fakecli)
        cfg, warn = ad.load_config(self.env)
        report, rc = ad.doctor(cfg, warn, self.env)
        self.assertEqual(rc, 0)
        self.assertIn("doctor: PASS", report)
        self.assertIn("core 1.4.0 schema 2", report)
        self.assertIn("store (via AGENDA_DIR): /tmp/x/store", report)

    def test_fail_without_cli(self):
        self.env["PATH"] = str(self.base / "empty")
        self.env["HERDR_PLUGIN_ROOT"] = str(self.base / "empty-tree" / "adapters" / "herdr")
        cfg, warn = ad.load_config(self.env)
        report, rc = ad.doctor(cfg, warn, self.env)
        self.assertEqual(rc, 1)
        self.assertIn("FAIL: no canonical agenda CLI", report)

    def test_fail_on_old_core(self):
        fakecli = self.base / "agenda"
        fakecli.write_text('#!/usr/bin/env python3\nimport json\nprint(json.dumps({"ok": True, "action": "info", '
                           '"version": "1.2.0", "schema": 2, "storage": "ok", "store": "/tmp/x"}))\n')
        fakecli.chmod(0o755)
        self.env["AGENDA_CLI"] = str(fakecli)
        cfg, warn = ad.load_config(self.env)
        report, rc = ad.doctor(cfg, warn, self.env)
        self.assertEqual(rc, 1)
        self.assertIn("older than 1.3.0", report)


class MainDispatchTest(AdapterTestBase):
    def test_unknown_mode_usage_exit_2(self):
        self.assertEqual(ad.main(["bogus"], self.env), 2)
        self.assertEqual(ad.main(["action", "bogus"], self.env), 2)
        self.assertEqual(ad.main(["pane", "bogus"], self.env), 2)

    def test_action_json_report(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ad.main(["action", "panel"], self.env)
        self.assertEqual(rc, 0)
        report = json.loads(buf.getvalue())
        self.assertTrue(report["ok"])
        self.assertEqual(report["action"], "panel")


class ManifestTest(unittest.TestCase):
    def test_manifest_contract(self):
        try:
            import tomllib
        except ImportError:
            self.skipTest("tomllib needs Python 3.11+")
        data = tomllib.loads((ROOT / "adapters" / "herdr" / "herdr-plugin.toml").read_text())
        for key in ("id", "name", "version", "min_herdr_version"):
            self.assertIn(key, data)
        self.assertEqual(data["min_herdr_version"], "0.8.0")
        self.assertEqual(data["platforms"], ["linux", "macos"])
        self.assertNotIn("startup", data)   # inert until invoked: no automatic hooks
        self.assertNotIn("events", data)
        actions = {a["id"] for a in data["actions"]}
        self.assertEqual(actions, {"panel", "dashboard", "capture", "workspace", "close", "doctor"})
        panes = {p["id"]: p for p in data["panes"]}
        self.assertEqual(set(panes), {"panel", "dashboard", "capture", "workspace"})
        self.assertEqual(panes["capture"]["placement"], "popup")
        for item in data["actions"] + data["panes"]:
            self.assertIsInstance(item["command"], list)
            self.assertTrue(all(isinstance(x, str) for x in item["command"]))
            self.assertNotIn(".", item["id"])


if __name__ == "__main__":
    unittest.main()
