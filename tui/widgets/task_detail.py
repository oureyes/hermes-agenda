"""The task detail panel: every attribute the core supports, empty ones shown as '—'.

User data is rendered as rich Text (never parsed as markup), so titles containing brackets or
style codes display literally. URL references open only through an explicit user action.
"""
from rich.text import Text
from textual.containers import VerticalScroll
from textual.widgets import Static

from .. import format


def _line(label, value, style=""):
    t = Text()
    t.append(f"{label:<12}", style="bold")
    t.append(str(value) if value not in (None, "", []) else format.EMPTY, style=style)
    return t


class TaskDetail(VerticalScroll):
    def __init__(self, date_format="%a %d %b %H:%M", **kwargs):
        super().__init__(**kwargs)
        self.date_format = date_format
        self.current_item = None
        self.current_refs = []

    def on_mount(self):
        # one Static whose content is replaced in place: no widget-tree churn, so updating the
        # detail never triggers a resize cascade back into the dashboard's refresh.
        self.mount(Static(Text("No task selected", style="dim"), id="detail-body"))

    def _body(self):
        return self.query_one("#detail-body", Static)

    def clear_item(self):
        self.current_item, self.current_refs = None, []
        self._body().update(Text("No task selected", style="dim"))

    def show(self, item):
        self.current_item = item
        if not item:
            self.clear_item()
            return
        d = item.get("derived", {})
        self.current_refs = list(item.get("refs", []))
        lines = []
        title = Text(item.get("text", ""), style="bold")
        lines.append(title)
        badges = Text()
        p = item.get("priority")
        if p:
            badges.append(f" {p} ", style=f"bold {format.PRIORITY_COLOR.get(p, '')}".strip())
        state = format.state_of(item)
        badges.append(f" {format.STATE_LABEL.get(state, state)} ", style=format.STATE_COLOR.get(state, ""))
        if d.get("overdue"):
            overdue = item.get("due") or item.get("when")
            badges.append(f" ! OVERDUE {format.overdue_elapsed(overdue)} ", style="bold red")
        if d.get("snoozed"):
            badges.append(f" 💤 snoozed until {format.fmt_dt(item.get('snooze_until'), self.date_format)} ", style="dim")
        if badges.plain.strip():
            lines.append(badges)
        lines.append(Text(""))
        lines.append(_line("Id", f"{item.get('id', '')}  (uid {item.get('uid', '')})  rev {item.get('rev', 0)}", "dim"))
        lines.append(_line("Description", item.get("description")))
        lines.append(_line("Context", item.get("context")))
        lines.append(_line("State", format.STATE_LABEL.get(state, state)))
        lines.append(_line("Priority", p or format.EMPTY))
        lines.append(_line("Rank", item.get("rank", 0)))
        lines.append(_line("Project", format.project_label(item)))
        lines.append(_line("Owner", "you" if item.get("owner", "me") == "me" else "the user"))
        lines.append(_line("Tags", " ".join("#" + t for t in item.get("tags", []))))
        refs = item.get("refs", [])
        lines.append(_line("Refs", ""))
        for n, ref in enumerate(refs, 1):
            lines.append(Text(f"  [{n}] {ref}" + ("  (url: O to open)" if format.is_url(ref) else ""), style="cyan" if format.is_url(ref) else ""))
        lines.append(_line("Due", format.fmt_dt(item.get("due"), self.date_format), "red" if d.get("overdue") else ""))
        lines.append(_line("Scheduled", format.fmt_dt(item.get("scheduled"), self.date_format)))
        lines.append(_line("When", format.fmt_dt(item.get("when"), self.date_format)))
        lines.append(_line("Review", format.fmt_dt(item.get("review"), self.date_format)))
        lines.append(_line("Duration", f"{item['duration']} min" if item.get("duration") else format.EMPTY))
        lines.append(_line("Reminder", format.fmt_dt(item.get("remind_at"), self.date_format)
                           + (f"  #{item['remind_token']}" if item.get("remind_token") else "") if item.get("remind_at") else format.EMPTY))
        lines.append(_line("Created", format.fmt_dt(item.get("created"), self.date_format)))
        lines.append(_line("Updated", format.fmt_dt(item.get("updated") or item.get("created"), self.date_format)))
        if item.get("status"):
            lines.append(_line("Closed", format.fmt_dt(item.get("closed"), self.date_format)))
            lines.append(_line("Outcome", item.get("note")))
        lines.append(Text(""))
        lines.append(Text("History", style="bold"))
        history = format.short_history(item)
        if history:
            for h in history:
                lines.append(Text("  " + h, style="dim"))
        else:
            lines.append(Text("  " + format.EMPTY, style="dim"))
        body = Text("\n").join(lines)
        self._body().update(body)
