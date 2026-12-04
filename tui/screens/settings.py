"""TUI settings (FR-003-032). Preferences live in their own file, separate from the task store;
saving is explicit and atomic, and updates never rewrite this file."""
from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, Select, Static

from .. import entry
from ..config import LAYOUTS, SORTS, THEMES


class SettingsScreen(ModalScreen):
    """Dismisses True when settings were saved."""

    def compose(self) -> ComposeResult:
        cfg = self.app.config
        with Vertical(classes="dialog form"):
            yield Static("TUI settings", classes="dialog-title")
            yield VerticalScroll(*self._fields(cfg), classes="form-fields")
            yield Static("", id="s-error", classes="error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Save", variant="primary", id="s-save")
                yield Button("Cancel", id="s-cancel")

    def _fields(self, cfg):
            yield Static(f"file: {cfg.path}", classes="hint")
            yield Label("Agenda executable (empty: auto)")
            yield Input(value=cfg["cli_path"], id="s-cli")
            yield Label("Default view")
            yield Select([(v.capitalize(), v) for v in entry.VIEWS], value=cfg["default_view"],
                         id="s-view", allow_blank=False)
            yield Label("Layout")
            yield Select([(v.capitalize(), v) for v in LAYOUTS], value=cfg["layout"],
                         id="s-layout", allow_blank=False)
            yield Label("Refresh interval, seconds (0: manual only)")
            yield Input(value=str(cfg["refresh_interval"]), id="s-refresh")
            yield Label("Default sort")
            yield Select([(v.capitalize(), v) for v in SORTS], value=cfg["default_sort"],
                         id="s-sort", allow_blank=False)
            yield Label("Theme")
            yield Select([(v, v) for v in THEMES], value=cfg["theme"], id="s-theme", allow_blank=False)
            yield Label("Visual date format (strftime)")
            yield Input(value=cfg["date_format"], id="s-datefmt")
            yield Checkbox("Show detail panel (full layout)", value=cfg["detail_visible"], id="s-detail")

    @on(Button.Pressed, "#s-save")
    def save(self):
        cfg = self.app.config
        try:
            cfg.set("cli_path", self.query_one("#s-cli", Input).value)
            cfg.set("default_view", self.query_one("#s-view", Select).value)
            cfg.set("layout", self.query_one("#s-layout", Select).value)
            cfg.set("refresh_interval", self.query_one("#s-refresh", Input).value)
            cfg.set("default_sort", self.query_one("#s-sort", Select).value)
            cfg.set("theme", self.query_one("#s-theme", Select).value)
            cfg.set("date_format", self.query_one("#s-datefmt", Input).value)
            cfg.set("detail_visible", self.query_one("#s-detail", Checkbox).value)
            cfg.save()
        except (OSError, ValueError) as e:
            self.query_one("#s-error", Static).update(Text(f"could not save: {e}"))
            return
        self.dismiss(True)

    @on(Button.Pressed, "#s-cancel")
    def cancel(self):
        self.dismiss(False)

    def key_escape(self):
        self.dismiss(False)
