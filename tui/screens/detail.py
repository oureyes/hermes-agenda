"""Detail as a modal screen: how medium/compact layouts open the detail on request (FR-003-002/031).

The same TaskDetail widget as the full-mode panel — one detail implementation, two presentations.
"""
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button

from ..widgets.task_detail import TaskDetail


class DetailScreen(ModalScreen):
    def __init__(self, item, dashboard, **kwargs):
        super().__init__(**kwargs)
        self.item = item
        self.dashboard = dashboard

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="dialog detail-dialog"):
            yield TaskDetail(id="modal-detail")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Edit", id="d-edit")
                yield Button("Done", id="d-done")
                yield Button("Schedule", id="d-schedule")
                yield Button("Close", variant="primary", id="d-close")

    def on_mount(self):
        detail = self.query_one("#modal-detail", TaskDetail)
        detail.date_format = self.app.config["date_format"]
        detail.show(self.item)

    def _act(self, action):
        self.dismiss()
        action()

    @on(Button.Pressed, "#d-edit")
    def edit(self):
        self._act(self.dashboard.action_edit_task)

    @on(Button.Pressed, "#d-done")
    def done(self):
        self._act(self.dashboard.action_done_task)

    @on(Button.Pressed, "#d-schedule")
    def schedule(self):
        self._act(self.dashboard.action_schedule)

    @on(Button.Pressed, "#d-close")
    def close(self):
        self.dismiss()

    def key_escape(self):
        self.dismiss()
