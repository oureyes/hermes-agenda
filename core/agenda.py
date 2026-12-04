"""Agenda core: the agent's own running todo list, shared by every agent adapter.

Open items live in <data dir>/open.json. Ticked or dropped items move to <data dir>/archive.jsonl
(append-only, searchable) so nothing is lost. seen.json remembers what each chat was last shown.

Adapters (Hermes plugin, bin/agenda for Claude Code / Codex / Antigravity / OpenCode / Pi) call
configure() with three things: where the data lives, how to read a setting, and how to set and
cancel alarms. Everything else (the tool, the per-turn due list) is the same for all of them.
Stdlib only.
"""
import contextlib, contextvars, fcntl, hashlib, json, os, re, secrets, time
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple, Optional
from zoneinfo import ZoneInfo

OPEN_VERSION = 2
VERSION = "1.4.0"  # core + CLI release version; the TUI checks it at startup
SOFT_CAP = 15
TEXT_MAX, CONTEXT_MAX = 120, 300  # chars per item; enforced on add/edit
DESCRIPTION_MAX = 2000  # chars for the longer description field
TAG_MAX, TAGS_MAX = 40, 10  # chars per tag, tags per item
REF_MAX, REFS_MAX = 300, 10  # chars per reference, references per item
STATES = ("inbox", "todo", "in_progress", "waiting", "someday", "done", "cancelled")
OPEN_STATES = ("inbox", "todo", "in_progress", "waiting", "someday")
DEFAULT_STATE = "inbox"  # a new item with no state asked for
LEGACY_STATE = "todo"  # items stored before states existed were all actionable
PRIORITIES = ("P1", "P2", "P3")  # optional; never assigned or changed automatically
CLEAR = "none"  # edit value that removes an optional field
DETAIL_HOURS = 48  # `agenda list`: items due this soon show their context line
INJECT_HOURS = 24  # per-turn view: only items due within this window (or overdue)
INJECT_MAX = 5     # and at most this many; the rest are a count
FULL_EVERY = 3600  # re-show the full due list at least hourly per chat, else only when it changes


class NoAlarms:
    """Alarms for hosts that can't wake the user. set() explains why; cancel() can't reach the alarm."""
    def set(self, when, prompt):
        return None, "reminder not set: this agent has no alarms; the item still comes up when due"

    def cancel(self, wid, deadline=None):
        return "this agent can't cancel alarms"


class StoreError(Exception):
    """The store exists but isn't a supported, readable item store. Nothing is written over it."""


class StoreBusy(Exception):
    """Another agent held the store lock past the wait limit."""


LOCK_WAIT = 15  # seconds a tool call waits for the store
CALL_BUDGET = 40  # seconds from the start of a tool call after which no new alarm cancel is started;
                  # with hermes calls capped at 15s, a call ends within Pi's 60s limit
class _Call:
    """The current write call: its deadline, the alarm ids actually tried (id -> error or None) and
    the queued ids whose attempt has been counted. Each id is tried at most once per call."""
    def __init__(self, deadline=float("inf")):
        self.deadline, self.tried, self.counted = deadline, {}, set()


# A ContextVar, so concurrent calls in one process (threads, several profile stores) each have their own.
_call = contextvars.ContextVar("agenda_call", default=None)
# The item affected by the current write call, for handle_full()'s structured result.
_item_out = contextvars.ContextVar("agenda_item_out", default=None)
RETRY_MAX = 10  # attempts for a queued alarm cancel before giving up and saying so


ERRORS = ("error", "no open item", "unknown action")


def is_error(text):
    """True when a tool result is a failure, for adapters that report errors separately (MCP isError, exit codes)."""
    return text.startswith(ERRORS)


_data_dir = lambda: Path(os.path.expanduser("~/.hermes")) / "agenda"
_get_setting = lambda key: None
_alarms = NoAlarms()


def configure(data_dir=None, setting=None, alarms=None):
    """data_dir: callable -> Path (resolved per call). setting: callable(key) -> value or None.
    alarms: object with set(when: datetime, prompt: str) -> (id | None, note) and
    cancel(id, deadline=None) -> None when the alarm is gone (cancelled or already fired), else a
    short error; deadline is a time.monotonic() value after which it shouldn't start new work."""
    global _data_dir, _get_setting, _alarms
    _data_dir = data_dir or _data_dir
    _get_setting = setting or _get_setting
    _alarms = alarms or _alarms


def _dir():
    return _data_dir()


def _open_f():
    return _dir() / "open.json"


def _archive_f():
    return _dir() / "archive.jsonl"


def _seen_f():
    return _dir() / "seen.json"


def _queue_f():
    return _dir() / "cancels.json"


@contextlib.contextmanager
def _lock(write=True, timeout=None):
    """Serialize read-modify-write of the store: several agents may share it. Yields whether the lock
    is held. Reads (write=False) don't create the store, and fall back to an unlocked snapshot when
    the store is read-only. With a timeout, raises StoreBusy when the wait runs out."""
    d = _dir()
    if not write and not d.exists():
        yield False
        return
    try:
        if write:
            d.mkdir(parents=True, exist_ok=True)
        f = open(d / ".lock", "a")
    except OSError:
        if write:
            raise
        yield False
        return
    with f:
        if timeout is None:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield True
            return
        end = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise StoreBusy(f"the agenda store at {d} is busy (another agent is using it); try again")
                time.sleep(0.05)
        yield True


def setting(key, default):
    try:
        v = _get_setting(key)
    except Exception:
        v = None
    return default if v in (None, "") else v


def _user():
    return setting("user_name", "the user")


def _tz():
    try:
        return ZoneInfo(setting("timezone", "")) if setting("timezone", "") else datetime.now().astimezone().tzinfo
    except Exception:
        return datetime.now().astimezone().tzinfo


def _now():
    return datetime.now(_tz())


def _parse_when(s):
    """'+30m' '+2h' '+3d', 'HH:MM' (next), 'YYYY-MM-DD', 'YYYY-MM-DD HH:MM' -> aware datetime."""
    s, now = (s or "").strip(), _now()
    low = s.lower()
    if low == "today":
        return now.replace(hour=23, minute=59, second=0, microsecond=0)
    if low == "tomorrow":
        return (now + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    if low == "this week":
        return (now + timedelta(days=6 - now.weekday())).replace(hour=18, minute=0, second=0, microsecond=0)
    if low == "next week":
        return (now + timedelta(days=7 - now.weekday())).replace(hour=10, minute=0, second=0, microsecond=0)
    m = re.fullmatch(r"\+(\d+)([mhd])", s)
    if m:
        unit = {"m": "minutes", "h": "hours", "d": "days"}[m[2]]
        try:
            return now + timedelta(**{unit: int(m[1])})
        except OverflowError:
            raise ValueError(f"time {s!r} is too far away")
    if re.fullmatch(r"\d{1,2}:\d{2}", s):
        h, mi = map(int, s.split(":"))
        t = now.replace(hour=h, minute=mi, second=0, microsecond=0)
        return t if t > now else t + timedelta(days=1)
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            t = datetime.strptime(s, fmt).replace(tzinfo=_tz())
            return t.replace(hour=10) if fmt == "%Y-%m-%d" else t
        except ValueError:
            pass
    raise ValueError(f"can't read time {s!r}; use today, tomorrow, this week, next week, +2h, 14:30, 2026-11-20 or 2026-11-20 14:30")


def _rel(t, now):
    days = (t.date() - now.date()).days
    if t < now:
        return "OVERDUE"
    return {0: "today", 1: "tomorrow"}.get(days, f"in {days}d")


def _fmt(iso):
    t = datetime.fromisoformat(iso).astimezone(_tz())
    return t.strftime("%a %d %b %H:%M")


class Scope(NamedTuple):
    """Which items a call sees. personal: items tied to no project. all: everything. project: one
    project's items, keyed by its git remote (or its folder when it has none), named for display."""
    kind: str
    key: Optional[str] = None
    name: Optional[str] = None


PERSONAL, ALL = Scope("personal"), Scope("all")


def _remote_key(url):
    """A git remote URL as a stable project key: host/path, lowercased, without scheme, user, port
    or .git, so https and ssh clones of one repo match. Local paths stay paths."""
    u = url.strip().rstrip("/")
    u = u[:-4] if u.endswith(".git") else u
    m = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^@/]*@)?([^/:]+)(?::\d+)?(/.*)?$", u, re.I)
    if m and not u.lower().startswith("file://"):
        return (m[1] + (m[2] or "")).lower()
    m = re.match(r"^(?:[^@/]+@)?([^/:]+):(?!/)(.+)$", u)  # scp form: git@host:owner/repo
    if m:
        return f"{m[1]}/{m[2]}".lower()
    return u[7:] if u.lower().startswith("file://") else u


