"""Textual UI tests (Pilot): navigation, shortcuts, CRUD, priority/rank, search/filters, quick
capture, responsive layout, resize, live refresh and concurrent-edit conflicts. Every test drives
the real CLI against an isolated temporary store — never personal data."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

try:
    import textual  # noqa: F401
except ImportError:
    raise unittest.SkipTest("textual not installed (optional TUI dependency)")

from textual.widgets import Input, Select, Static

from tui.app import AgendaApp
from tui.cli_client import AgendaClient
from tui.config import Config
from tui.dialogs.conflict import ConflictDialog
from tui.dialogs.edit import TaskForm
from tui.screens.capture import CaptureScreen
from tui.screens.dashboard import Dashboard
from tui.screens.help import HelpScreen
from tui.widgets.task_list import TaskList

BIN = ROOT / "bin" / "agenda"


class TuiTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.env = {**os.environ, "AGENDA_DIR": str(base / "store"),
                    "HERMES_HOME": str(base / "hermes"), "AGENDA_TUI_CONFIG": str(base / "tui.json")}
        self.env.pop("AGENDA_PROJECT", None)
        self.client = AgendaClient(BIN, env=self.env)
        self.config = Config.load(path=base / "tui.json")
        self.config.set("refresh_interval", 0)  # deterministic; refresh tested explicitly

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def make_app(self, opts=None):
        o = {"compact": False, "capture": False, "view": None, "project": None}
        o.update(opts or {})
        return AgendaApp(self.client, self.config, o, {})

    async def add(self, text="t", **kw):
        body = await self.client.call({"action": "add", "text": text, "project": "personal", **kw})
        return body["item"]

    async def settle(self, pilot):
        import asyncio
        app = pilot.app
        for _ in range(150):
            await pilot.pause()
            busy = any(w.is_running for s in app.screen_stack for w in s.workers)
            if not busy:
                break
            await asyncio.sleep(0.01)
        await pilot.pause()

    async def texts(self, project="all"):
        return [i["text"] for i in await self.client.items(project=project)]


class NavigationTest(TuiTest):
    async def test_digit_keys_switch_views(self):
        await self.add("a", due="today")
        await self.add("b")
        app = self.make_app()
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            self.assertEqual(app.state.view, "overview")
            for key, view in (("2", "today"), ("3", "inbox"), ("5", "all"), ("6", "backlog"), ("0", "archive")):
                await pilot.press(key)
                await self.settle(pilot)
                self.assertEqual(app.state.view, view)

    async def test_sidebar_selection_switches_view(self):
        app = self.make_app()
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.click("#nav-waiting")
            await self.settle(pilot)
            self.assertEqual(app.state.view, "waiting")

    async def test_jk_move_list_cursor(self):
        await self.add("first")
        await self.add("second")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            tl = app.screen.query_one("#tasks", TaskList)
            tl.focus()
            await pilot.pause()
            start = tl.cursor_row
            await pilot.press("j")
            await pilot.pause()
            self.assertEqual(tl.cursor_row, start + 1)
            await pilot.press("k")
            await pilot.pause()
            self.assertEqual(tl.cursor_row, start)

    async def test_help_screen(self):
        app = self.make_app()
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("question_mark")
            await pilot.pause()
            self.assertIsInstance(app.screen, HelpScreen)
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, Dashboard)


class CrudTest(TuiTest):
    async def test_create_title_only(self):
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("n")
            await pilot.pause()
            self.assertIsInstance(app.screen, TaskForm)
            self.assertEqual(app.screen.query_one("#f-title", Input).value, "")
            app.screen.query_one("#f-title", Input).value = "buy milk"
            await pilot.click("#f-save")
            await self.settle(pilot)
            self.assertIsInstance(app.screen, Dashboard)
            self.assertIn("buy milk", await self.texts())
            items = await self.client.items(project="all")
            self.assertEqual(items[0]["state"], "inbox")  # core default

    async def test_create_requires_title(self):
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("n")
            await pilot.pause()
            await pilot.click("#f-save")
            await pilot.pause()
            self.assertIsInstance(app.screen, TaskForm)  # stays open
            self.assertIn("required", str(app.screen.query_one("#f-error", Static).render()))
            self.assertEqual(await self.texts(), [])

    async def test_edit_only_changed_fields(self):
        item = await self.add("original", description="keep me", priority="P2")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("e")
            await pilot.pause()
            form = app.screen
            self.assertEqual(form.query_one("#f-title", Input).value, "original")
            form.query_one("#f-title", Input).value = "renamed"
            await pilot.click("#f-save")
            await self.settle(pilot)
            fresh = (await self.client.items(project="all"))[0]
            self.assertEqual(fresh["text"], "renamed")
            self.assertEqual(fresh["description"], "keep me")  # untouched
            self.assertEqual(fresh["priority"], "P2")

    async def test_complete_moves_to_archive(self):
        await self.add("finish me")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("x")
            await self.settle(pilot)
            self.assertEqual(await self.texts(), [])
            recs = await self.client.records(project="all")
            self.assertEqual(recs[0]["status"], "done")

    async def test_drop_requires_confirmation(self):
        await self.add("delete me")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("D")
            await pilot.pause()
            self.assertEqual(app.screen.__class__.__name__, "ConfirmDialog")
            await pilot.click("#confirm-no")
            await self.settle(pilot)
            self.assertIn("delete me", await self.texts())  # cancelled: nothing dropped
            await pilot.press("D")
            await pilot.pause()
            await pilot.click("#confirm-yes")
            await self.settle(pilot)
            self.assertEqual(await self.texts(), [])
            self.assertEqual((await self.client.records(project="all"))[0]["status"], "dropped")

    async def test_reopen_from_archive(self):
        item = await self.add("come back")
        await self.client.call({"action": "done", "id": item["id"]})
        app = self.make_app({"view": "archive"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            self.assertEqual(app.screen.query_one("#tasks", TaskList).row_count, 1)
            await pilot.press("R")
            await self.settle(pilot)
            self.assertIn("come back", await self.texts())

    async def test_validation_error_shown_in_form(self):
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("n")
            await pilot.pause()
            form = app.screen
            form.query_one("#f-title", Input).value = "x" * 200  # over the core's 120 limit
            await pilot.click("#f-save")
            await self.settle(pilot)
            self.assertIsInstance(app.screen, TaskForm)  # stays open on CLI error
            self.assertIn("120", str(app.screen.query_one("#f-error", Static).render()))


class PriorityRankTest(TuiTest):
    async def test_priority_quick_change(self):
        await self.add("task")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("p")
            await pilot.pause()
            await pilot.click("#choice-P1")
            await self.settle(pilot)
            self.assertEqual((await self.client.items(project="all"))[0]["priority"], "P1")

    async def test_state_quick_change(self):
        await self.add("task")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("t")
            await pilot.pause()
            await pilot.click("#choice-in_progress")
            await self.settle(pilot)
            self.assertEqual((await self.client.items(project="all"))[0]["state"], "in_progress")

    async def test_rank_move_persists(self):
        a = await self.add("aaa", priority="P1")
        b = await self.add("bbb", priority="P1")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            tl = app.screen.query_one("#tasks", TaskList)
            tl.focus()
            await pilot.pause()
            # cursor on first (aaa); move it down within P1
            await pilot.press("alt+down")
            await self.settle(pilot)
            order = [i["text"] for i in await self.client.items(project="all", sort="priority")]
            self.assertEqual(order, ["bbb", "aaa"])  # stored rank changed, not just visual
            ranks = {i["text"]: i["rank"] for i in await self.client.items(project="all")}
            self.assertLess(ranks["bbb"], ranks["aaa"])

    async def test_assign_project(self):
        await self.add("task")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("a")
            await pilot.pause()
            app.screen.query_one("#input-dialog-value", Input).value = "codewiki"
            await pilot.click("#input-ok")
            await self.settle(pilot)
            self.assertEqual((await self.client.items(project="all"))[0]["project"], "codewiki")

    async def test_snooze(self):
        await self.add("task")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("z")
            await pilot.pause()
            app.screen.query_one("#input-dialog-value", Input).value = "+3h"
            await pilot.click("#input-ok")
            await self.settle(pilot)
            it = (await self.client.items(project="all"))[0]
            self.assertIn("snooze_until", it)
            self.assertTrue(it["derived"]["snoozed"])
            self.assertEqual(it["state"], "inbox")  # snooze never changes state


class ScheduleTest(TuiTest):
    async def test_due_and_scheduled_independent(self):
        await self.add("task")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("s")
            await pilot.pause()
            dlg = app.screen
            dlg.query_one("#f-due", Input).value = "2026-12-20"
            dlg.query_one("#f-scheduled", Input).value = "2026-12-18 09:00"
            await pilot.click("#f-save")
            await self.settle(pilot)
            it = (await self.client.items(project="all"))[0]
            self.assertTrue(it["due"].startswith("2026-12-20"))
            self.assertTrue(it["scheduled"].startswith("2026-12-18T09:00"))
            # changing due alone must not alter scheduled
            await pilot.press("s")
            await pilot.pause()
            app.screen.query_one("#f-due", Input).value = "2026-12-25"
            await pilot.click("#f-save")
            await self.settle(pilot)
            it = (await self.client.items(project="all"))[0]
            self.assertTrue(it["due"].startswith("2026-12-25"))
            self.assertTrue(it["scheduled"].startswith("2026-12-18T09:00"))

    async def test_clear_field_with_none(self):
        await self.add("task", due="tomorrow")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("s")
            await pilot.pause()
            app.screen.query_one("#f-due", Input).value = "none"
            await pilot.click("#f-save")
            await self.settle(pilot)
            self.assertNotIn("due", (await self.client.items(project="all"))[0])


class SearchFilterTest(TuiTest):
    async def test_search(self):
        await self.add("find me relay")
        await self.add("other thing")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("slash")
            await pilot.pause()
            app.screen.query_one("#input-dialog-value", Input).value = "relay"
            await pilot.click("#input-ok")
            await self.settle(pilot)
            tl = app.screen.query_one("#tasks", TaskList)
            self.assertEqual(tl.row_count, 1)
            self.assertEqual(app.state.filters.query, "relay")

    async def test_filters_and_clear(self):
        await self.add("p1 task", priority="P1")
        await self.add("plain task")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("f")
            await pilot.pause()
            app.screen.query_one("#flt-priority", Select).value = "P1"
            await pilot.click("#flt-apply")
            await self.settle(pilot)
            self.assertEqual(app.screen.query_one("#tasks", TaskList).row_count, 1)
            self.assertTrue(app.state.filters.is_active())
            await pilot.press("c")
            await self.settle(pilot)
            self.assertEqual(app.screen.query_one("#tasks", TaskList).row_count, 2)
            self.assertFalse(app.state.filters.is_active())

    async def test_sort_cycle_and_group(self):
        await self.add("bbb")
        await self.add("aaa")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("o")
            await self.settle(pilot)
            self.assertEqual(app.state.sort, "due")
            await pilot.press("g")
            await self.settle(pilot)
            self.assertEqual(app.state.group_by, "priority")

    async def test_filesystem_path_project_scope_renders(self):
        # Regression (INC-004 Herdr workspace scoping): a path scope rendered as "[/tmp/…]" was
        # parsed as Rich markup (a closing tag) and crashed the dashboard. Header and chips must
        # render literally, in full and compact layouts.
        import subprocess
        repo = Path(self.tmp.name) / "wsrepo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin",
                        "git@github.com:example/wsrepo.git"], check=True, capture_output=True)
        await self.client.call({"action": "add", "text": "repo task", "project": str(repo)})
        for compact in (False, True):
            app = self.make_app({"view": "all", "project": str(repo), "compact": compact})
            async with app.run_test(size=(140, 40)) as pilot:
                await self.settle(pilot)
                header = app.screen.query_one("#header-counts", Static).render()
                self.assertIn(str(repo), str(header))
                self.assertEqual(app.screen.query_one("#tasks", TaskList).row_count, 1)


class CaptureTest(TuiTest):
    async def test_capture_save_exits_zero(self):
        app = self.make_app({"capture": True})
        async with app.run_test(size=(80, 24)) as pilot:
            await self.settle(pilot)
            self.assertIsInstance(app.screen, CaptureScreen)
            self.assertIsInstance(app.screen.focused, Input)  # focus on title
            app.screen.query_one("#c-title", Input).value = "captured"
            await pilot.click("#c-save")
            await self.settle(pilot)
        self.assertEqual(app.return_code, 0)
        self.assertIn("captured", await self.texts())

    async def test_capture_error_keeps_form(self):
        app = self.make_app({"capture": True})
        async with app.run_test(size=(80, 24)) as pilot:
            await self.settle(pilot)
            app.screen.query_one("#c-title", Input).value = "x" * 200
            await pilot.click("#c-save")
            await self.settle(pilot)
            self.assertIsInstance(app.screen, CaptureScreen)  # still open
            self.assertIn("120", str(app.screen.query_one("#c-error", Static).render()))
        self.assertEqual(await self.texts(), [])

    async def test_capture_cancel_no_write(self):
        app = self.make_app({"capture": True})
        async with app.run_test(size=(80, 24)) as pilot:
            await self.settle(pilot)
            app.screen.query_one("#c-title", Input).value = "never saved"
            await pilot.press("escape")
            await self.settle(pilot)
        self.assertEqual(app.return_code, 0)
        self.assertEqual(await self.texts(), [])

    async def test_capture_project_prefill_editable(self):
        app = self.make_app({"capture": True, "project": "codewiki"})
        async with app.run_test(size=(80, 24)) as pilot:
            await self.settle(pilot)
            self.assertEqual(app.screen.query_one("#c-project", Input).value, "codewiki")
            app.screen.query_one("#c-project", Input).value = ""  # clearable
            app.screen.query_one("#c-title", Input).value = "personal capture"
            await pilot.click("#c-save")
            await self.settle(pilot)
        items = await self.client.items(project="all")
        self.assertNotIn("project", items[0])  # personal


class ResponsiveTest(TuiTest):
    async def test_layout_modes_by_width(self):
        await self.add("task")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            self.assertIn("layout-full", app.screen.classes)
            self.assertTrue(app.screen.query_one("#detail").display)
        app2 = self.make_app({"view": "all"})
        async with app2.run_test(size=(100, 30)) as pilot:
            await self.settle(pilot)
            self.assertIn("layout-medium", app2.screen.classes)
            self.assertFalse(app2.screen.query_one("#detail").display)
        app3 = self.make_app({"view": "all"})
        async with app3.run_test(size=(60, 20)) as pilot:
            await self.settle(pilot)
            self.assertIn("layout-compact", app3.screen.classes)
            self.assertFalse(app3.screen.query_one("#nav").display)
            self.assertTrue(app3.screen.query_one("#compactnav").display)

    async def test_forced_compact(self):
        app = self.make_app({"view": "all", "compact": True})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            self.assertIn("layout-compact", app.screen.classes)

    async def test_resize_preserves_form_data(self):
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("n")
            await pilot.pause()
            app.screen.query_one("#f-title", Input).value = "draft survives resize"
            await pilot.resize_terminal(60, 20)
            await pilot.pause()
            self.assertIsInstance(app.screen, TaskForm)  # form still open
            self.assertEqual(app.screen.query_one("#f-title", Input).value, "draft survives resize")
            await pilot.resize_terminal(140, 40)
            await pilot.pause()
            self.assertEqual(app.screen.query_one("#f-title", Input).value, "draft survives resize")

    async def test_compact_full_crud(self):
        app = self.make_app({"view": "all", "compact": True})
        async with app.run_test(size=(60, 20)) as pilot:
            await self.settle(pilot)
            await pilot.press("n")
            await pilot.pause()
            app.screen.query_one("#f-title", Input).value = "compact create"
            await pilot.click("#f-save")
            await self.settle(pilot)
            self.assertIn("compact create", await self.texts())
            await pilot.press("x")
            await self.settle(pilot)
            self.assertEqual(await self.texts(), [])


class RefreshConflictTest(TuiTest):
    async def test_external_change_appears_and_selection_preserved(self):
        a = await self.add("first")
        await self.add("second")
        # 0.5s, not 0.05s: the poll worker is exclusive, so an interval shorter than a CLI
        # subprocess cancels every in-flight poll and refresh starves on slow CI runners.
        self.config.set("refresh_interval", 0.5)
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            tl = app.screen.query_one("#tasks", TaskList)
            tl.focus()
            await pilot.press("j")  # select second
            await pilot.pause()
            selected = app.state.selected_id
            await self.client.call({"action": "add", "text": "external", "project": "personal"})
            import asyncio
            # Wait for the refresh cycle to land (bounded): a fixed sleep flakes on slow CI
            # runners where each CLI subprocess takes longer than the poll interval.
            for _ in range(200):
                await asyncio.sleep(0.05)
                await pilot.pause()
                if app.screen.query_one("#tasks", TaskList).row_count == 3:
                    break
            self.assertEqual(app.screen.query_one("#tasks", TaskList).row_count, 3)
            self.assertEqual(app.state.selected_id, selected)  # selection kept by id

    async def test_conflict_dialog_on_concurrent_edit(self):
        await self.add("shared task")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("e")
            await pilot.pause()
            form = app.screen
            form.query_one("#f-title", Input).value = "my edit"
            # external modification while the form is open
            item = (await self.client.items(project="all"))[0]
            await self.client.call({"action": "edit", "id": item["id"], "text": "external edit"})
            await pilot.click("#f-save")
            await self.settle(pilot)
            self.assertIsInstance(app.screen, ConflictDialog)
            # user data preserved underneath
            await pilot.click("#conflict-back")
            await pilot.pause()
            self.assertIsInstance(app.screen, TaskForm)
            self.assertEqual(app.screen.query_one("#f-title", Input).value, "my edit")

    async def test_conflict_reload_loads_latest(self):
        await self.add("shared")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("e")
            await pilot.pause()
            app.screen.query_one("#f-title", Input).value = "mine"
            item = (await self.client.items(project="all"))[0]
            await self.client.call({"action": "edit", "id": item["id"], "text": "theirs"})
            await pilot.click("#f-save")
            await self.settle(pilot)
            await pilot.click("#conflict-reload")
            await self.settle(pilot)
            self.assertIsInstance(app.screen, TaskForm)
            self.assertEqual(app.screen.query_one("#f-title", Input).value, "theirs")

    async def test_conflict_overwrite_is_explicit(self):
        await self.add("shared")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("e")
            await pilot.pause()
            app.screen.query_one("#f-title", Input).value = "mine wins"
            item = (await self.client.items(project="all"))[0]
            await self.client.call({"action": "edit", "id": item["id"], "text": "theirs"})
            await pilot.click("#f-save")
            await self.settle(pilot)
            await pilot.click("#conflict-overwrite")
            await self.settle(pilot)
            self.assertIsInstance(app.screen, Dashboard)
            self.assertEqual((await self.client.items(project="all"))[0]["text"], "mine wins")

    async def test_quick_op_conflict_notifies_and_refreshes(self):
        await self.add("task")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            item = (await self.client.items(project="all"))[0]
            await self.client.call({"action": "edit", "id": item["id"], "text": "external"})
            await pilot.press("x")  # stale rev
            await self.settle(pilot)
            # not completed (conflict), still open with external text
            self.assertEqual((await self.client.items(project="all"))[0]["text"], "external")


class DetailSettingsTest(TuiTest):
    async def test_detail_modal_in_compact(self):
        await self.add("task", description="details here")
        app = self.make_app({"view": "all", "compact": True})
        async with app.run_test(size=(60, 20)) as pilot:
            await self.settle(pilot)
            await pilot.press("enter")
            await pilot.pause()
            self.assertEqual(app.screen.__class__.__name__, "DetailScreen")
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, Dashboard)

    async def test_settings_persist(self):
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("comma")
            await pilot.pause()
            app.screen.query_one("#s-refresh", Input).value = "3"
            app.screen.query_one("#s-theme", Select).value = "agenda-light"
            await pilot.click("#s-save")
            await self.settle(pilot)
        saved = Config.load(path=Path(self.env["AGENDA_TUI_CONFIG"]))
        self.assertEqual(saved["refresh_interval"], 3.0)
        self.assertEqual(saved["theme"], "agenda-light")

    async def test_open_ref_uses_browser(self):
        from unittest import mock
        await self.add("task", refs="https://example.test")
        app = self.make_app({"view": "all"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            with mock.patch("tui.screens.dashboard.webbrowser.open") as opened:
                await pilot.press("O")
                await self.settle(pilot)
                opened.assert_called_once_with("https://example.test")


if __name__ == "__main__":
    unittest.main()
