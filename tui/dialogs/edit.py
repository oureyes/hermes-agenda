"""The create/edit form (FR-003-016/017) and the concurrent-edit conflict flow (FR-003-030).

Validation rules stay in the core: the form only requires a non-empty title and passes every
other value through, showing the CLI's errors verbatim. On edit, only changed fields are sent,
so untouched attributes are never modified. Saves carry the item's rev; a conflict opens the
ConflictDialog with the user's input preserved — never a silent overwrite.
"""
from datetime import datetime

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static, TextArea

from ..cli_client import CliError
from ..format import STATE_LABEL, state_of

OPEN_STATES = ("inbox", "todo", "in_progress", "waiting", "someday")
TIME_FIELDS = ("when", "due", "scheduled", "review")
TEXT_FIELDS = ("context", "description")
LIST_FIELDS = ("tags", "refs")


def time_prefill(iso):
    """A core-readable prefill: the core parses 'YYYY-MM-DD HH:MM' (its own _parse_when rules)."""
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return str(iso)


def field(label, widget, hint=""):
    yield Label(label)
    yield widget
    if hint:
        yield Static(hint, classes="hint")


class TaskForm(ModalScreen):
    """Dismisses with {'saved': item} after a successful write, or None on cancel."""

    def __init__(self, client, scope, item=None, default_project="personal",
                 date_format="%a %d %b %H:%M", **kwargs):
        super().__init__(**kwargs)
        self.client = client
        self.scope = scope
        self.item = item
        self.default_project = default_project
        self.date_format = date_format
        self.base_rev = (item.get("rev") or 0) if item else None
        self._fresh = None
        self._saving = False

    @property
    def editing(self):
        return self.item is not None

    def compose(self) -> ComposeResult:
        it = self.item or {}
        with Vertical(classes="dialog form"):
            yield Static("Edit task" if self.editing else "New task", classes="dialog-title")
            yield VerticalScroll(*self._fields(it), classes="form-fields")
            yield Static("", id="f-error", classes="error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Save", variant="primary", id="f-save")
                yield Button("Cancel", id="f-cancel")

    def _fields(self, it):
            yield from field("Title *", Input(value=it.get("text", ""), id="f-title", placeholder="one-line title"))
            yield from field("Description", TextArea(it.get("description", ""), id="f-description"))
            yield from field("Context", Input(value=it.get("context", ""), id="f-context",
                                              placeholder="why it matters, source, next step"))
            with Horizontal(classes="form-row"):
                yield from field("Priority", Select(
                    [("None", ""), ("P1", "P1"), ("P2", "P2"), ("P3", "P3")],
                    value=it.get("priority", "") or "", id="f-priority", allow_blank=False))
                yield from field("State", Select(
                    [(STATE_LABEL[s], s) for s in OPEN_STATES],
                    value=(state_of(it) if state_of(it) in OPEN_STATES else "inbox") if self.editing else "inbox",
                    id="f-state", allow_blank=False))
                yield from field("Owner", Select(
                    [("you", "me"), ("the user", "user")], value=it.get("owner", "me"),
                    id="f-owner", allow_blank=False))
            yield from field("Project", Input(value=it.get("project") or ("personal" if self.editing else ""),
                                              id="f-project", placeholder="name, path, personal — empty: " + self.default_project),
                             "a project name or path; 'personal' for no project")
            yield from field("Tags", Input(value=",".join(it.get("tags", [])), id="f-tags", placeholder="comma,separated"))
            yield from field("References", Input(value=",".join(it.get("refs", [])), id="f-refs",
                                                 placeholder="comma,separated links / paths / ids"))
            yield Static("Times — today, tomorrow, this week, next week, +2h, 14:30, 2026-12-20, 2026-12-20 14:30; 'none' clears",
                         classes="hint")
            with Horizontal(classes="form-row"):
                yield from field("Due", Input(value=time_prefill(it.get("due")), id="f-due"))
                yield from field("Scheduled", Input(value=time_prefill(it.get("scheduled")), id="f-scheduled"))
            with Horizontal(classes="form-row"):
                yield from field("When", Input(value=time_prefill(it.get("when")), id="f-when"))
                yield from field("Review", Input(value=time_prefill(it.get("review")), id="f-review"))
            with Horizontal(classes="form-row"):
                yield from field("Duration (min)", Input(value=str(it.get("duration", "") or ""), id="f-duration"))
                yield from field("Reminder", Input(value=time_prefill(it.get("remind_at")), id="f-remind"),
                                 "alarms fire only inside Hermes")

    def on_mount(self):
        title = self.query_one_optional("#f-title", Input)
        if title is not None:
            title.focus()

    def _show_error(self, message):
        self.query_one("#f-error", Static).update(Text(message))

    def _value(self, fid):
        w = self.query_one(f"#{fid}")
        return (w.text if isinstance(w, TextArea) else w.value).strip()

    def _collect(self):
        """The args to send: everything non-empty on create; only changes on edit."""
        title = self._value("f-title")
        if not title:
            self._show_error("Title is required.")
            return None
        values = {
            "text": title,
            "description": self._value("f-description"),
            "context": self._value("f-context"),
            "priority": self._value("f-priority"),
            "owner": self._value("f-owner"),
            "project": self._value("f-project"),
            "tags": self._value("f-tags"),
            "refs": self._value("f-refs"),
            "duration": self._value("f-duration"),
            "remind_at": self._value("f-remind"),
            **{k: self._value(f"f-{k}") for k in TIME_FIELDS},
        }
        state = self._value("f-state")
        if not self.editing:
            args = {"action": "add", "text": title, "project": values["project"] or self.default_project}
            for key, v in values.items():
                if key in ("text", "project"):
                    continue
                if v:
                    args[key] = v
            if state and state != "inbox":
                args["state"] = state
            return args, None
        it = self.item
        changed = {}
        originals = {
            "text": it.get("text", ""),
            "description": it.get("description", ""),
            "context": it.get("context", ""),
            "priority": it.get("priority", ""),
            "owner": it.get("owner", "me"),
            "project": it.get("project") or "personal",
            "tags": ",".join(it.get("tags", [])),
            "refs": ",".join(it.get("refs", [])),
            "duration": str(it.get("duration", "") or ""),
            "remind_at": time_prefill(it.get("remind_at")),
            **{k: time_prefill(it.get(k)) for k in TIME_FIELDS},
        }
        for key, v in values.items():
            if v == originals[key]:
                continue
            changed[key] = v if v else "none"
        new_state = state if state != state_of(it) else None
        if not changed and not new_state:
            return {}, None  # nothing to do
        args = {"action": "edit", "id": it["id"], "rev": str(self.base_rev), **changed} if changed else None
        return args, new_state

    @on(Button.Pressed, "#f-save")
    def save_pressed(self):
        self.save()

    @on(Button.Pressed, "#f-cancel")
    def cancel_pressed(self):
        self.dismiss(None)

    def key_escape(self):
        self.dismiss(None)

    def key_ctrl_s(self):
        self.save()

    @work(exclusive=True, group="form-save")
    async def save(self):
        if self._saving:
            return
        collected = self._collect()
        if collected is None:
            return
        args, new_state = collected
        self._saving = True
        self._show_error("")
        self.query_one("#f-save", Button).disabled = True
        try:
            item = self.item
            if args:
                body = await self.client.call(args)
                item = body.get("item") or item
            if new_state:
                rev = (item or {}).get("rev", self.base_rev)
                body = await self.client.call({"action": "state", "id": self.item["id"],
                                               "state": new_state, "rev": str(rev)})
                item = body.get("item") or item
            self.dismiss({"saved": item})
        except CliError as e:
            if e.kind == "conflict":
                await self._conflict()
            else:
                self._show_error(e.message)
        finally:
            self._saving = False
            try:
                self.query_one("#f-save", Button).disabled = False
            except Exception:
                pass

    async def _fetch_fresh(self):
        iid = self.item["id"]
        for item in await self.client.items(project=self.scope):
            if item["id"] == iid:
                return item
        for rec in await self.client.records(project=self.scope):
            if rec.get("id") == iid:
                return rec
        return None

    async def _conflict(self):
        try:
            self._fresh = await self._fetch_fresh()
        except CliError:
            self._fresh = None
        from .conflict import ConflictDialog
        self.app.push_screen(ConflictDialog(self._fresh, self.item), self._conflict_result)

    def _conflict_result(self, result):
        fresh = self._fresh
        if result == "reload":
            if fresh and not fresh.get("status"):
                self._repopulate(fresh)
            else:
                self.dismiss(None)
        elif result == "overwrite":
            if fresh and not fresh.get("status"):
                self.base_rev = fresh.get("rev", 0)
                self.save()
            else:
                self._show_error("the task was closed elsewhere; reopen it from the Archive first")
        elif result == "close":
            self.dismiss(None)
        # "back" / None: keep editing with the user's data untouched

    def _repopulate(self, item):
        self.item = item
        self.base_rev = item.get("rev", 0)
        self.query_one("#f-title", Input).value = item.get("text", "")
        self.query_one("#f-description", TextArea).text = item.get("description", "")
        self.query_one("#f-context", Input).value = item.get("context", "")
        self.query_one("#f-priority", Select).value = item.get("priority", "") or ""
        state = state_of(item)
        self.query_one("#f-state", Select).value = state if state in OPEN_STATES else "inbox"
        self.query_one("#f-owner", Select).value = item.get("owner", "me")
        self.query_one("#f-project", Input).value = item.get("project") or "personal"
        self.query_one("#f-tags", Input).value = ",".join(item.get("tags", []))
        self.query_one("#f-refs", Input).value = ",".join(item.get("refs", []))
        self.query_one("#f-duration", Input).value = str(item.get("duration", "") or "")
        self.query_one("#f-remind", Input).value = time_prefill(item.get("remind_at"))
        for k in TIME_FIELDS:
            self.query_one(f"#f-{k}", Input).value = time_prefill(item.get(k))
        self._show_error("")


