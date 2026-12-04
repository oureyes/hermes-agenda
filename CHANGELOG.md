# Changelog

All notable changes to this project are documented here. This fork (`oureyes/hermes-agenda`) is the
sole publication source for the Agenda TUI (INC-003) and later increments.

## [1.4.0] — INC-004: native Herdr plugin

### Added
- **Native Herdr plugin** (`adapters/herdr/`): `herdr-plugin.toml` manifest (id `agenda`,
  `min_herdr_version = "0.8.0"` — the popup placement the quick capture needs, verified on
  Herdr 0.9.5) plus a stdlib-only Python adapter. Herdr is only the host: every Agenda operation
  goes through the canonical CLI and the existing standalone TUI; one core, one store,
  HermesAlarms unchanged as the sole reminder scheduler. No second UI, no direct storage access,
  no duplicated project resolution, no startup/event hooks (inert until invoked).
- Actions: `panel` (global compact panel), `dashboard` (global full dashboard), `capture`
  (quick-capture popup, project prefilled from the workspace context), `workspace` (compact panel
  scoped to the workspace's project via the core's `--project` resolution), `close` (the plugin's
  panes only), `doctor` (read-only diagnostics). Pane entrypoints exec `agenda tui …`.
- Duplicate-safe open-or-focus: tracked pane liveness, verified recovery after pane moves/state
  loss (title + foreground-process check), one pane per scope; adapter-only runtime state in
  `HERDR_PLUGIN_STATE_DIR/panes.json` (atomic writes, no task data).
