"""Argument parsing for `agenda tui` — stdlib only, so usage errors are reported even when the
optional TUI dependency (textual) is missing."""

VIEWS = ("overview", "today", "inbox", "upcoming", "all", "backlog", "waiting", "overdue",
         "projects", "archive")

USAGE = """agenda tui — the standalone Agenda TUI (no AI agent and no Hermes session needed)

  agenda tui                          full dashboard
  agenda tui --compact                force the compact panel (narrow terminals, future Herdr pane)
  agenda tui --capture                quick capture: one minimal form, exits after saving
  agenda tui --view VIEW              open a view: overview today inbox upcoming all backlog
                                      waiting overdue projects archive
  agenda tui --project P              start filtered to a project (name, path, personal or all)
  agenda tui --capture --project P    quick capture with the project prefilled (editable)

Options can be combined. Exit codes: 0 saved/normal exit, 1 error, 2 bad usage,
3 the optional 'textual' package is missing (python3 -m pip install textual).
"""

FLAGS = {"--compact", "--capture"}
VALUED = {"--view", "--project"}


def parse(argv):
    """argv -> (options dict, error string). (None, None) means --help was asked for."""
    opts = {"compact": False, "capture": False, "view": None, "project": None}
    rest = list(argv)
    while rest:
        a = rest.pop(0)
        if a in ("-h", "--help"):
            return None, None
        if a in FLAGS:
            opts[a[2:]] = True
        elif a in VALUED:
            if not rest or rest[0].startswith("--"):
                return None, f"{a} needs a value"
            opts[a[2:]] = rest.pop(0)
        else:
            return None, f"unknown option {a!r} (agenda tui --help)"
    if opts["view"] is not None and opts["view"] not in VIEWS:
        return None, f"unknown view {opts['view']!r}; use one of {', '.join(VIEWS)}"
    if not opts["project"]:
        opts["project"] = None
    return opts, None