def _git_remote(gitdir):
    """The origin URL (else the first remote's) from a repo's config, or None."""
    try:
        text = (gitdir / "config").read_text(errors="replace")
    except OSError:
        return None
    urls, sec = {}, None
    for line in text.splitlines():
        t = line.strip()
        m = re.match(r'^\[remote\s+"(.*)"\]', t)
        if t.startswith("["):
            sec = m[1] if m else None
        elif sec is not None and re.match(r"^url\s*=", t):
            urls.setdefault(sec, t.split("=", 1)[1].strip())
    return urls.get("origin") or next(iter(urls.values()), None)


def project_of(path):
    """The project a working directory belongs to, as a Scope, or PERSONAL for none (home, /, a
    missing path). In a git repo it is the repo, keyed by its remote so every clone and worktree
    shares one list (by the main repo's folder when there's no remote); elsewhere the folder."""
    try:
        p = Path(os.path.expanduser(str(path))).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return PERSONAL
    p = p if p.is_dir() else p.parent
    try:
        return _project_in(p)
    except OSError:  # an unreadable .git: the folder is the project
        return Scope("project", str(p), p.name)


def _project_in(p):
    home = Path.home().resolve()
    for d in (p, *p.parents):
        if d == home:
            break  # a dotfiles repo in ~ doesn't make every folder one project
        g = d / ".git"
        if not g.exists():
            continue
        gitdir = g
        if g.is_file():  # worktree or submodule: "gitdir: <path>"
            m = re.match(r"gitdir:\s*(.+)", g.read_text(errors="replace").strip())
            gitdir = (d / m[1].strip()).resolve() if m else g
        common = gitdir
        with contextlib.suppress(OSError):
            common = (gitdir / (gitdir / "commondir").read_text().strip()).resolve()
        url = _git_remote(common)
        root = common.parent if common.name == ".git" else d
        if url:
            name = re.split(r"[/:]", url.rstrip("/"))[-1]
            return Scope("project", _remote_key(url), name[:-4] if name.endswith(".git") else name)
        return Scope("project", str(root), root.name)
    if p == home or p == Path(p.anchor):
        return PERSONAL
    return Scope("project", str(p), p.name)


def _in(item, scope):
    if scope.kind == "all":
        return True
    pk = item.get("project") if isinstance(item.get("project"), str) else None
    if scope.kind == "personal":
        return not pk
    if pk == scope.key:
        return True
    # A project named by hand before any agent worked in it ("clashlens") joins the repo of that name,
    # and asking by name finds a repo's items.
    if "/" not in scope.key:
        return str(item.get("project_name", "")).lower() == scope.key
    return pk is not None and "/" not in pk and pk == (scope.name or "").lower()


def _resolve(value, store):
    """The `project` argument: all, personal, a path, or a project's name or key."""
    v = value.strip()
    if v.lower() == "all":
        return ALL
    if v.lower() in ("personal", "none"):
        return PERSONAL
    if v.startswith(("/", "~", "file://")) or re.match(r"^[A-Za-z]:[\\/]", v):
        path = v[7:] if v.startswith("file://") else v
        if not os.path.exists(os.path.expanduser(path)):
            raise ValueError(f"project path {v!r} doesn't exist; pass your working directory's absolute path, a project name, personal or all")
        return project_of(path)
    known = {}
    for i in store:
        if i.get("project") and v.lower() in (i["project"].lower(), str(i.get("project_name", "")).lower()):
            known[i["project"]] = i.get("project_name") or i["project"]
    if len(known) > 1:
        raise ValueError(f"several projects are called {v!r} ({', '.join(known)}); pass one of those keys or a path")
    if known:
        k, n = next(iter(known.items()))
        return Scope("project", k, n)
    return Scope("project", v.lower(), v)


def _label(item):
    return item.get("project_name") or item.get("project") or "personal"


def _state_of(i):
    """The lifecycle state: the item's own, or `todo` for items stored before states existed."""
    return i.get("state") or LEGACY_STATE


def _pkey(i):
    return PRIORITIES.index(i["priority"]) if i.get("priority") in PRIORITIES else len(PRIORITIES)


def _rank(i):
    r = i.get("rank")
    return r if isinstance(r, int) and not isinstance(r, bool) else 0


def _rev(i):
    """The item's revision: bumped on every stored mutation. Items from before revisions read 0."""
    r = i.get("rev")
    return r if isinstance(r, int) and not isinstance(r, bool) and r >= 0 else 0


def _order(i):
    """The deterministic order inside one due time: priority, then the stored rank, then creation.
    Items from before ranks existed all read as rank 0, so their order stays the old one."""
    return (_pkey(i), _rank(i), i["created"])


def _next_rank(store):
    return max((_rank(i) for i in store if not i.get("status")), default=-1) + 1


def _backlog(i):
    """The backlog is derived, never stored: open items with no time commitment."""
    return not (i.get("when") or i.get("due") or i.get("scheduled"))


def _marks(i):
    """The state/priority prefix on a list line, empty for a plain todo with no priority."""
    parts = [i["priority"]] if i.get("priority") in PRIORITIES else []
    if i.get("state") and i["state"] != LEGACY_STATE:
        parts.append(i["state"])
    return " ".join(parts) + " | " if parts else ""


def _bits(i):
    """The INC-002 fields on a list line's detail row, compact and in a fixed order."""
    out = []
    if i.get("description"):
        out.append(i["description"])
    for k, lbl in (("due", "due"), ("scheduled", "sched"), ("review", "review")):
        if i.get(k):
            out.append(f"{lbl} {_fmt(i[k])}")
    if i.get("duration"):
        out.append(f"{i['duration']}m")
    if i.get("tags"):
        out.append(" ".join("#" + t for t in i["tags"]))
    if i.get("refs"):
        out.append("refs: " + ", ".join(i["refs"]))
    return " | ".join(out)


def _counts(items, keep):
    """'clashlens 2, hermes-agenda 1' for the project items that pass keep(item)."""
    c = {}
    for i in items:
        if i.get("project") and keep(i):
            c[_label(i)] = c.get(_label(i), 0) + 1
    return ", ".join(f"{k} {n}" for k, n in sorted(c.items(), key=lambda kv: (-kv[1], kv[0])))


def _backup_legacy(f, raw):
    """Keep the exact legacy bytes in a new backup before replacing open.json."""
    for _ in range(10):
        backup = f.with_name(f"{f.name}.legacy-{time.time_ns()}-{secrets.token_hex(4)}.bak")
        created = False
        try:
            with backup.open("xb") as out:
                created = True
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
            return backup
        except FileExistsError:
            continue
        except Exception:
            if created:
                with contextlib.suppress(OSError):
                    backup.unlink()
            raise
    raise OSError("could not find a unique name for the legacy backup")


def _load():
    """Open items. Migrate a legacy list only after backing up its exact bytes; reject unknown formats."""
    f = _open_f()
    try:
        raw = f.read_bytes()
    except FileNotFoundError:
        return []
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as e:  # includes UnicodeDecodeError
        raise StoreError(f"{f} is not valid JSON ({e}); fix or move it, nothing was changed")

    legacy = isinstance(data, list)
    if legacy:
        items = data
    elif isinstance(data, dict) and type(data.get("version")) is int:
        version = data["version"]
        if version != OPEN_VERSION:
            raise StoreError(f"{f} uses unsupported schema version {version}; this version supports {OPEN_VERSION}; nothing was changed")
        if set(data) != {"version", "items"}:
            raise StoreError(f"{f} has an unexpected version {OPEN_VERSION} envelope; fix or move it, nothing was changed")
        items = data.get("items")
        if not isinstance(items, list):
            raise StoreError(f"{f} has a malformed version {OPEN_VERSION} envelope; fix or move it, nothing was changed")
    else:
        raise StoreError(f"{f} is neither a legacy item list nor a versioned envelope; fix or move it, nothing was changed")

    for i in items:
        if not _valid(i):
            raise StoreError(f"{f} has a malformed item ({json.dumps(i)[:80]}); fix or move it, nothing was changed")
    if legacy:
        _backup_legacy(f, raw)
        _save(items)
    return items


