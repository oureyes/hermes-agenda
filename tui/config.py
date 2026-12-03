"""TUI preferences, kept in a file separate from the task storage.

Path convention follows the project's: $AGENDA_TUI_CONFIG, else $HERMES_HOME/agenda-tui.json,
else ~/.hermes/agenda-tui.json. The file is only written when the user explicitly saves settings;
loading never creates or repairs it, and updates never overwrite it.
"""
import json
import os
import tempfile
from pathlib import Path

from . import entry

DEFAULTS = {
    "cli_path": "",                      # empty: auto-resolve the canonical agenda executable
    "default_view": "overview",
    "layout": "auto",                    # auto | full | medium | compact
    "refresh_interval": 1.0,             # seconds; 0 disables automatic refresh (manual r still works)
    "default_sort": "priority",
    "theme": "agenda-dark",
    "detail_visible": True,
    "date_format": "%a %d %b %H:%M",
}

LAYOUTS = ("auto", "full", "medium", "compact")
THEMES = ("agenda-dark", "agenda-light")
SORTS = ("priority", "due", "scheduled", "created", "updated", "title")


def config_path(env=None):
    env = os.environ if env is None else env
    if env.get("AGENDA_TUI_CONFIG"):
        return Path(os.path.expanduser(env["AGENDA_TUI_CONFIG"]))
    home = env.get("HERMES_HOME") or os.path.expanduser("~/.hermes")
    return Path(os.path.expanduser(home)) / "agenda-tui.json"


def _validated(values):
    """Known keys with sane values; anything invalid falls back to its default (never raises)."""
    out = dict(DEFAULTS)
    for key in DEFAULTS:
        if key not in values:
            continue
        v = values[key]
        if key == "refresh_interval":
            try:
                out[key] = min(max(float(v), 0.0), 60.0)
            except (TypeError, ValueError):
                pass
        elif key == "detail_visible":
            out[key] = bool(v) if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
        elif key == "default_view":
            out[key] = v if v in entry.VIEWS else DEFAULTS[key]
        elif key == "layout":
            out[key] = v if v in LAYOUTS else DEFAULTS[key]
        elif key == "default_sort":
            out[key] = v if v in SORTS else DEFAULTS[key]
        elif key == "theme":
            out[key] = v if v in THEMES else DEFAULTS[key]
        elif key == "date_format":
            if isinstance(v, str) and v.strip():
                try:
                    from datetime import datetime
                    datetime.now().strftime(v)
                    out[key] = v
                except (ValueError, TypeError):
                    pass
        elif key == "cli_path":
            if isinstance(v, str):
                out[key] = v.strip()
    return out


class Config:
    def __init__(self, values=None, path=None, warning=None):
        self.values = _validated(values or {})
        self.path = Path(path) if path else config_path()
        self.warning = warning          # a corrupt file is reported, never overwritten
        self._extra = {k: v for k, v in (values or {}).items() if k not in DEFAULTS}

    def __getitem__(self, key):
        return self.values[key]

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values = _validated({**self.values, key: value})

    @classmethod
    def load(cls, path=None, env=None):
        p = Path(path) if path else config_path(env)
        try:
            raw = p.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls({}, p)
        except OSError as e:
            return cls({}, p, warning=f"can't read {p}: {e}; using defaults")
        try:
            values = json.loads(raw)
        except ValueError:
            return cls({}, p, warning=f"{p} is not valid JSON; using defaults (the file was left untouched)")
        if not isinstance(values, dict):
            return cls({}, p, warning=f"{p} is not a settings object; using defaults (the file was left untouched)")
        return cls(values, p)

    def save(self):
        """Explicit save only: atomic write, unknown keys preserved."""
        data = {**self._extra, **self.values}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), prefix=".agenda-tui-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1, ensure_ascii=False)
                f.write("\n")
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
