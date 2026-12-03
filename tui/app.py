"""The Agenda TUI application shell and the `agenda tui` entrypoint.

One App serves the dashboard, the compact panel and quick capture. Startup validation checks the
canonical CLI, the core version, the storage (through the core) and the optional TUI dependency
before anything renders. A light poll of `agenda info` detects external changes (Hermes, CLI)
without ever reading the storage files; open forms are never overwritten by a refresh.
"""
import asyncio
import sys

from textual import work
from textual.app import App
from textual.theme import Theme

from .cli_client import AgendaClient, CliError, check_compatibility, resolve_cli
from .config import Config
from .screens.capture import CaptureScreen
from .screens.dashboard import Dashboard
from .state import UIState
from .widgets.task_list import TaskList

AGENDA_DARK = Theme(
    name="agenda-dark", primary="#5fa8f5", secondary="#8b93ff", accent="#5fa8f5",
    background="#14161a", surface="#1c1f26", panel="#2b2f3a",
    warning="#e5c07b", error="#e06c75", success="#98c379", dark=True,
)
AGENDA_LIGHT = Theme(
    name="agenda-light", primary="#2f6fbf", secondary="#5a63d8", accent="#2f6fbf",
    background="#f4f4f2", surface="#ffffff", panel="#e2e1dd",
    warning="#a06a00", error="#b03040", success="#2f7d32", dark=False,
)


class AgendaApp(App):
    CSS_PATH = "styles/agenda.tcss"
    TITLE = "AGENDA"

    def __init__(self, client, config, opts, info):
        super().__init__()
        self.client = client
        self.config = config
        self.opts = opts or {}
        self.info = info or {}
        sort = config["default_sort"]
        self.state = UIState(
            view=self.opts.get("view") or config["default_view"],
            sort=sort, desc=(sort == "updated"),
            detail_visible=config["detail_visible"],
            layout_pref=config["layout"],
            forced_compact=bool(self.opts.get("compact")),
        )
        if self.opts.get("project"):
            self.state.filters.project = self.opts["project"]
        self._stamp = self.info.get("stamp")
        self._timer = None

    def on_mount(self):
        self.register_theme(AGENDA_DARK)
        self.register_theme(AGENDA_LIGHT)
        self.theme = self.config["theme"]
        if self.opts.get("capture"):
            self.push_screen(CaptureScreen(self.client, project=self.opts.get("project")))
        else:
            self.push_screen(Dashboard())
            self.start_refresh()

    # -- live refresh (FR-003-028) -------------------------------------------

    def start_refresh(self):
        interval = self.config["refresh_interval"]
        if interval and interval > 0:
            self._timer = self.set_interval(interval, self._refresh_tick)

    def _refresh_tick(self):
        self.poll_info()

    @work(exclusive=True, group="poll")
    async def poll_info(self):
        try:
            info = await self.client.info()
        except CliError:
            return  # transient (busy store, timeout): the next tick retries
        if info.get("storage") != "ok":
            return
        if info.get("stamp") != self._stamp:
            self._stamp = info["stamp"]
            self.force_refresh()

    def force_refresh(self):
        """Refresh the dashboard under any open dialogs/forms — never the forms themselves."""
        for screen in self.screen_stack:
            if isinstance(screen, Dashboard):
                screen.fetch_view()
                break

    def apply_config(self):
        """Apply saved settings live (theme, layout, refresh, detail, date format)."""
        self.theme = self.config["theme"]
        self.state.layout_pref = self.config["layout"]
        self.state.detail_visible = self.config["detail_visible"]
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        self.start_refresh()
        fmt = self.config["date_format"]
        for screen in self.screen_stack:
            if isinstance(screen, Dashboard):
                screen.query_one("#tasks", TaskList).date_format = fmt
                screen.apply_layout()


async def _preflight(client):
    """info with a few retries while the store is briefly busy (another agent writing)."""
    info = await client.info()
    for _ in range(4):
        if info.get("storage") != "busy":
            break
        await asyncio.sleep(0.5)
        info = await client.info()
    return info


def main(opts, cli_path):
    """`agenda tui` -> exit code. 0 normal, 1 startup/runtime error, 2 usage (handled earlier),
    3 missing optional dependency (handled by bin/agenda)."""
    config = Config.load()
    if config.warning:
        print(f"agenda tui: {config.warning}", file=sys.stderr)
    try:
        cli = resolve_cli(config["cli_path"], sibling=cli_path)
        client = AgendaClient(cli)
        info = check_compatibility(asyncio.run(_preflight(client)))
    except CliError as e:
        print(f"agenda tui: {e.message}", file=sys.stderr)
        return 1
    app = AgendaApp(client, config, opts, info)
    app.run()
    return app.return_code
