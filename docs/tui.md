# Agenda TUI (INC-003)

A standalone Terminal User Interface for your personal Agenda tasks — consult, organize and manage
everything from the terminal, **without an AI agent, a Hermes session, or any LLM call**. It works
even when the Hermes gateway is stopped.

The TUI is a thin presentation layer over the **canonical Agenda core**: every read and write goes
through the Agenda CLI's structured JSON interface. It never opens the task storage files itself,
and it never duplicates application logic (validation, ranking, lifecycle, time parsing and view
semantics all live in `core/agenda.py`).

```
Hermes / Telegram ─ Hermes Plugin ─┐
                                   ├─ Agenda Core ─ JSON Storage v2
Other agents ─ Agenda CLI ─────────┘        ▲
                                            │ structured JSON (subprocess, no shell)
                                       Agenda TUI ─ Terminal / (future) Herdr pane
```

- **Stack:** Python 3.9+ and [Textual](https://github.com/Textualize/textual) (optional dependency).
- **Single source of truth:** one canonical core installation, one store, shared with Hermes.
- **Local-first:** no HTTP service, no daemon, no database added for the TUI.

---

## 1. Installation (fork-only)

The TUI is distributed **exclusively** from the fork: **`oureyes/hermes-agenda`**.
Do not install or update it from `zzzubair/hermes-agenda`.

The TUI ships inside the same plugin folder as the core, so there is **no second copy of the core**.
Hermes and the TUI operate on the same installation and the same store.

### 1.1 Install the plugin from the fork

If you already run the Agenda plugin, make sure its installation source is the fork. To install
fresh from the fork into your active Hermes profile:

```bash
# clone the fork into the Hermes plugins directory of the active profile
git clone https://github.com/oureyes/hermes-agenda "$HERMES_HOME/plugins/agenda"
# (with HERMES_HOME unset this is ~/.hermes/plugins/agenda)
hermes plugins enable agenda
hermes gateway restart
```

`hermes plugins install agenda` from the upstream catalog installs the *upstream* plugin; for the
fork's TUI use the fork clone above (or your fork-based install record). Verify the source:

```bash
git -C "$HERMES_HOME/plugins/agenda" remote get-url origin
# must be github.com/oureyes/hermes-agenda (https or ssh)
```

### 1.2 Install the optional TUI dependency

The Hermes plugin and the CLI run on the stdlib alone. The TUI additionally needs **Textual**,
installed into the *same Python that runs `bin/agenda`* (the `python3` on its shebang/PATH):

```bash
python3 -m pip install textual
```

If `python3 -m pip` is externally managed (PEP 668), use a user install or a virtual environment
whose `python3` is the one on PATH:

```bash
python3 -m pip install --user textual
```

Textual is **optional**: without it, `agenda tui` prints an install hint and exits with code 3;
every other command and the Hermes plugin keep working unchanged.

### 1.3 Make `agenda` available

`agenda tui` is a subcommand of the canonical CLI (`bin/agenda`). Put it on PATH, e.g.:

```bash
ln -s "$HERMES_HOME/plugins/agenda/bin/agenda" ~/.local/bin/agenda
```

The TUI resolves the canonical executable automatically (see §6); a PATH symlink is only for your
convenience when typing `agenda tui`.

### 1.4 Verify

```bash
agenda info          # structured store metadata: version, schema 2, storage ok
agenda tui           # launch the dashboard
```

---

## 2. Entry points

All entry points use the **same application and the same UI components**.

```bash
agenda tui                          # full dashboard
agenda tui --compact                # force the compact panel (narrow terminals / future Herdr pane)
agenda tui --capture                # quick capture: one minimal form, exits after saving
agenda tui --view today             # open a specific view
agenda tui --view inbox
agenda tui --view archive
agenda tui --project codewiki       # start filtered to a project (name, path, personal or all)
agenda tui --capture --project codewiki   # quick capture with the project prefilled (editable)
```

`--view` accepts: `overview today inbox upcoming all backlog waiting overdue projects archive`.
Options combine. `agenda tui --help` prints usage.

**Exit codes** (documented for scripting and the future Herdr popup):

| Code | Meaning |
|---|---|
| 0 | normal exit (dashboard quit; quick capture saved **or** cancelled) |
| 1 | startup/runtime error (incompatible core, unreadable store, CLI failure) |
| 2 | bad usage (unknown option/view) |
| 3 | the optional `textual` dependency is missing |

---

## 3. Views

| View | Shows |
|---|---|
| **Overview** | counters (open, P1, today, due today, overdue, waiting, inbox, to-plan) + priority tasks, today's plan, next deadlines, to-classify. Every counter is selectable and jumps to its filtered view. |
| **Today** | active items scheduled / due / up for review **today** (core timezone). The reason is shown per item; an item meeting several conditions appears once. |
| **Inbox** | items in state `inbox`, with quick classification (priority, project, description, state, due, scheduling). |
| **Upcoming** | items with a future scheduled or due time, chronological. A temporal list, not the INC-005 calendar. |
| **All Tasks** | all active items; sort, search, filter, group by priority/project, manual reorder. Default order is the core's (priority, stored rank, created). |
| **Backlog** | derived view: active items with no `when`/`due`/`scheduled`. Not a stored state. Schedule directly from here. |
| **Waiting** | items in state `waiting`, with reason/reference/follow-up where present. No follow-up automation (out of scope). |
| **Overdue** | active items whose `due` **or** `when` is past. A past `scheduled` is **not** overdue. Shows original deadline, elapsed time, priority, state. |
| **Projects** | per project: name, active count, P1 count, overdue count, completed count; plus a "personal" (no project) bucket. Enter navigates to the project's tasks. |
| **Archive** | completed and cancelled items; search, project filter, detail, completion dates, reopen. No permanent deletion of history. |

View semantics are computed by the **core** (`items --view …`, `counts`, and the read-only
`derived` flags on each item), so the TUI never re-implements them.

---

## 4. Keyboard shortcuts

Shortcuts never fire while you are typing in a text field.

| Key | Action |
|---|---|
| `n` | new task |
| `Enter` | open detail (modal in medium/compact; activates counters/projects) |
| `e` | edit |
| `x` | complete |
| `D` | delete (drop) — **asks confirmation** |
| `p` | change priority (P1/P2/P3/none) |
| `t` | change state (inbox/todo/in_progress/waiting/someday) |
| `s` | schedule (due / scheduled / when / review / duration) |
| `z` | snooze (hide until a time; no state change) |
| `a` | assign project |
| `R` | reopen (in Archive) |
| `/` | search |
| `f` | filters & sorting |
| `c` | clear all filters |
| `o` | cycle sort (priority → due → scheduled → created → updated → title) |
| `g` | group All Tasks (none → priority → project) |
| `j` / `k` | move down / up (list, sidebar or compact nav) |
| `Alt+Up` / `Alt+Down` | move within the same priority (stored rank) |
| `O` | open a URL reference in the browser (explicit action) |
| `d` | toggle the detail panel |
| `r` | refresh now |
| `Tab` | change focus |
| `Esc` | close dialog / clear search / go back |
| `,` | settings |
| `?` | help (full shortcut list) |
| `q` | quit |
| `1`…`9`, `0` | Overview Today Inbox Upcoming All Backlog Waiting Overdue Projects Archive |

The footer shows the shortcuts available in the current screen.

---

## 5. Task management

- **Create** (`n`): only the title is required; everything else uses core defaults (state `inbox`).
  The form validates presence and shows the CLI's validation errors verbatim — it does not duplicate
  the core's rules.
- **Edit** (`e`): every attribute the core's public operations support. Only **changed** fields are
  sent, so untouched attributes are never modified. Cleared optional fields send `none`.
- **Quick operations** from the list: complete, priority, state, project, schedule, snooze (via the
  CLI), reopen. Delete asks confirmation.
- **Priority & ranking** (`p`, `Alt+Up/Down`): priority is only ever set/cleared by hand; reordering
  uses the core's `move` operation and **persists the rank** in storage (never a visual-only order).
  Reordering is available in priority sort without grouping.
- **Scheduling** (`s`): `due`, `scheduled` (date+time), `when`, `review`, `duration` — each
  independent; changing one never alters the others. Times use the core's parser (`today`,
  `tomorrow`, `this week`, `next week`, `+2h`, `14:30`, `2026-12-20`, `2026-12-20 14:30`; `none`
  clears). Day/week/month calendars, overlap detection and visual time blocking are **INC-005**.
