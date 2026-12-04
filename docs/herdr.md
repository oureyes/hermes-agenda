# Agenda in Herdr — the native plugin (INC-004)

`adapters/herdr/` hosts the **existing standalone Agenda TUI** (INC-003) inside
[Herdr](https://herdr.dev) panes. Herdr is only the host: installation, keybindings, panes,
invocation context and logs. There is **one canonical Agenda CLI/core/store** and **HermesAlarms
remains the sole reminder scheduler** — the adapter adds no second UI, no direct JSON storage
access, no project-resolution copy and no reminder logic.

```text
Herdr (host)                          Agenda (canonical, unchanged)
────────────                          ─────────────────────────────
herdr-plugin.toml  ── actions ──►  adapters/herdr/agenda.py
                                     │  open-or-focus / close / doctor via the Herdr CLI
                                     └─ pane entrypoints exec ► bin/agenda tui …
                                                                  │  (Textual TUI, INC-003)
                                                                  └─ structured JSON ► core/agenda.py ► store
```

Every Agenda read/write goes through the canonical CLI (`agenda tui`, and read-only `agenda info`
for diagnostics). The adapter itself never opens the task storage files.

---

## 1. Requirements and minimum Herdr version

| Requirement | Value | Why |
|---|---|---|
| Herdr | **≥ 0.8.0** (verified on 0.9.5) | the quick-capture **popup** placement (`plugin pane open --placement popup --width --height`) was introduced in 0.8.0; 0.7.x only supports overlay/split/tab/zoomed. Everything else used (actions, panes, `--env/--cwd/--workspace/--target-pane/--focus`, `plugin pane focus/close`, `plugin config-dir`, state dir, context JSON, `plugin_action` keybindings) is documented since 0.7.0. |
| OS | Linux, macOS | the Agenda core's requirement (Windows: run the agent in WSL). Declared as `platforms = ["linux", "macos"]`. |
| Python | 3.10+ on PATH as `python3` | the adapter and core are stdlib-only |
| Agenda | this repo installed for Hermes (`hermes plugins install agenda` from the fork) **or** a checkout on disk | the adapter resolves the canonical CLI (§5) |
| Textual | optional, installed into the Python that runs the CLI | the TUI dependency; without it `agenda tui` exits 3 with an install hint |

The manifest declares `min_herdr_version = "0.8.0"`; Herdr refuses to link/install a plugin whose
minimum is newer than the running binary.

## 2. Install (fork-only)

**`oureyes/hermes-agenda` is the sole publication source.** Never install or update from
`zzzubair/hermes-agenda`.

```bash
herdr plugin install oureyes/hermes-agenda/adapters/herdr --yes
# pin a revision if you want one:
herdr plugin install oureyes/hermes-agenda/adapters/herdr --ref <tag-or-sha> --yes
```

`plugin install` clones the repository with git, validates `adapters/herdr/herdr-plugin.toml`,
and registers the plugin in a Herdr-managed checkout. No build commands are declared: the adapter
is stdlib-only Python and needs no toolchain. Registration and enabled state are **global to your
user** (available in every Herdr session). The manifest declares **no startup or event hooks**, so
the plugin is inert until you invoke an action — installing it changes nothing about your running
sessions and never touches Herdr's `config.toml`.

Verify:

```bash
herdr plugin list --plugin agenda
herdr plugin action list --plugin agenda
herdr plugin action invoke agenda.doctor     # read-only diagnostics (§8)
```

### Local development (link)

```bash
herdr plugin link /path/to/hermes-agenda/adapters/herdr
# … edit, invoke actions …
herdr plugin unlink agenda        # unregisters; files stay
```

Installing over a locally linked plugin is refused by Herdr; unlink first.

## 3. Actions and entrypoints

Invoke from the Herdr action palette, a keybinding (§6), or the CLI:

```bash
herdr plugin action invoke agenda.<action>
```

| Action | What it does | Agenda command run in the pane |
|---|---|---|
| `panel` | open-or-focus **one global compact panel** (split pane by default) | `agenda tui --compact --project all` |
| `dashboard` | open-or-focus **one global full dashboard** (new tab by default) | `agenda tui --project all` |
| `capture` | **quick-capture popup** (session-modal; closes when the form exits); project prefilled from the workspace context when available, else the TUI's `personal` default | `agenda tui --capture [--project <workspace path>]` |
| `workspace` | open-or-focus **one compact panel per workspace**, scoped to that workspace's project | `agenda tui --compact --project <workspace path>` |
| `close` | close the plugin's live panes (tracked + verified-owned); never touches other panes | — |
| `doctor` | read-only diagnostics, printed to the plugin log | read-only `agenda info` |

Action reports land in the plugin command log:

```bash
herdr plugin log list --plugin agenda --limit 10
```

Pane entrypoints (`herdr plugin pane open --plugin agenda --entrypoint <panel|dashboard|workspace|
capture>`) are also usable directly; the actions add duplicate-safe open-or-focus (§4) and context
resolution on top.

### Scopes and context resolution

- **Global** (`panel`, `dashboard`): `--project all` by default — every project plus personal.
  Change with `global_project` in the user config (§7); any value the CLI accepts works
  (name, path, `personal`, `all`).
- **Workspace** (`workspace`, and `capture`'s prefill): the adapter reads Herdr's invocation
  context (`HERDR_PLUGIN_CONTEXT_JSON`) and takes the first available of
  `worktree.checkout_path` → `workspace_cwd` → `focused_pane_cwd`. The path is passed **verbatim**
  to `--project`; the **core** resolves it to the git-remote-keyed project (or folder, or personal
  for `$HOME`/`/`). The adapter does not re-implement that algorithm.
- `workspace` invoked without any workspace context reports an error and suggests `agenda.panel`.
  A directly opened `workspace` pane without context falls back to `personal` (with a note).
- The TUI itself is unchanged: views, CRUD, filters, live refresh, conflict handling and settings
  are exactly `docs/tui.md`.

## 4. Duplicate-safe open-or-focus and adapter state

`panel` and `dashboard` keep **one** live pane each; `workspace` keeps one **per workspace**.
On every open request the adapter:

1. checks its tracked pane for that scope (`herdr pane get`) — alive → `herdr plugin pane focus`;
2. otherwise recovers a moved/untracked pane: candidates by pane title / `AGENDA` terminal title
   from `herdr api snapshot`, **verified** via `herdr pane process-info` (the foreground process
   must really be the Agenda CLI running `tui` with a matching view) → adopt + focus;
3. otherwise opens one new pane (`herdr plugin pane open`) and records the returned pane id.

Runtime state is **adapter-only**, in Herdr's plugin state directory:

```text
$HERDR_PLUGIN_STATE_DIR/panes.json     {"version":1,"panes":{"panel":{pane_id,…},…}}
```

Atomic writes (tmp + replace); a corrupt file degrades to empty with a warning. It contains pane
ids and scopes only — **no task data**. The capture popup is transient (no pane id, nothing
tracked); Herdr's session-modal semantics prevent a second popup (`ui_busy` is reported).

`close` closes tracked live panes plus verified-owned recovered panes, and prunes stale entries.
It never closes a pane it cannot verify as this plugin's Agenda TUI.

Plugin panes close when the TUI exits (`q`, or capture save/cancel) — verified in the smoke. The
next invoke opens a fresh pane; nothing is left behind.

## 5. Canonical CLI resolution and the Textual venv

The adapter resolves the Agenda executable with the same chain as the TUI (`docs/tui.md` §6),
extended with the persistent launcher and the Hermes installation:

1. `cli_path` from the user config (§7)
2. `$AGENDA_CLI`
3. the repo's `bin/agenda` next to the adapter (`<plugin root>/../../bin/agenda` — the same
   checkout, for both linked and GitHub-managed installs)
4. `agenda` on PATH (the persistent launcher `~/.local/bin/agenda`, which delegates to the
   Hermes-installed plugin CLI)
5. `${HERMES_HOME:-~/.hermes}/plugins/agenda/bin/agenda`

For TUI pane entrypoints the adapter prepends the **permanent Textual venv**
(`$AGENDA_VENV`, else `~/.local/share/agenda/venv`) to `PATH` when it exists — exactly the
launcher's convention — so the CLI's `env python3` shebang picks the interpreter that has
Textual. All calls are argv lists; user input is never interpolated into a shell command.

## 6. Keybindings (user opt-in)

The plugin **never edits Herdr's global configuration**. To bind keys, add to your
`~/.config/herdr/config.toml` yourself:

```toml
[[keys.command]]
key = "prefix+a"
type = "plugin_action"
command = "agenda.panel"
description = "Agenda compact panel"

[[keys.command]]
key = "prefix+shift+a"
type = "plugin_action"
command = "agenda.dashboard"
description = "Agenda dashboard"

[[keys.command]]
key = "prefix+c"
type = "plugin_action"
command = "agenda.capture"
description = "Agenda quick capture"

[[keys.command]]
key = "prefix+w"
type = "plugin_action"
command = "agenda.workspace"
description = "Agenda: this workspace's list"
```

Choose keys that do not collide with your existing bindings (`prefix+c`/`prefix+w` are Herdr
defaults for new tab / workspace picker — pick free chords). Reload with Herdr's normal
`reload_config` action after editing.

## 7. User configuration

User-editable settings live in the plugin **config** directory (separate from the managed
checkout and from the task store):

```bash
herdr plugin config-dir agenda        # prints the directory (created on demand)
# copy adapters/herdr/config.example.json there as config.json and edit
```

| Key | Default | Meaning |
|---|---|---|
| `cli_path` | `""` (auto) | explicit canonical Agenda executable |
| `global_project` | `"all"` | scope of the global panel/dashboard (name, path, `personal`, `all`) |
| `panel_placement` | `"split"` | `split`/`tab`/`zoomed`/`overlay` for the compact panel |
| `dashboard_placement` | `"tab"` | `tab`/`zoomed`/`split`/`overlay` for the dashboard |
| `split_direction` | `"right"` | `right`/`down` for split placements |
| `capture_width` | `"70%"` | popup width (cells or percent) |
| `capture_height` | `"60%"` | popup height (cells or percent) |

Loading never creates or overwrites the file; invalid values fall back to defaults; a corrupt file
warns and is left untouched. TUI preferences remain the TUI's own file (`docs/tui.md` §9) — the
adapter does not duplicate them.

## 8. Diagnostics (`agenda.doctor`)

Read-only; never modifies the store, your config, or Herdr configuration:

- Herdr binary/version and server reachability; plugin registration + manifest warnings
- Python version; resolved canonical CLI; `agenda info` (core version ≥ 1.3.0, schema 2, storage)
- the effective store path (so `AGENDA_DIR` isolation is visible)
- Textual availability in the permanent venv (or current python)
- config/state directory presence and writability; tracked pane liveness

```bash
herdr plugin action invoke agenda.doctor
herdr plugin log list --plugin agenda --limit 3     # the report is the action's stdout
```

Exit 0 = PASS, 1 = a critical check failed; warnings alone do not fail.

## 9. Update (fork-only)

```bash
herdr plugin update oureyes/hermes-agenda/adapters/herdr --yes
# or update every GitHub-managed plugin:
herdr plugin update --yes
```

`plugin update` re-fetches the ref recorded at install, skips unchanged commits, and keeps running
panes on their original files; new invocations use the new installation. **Update the Agenda
plugin itself separately** (`hermes plugins update agenda`, `docs/tui.md` §10) — the Herdr adapter
contains no core copy; and Textual separately (`python3 -m pip install --upgrade textual` into the
venv). Your config, state and task store are untouched.

Verify the source before updating: `herdr plugin list --plugin agenda --json` shows the GitHub
origin (`oureyes/hermes-agenda`).

## 10. Uninstall

```bash
herdr plugin action invoke agenda.close     # close the plugin's panes first
herdr plugin uninstall oureyes/hermes-agenda/adapters/herdr
# locally linked instead? herdr plugin unlink agenda
```

Uninstall unregisters the plugin; Herdr retains installation files until running processes finish
and cleans obsolete managed installations later. Your **config and state directories are
preserved** — remove them manually if you want a clean slate:

```bash
rm -rf "$(herdr plugin config-dir agenda)"   # prints the dir; remove it yourself
# state dir: $HERDR_PLUGIN_STATE_DIR (shown by agenda.doctor), e.g. under ~/.local/state/herdr/…
```

The Agenda plugin, the TUI, the store and HermesAlarms are unaffected. Remove any keybindings you
added (§6) from your `config.toml` yourself.

## 11. Safety and isolation

- One store: the adapter inherits `AGENDA_DIR`/`HERMES_HOME` exactly like any Agenda client; it
  never reads or writes storage files directly.
- Reminders: unchanged — only Hermes sets alarms; the TUI shows them and the core cancels them on
  close (`docs/tui.md` §12). The adapter schedules nothing.
- No global Herdr configuration changes: keybindings are documented examples you opt into.
- No startup/event hooks: installing the plugin runs nothing automatically.
- Tests and smoke runs use an explicit temporary `AGENDA_DIR` on **every** CLI/TUI invocation and
  the guarded named Herdr lab (`fm-herdr-lab.sh`), never the live fleet session.

## 12. Limitations (residual)

- Popup capture is session-modal: while Settings/Copy mode/another popup is open, `capture`
  reports `ui_busy` — close the modal and retry.
- Recovery after a pane **rename** is best-effort: a renamed pane is still found when its terminal
  title starts with `AGENDA` and its foreground process verifies; a pane whose title *and* process
  no longer look like Agenda is treated as foreign and never closed.
- Calendar views, overlap detection and visual time blocking remain **INC-005**; Pi-specific
  integration and the rest of the roadmap remain out of scope (no INC-005/INC-006 work here).
- Windows is not a declared platform (WSL per the core's requirement).
- Live Telegram → Hermes → store roundtrips and multi-client focus races are not exercised by the
  automated suite; see the smoke evidence for what was verified on macOS.

Smoke evidence: `docs/herdr-smoke.md`.
