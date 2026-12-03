"""Presentation helpers: labels, semantic colors and date formatting. Pure functions, unit-testable.

Color is never the only signal: priorities keep their P1/P2/P3 text, states their names, and
overdue items a '!' marker, so the interface stays readable on monochrome terminals.
"""
from datetime import datetime

PRIORITY_COLOR = {"P1": "red", "P2": "yellow", "P3": ""}
STATE_LABEL = {
    "inbox": "Inbox", "todo": "To do", "in_progress": "In progress", "waiting": "Waiting",
    "someday": "Someday", "done": "Done", "cancelled": "Cancelled",
}
STATE_COLOR = {
    "inbox": "", "todo": "", "in_progress": "blue", "waiting": "yellow",
    "someday": "dim", "done": "green", "cancelled": "dim",
}
EMPTY = "—"


def state_of(item):
    return item.get("state") or "todo"   # items stored before states existed read as todo


def priority_mark(item):
    p = item.get("priority")
    return p if p in PRIORITY_COLOR else "·"


def fmt_dt(iso, date_format="%a %d %b %H:%M"):
    if not iso:
        return EMPTY
    try:
        return datetime.fromisoformat(iso).strftime(date_format)
    except (ValueError, TypeError):
        return str(iso)


def fmt_day(iso, date_format="%a %d %b"):
    return fmt_dt(iso, date_format)


def overdue_elapsed(iso, now=None):
    """'2d 3h' since a deadline passed; '' when not overdue or no deadline."""
    if not iso:
        return ""
    try:
        t = datetime.fromisoformat(iso)
    except (ValueError, TypeError):
        return ""
    now = now or datetime.now(t.tzinfo)
    seconds = (now - t).total_seconds()
    if seconds <= 0:
        return ""
    days, rest = divmod(int(seconds), 86400)
    hours = rest // 3600
    if days:
        return f"{days}d {hours}h"
    minutes = rest // 60
    return f"{hours}h {minutes}m" if hours else f"{minutes}m"


def indicators(item):
    """Synthetic badges: reminder, snooze, overdue. Text markers, not color alone."""
    d = item.get("derived", {})
    out = []
    if d.get("overdue"):
        out.append("!")
    if item.get("remind_at"):
        out.append("⏰")
    if d.get("snoozed"):
        out.append("💤")
    if d.get("review_today"):
        out.append("↻")
    return " ".join(out)


def project_label(item):
    return item.get("project_name") or item.get("project") or "personal"


def is_url(ref):
    return isinstance(ref, str) and ref.lower().startswith(("http://", "https://"))


def reason_tags(item):
    """Why an item is in the Today view (FR-003-005): distinguishable, never duplicated."""
    d = item.get("derived", {})
    out = []
    if d.get("scheduled_today"):
        out.append("scheduled")
    if d.get("due_today"):
        out.append("due")
    if d.get("review_today"):
        out.append("review")
    return out


def short_history(item, limit=6):
    rows = item.get("history", [])[-limit:]
    return [f"{fmt_dt(t)}  {act}{'  ' + detail if detail else ''}" for t, act, detail in rows]