class ScheduleDialog(TaskForm):
    """Essential scheduling (FR-003-020): due / scheduled / when / review / duration, each
    independent — only changed fields are sent. Conflicts keep the input and offer a reload."""

    def compose(self) -> ComposeResult:
        it = self.item or {}
        with Vertical(classes="dialog form"):
            yield Static(f"Schedule [{it.get('id', '')}]", classes="dialog-title")
            yield VerticalScroll(*self._fields(it), classes="form-fields")
            yield Static("", id="f-error", classes="error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Save", variant="primary", id="f-save")
                yield Button("Reload", id="f-reload")
                yield Button("Cancel", id="f-cancel")

    def _fields(self, it):
            yield Static("today, tomorrow, this week, next week, +2h, 14:30, 2026-12-20, 2026-12-20 14:30; 'none' clears",
                         classes="hint")
            yield from field("Due (deadline)", Input(value=time_prefill(it.get("due")), id="f-due"))
            yield from field("Scheduled (start)", Input(value=time_prefill(it.get("scheduled")), id="f-scheduled"))
            yield from field("When", Input(value=time_prefill(it.get("when")), id="f-when"))
            yield from field("Review (revisit)", Input(value=time_prefill(it.get("review")), id="f-review"))
            yield from field("Duration (min)", Input(value=str(it.get("duration", "") or ""), id="f-duration"))

    def on_mount(self):
        self.query_one("#f-due", Input).focus()

    def _collect(self):
        it = self.item
        changed = {}
        for k in TIME_FIELDS:
            v = self._value(f"f-{k}")
            original = time_prefill(it.get(k))
            if v != original:
                changed[k] = v if v else "none"
        v = self._value("f-duration")
        if v != str(it.get("duration", "") or ""):
            changed["duration"] = v if v else "none"
        if not changed:
            return {}, None
        return {"action": "edit", "id": it["id"], "rev": str(self.base_rev), **changed}, None

    @on(Button.Pressed, "#f-reload")
    def reload_pressed(self):
        self.reload_latest()

    @work(exclusive=True, group="form-reload")
    async def reload_latest(self):
        try:
            fresh = await self._fetch_fresh()
        except CliError as e:
            self._show_error(e.message)
            return
        if fresh and not fresh.get("status"):
            self._repopulate(fresh)
        else:
            self._show_error("the task was closed elsewhere; reopen it from the Archive first")

    def _repopulate(self, item):
        self.item = item
        self.base_rev = item.get("rev", 0)
        for k in TIME_FIELDS:
            self.query_one(f"#f-{k}", Input).value = time_prefill(item.get(k))
        self.query_one("#f-duration", Input).value = str(item.get("duration", "") or "")
        self._show_error("")

    async def _conflict(self):
        self._show_error("changed elsewhere while you were editing — Reload to see the latest, or Cancel")
