"""Navigation: the full sidebar (ListView) and the compact synthetic nav (Tabs).

Both drive the same views and the same application state — one navigation model, two presentations.
"""
from textual.widgets import Label, ListItem, ListView, Tab, Tabs

from ..state import VIEW_LABEL, VIEW_ORDER


class Sidebar(ListView):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._counts = {}

    def compose(self):
        for view in VIEW_ORDER:
            yield ListItem(Label(VIEW_LABEL[view]), id=f"nav-{view}")

    def set_counts(self, counts):
        self._counts = counts or {}
        for view in VIEW_ORDER:
            label = self.query_one(f"#nav-{view} Label", Label)
            n = self._counts.get(view)
            label.update(VIEW_LABEL[view] + (f"  {n}" if isinstance(n, int) else ""))

    def select_view(self, view):
        if view in VIEW_ORDER:
            self.index = VIEW_ORDER.index(view)


class CompactNav(Tabs):
    def __init__(self, **kwargs):
        tabs = [Tab(VIEW_LABEL[v], id=f"ctab-{v}") for v in VIEW_ORDER]
        super().__init__(*tabs, **kwargs)

    def select_view(self, view):
        if view in VIEW_ORDER:
            self.active = f"ctab-{view}"
