"""INC-003 core/CLI contract tests: revisions and conflict guards, structured reads (items,
records, counts, info), handle_full, the tui entrypoint's dependency/usage handling, and JSON v2
compatibility. Stdlib only; every test uses an isolated temporary store, never personal data."""
import fcntl, json, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

try:  # package discovery (tests/) or flat discovery (tests on sys.path)
    from tests.test_agenda import Store, ROOT, BIN
except ImportError:
    from test_agenda import Store, ROOT, BIN


class StructuredStore(Store):
    def item(self, iid):
        return next(i for i in self.items() if i["id"] == iid)


def iso(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat(timespec="minutes")


def local_today(hour=12):
    return datetime.now().astimezone().replace(hour=hour, minute=0, second=0, microsecond=0).isoformat(timespec="minutes")


class Revisions(StructuredStore):
    def test_add_sets_rev_and_updated(self):
        iid = self.add("first")
        it = self.item(iid)
        self.assertEqual(it["rev"], 1)
        self.assertIn("updated", it)
        self.assertEqual(it["updated"], it["created"])

    def test_every_mutation_bumps_rev_and_updated(self):
        iid = self.add("t")
        seen = set()
        for args in ({"action": "edit", "id": iid, "text": "t2"},
                     {"action": "state", "id": iid, "state": "todo"},
                     {"action": "snooze", "id": iid, "until": "+1h"},
                     {"action": "move", "id": iid, "to": "top"},
                     {"action": "done", "id": iid}):
            out = self.core.handle(args)
            self.assertFalse(out.startswith("error:"), out)
            rev = self.core._rev(self.item(iid)) if args["action"] != "done" else None
            if rev is not None:
                self.assertNotIn(rev, seen)
                seen.add(rev)
        recs = [json.loads(l) for l in (self.dir / "archive.jsonl").read_text().splitlines()]
        self.assertEqual(recs[0]["rev"], 6)  # add + edit + state + snooze + move + done
        self.assertIn("updated", recs[0])

    def test_legacy_item_reads_rev_zero_and_first_mutation_sets_one(self):
        created = datetime.now(timezone.utc).isoformat(timespec="minutes")
        old = {"id": "ab12", "text": "old", "owner": "me", "created": created, "history": []}
        self.dir.mkdir(parents=True)
        (self.dir / "open.json").write_text(json.dumps([old]))  # legacy bare array
        self.assertEqual(self.core._rev(self.core._load()[0]), 0)
        self.core.handle({"action": "edit", "id": "ab12", "text": "new"})
        self.assertEqual(self.item("ab12")["rev"], 1)

    def test_move_bumps_only_items_whose_rank_changed(self):
        a, b, c = self.add("a"), self.add("b"), self.add("c")  # ranks 0, 1, 2
        revs = {i: self.item(i)["rev"] for i in (a, b, c)}
        self.core.handle({"action": "move", "id": c, "to": "top"})  # c:2->0, a:0->1, b:1->2
        for i in (a, b, c):
            self.assertEqual(self.item(i)["rev"], revs[i] + 1)
        revs = {i: self.item(i)["rev"] for i in (a, b, c)}
        self.core.handle({"action": "move", "id": c, "to": "top"})  # already top: no rank changes
        self.assertEqual(self.item(a)["rev"], revs[a])
        self.assertEqual(self.item(b)["rev"], revs[b])
        self.assertEqual(self.item(c)["rev"], revs[c] + 1)  # the moved item itself is always stamped

    def test_stale_rev_refuses_the_write_untouched(self):
        iid = self.add("mine", when="+1h")
        self.core.handle({"action": "edit", "id": iid, "text": "external change"})  # rev 2
        before = self.item(iid)
        for args in ({"action": "edit", "id": iid, "text": "stale", "rev": "1"},
                     {"action": "state", "id": iid, "state": "todo", "rev": "1"},
                     {"action": "done", "id": iid, "rev": "1"},
                     {"action": "drop", "id": iid, "rev": "1"},
                     {"action": "snooze", "id": iid, "until": "+3h", "rev": "1"},
                     {"action": "move", "id": iid, "to": "top", "rev": "1"}):
            out = self.core.handle(args)
            self.assertTrue(out.startswith("error: conflict:"), out)
            self.assertIn(iid, out)
            self.assertEqual(self.item(iid), before)  # nothing changed
        out = self.core.handle({"action": "edit", "id": iid, "text": "fresh", "rev": "2"})
        self.assertTrue(out.startswith("edited"), out)
        self.assertEqual(self.item(iid)["text"], "fresh")

    def test_matching_rev_and_absent_rev_both_work(self):
        iid = self.add("t")
        self.assertTrue(self.core.handle({"action": "edit", "id": iid, "text": "a", "rev": "1"}).startswith("edited"))
        self.assertTrue(self.core.handle({"action": "edit", "id": iid, "text": "b"}).startswith("edited"))

    def test_reopen_guard_covers_archive_and_pending(self):
        iid = self.add("t")
        self.core.handle({"action": "done", "id": iid})  # archived at rev 2
        out = self.core.handle({"action": "reopen", "id": iid, "rev": "1"})
        self.assertTrue(out.startswith("error: conflict:"), out)
        self.assertTrue(self.core.handle({"action": "reopen", "id": iid, "rev": "2"}).startswith("reopened"))
        self.core.handle({"action": "done", "id": iid})
        # a pending close: the closed item is still in open.json (a crashed archive step).
        # _settle would normally tidy it first, so hold it still to exercise reopen's pending path.
        rec = [json.loads(l) for l in (self.dir / "archive.jsonl").read_text().splitlines()][-1]
        self.core._save(self.core._load() + [rec])
        with mock.patch.object(self.core, "_settle", return_value=""):
            out = self.core.handle({"action": "reopen", "id": iid, "rev": "0"})
            self.assertTrue(out.startswith("error: conflict:"), out)
            out = self.core.handle({"action": "reopen", "id": iid, "rev": str(rec["rev"])})
            self.assertTrue(out.startswith("reopened"), out)

    def test_bad_rev_is_a_validation_error(self):
        iid = self.add("t")
        for bad in ("abc", "-1", "1.5"):
            out = self.core.handle({"action": "edit", "id": iid, "text": "x", "rev": bad})
            self.assertTrue(out.startswith("error:"), out)
            self.assertNotIn("conflict", out)


class HandleFull(StructuredStore):
    def test_write_returns_the_committed_item(self):
        text, item = self.core.handle_full({"action": "add", "text": "t", "project": "personal"})
        self.assertTrue(text.startswith("added"))
        self.assertEqual(item["rev"], 1)
        iid = item["id"]
        text, item = self.core.handle_full({"action": "edit", "id": iid, "text": "t2"})
        self.assertEqual((item["text"], item["rev"]), ("t2", 2))
        text, item = self.core.handle_full({"action": "state", "id": iid, "state": "waiting"})
        self.assertEqual(item["state"], "waiting")
        text, item = self.core.handle_full({"action": "snooze", "id": iid, "until": "+1h"})
        self.assertIn("snooze_until", item)
        text, item = self.core.handle_full({"action": "move", "id": iid, "to": "top"})
        self.assertEqual(item["rank"], 0)
        text, item = self.core.handle_full({"action": "done", "id": iid})
        self.assertEqual(item["status"], "done")
        text, item = self.core.handle_full({"action": "reopen", "id": iid})
        self.assertEqual(item["state"], "todo")
        self.assertNotIn("status", item)

    def test_errors_and_reads_return_no_item(self):
        text, item = self.core.handle_full({"action": "edit", "id": "nope", "text": "x"})
        self.assertIsNone(item)
        self.add("t")
        text, item = self.core.handle_full({"action": "list"})
        self.assertIsNone(item)
        text, item = self.core.handle_full({"action": "edit", "id": "nope", "text": "x", "rev": "9"})
        self.assertIsNone(item)

    def test_conflict_returns_no_item(self):
        iid = self.add("t")
        text, item = self.core.handle_full({"action": "edit", "id": iid, "text": "x", "rev": "0"})
        self.assertTrue(text.startswith("error: conflict:"))
        self.assertIsNone(item)


class StructuredItems(StructuredStore):
    def seed(self):
        """A controlled store: times are explicit so view semantics are deterministic."""
        items = [
            {"id": "t1", "uid": "u1", "text": "due today", "owner": "me", "created": iso(hours=-3),
             "state": "todo", "rank": 0, "priority": "P1", "due": local_today(0), "history": []},
            {"id": "t2", "uid": "u2", "text": "scheduled today", "owner": "me", "created": iso(hours=-2),
             "state": "inbox", "rank": 1, "scheduled": local_today(0), "history": []},
            {"id": "t3", "uid": "u3", "text": "review today", "owner": "me", "created": iso(hours=-1),
             "state": "waiting", "rank": 2, "review": local_today(0), "tags": ["work"], "history": []},
            {"id": "t4", "uid": "u4", "text": "overdue", "owner": "me", "created": iso(days=-5),
             "state": "todo", "rank": 3, "priority": "P2", "due": iso(days=-2), "history": []},
            {"id": "t5", "uid": "u5", "text": "past scheduled only", "owner": "me", "created": iso(days=-4),
             "state": "todo", "rank": 4, "scheduled": iso(days=-1), "history": []},
            {"id": "t6", "uid": "u6", "text": "future", "owner": "me", "created": iso(days=-1),
             "state": "someday", "rank": 5, "due": iso(days=3), "scheduled": iso(days=2), "history": []},
            {"id": "t7", "uid": "u7", "text": "backlog item", "owner": "me", "created": iso(days=-1),
             "state": "inbox", "rank": 6, "description": "no time commitment", "history": []},
            {"id": "t8", "uid": "u8", "text": "snoozed", "owner": "me", "created": iso(days=-1),
             "state": "todo", "rank": 7, "snooze_until": iso(hours=2), "when": iso(hours=1), "history": []},
            {"id": "t9", "uid": "u9", "text": "when overdue", "owner": "me", "created": iso(days=-2),
             "state": "todo", "rank": 8, "when": iso(days=-1), "history": []},
        ]
        self.dir.mkdir(parents=True, exist_ok=True)
        self.core._save(items)
        return items

    def ids(self, **kw):
        return [i["id"] for i in self.core.items(**kw)]

    def test_views_use_core_semantics(self):
        self.seed()
        self.assertEqual(self.ids(view="today"), ["t1", "t2", "t3"])  # one entry each, no duplicates
        # a due earlier today is already overdue; a past scheduled (t5) is NOT overdue
        self.assertEqual(self.ids(view="overdue"), ["t1", "t4", "t9"])
        self.assertEqual(self.ids(view="upcoming"), ["t6"])  # future due/scheduled; today is not future
        self.assertEqual(self.ids(view="backlog"), ["t3", "t7"])  # review is not a time commitment
        self.assertEqual(self.ids(view="inbox"), ["t2", "t7"])
        self.assertEqual(self.ids(view="waiting"), ["t3"])
        self.assertEqual(len(self.ids(view="all")), 9)

    def test_today_deduplicates_multiple_reasons(self):
        self.seed()
        items = self.core._load()
        items[0]["scheduled"] = local_today(16)  # t1 now due today AND scheduled today
        items[0]["review"] = local_today(17)
        self.core._save(items)
        self.assertEqual(self.ids(view="today").count("t1"), 1)
        d = next(i for i in self.core.items() if i["id"] == "t1")["derived"]
        self.assertTrue(d["due_today"] and d["scheduled_today"] and d["review_today"] and d["today"])

    def test_derived_flags_and_snooze(self):
        self.seed()
        by_id = {i["id"]: i for i in self.core.items()}
        self.assertTrue(by_id["t8"]["derived"]["snoozed"])
        self.assertFalse(by_id["t1"]["derived"]["snoozed"])
        self.assertTrue(by_id["t7"]["derived"]["backlog"])
        self.assertTrue(by_id["t4"]["derived"]["overdue"])
        self.assertIn("derived", by_id["t1"])
        self.assertNotIn("derived", self.core._load()[0])  # flags are read-only, never stored

    def test_filters_combine(self):
        self.seed()
        self.assertEqual(self.ids(state="todo", priority="P1"), ["t1"])
        self.assertEqual(self.ids(priority="none"), ["t2", "t3", "t5", "t6", "t7", "t8", "t9"])
        self.assertEqual(self.ids(tag="WORK"), ["t3"])  # case-insensitive tag match
        self.assertEqual(self.ids(query="backlog"), ["t7"])
        self.assertEqual(self.ids(query="no time commitment"), ["t7"])  # description is searchable
        self.assertEqual(self.ids(view="inbox", state="inbox", query="scheduled"), ["t2"])

    def test_project_scope(self):
        self.core.handle({"action": "add", "text": "personal thing", "project": "personal"})
        self.core.handle({"action": "add", "text": "codewiki thing", "project": "codewiki"})
        self.assertEqual(len(self.core.items(project="all")), 2)
        self.assertEqual([i["text"] for i in self.core.items(project="codewiki")], ["codewiki thing"])
        self.assertEqual([i["text"] for i in self.core.items(project="personal")], ["personal thing"])
        self.assertEqual([i["text"] for i in self.core.items()], ["personal thing"])  # default personal

    def test_sorts(self):
        self.seed()
        self.assertEqual(self.ids(sort="priority"), ["t1", "t4", "t2", "t3", "t5", "t6", "t7", "t8", "t9"])
        self.assertEqual(self.ids(sort="due")[:2], ["t4", "t1"])  # soonest due first, absent last
        self.assertEqual(self.ids(sort="due")[-1], "t9")
        self.assertEqual(self.ids(sort="scheduled")[0], "t5")
        self.assertEqual(self.ids(sort="created")[0], "t4")
        self.assertEqual(self.ids(sort="created", desc=True)[0], "t3")
        self.assertEqual(self.ids(sort="title")[0], "t7")  # "backlog item" sorts first by title
        self.assertEqual(self.ids(sort="updated"), self.ids(sort="created"))  # no updated yet: falls back

    def test_updated_sort_uses_last_modification(self):
        items = [
            {"id": "aa", "uid": "a", "text": "older edit", "owner": "me", "created": iso(days=-2),
             "updated": iso(days=-1), "history": [], "state": "todo", "rank": 0},
            {"id": "bb", "uid": "b", "text": "newer edit", "owner": "me", "created": iso(days=-1),
             "updated": iso(hours=-1), "history": [], "state": "todo", "rank": 1},
        ]
        self.dir.mkdir(parents=True, exist_ok=True)
        self.core._save(items)
        self.assertEqual(self.ids(sort="updated", desc=True), ["bb", "aa"])
        self.assertEqual(self.ids(sort="updated"), ["aa", "bb"])

    def test_invalid_arguments_raise(self):
        for kw in ({"view": "bogus"}, {"sort": "bogus"}, {"state": "finished"}, {"priority": "P9"}):
            with self.assertRaises(ValueError):
                self.core.items(**kw)

    def test_items_is_read_only(self):
        self.assertEqual(self.core.items(), [])
        self.assertFalse(self.dir.exists())


class StructuredRecords(StructuredStore):
    def test_records_include_archive_and_pending_closes(self):
        a, b = self.add("archived one"), self.add("pending one")
        self.core.handle({"action": "done", "id": a, "note": "finished"})
        self.core.handle({"action": "drop", "id": b, "note": "moot"})
        recs = self.core.records()
        self.assertEqual({r["id"] for r in recs}, {a, b})
        self.assertEqual({r["status"] for r in recs}, {"done", "dropped"})
        self.assertEqual([r["id"] for r in self.core.records(status="done")], [a])
        self.assertEqual([r["id"] for r in self.core.records(query="moot")], [b])
        self.assertIn("rev", recs[0])

    def test_records_project_filter(self):
        a = self.core.handle({"action": "add", "text": "p", "project": "codewiki"})
        self.core.handle({"action": "add", "text": "q", "project": "personal"})
        iid = a[7:11]
        self.core.handle({"action": "done", "id": iid})
        self.assertEqual([r["text"] for r in self.core.records(project="codewiki")], ["p"])
        self.assertEqual(len(self.core.records(project="all")), 1)

    def test_bad_status_raises(self):
        with self.assertRaises(ValueError):
            self.core.records(status="finished")


class Counts(StructuredStore):
    def test_counts_and_projects(self):
        self.core.handle({"action": "add", "text": "p1 today", "project": "personal", "priority": "P1",
                          "due": "today"})
        self.core.handle({"action": "add", "text": "waiting", "project": "personal", "state": "waiting"})
        self.core.handle({"action": "add", "text": "backlog", "project": "personal"})
        iid = self.core.handle({"action": "add", "text": "codewiki p1", "project": "codewiki", "priority": "P1"})[7:11]
        self.core.handle({"action": "edit", "id": iid, "due": "2020-01-01"})  # overdue
        done = self.core.handle({"action": "add", "text": "finished", "project": "codewiki"})[7:11]
        self.core.handle({"action": "done", "id": done})
        c = self.core.counts(project="all")
        self.assertEqual(c["all"], 4)
        self.assertEqual(c["p1"], 2)
        self.assertEqual(c["due_today"], 1)
        self.assertEqual(c["today"], 1)
        self.assertEqual(c["overdue"], 1)
        self.assertEqual(c["waiting"], 1)
        self.assertEqual(c["inbox"], 3)
        self.assertEqual(c["backlog"], 2)
        self.assertEqual(c["archived"], 1)
        self.assertEqual(c["done"], 1)
        by_key = {p["key"]: p for p in c["projects"]}
        self.assertEqual(by_key[""]["name"], "personal")
        self.assertEqual(by_key[""]["open"], 3)
        self.assertEqual(by_key["codewiki"]["open"], 1)
        self.assertEqual(by_key["codewiki"]["p1"], 1)
        self.assertEqual(by_key["codewiki"]["overdue"], 1)
        self.assertEqual(by_key["codewiki"]["done"], 1)
        self.assertEqual(c["projects"][0]["key"], "")  # personal bucket first
        cp = self.core.counts(project="personal")
        self.assertEqual(cp["all"], 3)
        self.assertEqual([p["key"] for p in cp["projects"]], [""])


class Info(StructuredStore):
    def test_info_on_empty_store_creates_nothing(self):
        info = self.core.info()
        self.assertEqual(info["version"], self.core.VERSION)
        self.assertEqual(info["schema"], 2)
        self.assertEqual(info["storage"], "ok")
        self.assertEqual((info["open"], info["archived"]), (0, 0))
        self.assertEqual(info["store"], str(self.dir))
        self.assertFalse(self.dir.exists())

    def test_stamp_changes_only_when_the_store_changes(self):
        s0 = self.core.info()["stamp"]
        self.assertEqual(self.core.info()["stamp"], s0)
        iid = self.add("t")
        s1 = self.core.info()["stamp"]
        self.assertNotEqual(s1, s0)
        self.assertEqual(self.core.info()["stamp"], s1)
        self.core.handle({"action": "done", "id": iid})
        self.assertNotEqual(self.core.info()["stamp"], s1)

    def test_corrupt_store_is_an_error_and_untouched(self):
        self.dir.mkdir(parents=True)
        (self.dir / "open.json").write_text('[{"id": "ab')
        with self.assertRaises(self.core.StoreError):
            self.core.info()
        self.assertEqual((self.dir / "open.json").read_text(), '[{"id": "ab')

    def test_busy_store_reports_busy(self):
        self.add("t")
        with open(self.dir / ".lock", "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                info = self.core.info()
                self.assertEqual(info["storage"], "busy")
                self.assertNotIn("open", info)
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)


class V2Compatibility(StructuredStore):
    def test_envelope_stays_v2_with_new_fields(self):
        iid = self.add("t")
        self.core.handle({"action": "edit", "id": iid, "priority": "P1"})
        data = json.loads((self.dir / "open.json").read_text())
        self.assertEqual(data["version"], 2)
        self.assertEqual(set(data), {"version", "items"})
        self.assertEqual(data["items"][0]["rev"], 2)
        self.assertIn("updated", data["items"][0])

    def test_bad_rev_or_updated_is_a_store_error(self):
        created = datetime.now(timezone.utc).isoformat(timespec="minutes")
        base = {"id": "ab12", "text": "t", "owner": "me", "created": created, "history": []}
        for bad in ({"rev": True}, {"rev": -1}, {"rev": "1"}, {"updated": "2026-01-01"},
                    {"updated": created.replace("+00:00", "")}):
            self.dir.mkdir(parents=True, exist_ok=True)
            raw = json.dumps({"version": 2, "items": [{**base, **bad}]})
            (self.dir / "open.json").write_text(raw)
            self.assertTrue(self.core.handle({"action": "list"}).startswith("error:"), bad)
            self.assertEqual((self.dir / "open.json").read_text(), raw)

    def test_old_reader_ignores_new_fields(self):
        # an item with rev/updated still passes the pre-INC-003 validation shape (unknown keys ignored)
        iid = self.add("t")
        it = self.item(iid)
        self.assertTrue(self.core._valid(it))
        legacy_view = {k: v for k, v in it.items() if k not in ("rev", "updated")}
        self.assertTrue(self.core._valid(legacy_view))


class CliStructured(StructuredStore):
    def test_items_records_counts_info_envelopes(self):
        self.add("cli task", when="+1h")
        for cmd, key in ((("items",), "items"), (("records",), "records"), (("counts",), "counts")):
            r = self.run_bin(*cmd)
            self.assertEqual(r.returncode, 0, r.stderr)
            body = json.loads(r.stdout)
            self.assertTrue(body["ok"])
            self.assertEqual(body["action"], cmd[0])
            self.assertIn(key, body)
        r = self.run_bin("info")
        body = json.loads(r.stdout)
        self.assertEqual((body["ok"], body["schema"], body["storage"]), (True, 2, "ok"))
        self.assertEqual(body["version"], self.core.VERSION)

    def test_items_options_and_errors(self):
        self.add("alpha", when="+1h")
        self.add("beta", when="")  # no time commitment: backlog
        r = self.run_bin("items", "--view", "backlog")
        self.assertEqual([i["text"] for i in json.loads(r.stdout)["items"]], ["beta"])
        r = self.run_bin("items", "--query", "alpha", "--sort", "title", "--desc")
        self.assertEqual([i["text"] for i in json.loads(r.stdout)["items"]], ["alpha"])
        r = self.run_bin("items", "--bogus", "x")
        self.assertEqual(r.returncode, 2)
        r = self.run_bin("items", "positional")
        self.assertEqual(r.returncode, 2)
        r = self.run_bin("items", "--view")
        self.assertEqual(r.returncode, 2)
        r = self.run_bin("items", "--view", "bogus")
        self.assertEqual(r.returncode, 1)
        self.assertFalse(json.loads(r.stdout)["ok"])

    def test_json_write_carries_item_and_rev_guard(self):
        r = self.run_bin("--json", "add", "guarded")
        body = json.loads(r.stdout)
        iid, rev = body["item"]["id"], body["item"]["rev"]
        r = self.run_bin("--json", "edit", iid, "--text", "stale", "--rev", str(rev - 1))
        self.assertEqual(r.returncode, 1)
        self.assertTrue(json.loads(r.stdout)["error"].startswith("error: conflict:"))
        r = self.run_bin("--json", "edit", iid, "--text", "fresh", "--rev", str(rev))
        self.assertEqual(r.returncode, 0)
        body = json.loads(r.stdout)
        self.assertEqual(body["item"]["text"], "fresh")
        self.assertEqual(body["item"]["rev"], rev + 1)
        r = self.run_bin("--json", "call", json.dumps({"action": "done", "id": iid, "rev": str(rev)}))
        self.assertEqual(r.returncode, 1)  # stale again
        r = self.run_bin("--json", "call", json.dumps({"action": "done", "id": iid}))
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["item"]["status"], "done")

    def test_plain_text_output_unchanged(self):
        r = self.run_bin("add", "plain")
        self.assertTrue(r.stdout.startswith("added ["))
        self.assertNotIn("{", r.stdout)


