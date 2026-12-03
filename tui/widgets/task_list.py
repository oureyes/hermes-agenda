"""The task list: a DataTable keyed by persistent item id (never by position), with semantic
colors plus text markers, optional grouping, and predictable selection across refreshes."""
from rich.text import Text
from textual.binding import Binding
from textual.widgets import DataTable

from .. import format
from ..state import restore_selection


class TaskList(DataTable):
    BINDINGS = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]

    def __init__(self, date_format="%a %d %b %H:%M", **kwargs):
        super().__init__(cursor_type="row", zebra_stripes=True, **kwargs)
        self.date_format = date_format
        self.compact = False
        self.archive = False
        self.reasons = False
        self._items = {}          # row key -> item dict
        self._row_of = {}         # item id -> row index
        self._group_rows = set()  # row indices of group separators (not selectable)

    def on_mount(self):
        self._setup_columns()

    def configure(self, compact=False, archive=False, reasons=False):
        self.compact, self.archive, self.reasons = compact, archive, reasons
        self._setup_columns()

    def _setup_columns(self):
        self.clear(columns=True)
        if self.archive:
            cols = [("", 3), ("Title", None), ("Status", 10), ("Project", 14), ("Closed", 17)]
        elif self.compact:
            cols = [("", 3), ("Title", None), ("When", 15)]
        else:
            cols = [("", 3), ("Title", None), ("State", 12), ("Project", 14), ("Due", 17), ("Sched", 17), ("", 6)]
        for n, (label, width) in enumerate(cols):
            self.add_column(label, width=width, key=f"col{n}")

    def _cells(self, item):
        d = item.get("derived", {})
        mark = Text(format.priority_mark(item), style=format.PRIORITY_COLOR.get(item.get("priority"), ""))
        title = Text(item.get("text", ""))
        if self.reasons:
            reasons = format.reason_tags(item)
            if reasons:
                title.append("  (" + ", ".join(reasons) + ")", style="dim")
        if self.archive:
            status = item.get("status", "?")
            status_text = Text("Done" if status == "done" else "Cancelled",
                               style="green" if status == "done" else "dim")
            return [mark, title, status_text, Text(format.project_label(item)),
                    Text(format.fmt_dt(item.get("closed"), self.date_format))]
        if self.compact:
            when = item.get("due") or item.get("scheduled") or item.get("when")
            when_text = Text(format.fmt_dt(when, self.date_format), style="red" if d.get("overdue") else "")
            if d.get("snoozed"):
                when_text = Text("snoozed", style="dim")
            return [mark, title, when_text]
        state = format.state_of(item)
        due = Text(format.fmt_dt(item.get("due"), self.date_format), style="red" if d.get("overdue") else "")
        return [mark, title,
                Text(format.STATE_LABEL.get(state, state), style=format.STATE_COLOR.get(state, "")),
                Text(format.project_label(item)), due,
                Text(format.fmt_dt(item.get("scheduled"), self.date_format)),
                Text(format.indicators(item))]

    def load(self, items, selected_id="", previous_index=0, group_by=""):
        """Rebuild rows, preserving scroll and selecting by persistent id (FR-003-029)."""
        scroll_y = self.scroll_y
        self.clear()
        self._items, self._row_of, self._group_rows = {}, {}, set()
        if group_by:
            items = self._grouped(items, group_by)
        row = 0
        for entry in items:
            if isinstance(entry, str):  # a group separator
                cells = [Text(""), Text(entry, style="bold")] + [Text("")] * (len(self.columns) - 2)
                self.add_row(*cells, key=f"grp:{row}")
                self._group_rows.add(row)
            else:
                self.add_row(*self._cells(entry), key=entry["id"])
                self._items[entry["id"]] = entry
                self._row_of[entry["id"]] = row
            row += 1
        ids = [i["id"] for i in items if not isinstance(i, str)]
        keep_id, index = restore_selection(ids, selected_id, previous_index)
        if keep_id:
            self.move_cursor(row=self._row_of[keep_id], animate=False)
        try:
            self.scroll_to(y=scroll_y, animate=False)
        except Exception:
            pass
        return keep_id

    def _grouped(self, items, group_by):
        """Visual grouping (All Tasks): group headers, core order preserved inside each group."""
        def key(item):
            if group_by == "priority":
                p = item.get("priority")
                return (0, p) if p in format.PRIORITY_COLOR else (1, "No priority")
            return (0, format.project_label(item))

        out, last = [], object()
        for item in sorted(items, key=key):
            g = key(item)[1]
            if g != last:
                out.append(f"── {g} ──")
                last = g
            out.append(item)
        return out

    def _step(self, delta):
        row = self.cursor_row + delta
        while 0 <= row < self.row_count and row in self._group_rows:
            row += delta
        if 0 <= row < self.row_count:
            self.move_cursor(row=row)

    def action_cursor_down(self):
        self._step(1)

    def action_cursor_up(self):
        self._step(-1)

    @property
    def selected_id(self):
        return self._id_at(self.cursor_row)

    def _id_at(self, row):
        if not (0 <= row < self.row_count):
            return ""
        for iid, r in self._row_of.items():
            if r == row:
                return iid
        return ""

    @property
    def selected_item(self):
        return self._items.get(self._id_at(self.cursor_row))

    def item_by_id(self, iid):
        return self._items.get(iid)
