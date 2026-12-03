"""Config, UI state, formatting and entry-parsing unit tests. Stdlib only (no Textual)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tui import entry, format
from tui.config import Config, config_path
from tui.state import Filters, UIState, cycle_sort, restore_selection


class ConfigTest(unittest.TestCase):
    def test_defaults_when_absent(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Config.load(path=Path(d) / "none.json")
            self.assertEqual(cfg["default_view"], "overview")
            self.assertEqual(cfg["refresh_interval"], 1.0)
            self.assertFalse((Path(d) / "none.json").exists())  # loading never creates the file

    def test_save_load_roundtrip_and_unknown_keys_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "tui.json"
            p.write_text(json.dumps({"theme": "agenda-light", "future_key": 42}))
            cfg = Config.load(path=p)
            self.assertEqual(cfg["theme"], "agenda-light")
            cfg.set("refresh_interval", 2.5)
            cfg.save()
            data = json.loads(p.read_text())
            self.assertEqual(data["refresh_interval"], 2.5)
            self.assertEqual(data["future_key"], 42)  # unknown keys survive a save
            self.assertEqual(Config.load(path=p)["refresh_interval"], 2.5)

    def test_corrupt_file_warns_and_is_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "tui.json"
            p.write_text("{not json")
            cfg = Config.load(path=p)
            self.assertIsNotNone(cfg.warning)
            self.assertEqual(cfg["default_view"], "overview")
            self.assertEqual(p.read_text(), "{not json")

    def test_invalid_values_fall_back(self):
        cfg = Config({"refresh_interval": "abc", "layout": "huge", "default_view": "nope",
                      "theme": "pink", "default_sort": "random", "date_format": "%Q"})
        self.assertEqual(cfg["refresh_interval"], 1.0)
        self.assertEqual(cfg["layout"], "auto")
        self.assertEqual(cfg["default_view"], "overview")
        self.assertEqual(cfg["theme"], "agenda-dark")
        self.assertEqual(cfg["default_sort"], "priority")

    def test_refresh_clamped(self):
        self.assertEqual(Config({"refresh_interval": -5})["refresh_interval"], 0.0)
        self.assertEqual(Config({"refresh_interval": 999})["refresh_interval"], 60.0)

    def test_path_convention(self):
        self.assertEqual(config_path({"AGENDA_TUI_CONFIG": "/x/y.json"}), Path("/x/y.json"))
        self.assertEqual(config_path({"HERMES_HOME": "/h"}), Path("/h/agenda-tui.json"))
        self.assertTrue(str(config_path({})).endswith(".hermes/agenda-tui.json"))


class StateTest(unittest.TestCase):
    def test_layout_mode(self):
        s = UIState()
        self.assertEqual(s.layout_mode(140), "full")
        self.assertEqual(s.layout_mode(100), "medium")
        self.assertEqual(s.layout_mode(60), "compact")
        s.forced_compact = True
        self.assertEqual(s.layout_mode(140), "compact")
        s.forced_compact = False
        s.layout_pref = "medium"
        self.assertEqual(s.layout_mode(140), "medium")

    def test_filters_combine_and_chips(self):
        f = Filters(priority="P1", state="waiting", tag="work", query="relay", due="overdue")
        self.assertTrue(f.is_active())
        self.assertEqual(f.core_args(), {"priority": "P1", "state": "waiting", "tag": "work", "query": "relay"})
        self.assertIn("priority:P1", f.chips())
        self.assertIn("due:overdue", f.chips())
        self.assertFalse(f.cleared().is_active())

    def test_window_filters_on_derived_flags(self):
        f = Filters(due="overdue")
        self.assertTrue(f.matches({"due": "x", "derived": {"overdue": True}}))
        self.assertFalse(f.matches({"due": "x", "derived": {"overdue": False}}))
        f = Filters(due="none")
        self.assertTrue(f.matches({"derived": {}}))
        self.assertFalse(f.matches({"due": "x", "derived": {}}))
        f = Filters(scheduled="future")
        self.assertTrue(f.matches({"derived": {"scheduled_future": True}}))
        self.assertFalse(f.matches({"derived": {"scheduled_future": False}}))

    def test_scope(self):
        s = UIState()
        self.assertEqual(s.scope(), "all")
        self.assertEqual(s.scope("codewiki"), "codewiki")
        s.filters.project = "relay"
        self.assertEqual(s.scope("codewiki"), "relay")

    def test_restore_selection(self):
        self.assertEqual(restore_selection(["a", "b", "c"], "b", 0), ("b", 1))
        self.assertEqual(restore_selection(["a", "b", "c"], "gone", 2), ("c", 2))  # nearest position
        self.assertEqual(restore_selection(["a", "b", "c"], "gone", 9), ("c", 2))  # clamped
        self.assertEqual(restore_selection([], "a", 0), ("", 0))

    def test_cycle_sort(self):
        self.assertEqual(cycle_sort("priority", False), ("due", False))
        self.assertEqual(cycle_sort("title", False), ("priority", False))
        self.assertEqual(cycle_sort("created", False), ("updated", True))  # updated newest-first


class FormatTest(unittest.TestCase):
    def test_priority_and_state_markers(self):
        self.assertEqual(format.priority_mark({"priority": "P1"}), "P1")
        self.assertEqual(format.priority_mark({}), "·")
        self.assertEqual(format.state_of({}), "todo")  # legacy
        self.assertEqual(format.STATE_LABEL["in_progress"], "In progress")

    def test_indicators_text_not_color_only(self):
        item = {"remind_at": "x", "derived": {"overdue": True, "snoozed": True, "review_today": True}}
        ind = format.indicators(item)
        self.assertIn("!", ind)
        self.assertIn("⏰", ind)
        self.assertIn("💤", ind)

    def test_overdue_elapsed(self):
        from datetime import datetime, timedelta, timezone
        now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        past = (now - timedelta(days=2, hours=3)).isoformat()
        self.assertEqual(format.overdue_elapsed(past, now), "2d 3h")
        self.assertEqual(format.overdue_elapsed(None, now), "")
        future = (now + timedelta(days=1)).isoformat()
        self.assertEqual(format.overdue_elapsed(future, now), "")

    def test_is_url(self):
        self.assertTrue(format.is_url("https://x.test"))
        self.assertFalse(format.is_url("/path/to/file"))
        self.assertFalse(format.is_url("ftp://x"))

    def test_reason_tags(self):
        item = {"derived": {"scheduled_today": True, "due_today": True, "review_today": False}}
        self.assertEqual(format.reason_tags(item), ["scheduled", "due"])


class EntryTest(unittest.TestCase):
    def test_parse(self):
        opts, err = entry.parse(["--compact", "--capture", "--view", "inbox", "--project", "codewiki"])
        self.assertIsNone(err)
        self.assertTrue(opts["compact"] and opts["capture"])
        self.assertEqual(opts["view"], "inbox")
        self.assertEqual(opts["project"], "codewiki")

    def test_defaults_and_help(self):
        opts, err = entry.parse([])
        self.assertIsNone(err)
        self.assertEqual(opts, {"compact": False, "capture": False, "view": None, "project": None})
        self.assertEqual(entry.parse(["--help"]), (None, None))

    def test_errors(self):
        for argv in (["--view", "nope"], ["--view"], ["--project"], ["--unknown"], ["positional"]):
            self.assertIsNotNone(entry.parse(argv)[1], argv)


if __name__ == "__main__":
    unittest.main()