class TuiEntrypoint(StructuredStore):
    def test_help_and_usage_without_textual(self):
        r = self.run_bin("tui", "--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--capture", r.stdout)
        r = self.run_bin("tui", "--view", "bogus")
        self.assertEqual(r.returncode, 2)
        r = self.run_bin("tui", "--nope")
        self.assertEqual(r.returncode, 2)
        r = self.run_bin("tui", "--project")
        self.assertEqual(r.returncode, 2)

    def test_missing_textual_exits_3_with_install_hint(self):
        with tempfile.TemporaryDirectory() as shim:
            (Path(shim) / "textual.py").write_text("raise ImportError('blocked for test')")
            r = self.run_bin("tui", env={**self.env, "PYTHONPATH": shim})
            self.assertEqual(r.returncode, 3)
            self.assertIn("pip install textual", r.stderr)

    def test_entry_parse(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("tui_entry_test", ROOT / "tui" / "entry.py")
        entry = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(entry)
        opts, err = entry.parse(["--compact", "--view", "today", "--project", "codewiki"])
        self.assertIsNone(err)
        self.assertEqual(opts, {"compact": True, "capture": False, "view": "today", "project": "codewiki"})
        opts, err = entry.parse(["--capture", "--project", ""])
        self.assertIsNone(err)
        self.assertTrue(opts["capture"])
        self.assertIsNone(opts["project"])
        self.assertEqual(entry.parse(["--help"]), (None, None))
        self.assertIsNotNone(entry.parse(["--view", "nope"])[1])
        self.assertIsNotNone(entry.parse(["--view"])[1])
        self.assertIsNotNone(entry.parse(["positional"])[1])


if __name__ == "__main__":
    unittest.main()
