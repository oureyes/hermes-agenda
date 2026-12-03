"""Combinable filters, sorting and the clear-all action (FR-003-022/023).

Priority/state/tag/search/project filters are applied by the core; the due/scheduled window
filters select on core-derived flags. The dialog returns (Filters, sort, desc) or None.
"""
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, Select, Static

from ..config import SORTS
from ..format import STATE_LABEL
from ..state import DUE_FILTERS, SCHEDULED_FILTERS, Filters

ANY = ("Any", "")


def _select(options, value, fid):
    return Select(options, value=value if value in [v for _, v in options] else "", id=fid, allow_blank=False)


class FiltersDialog(ModalScreen):
    def __init__(self, filters, sort, desc, **kwargs):
        super().__init__(**kwargs)
        self.filters = filters
        self.sort = sort
        self.desc = desc

    def compose(self) -> ComposeResult:
        f = self.filters
        with Vertical(classes="dialog form"):
            yield Static("Filters & sorting", classes="dialog-title")
            yield VerticalScroll(*self._fields(f), classes="form-fields")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Apply", variant="primary", id="flt-apply")
                yield Button("Clear all", id="flt-clear")
                yield Button("Cancel", id="flt-cancel")

    def _fields(self, f):
            with Horizontal(classes="form-row"):
                yield Label("Priority")
                yield _select([ANY, ("P1", "P1"), ("P2", "P2"), ("P3", "P3"), ("No priority", "none")],
                              f.priority, "flt-priority")
                yield Label("State")
                yield _select([ANY] + [(STATE_LABEL[s], s) for s in ("inbox", "todo", "in_progress", "waiting", "someday")],
                              f.state, "flt-state")
            with Horizontal(classes="form-row"):
                yield Label("Due")
                yield _select([ANY, ("No due date", "none"), ("Overdue", "overdue"), ("Today", "today"), ("Future", "future")],
                              f.due, "flt-due")
                yield Label("Scheduled")
                yield _select([ANY, ("Not scheduled", "none"), ("Today", "today"), ("Future", "future")],
                              f.scheduled, "flt-scheduled")
            yield Label("Project (name, path, personal or all)")
            yield Input(value=f.project, id="flt-project")
            yield Label("Tag")
            yield Input(value=f.tag, id="flt-tag")
            yield Label("Search (title, description, project, tags, refs)")
            yield Input(value=f.query, id="flt-query")
            with Horizontal(classes="form-row"):
                yield Label("Sort by")
                yield _select([(s.capitalize(), s) for s in SORTS], self.sort, "flt-sort")
                yield Checkbox("Descending", value=self.desc, id="flt-desc")

    @on(Button.Pressed, "#flt-apply")
    def apply(self):
        f = Filters(
            priority=self.query_one("#flt-priority", Select).value or "",
            state=self.query_one("#flt-state", Select).value or "",
            project=self.query_one("#flt-project", Input).value.strip(),
            tag=self.query_one("#flt-tag", Input).value.strip(),
            query=self.query_one("#flt-query", Input).value.strip(),
            due=self.query_one("#flt-due", Select).value or "",
            scheduled=self.query_one("#flt-scheduled", Select).value or "",
        )
        sort = self.query_one("#flt-sort", Select).value or "priority"
        desc = self.query_one("#flt-desc", Checkbox).value
        self.dismiss((f, sort, desc))

    @on(Button.Pressed, "#flt-clear")
    def clear_all(self):
        self.dismiss((Filters(), "priority", False))

    @on(Button.Pressed, "#flt-cancel")
    def cancel(self):
        self.dismiss(None)

    def key_escape(self):
        self.dismiss(None)
