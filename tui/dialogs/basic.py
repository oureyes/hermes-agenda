"""Small modal dialogs: confirmation, choice, text input. Each dismisses with its result."""
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static


class ConfirmDialog(ModalScreen):
    """Yes/no confirmation; destructive operations always go through this (FR-003-018)."""

    def __init__(self, message, confirm_label="Confirm", **kwargs):
        super().__init__(**kwargs)
        self.message = message
        self.confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self.message, classes="dialog-title")
            with Horizontal(classes="dialog-buttons"):
                yield Button(self.confirm_label, variant="error", id="confirm-yes")
                yield Button("Cancel", id="confirm-no")

    @on(Button.Pressed, "#confirm-yes")
    def yes(self):
        self.dismiss(True)

    @on(Button.Pressed, "#confirm-no")
    def no(self):
        self.dismiss(False)

    def key_escape(self):
        self.dismiss(False)


class ChoiceDialog(ModalScreen):
    """Pick one of a few labeled values (priority, state). Dismisses with the value or None."""

    def __init__(self, title, options, **kwargs):
        super().__init__(**kwargs)
        self.title_text = title
        self.options = options  # [(label, value)]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self.title_text, classes="dialog-title")
            for label, value in self.options:
                yield Button(label, id=f"choice-{value or 'none'}", classes="choice")
            yield Button("Cancel", id="choice-cancel")

    @on(Button.Pressed, ".choice")
    def chosen(self, event: Button.Pressed):
        value = event.button.id[len("choice-"):]
        self.dismiss("" if value == "none" else value)

    @on(Button.Pressed, "#choice-cancel")
    def cancel(self):
        self.dismiss(None)

    def key_escape(self):
        self.dismiss(None)


class InputDialog(ModalScreen):
    """One line of text (project assignment, search). Dismisses with the string or None."""

    def __init__(self, title, value="", hint="", **kwargs):
        super().__init__(**kwargs)
        self.title_text = title
        self.initial = value
        self.hint = hint

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self.title_text, classes="dialog-title")
            yield Input(value=self.initial, id="input-dialog-value")
            if self.hint:
                yield Static(self.hint, classes="hint")
            with Horizontal(classes="dialog-buttons"):
                yield Button("OK", variant="primary", id="input-ok")
                yield Button("Cancel", id="input-cancel")

    def on_mount(self):
        self.query_one("#input-dialog-value", Input).focus()

    @on(Button.Pressed, "#input-ok")
    def ok(self):
        self.dismiss(self.query_one("#input-dialog-value", Input).value.strip())

    @on(Button.Pressed, "#input-cancel")
    def cancel(self):
        self.dismiss(None)

    @on(Input.Submitted, "#input-dialog-value")
    def submitted(self):
        self.ok()

    def key_escape(self):
        self.dismiss(None)
