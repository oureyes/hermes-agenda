"""CLI client unit tests against a real core with an isolated temporary store (never personal data),
plus fake executables for timeout/protocol/missing paths. Stdlib only — the client itself has no
Textual dependency."""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
BIN = ROOT / "bin" / "agenda"

from tui.cli_client import AgendaClient, CliError, check_compatibility, resolve_cli


class ClientTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "store"
        self.env = {**os.environ, "AGENDA_DIR": str(self.dir),
                    "HERMES_HOME": str(Path(self.tmp.name) / "hermes")}
        self.env.pop("AGENDA_PROJECT", None)
        self.client = AgendaClient(BIN, env=self.env)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def add(self, text="t", **kw):
        body = await self.client.call({"action": "add", "text": text, "project": "personal", **kw})
        return body["item"]

    async def test_reads_return_structured_data(self):
        await self.add("alpha", priority="P1", due="today")
        info = await self.client.info()
        self.assertEqual(info["schema"], 2)
        self.assertEqual(info["storage"], "ok")
        items = await self.client.items(project="all")
        self.assertEqual(items[0]["text"], "alpha")
        self.assertIn("derived", items[0])
        counts = await self.client.counts(project="all")
        self.assertEqual(counts["all"], 1)
        self.assertEqual(await self.client.records(project="all"), [])

    async def test_write_returns_committed_item_with_rev(self):
        item = await self.add("x")
        self.assertEqual(item["rev"], 1)
        body = await self.client.call({"action": "edit", "id": item["id"], "text": "y", "rev": "1"})
        self.assertEqual(body["item"]["text"], "y")
        self.assertEqual(body["item"]["rev"], 2)

    async def test_tool_error_kind(self):
        with self.assertRaises(CliError) as ctx:
            await self.client.call({"action": "edit", "id": "zzzz", "text": "x"})
        self.assertEqual(ctx.exception.kind, "tool")

    async def test_conflict_kind(self):
        item = await self.add("x")
        await self.client.call({"action": "edit", "id": item["id"], "text": "external"})
        with self.assertRaises(CliError) as ctx:
            await self.client.call({"action": "edit", "id": item["id"], "text": "stale", "rev": "1"})
        self.assertEqual(ctx.exception.kind, "conflict")

    async def test_usage_error_kind(self):
        with self.assertRaises(CliError) as ctx:
            await self.client.run("items", "--bogus", "x")
        self.assertEqual(ctx.exception.kind, "usage")

    async def test_filters_pass_through(self):
        await self.add("alpha", priority="P1", when="+1h")
        await self.add("beta")
        items = await self.client.items(project="all", priority="P1")
        self.assertEqual([i["text"] for i in items], ["alpha"])
        items = await self.client.items(project="all", view="backlog")
        self.assertEqual([i["text"] for i in items], ["beta"])
        items = await self.client.items(project="all", sort="title", desc=True)
        self.assertEqual([i["text"] for i in items], ["beta", "alpha"])

    async def test_timeout_kind(self):
        slow = Path(self.tmp.name) / "slow.py"
        slow.write_text("import time\ntime.sleep(5)\nprint('{}')\n")
        client = AgendaClient(slow, env=self.env, timeout=0.3)
        with self.assertRaises(CliError) as ctx:
            await client.run("items")
        self.assertEqual(ctx.exception.kind, "timeout")

    async def test_protocol_error_kind(self):
        bad = Path(self.tmp.name) / "bad.py"
        bad.write_text("print('not json')\n")
        client = AgendaClient(bad, env=self.env)
        with self.assertRaises(CliError) as ctx:
            await client.info()
        self.assertEqual(ctx.exception.kind, "protocol")

    async def test_missing_executable_kind(self):
        client = AgendaClient(Path(self.tmp.name) / "nope", env=self.env)
        with self.assertRaises(CliError) as ctx:
            await client.info()
        self.assertEqual(ctx.exception.kind, "missing")

    async def test_user_input_is_not_shell_interpolated(self):
        # a title full of shell metacharacters must be stored literally, never executed
        nasty = "$(touch /tmp/pwned); `id`; | rm -rf ~; 'quote'\"double\""
        item = await self.add(nasty)
        self.assertEqual(item["text"], nasty)
        self.assertFalse(Path("/tmp/pwned").exists())
        items = await self.client.items(project="all", query="pwned")
        self.assertEqual(items[0]["text"], nasty)


class ResolveCliTest(unittest.TestCase):
    def test_resolution_order(self):
        with tempfile.TemporaryDirectory() as d:
            sibling = Path(d) / "agenda"
            sibling.write_text("#!/bin/sh\n")
            sibling.chmod(0o755)
            configured = Path(d) / "custom"
            configured.write_text("#!/bin/sh\n")
            # configured wins
            self.assertEqual(resolve_cli(str(configured), sibling=sibling, env={}), configured)
            # else sibling
            self.assertEqual(resolve_cli("", sibling=sibling, env={}), sibling)
            # else $AGENDA_CLI
            self.assertEqual(resolve_cli("", sibling=None, env={"AGENDA_CLI": str(configured)}), configured)
            # nothing -> missing
            with self.assertRaises(CliError):
                resolve_cli("", sibling=None, env={"PATH": d + "/empty"})


class CompatibilityTest(unittest.TestCase):
    def test_ok(self):
        info = {"version": "1.3.0", "schema": 2, "storage": "ok", "store": "/x"}
        self.assertIs(check_compatibility(info), info)

    def test_old_version(self):
        with self.assertRaises(CliError) as ctx:
            check_compatibility({"version": "1.2.0", "schema": 2, "storage": "ok"})
        self.assertEqual(ctx.exception.kind, "incompatible")

    def test_bad_schema(self):
        with self.assertRaises(CliError) as ctx:
            check_compatibility({"version": "1.3.0", "schema": 3, "storage": "ok"})
        self.assertEqual(ctx.exception.kind, "incompatible")

    def test_busy_store(self):
        with self.assertRaises(CliError) as ctx:
            check_compatibility({"version": "1.3.0", "schema": 2, "storage": "busy"})
        self.assertEqual(ctx.exception.kind, "store")


if __name__ == "__main__":
    unittest.main()
