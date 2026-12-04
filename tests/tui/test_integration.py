"""Integration tests: a real core with isolated temporary storage, driven through both the CLI and
the TUI. Verifies cross-interface consistency, live refresh, concurrent edits, JSON v2 preservation,
legacy compatibility, and operation without a Hermes gateway. Never uses personal data."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

try:
    import textual  # noqa: F401
except ImportError:
    raise unittest.SkipTest("textual not installed (optional TUI dependency)")

from textual.widgets import Input

from tui.app import AgendaApp
from tui.cli_client import AgendaClient
from tui.config import Config
from tui.widgets.task_list import TaskList

BIN = ROOT / "bin" / "agenda"


class IntegrationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.store = base / "store"
        self.env = {**os.environ, "AGENDA_DIR": str(self.store),
                    "HERMES_HOME": str(base / "hermes"), "AGENDA_TUI_CONFIG": str(base / "tui.json")}
        self.env.pop("AGENDA_PROJECT", None)
        self.client = AgendaClient(BIN, env=self.env)
        self.config = Config.load(path=base / "tui.json")
        self.config.set("refresh_interval", 0)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def app(self, opts=None):
        o = {"compact": False, "capture": False, "view": "all", "project": None}
        o.update(opts or {})
        return AgendaApp(self.client, self.config, o, {})

    async def settle(self, pilot):
        import asyncio
        for _ in range(150):
            await pilot.pause()
            if not any(w.is_running for s in pilot.app.screen_stack for w in s.workers):
                break
            await asyncio.sleep(0.01)
        await pilot.pause()

    def open_items(self):
        return json.loads((self.store / "open.json").read_text())

    async def test_cli_create_then_tui_reads(self):
        await self.client.call({"action": "add", "text": "from cli", "project": "personal", "priority": "P1"})
        app = self.app()
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            tl = app.screen.query_one("#tasks", TaskList)
            self.assertEqual(tl.row_count, 1)
            self.assertEqual(tl.selected_item["text"], "from cli")

    async def test_tui_create_then_cli_reads(self):
        app = self.app()
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("n")
            await pilot.pause()
            app.screen.query_one("#f-title", Input).value = "from tui"
            await pilot.click("#f-save")
            await self.settle(pilot)
        items = await self.client.items(project="all")
        self.assertEqual([i["text"] for i in items], ["from tui"])
        self.assertEqual(items[0]["state"], "inbox")

    async def test_tui_edit_preserves_json_v2(self):
        await self.client.call({"action": "add", "text": "v2 check", "project": "personal"})
        app = self.app()
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("e")
            await pilot.pause()
            app.screen.query_one("#f-title", Input).value = "v2 edited"
            await pilot.click("#f-save")
            await self.settle(pilot)
        data = self.open_items()
        self.assertEqual(data["version"], 2)               # envelope unchanged
        self.assertEqual(set(data), {"version", "items"})
        it = data["items"][0]
        self.assertEqual(it["text"], "v2 edited")
        self.assertEqual(it["rev"], 2)                     # revision tracked in v2
        self.assertIn("updated", it)

    async def test_concurrent_edit_detected_and_storage_safe(self):
        item = (await self.client.call({"action": "add", "text": "shared", "project": "personal"}))["item"]
        app = self.app()
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("e")
            await pilot.pause()
            app.screen.query_one("#f-title", Input).value = "tui version"
            # Hermes/CLI modifies the same item concurrently
            await self.client.call({"action": "edit", "id": item["id"], "text": "hermes version"})
            await pilot.click("#f-save")
            await self.settle(pilot)
            self.assertEqual(app.screen.__class__.__name__, "ConflictDialog")
            await pilot.click("#conflict-back")
            await pilot.pause()
        # the external edit was NOT silently overwritten
        self.assertEqual((await self.client.items(project="all"))[0]["text"], "hermes version")

    async def test_live_refresh_external_change(self):
        import asyncio
        await self.client.call({"action": "add", "text": "initial", "project": "personal"})
        # 0.5s, not 0.05s: the poll worker is exclusive, so an interval shorter than a CLI
        # subprocess cancels every in-flight poll and refresh starves on slow CI runners.
        self.config.set("refresh_interval", 0.5)
        app = self.app()
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            self.assertEqual(app.screen.query_one("#tasks", TaskList).row_count, 1)
            await self.client.call({"action": "add", "text": "external via cli", "project": "personal"})
            # Wait for the refresh cycle to land (bounded): a fixed sleep flakes on slow CI
            # runners where each CLI subprocess takes longer than the poll interval.
            for _ in range(200):
                await asyncio.sleep(0.05)
                await pilot.pause()
                if app.screen.query_one("#tasks", TaskList).row_count == 2:
                    break
            self.assertEqual(app.screen.query_one("#tasks", TaskList).row_count, 2)

    async def test_legacy_store_migrates_and_tui_reads(self):
        created = datetime.now(timezone.utc).isoformat(timespec="minutes")
        legacy = [{"id": "ab12", "text": "legacy item", "owner": "me", "created": created,
                   "when": created, "context": "c", "history": [[created, "added", ""]]}]
        self.store.mkdir(parents=True)
        (self.store / "open.json").write_text(json.dumps(legacy))
        app = self.app()
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            tl = app.screen.query_one("#tasks", TaskList)
            self.assertEqual(tl.row_count, 1)
            self.assertEqual(tl.selected_item["text"], "legacy item")
        self.assertEqual(self.open_items()["version"], 2)  # migrated to v2
        self.assertTrue(list(self.store.glob("open.json.legacy-*.bak")))  # exact bytes backed up

    async def test_complete_without_hermes_gateway(self):
        # HERMES_HOME points at an empty temp dir: no gateway, no hermes profile. Closing an item
        # with no alarms must work purely through the core (HermesAlarms is cancel-only here).
        item = (await self.client.call({"action": "add", "text": "no gateway", "project": "personal"}))["item"]
        app = self.app()
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            await pilot.press("x")
            await self.settle(pilot)
        self.assertEqual(await self.client.items(project="all"), [])
        recs = await self.client.records(project="all")
        self.assertEqual(recs[0]["status"], "done")
        self.assertFalse((Path(self.env["HERMES_HOME"]) / "agenda").exists())  # store stayed in AGENDA_DIR

    async def test_archive_reopen_roundtrip(self):
        item = (await self.client.call({"action": "add", "text": "roundtrip", "project": "personal"}))["item"]
        await self.client.call({"action": "done", "id": item["id"]})
        app = self.app({"view": "archive"})
        async with app.run_test(size=(140, 40)) as pilot:
            await self.settle(pilot)
            self.assertEqual(app.screen.query_one("#tasks", TaskList).row_count, 1)
            await pilot.press("R")
            await self.settle(pilot)
        items = await self.client.items(project="all")
        self.assertEqual([i["text"] for i in items], ["roundtrip"])
        self.assertEqual(items[0]["id"], item["id"])  # same id preserved


if __name__ == "__main__":
    unittest.main()