- User config in `HERDR_PLUGIN_CONFIG_DIR/config.json` (`config.example.json`): cli_path,
  global_project, panel/dashboard placement, split direction, popup size; validated, never
  auto-created or overwritten. Example `plugin_action` keybindings documented (user opt-in; the
  plugin never edits Herdr's global configuration).
- Canonical CLI resolution mirrors the TUI chain plus the persistent launcher and the Hermes
  install; the permanent Textual venv is prepended to PATH for TUI execs (the launcher convention).
- Documentation: `docs/herdr.md` (install/update/uninstall fork-only, actions, scopes, keybindings,
  config, diagnostics, limitations), `adapters/herdr/README.md`, `docs/herdr-smoke.md` (macOS smoke
  evidence from the guarded named Herdr lab).
- Tests: `tests/herdr/` — 61 unit/integration tests (fake Herdr executable with recorded argv, real
  CLI against an explicit temporary `AGENDA_DIR`, pane-exec delegation, open-or-focus/close
  lifecycle, manifest contract). Full suite: 275 tests with Textual, 232 + 2 module skips without.

### Changed
- Version bumped to 1.4.0 across plugin manifests and the core.
- `docs/tui.md` §12–13: the INC-004 handoff now points at the shipped adapter.

### Fixed
- **TUI crash on filesystem-path project scopes** (found by the Herdr workspace smoke; the
  preflight's parser-only `--project <path>` gap): the dashboard header rendered `[/tmp/…]` as
  Rich markup (a closing tag) and raised `MarkupError`. Header/chips and the settings/form error
  lines now render as literal `Text`; regression test covers full + compact layouts.
- Herdr manifest commands are cwd-independent (`HERDR_PLUGIN_ROOT`), so `plugin pane open --cwd`
  no longer breaks pane entrypoints.

### Preserved (no regressions)
- The TUI, core, CLI contract, JSON v2 storage, Hermes adapter and HermesAlarms are untouched;
  all 214 pre-existing tests still pass. Textual stays optional.

## [1.3.0] — INC-003: Agenda Standalone TUI

### Added
- **Standalone Textual TUI** (`agenda tui`): full dashboard with header, sidebar, task list, detail
  panel and contextual footer. No AI agent, Hermes session or LLM call required; works with the
  Hermes gateway stopped.
- Entry points: `--compact`, `--capture`, `--view {overview,today,inbox,upcoming,all,backlog,waiting,
  overdue,projects,archive}`, `--project P` (combinable). One application and one component set.
- Views: Overview (selectable counters + sections), Today, Inbox, Upcoming, All Tasks, Backlog,
  Waiting, Overdue, Projects (per-project counts + personal bucket), Archive (search, reopen).
- Task management UI: create (title-only), edit (changed fields only), complete, delete (with
  confirmation), priority, state, project assignment, scheduling, reopen; persisted manual ranking
  (`Alt+Up/Down`) via the core's `move`.
- Essential scheduling: independent `due`, `scheduled`, `when`, `review`, `duration`.
- Search and combinable filters (priority, state, project, tag, due/scheduled windows, search),
  sorting (priority/due/scheduled/created/updated/title), grouping, clear-all.
- Quick capture mode: minimal form, focus on title, prefilled editable project, exits 0 after
  save/cancel, keeps the form open on error.
- Responsive layout (full ≥120 / medium ≥80 / compact <80 columns), forced `--compact`, resize-safe;
  compact is fully writable and is the intended future Herdr pane entry point.
- Live refresh by polling the core's `info` stamp (configurable interval, ~2 s target); preserves
  view, filters, sort, scroll, selection by id, and open forms.
- Concurrent-edit detection via the core's revision guard; conflict dialog preserves user input and
  offers load-latest / explicit-overwrite / keep-editing.
- TUI settings in a separate file (`$AGENDA_TUI_CONFIG` → `$HERMES_HOME/agenda-tui.json`):
  cli_path, default_view, layout, refresh_interval, default_sort, theme, detail_visible, date_format.
  Two themes (agenda-dark/light); semantic colors with text markers (monochrome-safe).
- **Core/CLI contract additions (in the shared core, not the TUI):**
  - Structured reads: `agenda items`, `agenda records`, `agenda counts`, `agenda info` (always JSON).
  - Per-item `rev` (bumped on every stored mutation) and `updated` timestamp; optional `rev` guard on
    edit/state/done/drop/snooze/move/reopen returns `error: conflict` and changes nothing on mismatch.
  - `--json` writes now also return the committed `item` (with its new `rev`) via `core.handle_full`.
  - Read-only `derived` flags and core view predicates (today/upcoming/overdue/backlog) so clients
    never re-implement view semantics.
- Documentation: `docs/tui.md` (features, shortcuts, fork-only install/update/uninstall, config,
  CLI contract, limitations, INC-004 handoff), `docs/tui-smoke.md` (smoke evidence).
- Tests: CLI client, config/state/format/entry units, Textual Pilot UI tests, integration tests
  (CLI↔TUI, concurrency, live refresh, JSON v2 preservation, legacy migration, no-gateway), and
  core/CLI contract tests. CI installs the optional Textual dependency and adds a stdlib-only job.

### Changed
- Version bumped to 1.3.0 across plugin manifests; `plugin.json` repository/homepage point to the
  fork (`oureyes/hermes-agenda`), the sole publication source.
- CI discovery command standardized to `python -m unittest discover -s tests -t .`.

### Preserved (no regressions)
- JSON storage **v2** envelope unchanged (`rev`/`updated` are optional item fields; old readers ignore
  them). Legacy migration and backups intact.
- **HermesAlarms** and the Hermes adapter untouched; plain-text tool results and exit codes unchanged.
- Textual is **optional**: the plugin and every non-TUI command run on the stdlib alone; `agenda tui`
  exits 3 with an install hint when Textual is absent.
- All 96 pre-existing tests still pass.

## [1.2.0] — INC-002: personal task management on the shared core
- Lifecycle states, optional manual priorities, stored manual ranking (`move`), `description`,
  `tags`, `refs`, independent time fields (`due`, `scheduled`, `duration`, `review`), derived backlog
  view, `reopen` with id and history. Title-only capture to the inbox.

## [1.1.0] — one shared core
- One agenda core installed through each agent's own plugin manager (Hermes, Claude Code, Codex,
  Copilot, Antigravity, OpenCode, Pi, Cursor, Kiro); store locking; v2 store migration; alarm
  cancellation across profiles.

## [1.0.0] — initial plugin
- Hermes agenda tool: add/done/drop/snooze/edit/list/search, per-turn due list, archive, reminders.

[1.3.0]: https://github.com/oureyes/hermes-agenda