- **Detail** shows every core attribute (id, uid, rev, title, description, context, state, priority,
  rank, project, owner, tags, refs, due, scheduled, when, review, duration, snooze, reminder, created,
  updated, history, outcome). Empty attributes show `—`. URL refs open only via the explicit `O` action.
- **Reminders** (`remind_at`) are consultable in the detail. Alarms can only be *set* inside Hermes;
  the TUI passes the field through and surfaces the core's note. Existing reminders are preserved.

Colors are semantic (P1 red, P2 yellow, P3 neutral; overdue red, in-progress blue, waiting yellow,
done green, inbox neutral) but **never the only signal**: priorities keep their `P1/P2/P3` text,
states their names, overdue a `!` marker, reminders `⏰`, snooze `💤`. Readable on monochrome terminals.

---

## 6. CLI client and core compatibility

`tui/cli_client.py` is the only door to the core:

- **Canonical executable resolution:** configured `cli_path` → `$AGENDA_CLI` → the `bin/agenda`
  next to the TUI (the same installation the plugin uses) → `agenda` on PATH.
- **Execution:** one `asyncio` subprocess per call, **argv list, never a shell string** — user input
  is never interpolated into a command. Calls are async and never block rendering.
- **Parsing / errors / timeouts:** parses the JSON envelope; maps exit codes and error prefixes to
  typed errors (`tool`, `conflict`, `usage`, `store`, `timeout`, `protocol`, `missing`, `incompatible`);
  per-call timeout; cancelled calls kill the child (no orphans).