def _valid(i):
    """An item the code can handle: string id and text, timezone-aware ISO times, a list history,
    a list of stale alarm ids."""
    if not (isinstance(i, dict) and isinstance(i.get("id"), str) and isinstance(i.get("text"), str)):
        return False
    if not isinstance(i.get("history", []), list) or not isinstance(i.get("stale_alarms", []), list):
        return False
    if not all(isinstance(i.get(k, ""), str) for k in ("project", "project_name", "description")):
        return False
    if i.get("state") is not None and i["state"] not in STATES:
        return False
    if i.get("priority") is not None and i["priority"] not in PRIORITIES:
        return False
    for k in ("tags", "refs"):
        v = i.get(k)
        if v is not None and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            return False
    for k in ("rank", "duration"):
        v = i.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
            return False
    v = i.get("rev")
    if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 0):
        return False
    try:
        for k in ("created", "when", "snooze_until", "due", "scheduled", "review", "updated"):
            if k == "created" or i.get(k) is not None:
                if datetime.fromisoformat(i[k]).tzinfo is None:
                    return False
    except (KeyError, TypeError, ValueError):
        return False
    return True


def _save(items):
    f = _open_f()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    envelope = {"version": OPEN_VERSION, "items": items}
    tmp.write_text(json.dumps(envelope, indent=1, ensure_ascii=False))
    os.replace(tmp, f)


def _records():
    """Archive records, one per physical line, each decoded on its own: a torn or bad line is
    skipped without hiding the rest (and U+2028 inside a record doesn't split it)."""
    f = _archive_f()
    if not f.exists():
        return
    for line in f.read_bytes().split(b"\n"):
        try:
            r = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(r, dict):
            yield r


def _short(wid):
    return str(wid).split("@", 1)[0]  # Hermes alarm ids carry "@<profile home>"


def _retire(item):
    """Move the item's current alarm onto its cancel list and clear its reminder time. Saved before
    any cancel is tried, so an interrupted call leaves the id on disk, never only in memory."""
    if item.get("wake_id"):
        item.setdefault("stale_alarms", []).append(item.pop("wake_id"))
    item.pop("remind_at", None)
    item.pop("remind_token", None)


def _cancel(item):
    """Cancel the item's retired alarms (stale_alarms). An id stays until its cancel is confirmed,
    so it can be retried; past the call's time budget the rest wait for the next call.
    Returns a note for the model, empty when all went well."""
    failed = {}
    for wid in item.get("stale_alarms", []):
        err = _try_cancel(wid)
        if err:
            failed[wid] = err
    if failed:
        item["stale_alarms"] = list(failed)
    else:
        item.pop("stale_alarms", None)
    return "; ".join(f"alarm {_short(w)} may still fire ({e})" for w, e in failed.items())


def _try_cancel(wid):
    """At most one cancel attempt per id per call, within the call's budget. None when the alarm is
    gone; otherwise why not (including "not tried yet" when out of time)."""
    call = _call.get() or _Call()
    if wid in call.tried:
        return call.tried[wid]
    if time.monotonic() > call.deadline:
        return "not tried yet: out of time"
    try:
        err = _alarms.cancel(wid, deadline=call.deadline)
    except Exception as e:
        err = str(e) or type(e).__name__
    call.tried[wid] = err
    return err


