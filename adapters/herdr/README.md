# Agenda — native Herdr plugin (INC-004)

Herdr hosts the **existing standalone Agenda TUI** (`agenda tui`): one canonical CLI/core/store,
HermesAlarms as the sole reminder scheduler. This directory is a thin adapter — no second UI, no
direct storage access, no duplicated project resolution.

Full documentation (install/update/uninstall from the fork, actions, scopes, keybindings,
configuration, diagnostics, limitations): **[docs/herdr.md](../../docs/herdr.md)**.

## Quick start

```bash
# from the fork only — never zzzubair/hermes-agenda
herdr plugin install oureyes/hermes-agenda/adapters/herdr --yes

herdr plugin action invoke agenda.panel       # compact panel (split pane)
herdr plugin action invoke agenda.dashboard   # full dashboard (new tab)
herdr plugin action invoke agenda.capture     # quick-capture popup
herdr plugin action invoke agenda.workspace   # this workspace's project list
herdr plugin action invoke agenda.close       # close the plugin's panes
herdr plugin action invoke agenda.doctor      # read-only diagnostics
```

Requires Herdr ≥ 0.8.0 (popup placement), the Agenda plugin installed for Hermes (or this repo on
disk), Python 3.10+, and the optional `textual` package for the TUI. Local development:
`herdr plugin link /path/to/hermes-agenda/adapters/herdr`.

Example keybindings and the user config file (`config.example.json` → the plugin config dir printed
by `herdr plugin config-dir agenda`) are documented in [docs/herdr.md](../../docs/herdr.md).