- **Startup validation** (`agenda info`): core present, version ≥ 1.3.0, storage schema 2, store
  readable through the core, Textual importable. On incompatibility it prints a diagnostic and exits
  1 — it never modifies, rebuilds or converts the store.

### Structured CLI contract (added in INC-003, in the core/CLI — not the TUI)

| Command | Result |
|---|---|
| `agenda items [--project P] [--view V] [--state S] [--priority P1\|P2\|P3\|none] [--tag T] [--query Q] [--sort K] [--desc]` | `{"ok","action","items":[…]}`; each item carries storage fields + read-only `derived` flags |
| `agenda records [--project P] [--query Q] [--status done\|dropped]` | `{"ok","action","records":[…]}` (archive + pending closes) |
| `agenda counts [--project P]` | per-view totals, P1, due-today, archive totals, per-project breakdown |
| `agenda info` | `version, schema, store, storage, stamp, open, archived` (read-only; never creates the store) |
| `agenda --json <write>` | the usual `{"ok","action","result"\|"error"}` **plus the committed `item`** (with its new `rev`) |

These commands always emit JSON. Plain-text tool results and exit codes for existing commands are
unchanged, so Hermes and the other agents are unaffected.

---

## 7. Live refresh and concurrency

- **Automatic refresh:** a light poll of `agenda info` compares a cheap store **stamp** (file stat
  fingerprint, computed by the core). When it changes — e.g. Hermes saved a task from Telegram — the
  current view refetches. Target: visible within ~2 s under normal conditions. The interval is
  configurable (`refresh_interval`, default 1.0 s; `0` = manual `r` only). No direct storage reads.
