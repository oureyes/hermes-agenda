"""Pure UI state: views, combinable filters, sorting, layout mode and selection by persistent id.

No Textual imports — this module is unit-testable on its own. View semantics (today/overdue/...)
live in the core; the filters here only select on fields and core-derived flags.
"""
from dataclasses import dataclass, field

# TUI view -> core `items --view` value (None: a screen of its own, not an item view)
CORE_VIEW = {
    "today": "today", "inbox": "inbox", "upcoming": "upcoming", "all": "all",
    "backlog": "backlog", "waiting": "waiting", "overdue": "overdue",
    "overview": None, "projects": None, "archive": None,
}
VIEW_ORDER = ("overview", "today", "inbox", "upcoming", "all", "backlog", "waiting", "overdue",
              "projects", "archive")
VIEW_LABEL = {
    "overview": "Overview", "today": "Today", "inbox": "Inbox", "upcoming": "Upcoming",
    "all": "All Tasks", "backlog": "Backlog", "waiting": "Waiting", "overdue": "Overdue",
    "projects": "Projects", "archive": "Archive",
}

FULL_WIDTH, MEDIUM_WIDTH = 120, 80   # terminal columns: full >= 120, medium >= 80, compact below

DUE_FILTERS = ("", "none", "overdue", "today", "future")
SCHEDULED_FILTERS = ("", "none", "today", "future")


@dataclass
class Filters:
    """Combinable filters. Empty string means 'any'. priority 'none' means 'no priority set'."""
    priority: str = ""
    state: str = ""
    project: str = ""
    tag: str = ""
    query: str = ""
    due: str = ""
    scheduled: str = ""

    def core_args(self):
        """The filters the core applies itself (project is the scope, handled by the caller)."""
        out = {}
        for key in ("priority", "state", "tag", "query"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        return out

    def window_args(self):
        return {k: getattr(self, k) for k in ("due", "scheduled") if getattr(self, k)}

    def matches(self, item):
        """The date-window filters, on core-derived flags and field presence only."""
        d = item.get("derived", {})
        if self.due == "none" and item.get("due"):
            return False
        if self.due == "overdue" and not d.get("overdue"):
            return False
        if self.due == "today" and not d.get("due_today"):
            return False
        if self.due == "future" and not d.get("due_future"):
            return False
        if self.scheduled == "none" and item.get("scheduled"):
            return False
        if self.scheduled == "today" and not d.get("scheduled_today"):
            return False
        if self.scheduled == "future" and not d.get("scheduled_future"):
            return False
        return True

    def chips(self):
        labels = {"priority": "priority", "state": "state", "project": "project", "tag": "tag",
                  "query": "search", "due": "due", "scheduled": "sched"}
        out = []
        for key, label in labels.items():
            v = getattr(self, key)
            if v:
                out.append(f"{label}:{v}")
        return out

    def is_active(self):
        return bool(self.chips())

    def cleared(self):
        return Filters()


@dataclass
class UIState:
    view: str = "overview"
    filters: Filters = field(default_factory=Filters)
    sort: str = "priority"
    desc: bool = False
    selected_id: str = ""
    group_by: str = ""               # "" | "priority" | "project" (All Tasks grouping)
    detail_visible: bool = True
    layout_pref: str = "auto"
    forced_compact: bool = False

    def layout_mode(self, width):
        if self.forced_compact:
            return "compact"
        if self.layout_pref != "auto":
            return self.layout_pref
        if width >= FULL_WIDTH:
            return "full"
        if width >= MEDIUM_WIDTH:
            return "medium"
        return "compact"

    def core_view(self):
        return CORE_VIEW.get(self.view)

    def scope(self, entry_project=None):
        """The project scope every read uses: an explicit filter, else the entrypoint's, else all."""
        return self.filters.project or entry_project or "all"


def restore_selection(ids, previous_id, previous_index):
    """Predictable selection across refreshes: keep the selected id; if it is gone (completed or
    deleted elsewhere), keep the nearest position; empty list -> nothing selected."""
    if not ids:
        return "", 0
    if previous_id and previous_id in ids:
        i = ids.index(previous_id)
        return previous_id, i
    i = min(max(previous_index, 0), len(ids) - 1)
    return ids[i], i


def cycle_sort(current, desc):
    from .config import SORTS
    i = (SORTS.index(current) + 1) % len(SORTS) if current in SORTS else 0
    nxt = SORTS[i]
    return nxt, nxt == "updated"  # last-modified reads newest-first