def _read_queue():
    """cancels.json: [{"id": str, "item": str, "tries": int}]. Anything else is a StoreError and the
    file is left as it is, so a pending cancel is never overwritten."""
    try:
        q = json.loads(_queue_f().read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return []
    except ValueError:
        q = None
    ok = isinstance(q, list) and all(
        isinstance(e, dict) and isinstance(e.get("id"), str) and isinstance(e.get("item", ""), str)
        and isinstance(e.get("tries", 0), int) and not isinstance(e.get("tries", 0), bool) for e in q)
    if not ok:
        raise StoreError(f"{_queue_f()} isn't a list of pending alarm cancels; fix or move it, nothing was changed")
    return q


def _write_queue(q):
    if not q:
        _queue_f().unlink(missing_ok=True)
        return
    tmp = _queue_f().with_suffix(".tmp")
    tmp.write_text(json.dumps(q, indent=1, ensure_ascii=False))
    os.replace(tmp, _queue_f())


def _retry_queue(add=()):
    """Alarms whose cancel isn't confirmed (from closed or adopted items) live in cancels.json and are
    retried on every write until the backend confirms, giving up after RETRY_MAX real attempts. An id
    skipped for time isn't counted. Returns a note, empty when all is well."""
    q = _read_queue()
    known = {e["id"] for e in q}
    q += [{"id": w, "item": label, "tries": 0} for w, label in add if w not in known]
    if not q:
        return ""
    notes, keep = [], []
    for e in q:
        if _try_cancel(e["id"]) is None:
            continue
        call = _call.get() or _Call()
        if e["id"] in call.tried and e["id"] not in call.counted:  # a real attempt, counted once per call
            call.counted.add(e["id"])
            e["tries"] = e.get("tries", 0) + 1
        if e["tries"] >= RETRY_MAX:
            notes.append(f"gave up cancelling alarm {_short(e['id'])} for {e.get('item', '?')} after {e['tries']} tries; it may still fire")
            continue
        keep.append(e)
    _write_queue(keep)
    return "; ".join(notes)


def _plan_alarm(item, when):
    """Record the reminder before creating it: its time, a fresh random token that names this one
    schedule, and a pending flag. The caller saves this before calling _set_alarm. Returns what to
    restore if no alarm gets set."""
    prev = {k: item.get(k) for k in ("remind_at", "remind_token", "alarm_pending")}
    item.update(remind_at=when.isoformat(timespec="minutes"), remind_token=secrets.token_hex(3), alarm_pending=True)
    return prev


def _set_alarm(item, when, why, prev):
    """Create the alarm planned by _plan_alarm and retire the one it replaces. If none is set, the
    old reminder stays. Returns (new alarm id or None, note for the model).

    Every alarm prompt carries its schedule token and says to act only while `agenda list` still
    shows that token on the open item, and to use the item as it reads then. So an alarm whose id
    was lost (the process died between creating it and saving its id) does nothing once the item is
    closed, snoozed or rescheduled, and is the requested reminder otherwise."""
    iid, tok = item["id"], item["remind_token"]
    try:
        wid, note = _alarms.set(when, f"Agenda [{iid}] {why} #{tok}. First run `agenda list`: act only if "
                                      f"[{iid}] is still open and its line shows '#{tok}'; otherwise do nothing "
                                      f"and say nothing. If it does, act on the item as the list shows it now, or "
                                      f"message {_user()}, and update the agenda. (When set: {item['text']})")
    except Exception:
        wid, note = None, "reminder not set: the reminder backend failed"
    if not wid:
        for k, v in prev.items():
            item.pop(k, None) if v is None else item.__setitem__(k, v)
        return None, "; ".join(x for x in (note, "the earlier alarm still stands" if item.get("wake_id") else "") if x)
    keep = {k: item[k] for k in ("remind_at", "remind_token")}
    _retire(item)
    item.update(wake_id=wid, **keep)
    item.pop("alarm_pending", None)
    return wid, ""


def _commit(items, new_wid=None):
    """Save, which is the commit point; then cancel retired alarms and move closed items to the
    archive, saving again. If the first save fails, take back the alarm just set, or name it so it
    can be cancelled by hand. Anything after the commit that fails is reported, not raised: it
    finishes on the next change."""
    try:
        _save(items)
    except Exception as e:
        if new_wid:
            try:
                err = _alarms.cancel(new_wid)
            except Exception as ce:
                err = str(ce) or type(ce).__name__
            if err:
                raise OSError(getattr(e, "errno", None), f"{getattr(e, 'strerror', None) or e}; and alarm "
                              f"{new_wid} was set but couldn't be taken back ({err}): cancel it by hand")
        raise
    return _settle(items)


def _settle(items):
    """Finish committed work: cancel retired alarms, then archive closed items (once each, by uid)
    and drop them from open.json. Safe to rerun after a crash at any point."""
    if not any(i.get("stale_alarms") or i.get("status") or i.get("alarm_pending") for i in items) \
            and not _queue_f().exists():
        return ""
    notes = []
    for it in items:
        if it.pop("alarm_pending", None) and it.get("remind_at") and not it.get("status"):
            # The new reminder was being set when the call died. The alarm it replaces goes (it may be an
            # old one with no token check); the new one, if it exists, is the one the item now shows.
            plan = {k: it.get(k) for k in ("remind_at", "remind_token")}
            _retire(it)
            it.update({k: v for k, v in plan.items() if v})
            notes.append(f"[{it['id']}]: setting its reminder for {_fmt(it['remind_at'])} was interrupted, so it may "
                         f"not exist; set it again with edit remind_at if it matters")
    try:
        for it in items:
            if it.get("stale_alarms"):
                notes.append(_cancel(it))
        closed = [i for i in items if i.get("status")]
        # A closed item's alarms that still won't cancel go to the retry queue before it's archived.
        notes.append(_retry_queue([(w, f"[{i['id']}] {i['text']}") for i in closed for w in i.get("stale_alarms", [])]))
        if closed:
            done = {r.get("uid") for r in _records() if r.get("uid")}
            f = _archive_f()
            lead = ""
            if f.exists() and f.stat().st_size:
                with f.open("rb") as fh:
                    fh.seek(-1, 2)
                    lead = "" if fh.read(1) == b"\n" else "\n"  # a torn last line stays on its own
            new = [i for i in closed if i["uid"] not in done]
            if new:
                with f.open("a", encoding="utf-8") as fh:
                    fh.write(lead + "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in new))
            items[:] = [i for i in items if not i.get("status")]
        _save(items)
    except Exception as e:
        notes.append(f"saved, but tidying up failed ({e}); it finishes on the next change")
    return "; ".join(n for n in notes if n)


def _budget():
    """max_tokens setting as an int; bad values fall back to 300, and below 80 the header won't fit."""
    try:
        return max(int(setting("max_tokens", 300)), 80)
    except (TypeError, ValueError, OverflowError):
        return 300


def _render(items, now, budget=None, label=None, tag=False):
    """Open items, soonest first. Context lines only for items due within DETAIL_HOURS.
    With a token budget (~4 chars/token), stop early and count what's left. label names the
    project in the header; tag puts each item's project on its line (the all view)."""
    far = datetime.max.replace(tzinfo=_tz())
    key = lambda i: ((datetime.fromisoformat(i["when"]) if i.get("when") else far),) + _order(i)
    live = [i for i in sorted(items, key=key)
            if not (i.get("snooze_until") and datetime.fromisoformat(i["snooze_until"]) > now)]
    hidden = len(items) - len(live)
    head = f"[agenda] {label + ': ' if label else ''}{len(live)} open"
    head += f", {hidden} snoozed" if hidden else ""
    if len(live) > SOFT_CAP:
        head += f". Over {SOFT_CAP}: tick, drop or merge stale items"
    due = sum(1 for i in live if i.get("when") and datetime.fromisoformat(i["when"]) <= now)
    head += " (tool `agenda`: add/done/drop/snooze/edit/list/search/state/reopen/move; keep it true)"
    if due:
        head += (f". {due} due: raise ONE at a natural break (task just finished, or a casual message), never mid-task;"
                 " if they defer, snooze it: 'later' = +2h, 'tomorrow' = tomorrow, or the time they name")
    head += ":"
    lines, used, left = [head], len(head), 0
    limit = budget * 4 if budget else None
    for n, it in enumerate(live):
        who = "you" if it.get("owner", "me") == "me" else _user()
        w = it.get("when")
        wt = datetime.fromisoformat(w) if w else None
        when = f"{_rel(wt, now)}, {_fmt(w)}" if w else "NO DATE: set one"
        line = f"- [{it['id']}] {_marks(it)}{when} | {who}: " + (f"({_label(it)}) " if tag else "") + it["text"]
        if it.get("remind_at"):  # also while pending: an alarm created just before a crash is this one
            line += f" | reminder {_fmt(it['remind_at'])}" + (f" #{it['remind_token']}" if it.get("remind_token") else "")
        if not budget or (wt and (wt - now).total_seconds() < DETAIL_HOURS * 3600):
            ctx = it.get("context") or "no context: add why/source/next step"
            line += f"\n    {ctx} (added {_fmt(it['created'])})"
            bits = _bits(it)
            if bits:
                line += f"\n    {bits}"
        if limit and used + len(line) > limit:
            left = len(live) - n
            break
        lines.append(line)
        used += len(line) + 1
    if left:
        lines.append(f"+{left} later item(s) not shown: `agenda list` for all")
    return "\n".join(lines)


def _due_soon(i, now):
    """Not snoozed, and due within INJECT_HOURS (or overdue)."""
    if i.get("snooze_until") and datetime.fromisoformat(i["snooze_until"]) > now:
        return False
    return bool(i.get("when")) and (datetime.fromisoformat(i["when"]) - now).total_seconds() < INJECT_HOURS * 3600


def _render_due(items, now, budget, label=None, others=""):
    """Per-turn view: only what's due within INJECT_HOURS (max INJECT_MAX), one line each,
    context only for overdue/due-now items. label names the project shown; others counts what's
    due in projects (the personal view). Nothing to say -> None."""
    live = [i for i in items if not (i.get("snooze_until") and datetime.fromisoformat(i["snooze_until"]) > now)]
    due = sorted((i for i in live if _due_soon(i, now)),
                 key=lambda i: datetime.fromisoformat(i["when"]))  # by instant: items may carry different offsets
    tail = f"Also due in projects: {others} (`list` with project=<name>)." if others else ""
    if not due:
        return (f"[agenda] nothing personal due; due within {INJECT_HOURS}h in projects: {others} "
                "(tool `agenda`: `list` with project=<name>).") if others else None
    head = (f"[agenda] {label + ': ' if label else ''}{len(due)} due within {INJECT_HOURS}h of {len(live)} open "
            "(tool `agenda`; `list` for the rest). Raise ONE at a natural break, never mid-task; "
            "'later' = snooze +2h:")
    lines, limit = [head], budget * 4 - 32 - len(tail)  # room for the "+N more" and projects lines
    for it in due[:INJECT_MAX]:
        wt = datetime.fromisoformat(it["when"])
        tag = "you" if it.get("owner", "me") == "me" else _user()
        line = f"- [{it['id']}] {_rel(wt, now)}, {_fmt(it['when'])} | {tag}: {it['text']}"
        if wt <= now:
            line += f"\n    {it.get('context', '')}"
        if sum(len(l) + 1 for l in lines) + len(line) > limit:
            break
        lines.append(line)
    more = len(due) - (len(lines) - 1)
    if more > 0:
        lines.append(f"+{more} more due: `agenda list`")
    return "\n".join(lines + ([tail] if tail else []))


CLEARED = "[agenda] nothing due now: the items shown earlier were closed, snoozed or moved."


def _read_seen():
    try:
        seen = json.loads(_seen_f().read_text())
    except Exception:
        return {}
    if not isinstance(seen, dict):
        return {}
    return {k: v for k, v in seen.items()
            if isinstance(v, dict) and isinstance(v.get("h"), str) and isinstance(v.get("t"), (int, float))
            and not isinstance(v["t"], bool) and 0 <= v["t"] < 1e11}


def due_now(session_id=None, first_turn=False, scope=PERSONAL):
    """The per-turn due list for scope: a project shows only its own items; personal shows items
    tied to no project plus a count of what's due in projects.
    Returns (text, fresh), or (None, False) when there's nothing to say.
    With a session_id: when this chat saw the same list within the hour, text is a one-line
    "unchanged" reminder and fresh is False; when a list it saw has emptied, text says so once.
    Without one: the full list whenever something is due, always fresh."""
    try:
        with _lock(write=False, timeout=3):
            store = [i for i in _load() if not i.get("status")]  # closed items waiting for the archive don't count
    except (StoreError, StoreBusy, OSError):
        return None, False
    at = _now()
    items = [i for i in store if _in(i, scope)]
    others = _counts(store, lambda i: _due_soon(i, at)) if scope.kind == "personal" else ""
    body = _render_due(items, at, _budget(), scope.name, others) if items or others else None
    if not session_id:
        return (body, True) if body else (None, False)
    sid, h = str(session_id), hashlib.sha1(body.encode()).hexdigest()[:10] if body else "empty"
    prev = _read_seen().get(sid) or {}
    if not body and prev.get("h", "empty") == "empty":
        return None, False
    t0, now = prev.get("t", 0), time.time()
    soon = now + INJECT_HOURS * 3600
    woke = any(i.get("snooze_until") and i.get("when") and datetime.fromisoformat(i["when"]).timestamp() < soon
               and t0 < datetime.fromisoformat(i["snooze_until"]).timestamp() <= now
               for i in items)  # a due item's snooze ended since this chat last saw the list: show it again
    if body and not first_turn and not woke and prev.get("h") == h and now - t0 <= FULL_EVERY:
        return body.split(" (tool", 1)[0] + ", unchanged since last shown.", False
    try:
        with _lock(timeout=3) as held:  # hooks have short timeouts; if a tool call holds the lock, skip the record
            if held:
                seen = _read_seen()
                seen[sid] = {"h": h, "t": now}
                seen = dict(sorted(seen.items(), key=lambda kv: kv[1].get("t", 0))[-200:])
                tmp = _seen_f().with_suffix(f".{os.getpid()}.tmp")
                tmp.write_text(json.dumps(seen))
                os.replace(tmp, _seen_f())
    except (OSError, StoreBusy):
        pass
    return (body or CLEARED), True


def _touch(it):
    """Every stored mutation bumps the item's revision and stamps its last-modified time, so a
    concurrent writer can be detected (rev guard) and clients can sort by last change."""
    it["rev"] = _rev(it) + 1
    it["updated"] = _now().isoformat(timespec="minutes")


def _log(it, action, detail=""):
    _touch(it)
    it.setdefault("history", []).append([_now().isoformat(timespec="minutes"), action, detail])


def _too_long(args):
    if len(args.get("text") or "") > TEXT_MAX:
        return f"error: text over {TEXT_MAX} chars; shorten it (detail goes in context)"
    if len(args.get("context") or "") > CONTEXT_MAX:
        return f"error: context over {CONTEXT_MAX} chars; keep why/source/next step only"
    if len(args.get("description") or "") > DESCRIPTION_MAX:
        return f"error: description over {DESCRIPTION_MAX} chars; keep the essentials"
    if len(args.get("tags") or "") > TAGS_MAX * (TAG_MAX + 1):
        return f"error: too many or too long tags (max {TAGS_MAX} tags of {TAG_MAX} chars)"
    if len(args.get("refs") or "") > REFS_MAX * (REF_MAX + 1):
        return f"error: too many or too long refs (max {REFS_MAX} refs of {REF_MAX} chars)"


def _words(s):
    """A comma-separated list argument -> its trimmed, deduped, non-empty entries."""
    return list(dict.fromkeys(w for w in (x.strip() for x in s.split(",")) if w))


def _tags(s):
    tags = _words(s)
    if len(tags) > TAGS_MAX:
        raise ValueError(f"too many tags (max {TAGS_MAX})")
    if any(len(t) > TAG_MAX for t in tags):
        raise ValueError(f"a tag is over {TAG_MAX} chars")
    return tags


def _refs(s):
    refs = _words(s)
    if len(refs) > REFS_MAX:
        raise ValueError(f"too many refs (max {REFS_MAX})")
    if any(len(r) > REF_MAX for r in refs):
        raise ValueError(f"a ref is over {REF_MAX} chars")
    return refs


def _minutes(s):
    try:
        m = int(str(s).strip())
    except (ValueError, OverflowError):
        raise ValueError(f"duration {s!r} isn't a whole number of minutes")
    if not 1 <= m <= 365 * 24 * 60:
        raise ValueError("duration must be between 1 minute and a year")
    return m


ACTIONS = ("list", "add", "done", "drop", "snooze", "edit", "search", "state", "reopen", "move")
READS = ("list", "search")


def _clean(args):
    """Validate tool arguments at the boundary: known action, string fields, trimmed, empty means absent."""
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    props = _SCHEMA["parameters"]["properties"]
    out = {}
    for k, v in args.items():
        if v is None or k not in props:
            if k == "keep_wake":
                out[k] = bool(v)
            continue
        if not isinstance(v, str):
            raise ValueError(f"`{k}` must be a string")
        v = v.strip()
        if v:
            out[k] = v
    if out.get("action") not in ACTIONS:
        raise ValueError(f"unknown action {out.get('action')!r}; use one of {', '.join(ACTIONS)}")
    if "owner" in out and out["owner"] not in ("me", "user"):
        raise ValueError("`owner` must be me or user")
    if out.get("state") and out["state"] not in STATES:
        raise ValueError(f"`state` must be one of {', '.join(STATES)}")
    if out.get("priority") and out["priority"] not in PRIORITIES + (CLEAR,):
        raise ValueError("`priority` must be P1, P2 or P3; none clears it")
    if out.get("view") and out["view"] != "backlog":
        raise ValueError("`view` must be backlog")
    if "rev" in out:
        try:
            out["rev"] = int(out["rev"])
        except ValueError:
            raise ValueError("`rev` must be a whole number: the item's revision from a structured read")
        if out["rev"] < 0:
            raise ValueError("`rev` must be a whole number: the item's revision from a structured read")
    return out


def _adopt(store):
    """Give items from before 1.1 a uid before anything can close them. An old item that's already
    in the archive under the same id, creation time and text was closed by a 1.0 run that died
    before saving open.json: finish that close instead of letting it be closed a second time."""
    legacy = [i for i in store if not i.get("uid")]
    if not legacy:
        return ""
    old = [r for r in _records() if not r.get("uid") and r.get("status")]

    def closed_copy(i, r):  # r is exactly i plus what a 1.0 close adds: status, closed, note, one history entry
        h, rh = i.get("history", []), r.get("history", [])
        rest = {k: v for k, v in r.items() if k not in ("status", "closed", "note", "history")}
        return rest == {k: v for k, v in i.items() if k != "history"} and len(rh) == len(h) + 1 and rh[:len(h)] == h

    gone = [i for i in legacy if any(closed_copy(i, r) for r in old)]
    for i in legacy:
        i["uid"] = secrets.token_hex(8)
    if gone:
        # 1.0 cancelled the alarm before appending, but that cancel may have failed: queue it first.
        _retry_queue([(i["wake_id"], f"[{i['id']}] {i['text']}") for i in gone if i.get("wake_id")])
        store[:] = [i for i in store if i not in gone]
        _save(store)
        return "; ".join(f"[{i['id']}] was already archived by an earlier close; took it off the open list" for i in gone)
    return ""


def handle(args, scope=None, **_):
    """The `agenda` tool. Returns a short text result for the model. scope is the caller's default
    view (a coding agent's project); None is personal. A `project` argument overrides it."""
    start = time.monotonic()
    try:
        args = _clean(args)
        write = args["action"] not in READS
        with _lock(write=write, timeout=LOCK_WAIT):
            if not write:
                return _handle(args, scope or PERSONAL)
            token = _call.set(_Call(start + CALL_BUDGET))
            try:
                return _handle(args, scope or PERSONAL)
            finally:
                _call.reset(token)
    except (ValueError, StoreError, StoreBusy) as e:
        return f"error: {e}"
    except OSError as e:
        return f"error: can't use the agenda store at {_dir()}: {e.strerror or e}"


def _handle(args, scope):
    a = args["action"]
    store, now, pre = _load(), _now(), ""
    if a not in READS:
        pre = _adopt(store)
        pre = "; ".join(x for x in (pre, _settle(store)) if x)  # finish what an interrupted call left
    items = [i for i in store if not i.get("status")]
    asked = _resolve(args["project"], items) if args.get("project") else None
    if asked == ALL and a in ("add", "edit"):
        return "error: `project` all is only for list and search; pass a project, personal or a path"
    view = asked or scope

    def place(it, sc):
        it.pop("project", None), it.pop("project_name", None)
        if sc.kind == "project":
            it.update(project=sc.key, project_name=sc.name)

    def find(i):
        hits = [x for x in items if x["id"] == i]
        if len(hits) > 1:
            raise ValueError(f"{len(hits)} open items share id {i!r}; edit one by hand in {_open_f()}")
        return hits[0] if hits else None

    def joined(*notes):
        parts = [p for n in notes if n for p in n.split("; ")]
        return "".join(f"; {p}" for p in dict.fromkeys(parts))

    try:
        if a == "list":
            waiting = sum(1 for i in store if i.get("status"))
            tail = f"\n({waiting} closed item(s) waiting to move to the archive; `search` finds them)" if waiting else ""
            shown = [i for i in items if _in(i, view)]
            rest = len(items) - len(shown)
            backlog = args.get("view") == "backlog"
            if backlog:  # the backlog is derived: the open items with no time commitment
                shown = [i for i in shown if _backlog(i)]
            if view.kind == "personal" and rest:  # a project's view says nothing of other lists: no bloat, no detours
                tail = f"\nProjects: {_counts(items, lambda i: True)} open (`list` with project=<name>, or all)" + tail
            name = view.name if view.kind == "project" else None
            if not shown:
                if backlog:
                    return "backlog empty: every open item has a when, due or scheduled time" + tail
                return f"agenda empty{' for ' + name if name else ''}" + tail
            sn = [f"- [{i['id']}] snoozed until {_fmt(i['snooze_until'])} | {i['text']}"
                  for i in shown if i.get("snooze_until") and datetime.fromisoformat(i["snooze_until"]) > now]
            return _render(shown, now, label=name, tag=view.kind == "all") + ("\nSnoozed:\n" + "\n".join(sn) if sn else "") + tail
        if a in ("add", "edit") and _too_long(args):
            return _too_long(args)
        if a == "add":
            if not args.get("text"):
                return "error: add needs `text` (a one-line title); `when`, `context` and the other fields are optional"
            state = args.get("state") or DEFAULT_STATE
            if state not in OPEN_STATES:
                return "error: a new item can't start done or cancelled; add it, then close it"
            ids, iid = {i["id"] for i in store}, secrets.token_hex(2)
            while iid in ids:
                iid = secrets.token_hex(2)
            it = {"id": iid, "uid": secrets.token_hex(8), "text": args["text"], "owner": args.get("owner", "me"),
                  "created": now.isoformat(timespec="minutes"), "state": state, "rank": _next_rank(store)}
            for k in ("context", "description"):
                if args.get(k):
                    it[k] = args[k]
            if args.get("tags"):
                it["tags"] = _tags(args["tags"])
            if args.get("refs"):
                it["refs"] = _refs(args["refs"])
            if args.get("priority") in PRIORITIES:  # only when explicitly asked for, never by default
                it["priority"] = args["priority"]
            for k in ("when", "due", "scheduled", "review"):
                if args.get(k):
                    it[k] = _parse_when(args[k]).isoformat(timespec="minutes")
            if args.get("duration"):
                it["duration"] = _minutes(args["duration"])
            place(it, view)
            _log(it, "added", f"when {_fmt(it['when'])}" if it.get("when") else state)
            store.append(it)
            wid, note = None, ""
            if args.get("remind_at"):
                remind = _parse_when(args["remind_at"])
                prev = _plan_alarm(it, remind)
                _save(store)  # the item and its planned reminder are on disk before the alarm exists
                wid, note = _set_alarm(it, remind, "reminder", prev)
            after = _commit(store, wid)
            where = f" to {view.name}" if view.kind == "project" else " (personal)"
            return _out(it, f"added [{it['id']}]{where}" + (f", wake {_short(wid)}" if wid else "") + joined(pre, note, after))
        if a in ("done", "drop"):
            it = find(args.get("id"))
            if not it:
                return f"no open item {args.get('id')!r}"
            conflict = _guard(it, args)
            if conflict:
                return conflict
            status = "done" if a == "done" else "dropped"
            it.update(status=status, state="done" if a == "done" else "cancelled",
                      closed=now.isoformat(timespec="minutes"), note=args.get("note", ""))
            _log(it, status, args.get("note", ""))
            _retire(it)
            return _out(it, f"{a} [{it['id']}] archived" + joined(pre, _commit(store)))
        if a == "snooze":
            it = find(args.get("id"))
            if not it:
                return f"no open item {args.get('id')!r}"
            conflict = _guard(it, args)
            if conflict:
                return conflict
            t = _parse_when(args.get("until") or "+2h")
            it["snooze_until"] = t.isoformat(timespec="minutes")
            _log(it, "snoozed", f"until {_fmt(it['snooze_until'])}")
            if not args.get("keep_wake"):
                _retire(it)
            return _out(it, f"snoozed [{it['id']}] until {_fmt(it['snooze_until'])}" + joined(pre, _commit(store)))
        if a == "edit":
            it = find(args.get("id"))
            if not it:
                return f"no open item {args.get('id')!r}"
            conflict = _guard(it, args)
            if conflict:
                return conflict
            for k in ("text", "owner", "context", "description"):
                if args.get(k) == CLEAR and k in ("context", "description"):
                    it.pop(k, None)
                elif args.get(k):
                    it[k] = args[k]
            for k, parse in (("tags", _tags), ("refs", _refs)):
                if args.get(k) == CLEAR:
                    it.pop(k, None)
                elif args.get(k):
                    it[k] = parse(args[k])
            if args.get("priority") == CLEAR:  # a priority is only ever set or cleared by hand
                it.pop("priority", None)
            elif args.get("priority") in PRIORITIES:
                it["priority"] = args["priority"]
            for k in ("when", "due", "scheduled", "review"):
                if args.get(k) == CLEAR:
                    it.pop(k, None)
                elif args.get(k):
                    it[k] = _parse_when(args[k]).isoformat(timespec="minutes")
            if args.get("duration") == CLEAR:
                it.pop("duration", None)
            elif args.get("duration"):
                it["duration"] = _minutes(args["duration"])
            if asked:
                place(it, asked)
            _log(it, "edited", ", ".join(k for k in ("text", "owner", "context", "description", "when", "due",
                 "scheduled", "review", "duration", "priority", "tags", "refs", "remind_at", "project") if args.get(k)))
            wid, note = None, ""
            if args.get("remind_at"):
                remind = _parse_when(args["remind_at"])
                prev = _plan_alarm(it, remind)
                _save(store)  # the edit and its planned reminder are on disk before the alarm exists
                wid, note = _set_alarm(it, remind, "reminder", prev)
            return _out(it, f"edited [{it['id']}]" + joined(pre, note, _commit(store, wid)))
        if a == "state":
            it = find(args.get("id"))
            if not it:
                return f"no open item {args.get('id')!r}"
            conflict = _guard(it, args)
            if conflict:
                return conflict
            target = args.get("state")
            if not target:
                return f"error: state needs the new `state`: {', '.join(STATES)}"
            if target in ("done", "cancelled"):
                it.update(status=target, state=target, closed=now.isoformat(timespec="minutes"),
                          note=args.get("note", ""))
                _log(it, target, args.get("note", ""))
                _retire(it)
                return _out(it, f"{target} [{it['id']}] archived" + joined(pre, _commit(store)))
            old = _state_of(it)
            it["state"] = target
            _log(it, "state", f"{old} -> {target}")
            return _out(it, f"[{it['id']}] {old} -> {target}" + joined(pre, _commit(store)))
        if a == "reopen":
            rid = args.get("id")
            target = args.get("state") or "todo"
            if target not in OPEN_STATES:
                return f"error: reopen needs an open `state`: {', '.join(OPEN_STATES)}"
            hits = [x for x in store if x["id"] == rid]
            live = next((x for x in hits if not x.get("status")), None)
            if live:
                return f"error: [{rid}] is open ({_state_of(live)}); use state to change it"
            pending = next((x for x in hits if x.get("status")), None)
            if pending:  # closed but not archived yet: take the close back
                it = pending
                conflict = _guard(it, args)
                if conflict:
                    return conflict
                was = it.pop("status")
                it.pop("closed", None), it.pop("note", None)
                it["state"] = target
                _log(it, "reopened", f"was {was}")
                return _out(it, f"reopened [{rid}] as {target}" + joined(pre, _commit(store)))
            recs = [r for r in _records() if r.get("id") == rid and r.get("status")]
            if not recs:
                return f"error: no closed item {rid!r} to reopen"
            r = recs[-1]
            conflict = _guard(r, args)
            if conflict:
                return conflict
            it = {k: v for k, v in r.items()
                  if k not in ("status", "closed", "note", "wake_id", "stale_alarms",
                               "remind_at", "remind_token", "alarm_pending")}
            it["uid"] = secrets.token_hex(8)  # a fresh uid, so closing it again archives a new record
            it["state"] = target
            _log(it, "reopened", f"was {r.get('status')}")
            store.append(it)
            return _out(it, f"reopened [{rid}] as {target}" + joined(pre, _commit(store)))
        if a == "move":
            it = find(args.get("id"))
            if not it:
                return f"no open item {args.get('id')!r}"
            conflict = _guard(it, args)
            if conflict:
                return conflict
            to = (args.get("to") or "").strip().lower()
            order = sorted(items, key=lambda i: (_rank(i), i["created"]))
            rest = [i for i in order if i is not it]
            if to == "top":
                pos = 0
            elif to == "bottom":
                pos = len(rest)
            elif to.startswith(("before:", "after:")):
                tid = to.split(":", 1)[1].strip()
                idx = next((n for n, x in enumerate(rest) if x["id"] == tid), None)
                if idx is None:
                    return f"error: no open item {tid!r} to move next to"
                pos = idx if to.startswith("before:") else idx + 1
            else:
                return "error: move needs `to`: top, bottom, before:<id> or after:<id>"
            rest.insert(pos, it)
            for n, x in enumerate(rest):  # the ranks are stored, so the order survives every reload
                if _rank(x) != n:
                    x["rank"] = n
                    if x is not it:
                        _touch(x)  # a stored rank change is a modification: its revision moves too
            _log(it, "moved", to)
            return _out(it, f"moved [{it['id']}] to {to}" + joined(pre, _commit(store)))
        if a == "search":
            q, out = (args.get("query") or "").lower(), []
            recs = list(_records())
            seen_uids = {r.get("uid") for r in recs if r.get("uid")}
            recs += [i for i in store if i.get("status") and i.get("uid") not in seen_uids]  # closed, archive pending
            for r in recs:
                if asked and not _in(r, asked):
                    continue
                if _matches(r, q):
                    try:
                        hist = "; ".join(f"{_fmt(t)} {act}{' ' + d if d else ''}" for t, act, d in r.get("history", []))
                        where = f" ({_label(r)})" if r.get("project") else ""
                        out.append(f"[{r['id']}] {r.get('status', '?')}{where}: {r['text']}\n    {hist or 'added ' + _fmt(r['created'])}"
                                   + (f"\n    outcome: {r['note']}" if r.get("note") else ""))
                    except (KeyError, TypeError, ValueError):
                        continue  # a damaged record: skip it, keep searching
            return "\n".join(out[-20:]) or "no archived match"
    except (KeyError, ValueError, OverflowError) as e:
        return f"error: {e}"


def _guard(it, args):
    """Optimistic concurrency: a writer that read the item at revision N passes rev=N; if the stored
    revision moved on, the write is refused and nothing changes. Without rev, behavior is unchanged."""
    if args.get("rev") is not None and _rev(it) != args["rev"]:
        return (f"error: conflict: [{it.get('id')}] was modified elsewhere (rev {_rev(it)}, "
                f"expected {args['rev']}); reload it and retry")
    return None


def _out(it, text):
    """Record the committed item for handle_full()'s structured result."""
    _item_out.set(dict(it))
    return text


def handle_full(args, scope=None):
    """handle() plus the committed item the call affected (a dict copy, with its new rev), or None
    for reads and errors. The structured CLI uses this so clients need no second read after a write."""
    token = _item_out.set(None)
    try:
        text = handle(args, scope)
        return text, _item_out.get()
    finally:
        _item_out.reset(token)


def _matches(i, q):
    """The search action's matching: a case-insensitive substring of the record's JSON, so title,
    description, project, tags, refs and history are all searchable."""
    return q.lower() in json.dumps(i, ensure_ascii=False).lower()


VIEWS = ("all", "today", "inbox", "upcoming", "backlog", "waiting", "overdue")
SORTS = ("priority", "due", "scheduled", "created", "updated", "title")


def _derive(i, now):
    """Read-only flags computed by the core so clients never re-implement view semantics: today =
    scheduled/due/review date is today (core timezone); upcoming = a scheduled or due instant in the
    future; overdue = a due or when instant in the past (a past scheduled is NOT overdue)."""
    tz = _tz()

    def day(k):
        v = i.get(k)
        return datetime.fromisoformat(v).astimezone(tz).date() if v else None

    def past(k):
        return bool(i.get(k)) and datetime.fromisoformat(i[k]) < now

    def future(k):
        return bool(i.get(k)) and datetime.fromisoformat(i[k]) > now

    today = now.date()
    due_today, scheduled_today, review_today = day("due") == today, day("scheduled") == today, day("review") == today
    due_future, scheduled_future = future("due"), future("scheduled")
    return {"today": due_today or scheduled_today or review_today, "due_today": due_today,
            "scheduled_today": scheduled_today, "review_today": review_today,
            "overdue": past("due") or past("when"), "upcoming": due_future or scheduled_future,
            "due_future": due_future, "scheduled_future": scheduled_future,
            "backlog": _backlog(i),
            "snoozed": bool(i.get("snooze_until")) and datetime.fromisoformat(i["snooze_until"]) > now}


def _in_view(i, view, now, d=None):
    if view == "all":
        return True
    if view in ("inbox", "waiting"):
        return _state_of(i) == view
    return (d or _derive(i, now))[view]


def _sort_key(i, sort):
    """Ascending sort keys; `desc` reverses. Absent times sort last (a far-future sentinel)."""
    far = datetime.max.replace(tzinfo=_tz())

    def t(k):
        v = i.get(k) or (i.get("created") if k == "updated" else None)
        return datetime.fromisoformat(v) if v else far

    if sort in ("due", "scheduled", "created", "updated"):
        return (t(sort),) + _order(i)
    if sort == "title":
        return (i["text"].casefold(), i["created"])
    return _order(i)  # priority: the core's canonical order (priority, stored rank, created)


def items(scope=None, view="all", project=None, state=None, priority=None, tag=None, query=None,
          sort="priority", desc=False):
    """Structured open items for clients (the TUI): each item's storage fields plus a read-only
    `derived` flag dict. Filters combine; the order is the core's. Read-only: never creates the store."""
    if view not in VIEWS:
        raise ValueError(f"view must be one of {', '.join(VIEWS)}")
    if sort not in SORTS:
        raise ValueError(f"sort must be one of {', '.join(SORTS)}")
    if state is not None and state not in STATES:
        raise ValueError(f"state must be one of {', '.join(STATES)}")
    if priority is not None and priority not in PRIORITIES + (CLEAR,):
        raise ValueError("priority must be P1, P2, P3 or none")
    with _lock(write=False, timeout=LOCK_WAIT):
        store = _load()
        now = _now()
        live = [i for i in store if not i.get("status")]
        asked = _resolve(project, live) if project else None
        view_scope = asked or scope or PERSONAL
        out = []
        for i in live:
            if not _in(i, view_scope):
                continue
            d = _derive(i, now)
            if not _in_view(i, view, now, d):
                continue
            if state and _state_of(i) != state:
                continue
            if priority == CLEAR:
                if i.get("priority") in PRIORITIES:
                    continue
            elif priority and i.get("priority") != priority:
                continue
            if tag and tag.casefold() not in [t.casefold() for t in i.get("tags", [])]:
                continue
            if query and not _matches(i, query):
                continue
            out.append({**i, "derived": d})
        out.sort(key=lambda x: _sort_key(x, sort), reverse=bool(desc))
        return out


def records(scope=None, project=None, query=None, status=None):
    """Structured archive records (closed items) in store order, including closes still pending
    archival; the same matching and project resolution as the search action."""
    if status is not None and status not in ("done", "dropped"):
        raise ValueError("status must be done or dropped")
    with _lock(write=False, timeout=LOCK_WAIT):
        store = _load()
        recs = list(_records())
        seen = {r.get("uid") for r in recs if r.get("uid")}
        recs += [i for i in store if i.get("status") and i.get("uid") not in seen]
        asked = _resolve(project, recs) if project else None
        view = asked or scope or PERSONAL
        out = []
        for r in recs:
            if not _in(r, view):
                continue
            if status and r.get("status") != status:
                continue
            if query and not _matches(r, query):
                continue
            out.append(dict(r))
        return out


def counts(scope=None, project=None):
    """Dashboard counters computed with the core's own view predicates: per-view totals, P1,
    due-today, archive totals and a per-project breakdown (including the personal bucket)."""
    with _lock(write=False, timeout=LOCK_WAIT):
        store = _load()
        now = _now()
        live = [i for i in store if not i.get("status")]
        asked = _resolve(project, live) if project else None
        view = asked or scope or PERSONAL
        pairs = [(i, _derive(i, now)) for i in live if _in(i, view)]
        c = {v: sum(1 for i, d in pairs if _in_view(i, v, now, d)) for v in VIEWS}
        c["p1"] = sum(1 for i, d in pairs if i.get("priority") == "P1")
        c["due_today"] = sum(1 for i, d in pairs if d["due_today"])
        recs = list(_records())
        seen = {r.get("uid") for r in recs if r.get("uid")}
        recs += [i for i in store if i.get("status") and i.get("uid") not in seen]
        closed = [r for r in recs if _in(r, view)]
        c["archived"] = len(closed)
        c["done"] = sum(1 for r in closed if r.get("status") == "done")
        c["cancelled"] = sum(1 for r in closed if r.get("status") == "dropped")
        projects = {}

        def bucket(key, name):
            return projects.setdefault(key, {"key": key, "name": name, "open": 0, "p1": 0, "overdue": 0, "done": 0})

        for i, d in pairs:
            p = bucket(i.get("project") or "", _label(i))
            p["open"] += 1
            p["p1"] += 1 if i.get("priority") == "P1" else 0
            p["overdue"] += 1 if d["overdue"] else 0
        for r in closed:
            p = bucket(r.get("project") or "", _label(r))
            p["done"] += 1 if r.get("status") == "done" else 0
        c["projects"] = sorted(projects.values(), key=lambda p: (p["key"] != "", p["name"].casefold()))
        return c


def _stamp():
    """A cheap change fingerprint for pollers: stat of the store files, no content read."""
    h = hashlib.sha1()
    for f in (_open_f(), _archive_f()):
        try:
            st = f.stat()
            h.update(f"{f.name}:{st.st_mtime_ns}:{st.st_size}".encode())
        except OSError:
            h.update(f"{f.name}:absent".encode())
    return h.hexdigest()[:16]


def info():
    """Store metadata for client startup validation and change polling. Read-only: an absent store
    is reported empty, never created; a corrupt or unsupported store raises StoreError, never repaired."""
    out = {"version": VERSION, "schema": OPEN_VERSION, "store": str(_dir()), "stamp": _stamp()}
    try:
        with _lock(write=False, timeout=3):
            store = _load()
            out["open"] = sum(1 for i in store if not i.get("status"))
            out["archived"] = sum(1 for _ in _records())
            out["storage"] = "ok"
    except StoreBusy:
        out["storage"] = "busy"
    return out


UNKNOWN = Scope("unknown")  # a coding agent whose tool can't tell which project it's in


def _project_help(coding, here):
    if not coding:
        return ("Items can belong to a code project (coding agents file them under the repo they work in). You see "
                "personal items and a count per project; pass `project` (a name, or all) to see or add to a project's list. ")
    if here == UNKNOWN:
        return ("Items belong to the project you work in (its git repo) and you see only that project's items. This agent "
                "doesn't tell the tool where you are, so pass `project` = the absolute path of your working directory on "
                "every call; `personal` for something not tied to code, `all` to list everything. ")
    where = f", here {here.name}," if here and here.kind == "project" else (
        "; here there's none, so items are personal" if here == PERSONAL else "")
    return (f"Items belong to the project you work in (its git repo){where} and you see only that project's items; "
            "don't pass `project` for it. `project` picks another list: a path or name, `personal`, or `all` to list everything. ")


def schema(coding=False, here=None):
    """The tool schema. coding: for coding agents, which work inside a project. here: the project the
    tool detected (a Scope), UNKNOWN when it can't tell, None when it will know only per call."""
    out = json.loads(json.dumps(_SCHEMA))
    out["description"] = out["description"].replace("{projects}", _project_help(coding, here))
    return out


_SCHEMA = {
    "name": "agenda",
    "description": (
        "Your running todo list, kept across sessions. Some agents show you items due within 24h automatically; otherwise call `list` at the start of a session. Add anything you owe the user or are waiting on them for. {projects}"
        "Only `text` (a one-line title) is required on add; `when` (today, tomorrow, this week, a date or a time: when it must happen or be looked at) and `context` (why it matters, where it came from, the next step) are wanted for anything time-bound. "
        "Each item has a `state`: inbox (the default), todo, in_progress, waiting, someday; `done` and `cancelled` close it. The `state` action moves an item between states, `reopen` brings a closed one back with its id and history. "
        "`priority` (P1, P2, P3) is optional and only set when the user asks for one; nothing assigns or changes it automatically, and being overdue never reprioritizes an item. `move` (top, bottom, before:<id>, after:<id>) saves a manual order; `list` with `view` = backlog shows the open items with no when/due/scheduled time. "
        "Independent optional time fields: `due` (deadline), `scheduled` (when work starts), `duration` (effort in minutes), `review` (when to look at it again), alongside `when`, `remind_at` and snooze. `description` holds longer detail; `tags` and `refs` (links, paths, ids) are comma-separated lists; every change is kept in the item's history. "
        "Items are raised in conversation when due, not by alarms. Security alerts (sign-ins, password or recovery changes) and money at risk are never agenda items: tell the user right away. "
        "Use remind_at ONLY for hard deadlines that must fire even if the user is silent (flight check-in, a renewal cutoff, a timed job of yours); it only works where alarms are available, and the result says when it wasn't set. "
        "Snooze hides an item until a time whatever its state, and changes no state; it comes back into this list then, with no alarm. If the user defers: 'later' = +2h, 'tomorrow' only if they say it, else the time they name. "
        "Tick (done) or drop items the moment they resolve, with a short note; they move to a searchable archive. "
        "Keep it under 15 open: merge or drop stale items. Times: today, tomorrow, this week, next week, +2h, 14:30, 2026-11-20, 2026-11-20 14:30."
    ),
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["list", "add", "done", "drop", "snooze", "edit", "search", "state", "reopen", "move"]},
        "id": {"type": "string", "description": "item id for done/drop/snooze/edit/state/reopen/move"},
        "text": {"type": "string", "description": "one line: what, and the next step"},
        "owner": {"type": "string", "enum": ["me", "user"], "description": "who has the next move (default me)"},
        "state": {"type": "string", "enum": ["inbox", "todo", "in_progress", "waiting", "someday", "done", "cancelled"], "description": "add: the initial state (default inbox); state: the new state; reopen: the state to reopen into (default todo)"},
        "when": {"type": "string", "description": "when it must happen or be looked at; drives the due list (edit: none clears)"},
        "context": {"type": "string", "description": "why it matters, source, next step (1-2 lines; edit: none clears)"},
        "priority": {"type": "string", "enum": ["P1", "P2", "P3", "none"], "description": "optional; only when the user asks for one; none clears it"},
        "description": {"type": "string", "description": "longer detail beyond the one-line text (edit: none clears)"},
        "tags": {"type": "string", "description": "comma-separated tags; replaces the item's tags (none clears)"},
        "refs": {"type": "string", "description": "comma-separated references: links, paths, ids; replaces the item's refs (none clears)"},
        "due": {"type": "string", "description": "deadline, independent of when (none clears)"},
        "scheduled": {"type": "string", "description": "when work on it is scheduled to start (none clears)"},
        "duration": {"type": "string", "description": "expected effort in whole minutes (none clears)"},
        "review": {"type": "string", "description": "when to review it (none clears)"},
        "remind_at": {"type": "string", "description": "hard deadlines only: schedules an alarm that fires even if the user is silent"},
        "until": {"type": "string", "description": "snooze: hide until this time (default +2h); no alarm, no state change"},
        "note": {"type": "string", "description": "done/drop/state done|cancelled: outcome, kept in the archive"},
        "to": {"type": "string", "description": "move: top, bottom, before:<id> or after:<id>; the order is stored"},
        "view": {"type": "string", "enum": ["backlog"], "description": "list: backlog shows the open items with no when/due/scheduled time"},
        "rev": {"type": "string", "description": "optional concurrency guard for writes: the item's revision from a structured read; if it changed since, the write is refused as a conflict"},
        "query": {"type": "string", "description": "search: text to find in the archive"},
        "project": {"type": "string", "description": "which list: a working directory path, a project name, personal or all (list/search). On edit, moves the item"},
    }, "required": ["action"]},
}
SCHEMA = schema()