- **State preservation:** refresh keeps the view, filters, sorting, scroll position (where possible),
  the selected task **by persistent id**, and any open forms/unsaved input. If the selected task is
  completed/deleted elsewhere, selection moves to the nearest position predictably.
- **Concurrent editing:** every stored mutation bumps the item's `rev` and `updated`. Writes from the
  TUI carry the `rev` they read. If the item changed elsewhere, the core **atomically refuses** the
  write (`error: conflict`) — nothing is overwritten. The TUI shows a conflict dialog, preserves your
  input, and offers: **Load latest**, **Overwrite with mine** (an explicit, reviewed choice), or
  **Keep editing**. Quick operations notify and refresh on conflict. Resolution is backed by the
  core's atomic guard, not just UI checks.

---

## 8. Compact mode and responsive layout

Three layout modes adapt automatically to terminal width:

| Mode | Width | Layout |
|---|---|---|
| Full | ≥ 120 cols | sidebar + list + detail panel |
| Medium | 80–119 cols | sidebar + list; detail on request (modal) |
| Compact | < 80 cols | list + synthetic tab navigation; detail via modal |

`--compact` forces compact at any width; the `layout` setting can force any mode. Resizing never
loses data, closes the app, or interrupts open forms. Compact is **fully writable** (all CRUD,
search, filters) — it is the entry point intended for the future native Herdr pane.

---

## 9. Configuration

TUI preferences live in a **separate file from the task storage**, following the project's convention:

```
$AGENDA_TUI_CONFIG  →  else $HERMES_HOME/agenda-tui.json  →  else ~/.hermes/agenda-tui.json
```

Edit them in-app with `,` (Settings). Keys:

| Key | Default | Meaning |
|---|---|---|
| `cli_path` | `""` (auto) | canonical Agenda executable |
| `default_view` | `overview` | view opened at startup |
| `layout` | `auto` | `auto`/`full`/`medium`/`compact` |
| `refresh_interval` | `1.0` | seconds; `0` disables auto refresh |
| `default_sort` | `priority` | initial sort key |
| `theme` | `agenda-dark` | `agenda-dark` / `agenda-light` |
| `detail_visible` | `true` | detail panel in full layout |
| `date_format` | `%a %d %b %H:%M` | visual date format (strftime) |

Loading never creates or repairs the file; a corrupt file warns and falls back to defaults without
overwriting. Saving is explicit and atomic, and preserves unknown keys. **Updates never rewrite your
preferences.** This file does not duplicate Hermes plugin settings.

---

## 10. Updating (fork-only) and uninstalling

### Update

```bash
hermes plugins update agenda      # updates the plugin FILES (core, CLI and tui/) from its recorded source
hermes gateway restart
python3 -m pip install --upgrade textual   # the optional TUI dependency, separately
```

**Verified behavior (FR-003-034):** `hermes plugins update` performs a `git pull` (or re-clone from
the recorded install source) of the plugin folder. It updates the TUI **code** (`tui/`) together with
the core, but it does **not** install or upgrade Python packages. The Hermes plugin manager must not
be assumed to install new Python dependencies — so **Textual must be installed/upgraded separately**
with `pip` into the Python that runs `bin/agenda`. The plugin declares no required Python dependency,
keeping Textual optional.

Make sure the plugin's install source is the fork before updating:

```bash
git -C "$HERMES_HOME/plugins/agenda" remote get-url origin   # → oureyes/hermes-agenda
```

If the plugin was installed from the upstream catalog, re-point it to the fork (re-clone from
`oureyes/hermes-agenda` as in §1.1) so updates come from the fork only.

Your `agenda-tui.json` preferences and your task store are untouched by updates.

### Uninstall

```bash
# remove the TUI dependency (optional; the plugin keeps working without it)
python3 -m pip uninstall textual
# remove the PATH symlink if you created one
rm -f ~/.local/bin/agenda
# to remove the whole plugin (core + TUI):
hermes plugins disable agenda
rm -rf "$HERMES_HOME/plugins/agenda"
```

