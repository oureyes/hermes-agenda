"""The dashboard shell (FR-003-001/002): header, sidebar, main area, detail panel, footer.

One screen serves every view; Overview/Projects/Archive swap the main content. The layout mode
(full/medium/compact) adapts to the terminal width and can be forced; resize never drops data or
forms. All data arrives through the CLI client — this screen never reads storage files.
"""
import webbrowser

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Button, DataTable, Footer, ListView, Static, Tabs

from .. import format
from ..cli_client import CliError
from ..state import VIEW_ORDER, cycle_sort
from ..widgets.counters import Overview
from ..widgets.navigation import CompactNav, Sidebar
from ..widgets.task_detail import TaskDetail
from ..widgets.task_list import TaskList
from .detail import DetailScreen
from ..dialogs.basic import ChoiceDialog, ConfirmDialog, InputDialog
from ..dialogs.edit import ScheduleDialog, TaskForm
from ..dialogs.filters import FiltersDialog

DIGIT_VIEWS = dict(zip("1234567890", VIEW_ORDER))


class Dashboard(Screen):
    BINDINGS = [
        Binding("n", "new_task", "New"),
        Binding("e", "edit_task", "Edit"),
        Binding("x", "done_task", "Done"),
        Binding("D", "drop_task", "Drop"),
        Binding("p", "priority", "Priority"),
        Binding("t", "state", "State"),
        Binding("s", "schedule", "Schedule"),
        Binding("z", "snooze", "Snooze"),
        Binding("a", "assign_project", "Project"),
        Binding("R", "reopen_task", "Reopen"),
        Binding("slash", "search", "Search"),
        Binding("f", "filters", "Filters"),
        Binding("c", "clear_filters", "Clear"),
        Binding("o", "cycle_sort", "Sort"),
        Binding("g", "cycle_group", "Group"),
        Binding("d", "toggle_detail", "Detail"),
        Binding("r", "refresh", "Refresh"),
        Binding("O", "open_ref", "Open ref"),
        Binding("enter", "open_detail", "Open"),
        Binding("question_mark", "help", "Help"),
        Binding("comma", "settings", "Settings"),
        Binding("q", "quit_app", "Quit"),
        Binding("j", "nav_down", "Down", show=False),
        Binding("k", "nav_up", "Up", show=False),
        Binding("alt+up", "rank_up", "Rank up", show=False),
        Binding("alt+down", "rank_down", "Rank down", show=False),
        Binding("escape", "back", "Back", show=False),
        *[Binding(d, f"goto_view('{v}')", v.capitalize(), show=False) for d, v in DIGIT_VIEWS.items()],
    ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._mode = None
        self._projects = []
        self._last_items = []      # cached rows, so a layout change rebuilds without a CLI call
        self._last_group = ""
        self._nav_lock = False     # ignore selection events fired by programmatic nav sync

    # -- composition ---------------------------------------------------------

    def compose(self) -> ComposeResult:
        with Horizontal(id="header"):
            yield Static("📋 AGENDA", id="brand")
            yield Static("", id="header-counts")
        yield CompactNav(id="compactnav")
        with Horizontal(id="body"):
            yield Sidebar(id="nav")
            with Vertical(id="main"):
                yield Static("", id="chips")
                yield TaskList(id="tasks")
                yield Overview(id="overview")
                yield DataTable(id="projects", cursor_type="row", zebra_stripes=True)
            yield TaskDetail(id="detail")
        yield Footer()

    def on_mount(self):
        cfg = self.app.config
        fmt = cfg["date_format"]
        self.query_one("#tasks", TaskList).date_format = fmt
        self.query_one("#detail", TaskDetail).date_format = fmt
        projects = self.query_one("#projects", DataTable)
        projects.add_columns("Project", "Open", "P1", "Overdue", "Done")
        self.query_one(Sidebar).select_view(self.app.state.view)
        self.query_one(CompactNav).select_view(self.app.state.view)
        self._nav_lock = True
        self.call_after_refresh(self._release_nav)
        self.apply_layout()
        self.fetch_view()
        self.query_one("#tasks", TaskList).focus()

    def _release_nav(self):
        self._nav_lock = False

    def _sync_nav(self):
        """Point both navs at the current view without letting their selection events re-enter
        goto_view (which would ping-pong between the sidebar and the compact tabs)."""
        self._nav_lock = True
        self.query_one(Sidebar).select_view(self.state.view)
        self.query_one(CompactNav).select_view(self.state.view)
        self.call_after_refresh(self._release_nav)

    # -- helpers -------------------------------------------------------------

    @property
    def state(self):
        return self.app.state

    @property
    def client(self):
        return self.app.client

    def scope(self):
        return self.state.scope(self.app.opts.get("project"))

    def current_item(self):
        if self.state.view in ("overview", "projects"):
            return None
        return self.query_one("#tasks", TaskList).selected_item

    def _show_content(self, which):
        self.query_one("#tasks", TaskList).display = which == "tasks"
        self.query_one("#overview", Overview).display = which == "overview"
        self.query_one("#projects", DataTable).display = which == "projects"

    def _update_header(self, counts):
        scope = self.scope()
        text = f"Open: {counts.get('all', 0)}   Today: {counts.get('today', 0)}   Overdue: {counts.get('overdue', 0)}   Archived: {counts.get('archived', 0)}"
        if scope != "all":
            text = f"[{scope}]  " + text
        # Text, not str: a filesystem-path scope (Herdr workspace scoping) or any bracketed user
        # text must render literally, never as Rich markup (a path like [/tmp/…] is a closing tag).
        self.query_one("#header-counts", Static).update(Text(text))

    def _update_chips(self):
        chips = self.state.filters.chips()
        parts = []
        if chips:
            parts.append("filters: " + " · ".join(chips) + "  (c clear)")
        parts.append(f"sort: {self.state.sort}{' ↓' if self.state.desc else ' ↑'}")
        if self.state.group_by:
            parts.append(f"group: {self.state.group_by}")
        self.query_one("#chips", Static).update(Text("   ".join(parts)))

    def _update_detail(self):
        detail = self.query_one("#detail", TaskDetail)
        item = self.current_item()
        if item:
            detail.show(item)
        else:
            detail.clear_item()

    # -- layout --------------------------------------------------------------

    def apply_layout(self):
        mode = self.state.layout_mode(self.size.width)
        for m in ("full", "medium", "compact"):
            self.set_class(mode == m, f"layout-{m}")
        self.set_class(not self.state.detail_visible, "hide-detail")
        if mode != self._mode:
            self._mode = mode
            # rebuild the list for the new column set from cached data — never a CLI call here,
            # so a resize can't feed back into the refresh loop.
            if self.state.view not in ("overview", "projects"):
                tasks = self.query_one("#tasks", TaskList)
                tasks.configure(compact=(mode == "compact"), archive=(self.state.view == "archive"),
                                reasons=(self.state.view == "today"))
                tasks.load(self._last_items, self.state.selected_id, tasks.cursor_row,
                           group_by=self._last_group)

    def on_resize(self, event):
        self.apply_layout()

    # -- data ----------------------------------------------------------------

    @work(exclusive=True, group="fetch")
    async def fetch_view(self):
        state = self.state
        scope = self.scope()
        fmt = self.app.config["date_format"]
        compact = self._mode == "compact"
        try:
            counts = await self.client.counts(project=scope)
            self._update_header(counts)
            self.query_one(Sidebar).set_counts(counts)
            view = state.view
            tasks = self.query_one("#tasks", TaskList)
            if view == "overview":
                self._show_content("overview")
                items = await self.client.items(project=scope, sort="priority")
                sections = {
                    "priority": [i for i in items if i.get("priority") == "P1"],
                    "today": [i for i in items if i.get("derived", {}).get("today")],
                    "deadlines": sorted([i for i in items if i.get("due")], key=lambda i: i["due"])[:6],
                    "classify": [i for i in items if format.state_of(i) == "inbox"],
                }
                ov = self.query_one("#overview", Overview)
                ov.update_counts(counts)
                ov.update_sections(sections, fmt)
            elif view == "projects":
                self._show_content("projects")
                self._load_projects(counts)
            elif view == "archive":
                self._show_content("tasks")
                recs = await self.client.records(project=scope, query=state.filters.query or None)
                recs = [r for r in recs if self._record_matches(r)]
                recs.reverse()  # newest closed first (presentation order)
                self._last_items, self._last_group = recs, ""
                tasks.configure(compact=compact, archive=True)
                prev = tasks.cursor_row
                state.selected_id = tasks.load(recs, state.selected_id, prev)
            else:
                self._show_content("tasks")
                items = await self.client.items(project=scope, view=state.core_view(),
                                                sort=state.sort, desc=state.desc, **state.filters.core_args())
                items = [i for i in items if state.filters.matches(i)]
                group = state.group_by if view == "all" else ""
                self._last_items, self._last_group = items, group
                tasks.configure(compact=compact, archive=False, reasons=(view == "today"))
                prev = tasks.cursor_row
                state.selected_id = tasks.load(items, state.selected_id, prev, group_by=group)
            self._update_detail()
            self._update_chips()
        except CliError as e:
            self.app.notify(f"agenda: {e.message}", severity="error", timeout=8)

    def _record_matches(self, rec):
        f = self.state.filters
        if f.priority == "none" and rec.get("priority"):
            return False
        if f.priority and f.priority != "none" and rec.get("priority") != f.priority:
            return False
        if f.tag and f.tag.casefold() not in [t.casefold() for t in rec.get("tags", [])]:
            return False
        return True

    def _load_projects(self, counts):
        table = self.query_one("#projects", DataTable)
        table.clear()
        self._projects = counts.get("projects", [])
        for p in self._projects:
            table.add_row(p["name"] or "personal", str(p["open"]), str(p["p1"]),
                          str(p["overdue"]), str(p["done"]), key=p["key"] or "personal")

    # -- navigation ----------------------------------------------------------

    def action_goto_view(self, view):
        if view not in VIEW_ORDER or view == self.state.view:
            return  # no-op on the same view
        self.state.view = view
        self._sync_nav()
        self.fetch_view()

    def action_nav_down(self):
        self._nav_step(1)

    def action_nav_up(self):
        self._nav_step(-1)

    def _nav_step(self, delta):
        focused = self.focused
        if isinstance(focused, Sidebar):
            focused.action_cursor_down() if delta > 0 else focused.action_cursor_up()
        elif isinstance(focused, CompactNav):
            tabs = list(VIEW_ORDER)
            i = tabs.index(self.state.view) if self.state.view in tabs else 0
            self.action_goto_view(tabs[(i + delta) % len(tabs)])
        elif self.state.view in ("overview", "projects"):
            return
        else:
            self.query_one("#tasks", TaskList)._step(delta)

    @on(ListView.Selected, "#nav")
    def nav_selected(self, event):
        if self._nav_lock:
            return
        view = (event.item.id or "").removeprefix("nav-")
        if view:
            self.action_goto_view(view)

    @on(Tabs.TabActivated, "#compactnav")
    def tab_activated(self, event):
        if self._nav_lock:
            return
        view = (event.tab.id or "").removeprefix("ctab-")
        if view:
            self.action_goto_view(view)

    @on(DataTable.RowSelected, "#tasks")
    def task_opened(self, event):
        self.action_open_detail()

    @on(DataTable.RowSelected, "#projects")
    def project_opened(self, event):
        key = str(event.row_key)
        self.state.filters.project = "" if key == "personal" else key
        self.action_goto_view("all")

    @on(DataTable.RowHighlighted, "#tasks")
    def task_highlighted(self, event):
        self.state.selected_id = self.query_one("#tasks", TaskList).selected_id
        self._update_detail()

    @on(Button.Pressed, ".counter")
    def counter_pressed(self, event):
        target = event.button.id.removeprefix("count-")
        mapping = {"open": ("all", {}), "p1": ("all", {"priority": "P1"}), "today": ("today", {}),
                   "due-today": ("today", {}), "overdue": ("overdue", {}), "waiting": ("waiting", {}),
                   "inbox": ("inbox", {}), "backlog": ("backlog", {})}
        view, extra = mapping.get(target, ("all", {}))
        for k, v in extra.items():
            setattr(self.state.filters, k, v)
        self.action_goto_view(view)

    # -- task operations -----------------------------------------------------

    def _require_item(self):
        item = self.current_item()
        if not item:
            self.app.notify("select a task first", severity="warning")
        return item

    @work(group="quick-op")
    async def quick_op(self, args, message):
        item = self.current_item()
        if not item:
            return
        call_args = {**args, "id": item["id"], "rev": str(item.get("rev", 0))}
        try:
            await self.client.call(call_args)
            self.app.notify(message)
            self.app.force_refresh()
        except CliError as e:
            if e.kind == "conflict":
                self.app.notify("changed elsewhere — refreshed", severity="warning")
                self.app.force_refresh()
            else:
                self.app.notify(e.message, severity="error", timeout=8)

    def action_new_task(self):
        default = self.scope() if self.scope() != "all" else "personal"
        self.app.push_screen(TaskForm(self.client, self.scope(), default_project=default,
                                      date_format=self.app.config["date_format"]), self._form_result)

    def action_edit_task(self):
        item = self._require_item()
        if item:
            self.app.push_screen(TaskForm(self.client, self.scope(), item=item,
                                          date_format=self.app.config["date_format"]), self._form_result)

    def _form_result(self, result):
        if result and result.get("saved"):
            self.app.notify("saved")
            self.app.force_refresh()

    def action_done_task(self):
        item = self._require_item()
        if item:
            self.quick_op({"action": "done"}, f"done [{item['id']}]")

    def action_drop_task(self):
        item = self._require_item()
        if not item:
            return

        def confirmed(yes):
            if yes:
                self.quick_op({"action": "drop"}, f"dropped [{item['id']}]")

        self.app.push_screen(ConfirmDialog(f"Delete [{item['id']}] {item.get('text', '')}?\n"
                                           "It moves to the archive (cancelled).", "Delete"), confirmed)

    def action_priority(self):
        item = self._require_item()
        if not item:
            return

        def chosen(value):
            if value is not None:
                self.quick_op({"action": "edit", "priority": value or "none"}, "priority updated")

        self.app.push_screen(ChoiceDialog(f"Priority for [{item['id']}]",
                                          [("P1", "P1"), ("P2", "P2"), ("P3", "P3"), ("None", "")]), chosen)

    def action_state(self):
        item = self._require_item()
        if not item:
            return

        def chosen(value):
            if value:
                self.quick_op({"action": "state", "state": value}, f"state → {value}")

        options = [(format.STATE_LABEL[s], s) for s in ("inbox", "todo", "in_progress", "waiting", "someday")]
        self.app.push_screen(ChoiceDialog(f"State for [{item['id']}]", options), chosen)

    def action_schedule(self):
        item = self._require_item()
        if item:
            self.app.push_screen(ScheduleDialog(self.client, self.scope(), item=item,
                                                date_format=self.app.config["date_format"]), self._form_result)

    def action_snooze(self):
        item = self._require_item()
        if not item:
            return

        def chosen(value):
            if value:
                self.quick_op({"action": "snooze", "until": value}, f"snoozed [{item['id']}] until {value}")

        self.app.push_screen(InputDialog(f"Snooze [{item['id']}] until", value="+2h",
                                         hint="+2h, tomorrow, +1d, 14:30, 2026-12-20 14:30"), chosen)

    def action_assign_project(self):
        item = self._require_item()
        if not item:
            return

        def chosen(value):
            if value:
                self.quick_op({"action": "edit", "project": value}, "project updated")

        self.app.push_screen(InputDialog(f"Project for [{item['id']}]", value=item.get("project") or "personal",
                                         hint="name, path, or personal"), chosen)

    def action_reopen_task(self):
        item = self._require_item()
        if not item:
            return
        if self.state.view != "archive":
            self.app.notify("reopen is for archived tasks (0 / Archive)", severity="warning")
            return
        self.quick_op({"action": "reopen"}, f"reopened [{item['id']}]")

    def action_open_ref(self):
        item = self._require_item()
        if not item:
            return
        urls = [r for r in item.get("refs", []) if format.is_url(r)]
        if not urls:
            self.app.notify("no URL references on this task", severity="warning")
            return
        if len(urls) == 1:
            webbrowser.open(urls[0])
            return

        def chosen(value):
            if value:
                webbrowser.open(value)

        self.app.push_screen(ChoiceDialog("Open reference", [(u, u) for u in urls]), chosen)

    def action_open_detail(self):
        item = self.current_item()
        if item:
            self.app.push_screen(DetailScreen(item, self))

    # -- rank ----------------------------------------------------------------

    def _rank_move(self, direction):
        item = self._require_item()
        if not item:
            return
        if self.state.sort != "priority" or self.state.group_by:
            self.app.notify("switch to priority sort without grouping (o) to reorder", severity="warning")
            return
        tasks = self.query_one("#tasks", TaskList)
        ids = [tasks._id_at(r) for r in range(tasks.row_count) if r not in tasks._group_rows]
        items = [tasks.item_by_id(i) for i in ids]
        if item["id"] not in ids:
            return
        idx = ids.index(item["id"])
        p = item.get("priority")
        neighbor = None
        for step in range(idx + direction, -1 if direction < 0 else len(items), direction):
            if step < 0 or step >= len(items):
                break
            if items[step].get("priority") == p:
                neighbor = items[step]
                break
        if not neighbor:
            self.app.notify("already at the edge of its priority group", severity="information")
            return
        to = f"before:{neighbor['id']}" if direction < 0 else f"after:{neighbor['id']}"
        self.quick_op({"action": "move", "to": to}, "order saved")

    def action_rank_up(self):
        self._rank_move(-1)

    def action_rank_down(self):
        self._rank_move(1)

    # -- search / filters / sort ---------------------------------------------

    def action_search(self):
        def chosen(value):
            if value is not None:
                self.state.filters.query = value
                self.fetch_view()

        self.app.push_screen(InputDialog("Search tasks", value=self.state.filters.query,
                                         hint="title, description, project, tags, refs"), chosen)

    def action_filters(self):
        def applied(result):
            if result:
                filters, sort, desc = result
                self.state.filters = filters
                self.state.sort, self.state.desc = sort, desc
                self.fetch_view()

        self.app.push_screen(FiltersDialog(self.state.filters, self.state.sort, self.state.desc), applied)

    def action_clear_filters(self):
        self.state.filters = self.state.filters.cleared()
        self.fetch_view()

    def action_cycle_sort(self):
        self.state.sort, self.state.desc = cycle_sort(self.state.sort, self.state.desc)
        self.fetch_view()

    def action_cycle_group(self):
        if self.state.view != "all":
            self.app.notify("grouping is available in All Tasks", severity="warning")
            return
        self.state.group_by = {"": "priority", "priority": "project", "project": ""}[self.state.group_by]
        self.fetch_view()

    def action_toggle_detail(self):
        self.state.detail_visible = not self.state.detail_visible
        self.apply_layout()

    def action_refresh(self):
        self.app.force_refresh()

    def action_back(self):
        if self.state.filters.query:
            self.state.filters.query = ""
            self.fetch_view()

    def action_help(self):
        from .help import HelpScreen
        self.app.push_screen(HelpScreen(self.app.info))

    def action_settings(self):
        from .settings import SettingsScreen
        self.app.push_screen(SettingsScreen(), self._settings_saved)

    def _settings_saved(self, saved):
        if saved:
            self.app.apply_config()
            self.fetch_view()

    def action_quit_app(self):
        self.app.exit()
