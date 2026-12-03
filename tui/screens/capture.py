"""Quick capture (FR-003-024/025): one minimal form, title required, focus on the title.

A successful save exits the app (code 0); an error keeps the form open with the message; Cancel
exits (code 0) without touching the storage. No AI agent is involved. The same application and
CLI client serve this mode, ready to be hosted in a future Herdr popup.
"""
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Input, Label, Select, Static, TextArea

from ..cli_client import CliError


class CaptureScreen(Screen):
    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+s", "save", "Save"),
    ]

    def __init__(self, client, project=None, **kwargs):
        super().__init__(**kwargs)
        self.client = client
        self.project = project or ""

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog capture"):
            yield Static("NEW AGENDA TASK", classes="dialog-title")
            yield VerticalScroll(*self._fields(), classes="capture-fields")
            yield Static("", id="c-error", classes="error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Save to Inbox", variant="primary", id="c-save")
                yield Button("Cancel", id="c-cancel")

    def _fields(self):
            yield Label("Title *")
            yield Input(id="c-title", placeholder="what needs doing")
            yield Label("Priority")
            yield Select([("None", ""), ("P1", "P1"), ("P2", "P2"), ("P3", "P3")],
                         value="", id="c-priority", allow_blank=False)
            yield Label("Project")
            yield Input(value=self.project, id="c-project", placeholder="personal")
            yield Label("Due")
            yield Input(id="c-due", placeholder="today, tomorrow, +2h, 2026-12-20 …")
            yield Label("Description")
            yield TextArea(id="c-description")

    def on_mount(self):
        self.query_one("#c-title", Input).focus()

    @on(Button.Pressed, "#c-save")
    def save_pressed(self):
        self.action_save()

    @on(Button.Pressed, "#c-cancel")
    def cancel_pressed(self):
        self.action_cancel()

    def action_cancel(self):
        self.app.exit(return_code=0)

    @work(exclusive=True, group="capture-save")
    async def action_save(self):
        title = self.query_one("#c-title", Input).value.strip()
        error = self.query_one("#c-error", Static)
        if not title:
            error.update("Title is required.")
            return
        args = {"action": "add", "text": title,
                "project": self.query_one("#c-project", Input).value.strip() or "personal"}
        priority = self.query_one("#c-priority", Select).value
        if priority:
            args["priority"] = priority
        due = self.query_one("#c-due", Input).value.strip()
        if due:
            args["due"] = due
        description = self.query_one("#c-description", TextArea).text.strip()
        if description:
            args["description"] = description
        error.update("")
        self.query_one("#c-save", Button).disabled = True
        try:
            await self.client.call(args)  # state defaults to inbox in the core
        except CliError as e:
            error.update(e.message)
            self.query_one("#c-save", Button).disabled = False
            return  # keep the form open on error
        self.app.exit(return_code=0)
