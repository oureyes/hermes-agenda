"""Overview counters and sections (FR-003-004). Every counter is a button that jumps to its
filtered view; the sections summarize priority tasks, today's plan, next deadlines and the inbox.
All numbers come from the core's `counts`; all membership from core views/derived flags."""
from rich.text import Text
from textual.containers import Grid, VerticalScroll
from textual.widgets import Button, Static

from .. import format

# (counter key in core counts, button id suffix, label)
COUNTERS = [
    ("all", "open", "Open"),
    ("p1", "p1", "P1 tasks"),
    ("today", "today", "Today"),
    ("due_today", "due-today", "Due today"),
    ("overdue", "overdue", "Overdue"),
    ("waiting", "waiting", "Waiting"),
    ("inbox", "inbox", "Inbox"),
    ("backlog", "backlog", "To plan"),
]


class Overview(VerticalScroll):
    def compose(self):
        with Grid(id="counters"):
            for key, suffix, label in COUNTERS:
                yield Button(f"{label}\n0", id=f"count-{suffix}", classes="counter")
        yield Static(id="ov-sections")

    def update_counts(self, counts):
        for key, suffix, label in COUNTERS:
            self.query_one(f"#count-{suffix}", Button).label = f"{label}\n{counts.get(key, 0)}"

    def update_sections(self, sections, date_format):
        """sections: {'priority': [...], 'today': [...], 'deadlines': [...], 'classify': [...]}"""
        out = []
        titles = [("priority", "Priority tasks (P1)"), ("today", "Today's plan"),
                  ("deadlines", "Next deadlines"), ("classify", "To classify (Inbox)")]
        for key, title in titles:
            out.append(Text(title, style="bold"))
            items = sections.get(key, [])
            if not items:
                out.append(Text("  " + format.EMPTY, style="dim"))
            for item in items[:6]:
                line = Text("  ")
                p = item.get("priority")
                if p:
                    line.append(f"{p} ", style=format.PRIORITY_COLOR.get(p, ""))
                line.append(f"[{item.get('id', '')}] {item.get('text', '')}")
                when = item.get("due") or item.get("scheduled")
                if when:
                    line.append(f"  · {format.fmt_dt(when, date_format)}", style="dim")
                out.append(line)
            out.append(Text(""))
        self.query_one("#ov-sections", Static).update(Text("\n").join(out))
