"""Help screen (FR-003-027): the complete shortcut list plus startup diagnostics."""
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Static

SHORTCUTS = """\
Navigation
  1…9, 0      Overview Today Inbox Upcoming All Backlog Waiting Overdue Projects Archive
  j / k       move down / up (list, sidebar or compact nav)
  Tab         change focus        Enter  open detail / activate
  Esc         close dialog, clear search, or go back

Tasks
  n  new task          e  edit            x  complete
  D  delete (confirm)  R  reopen (Archive)
  p  priority          t  state           a  assign project
  s  schedule (due / scheduled / when / review / duration)
  z  snooze (hide until a time; no state change)
  Alt+Up / Alt+Down    move within the same priority (stored rank)
  O  open a URL reference in the browser (explicit action)

Search & filters
  /  search            f  filters & sorting     c  clear all filters
  o  cycle sort        g  group All Tasks (priority / project)

App
  d  toggle detail panel    r  refresh now      ,  settings
  ?  help                   q  quit

Views: Today = scheduled/due/review today · Upcoming = future scheduled/due ·
Overdue = past due or when (a past scheduled is not overdue) · Backlog = no time commitment.
Colors carry text markers too (P1/P2/P3, state names, ! overdue), for monochrome terminals.
"""


class HelpScreen(Screen):
    BINDINGS = [("escape", "dismiss", "Close"), ("q", "dismiss", "Close")]

    def __init__(self, info=None, **kwargs):
        super().__init__(**kwargs)
        self.info = info or {}

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="dialog help"):
            yield Static("AGENDA — keyboard shortcuts", classes="dialog-title")
            yield Static(SHORTCUTS)
            yield Static(
                f"core {self.info.get('version', '?')} · schema v{self.info.get('schema', '?')} · "
                f"store {self.info.get('store', '?')}", classes="hint")
            yield Static("Esc to close", classes="hint")

    def action_dismiss(self):
        self.app.pop_screen()