Uninstalling the TUI dependency never affects Hermes or the stored tasks.

---

## 11. Testing

```bash
python3 -m pip install textual                 # optional, for the UI tests
python3 -m unittest discover -v -s tests -t .  # full suite
```

- **Unit:** CLI client (real core + fake executables for timeout/protocol/missing), JSON parsing,
  error kinds, config, UI state, formatting, entry parsing, form validation.
- **TUI (Textual Pilot):** navigation, shortcuts, create/edit/complete/reopen, priority, persisted
  ranking, search, filters, quick capture, responsive layout, resize, error handling, conflicts.
- **Integration:** CLI→TUI and TUI→CLI consistency, concurrent edit, live refresh, JSON v2
  preservation, legacy migration, operation without a Hermes gateway.
- **Core/CLI contract:** revisions and conflict guards, structured reads, `handle_full`, v2 compat.

Every automated test uses an **isolated temporary store** (`AGENDA_DIR`/`HERMES_HOME` in a temp dir) —
never personal task data. Without Textual installed, the UI tests skip and the rest pass, proving the
dependency is optional. CI runs the full matrix (ubuntu/macos × Python 3.10/3.13) plus a stdlib-only job.

Smoke-test evidence (headless screenshots, a standalone PTY run, and the guarded Herdr-lab pane run)
is recorded in `docs/tui-smoke.md`.

---

## 12. Limitations (residual)

- Calendar views (day/week/month), overlap detection and visual time blocking are **INC-005**.
- No new reminder dispatcher, local/desktop notifications, recurring tasks, follow-up automation,
  daily briefing/weekly review, external calendars, Pi-specific integration, web dashboard, SQLite
  migration or multi-host sync (all out of scope for INC-003).
- Alarms (`remind_at`) can only be *set* inside Hermes; the TUI shows existing reminders and passes
  edits through with the core's note.
- The native Herdr plugin, manifest, global shortcuts, automatic pane management and workspace
  detection are **INC-004** — shipped in `adapters/herdr/` ([docs/herdr.md](herdr.md)); the TUI
  itself is unchanged and remains usable standalone.
- Archive filtering supports search + project (per FR-003-013); the open-state filters apply to open
  views. Date-window filters select on core-derived flags.
- On macOS, Python's asyncio may print a benign `InvalidStateError` from subprocess transport cleanup
  at interpreter shutdown; it does not affect behavior or exit codes.

---

## 13. Technical handoff for INC-004 (native Herdr pane)

**Status: implemented.** INC-004 shipped as `adapters/herdr/` — see [docs/herdr.md](herdr.md).
The handoff below is kept as the design record of what INC-003 left ready for it.

INC-003 deliberately stops at a standalone TUI. What INC-004 can build on:

- **Entry points ready for a pane:** `agenda tui --compact` is the intended pane entry point (fully
  writable, synthetic navigation, detail via modal). `agenda tui --capture` is a self-contained popup
  candidate: it exits 0 after save/cancel and 1 on error, with documented codes (§2).
- **Canonical CLI resolution** (§6) already works from any cwd; a Herdr plugin can launch
  `bin/agenda tui --compact` from the single canonical installation. No second core copy is needed.
- **Structured contract** (§6) is stable and versioned (`info.version`, `info.schema`); a pane can
  reuse `items/records/counts/info` and the `rev` conflict guard.
- **Isolation for Herdr smoke tests:** INC-003 used only the generated named isolated Herdr lab and
  its guarded helper (`fm-herdr-lab.sh`), never the fleet/captain session. INC-004 should keep that
  contract for any lifecycle behavior.
- **Not done here (INC-004 scope):** `herdr-plugin.toml` manifest, native plugin registration, global
  shortcuts, automatic pane management, workspace detection.

Do not proceed to INC-004 before the TUI is validated. (Validated by `docs/tui-smoke.md` and the
INC-004 preflight; INC-004 is now shipped.)