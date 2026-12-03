"""Concurrent-edit conflict resolution (FR-003-030), backed by the core's atomic rev guard.

The user's input stays in the form underneath. This dialog shows what changed externally and
offers explicit choices: load the latest, overwrite with the user's version (a deliberate,
reviewed choice — never silent), or go back to editing.
"""
from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from .. import format


class ConflictDialog(ModalScreen):
    """Dismisses with 'reload' | 'overwrite' | 'back' | 'close'."""

    def __init__(self, fresh, mine, **kwargs):
        super().__init__(**kwargs)
        self.fresh = fresh      # the item as it is now (open dict, archived record, or None)
        self.mine = mine        # the item the form was editing

    def compose(self) -> ComposeResult:
        closed = bool(self.fresh and self.fresh.get("status")) or self.fresh is None
        with Vertical(classes="dialog"):
            yield Static("⚠ Concurrent modification", classes="dialog-title")
            if closed:
                yield Static(Text(f"[{self.mine.get('id', '')}] was completed or deleted elsewhere "
                                  "while you were editing. Your input is still in the form.", style="yellow"))
            else:
                yield Static(Text(f"[{self.fresh.get('id', '')}] was modified elsewhere "
                                  f"(rev {self.mine.get('rev', 0)} → {self.fresh.get('rev', 0)}). "
                                  "Your input is still in the form.", style="yellow"))
                summary = Text("Now: ", style="bold")
                summary.append(self.fresh.get("text", ""))
                summary.append(f"  · {format.STATE_LABEL.get(format.state_of(self.fresh), '')}")
                if self.fresh.get("priority"):
                    summary.append(f"  · {self.fresh['priority']}")
                if self.fresh.get("due"):
                    summary.append(f"  · due {format.fmt_dt(self.fresh['due'])}")
                yield Static(summary)
            with Horizontal(classes="dialog-buttons"):
                if closed:
                    yield Button("Close form", id="conflict-close")
                else:
                    yield Button("Load latest", variant="primary", id="conflict-reload")
                    yield Button("Overwrite with mine", variant="warning", id="conflict-overwrite")
                yield Button("Keep editing", id="conflict-back")

    @on(Button.Pressed, "#conflict-reload")
    def reload(self):
        self.dismiss("reload")

    @on(Button.Pressed, "#conflict-overwrite")
    def overwrite(self):
        self.dismiss("overwrite")

    @on(Button.Pressed, "#conflict-back")
    def back(self):
        self.dismiss("back")

    @on(Button.Pressed, "#conflict-close")
    def close(self):
        self.dismiss("close")

    def key_escape(self):
        self.dismiss("back")
