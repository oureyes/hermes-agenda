# INC-004 Herdr plugin — macOS smoke evidence

**Date:** 2026-12-04 · **Host:** macOS (arm64), Herdr **0.9.5** (`/opt/homebrew/bin/herdr`),
Python 3.15.2, Textual **8.2.8** in the permanent venv `~/.local/share/agenda/venv`.
**Code:** branch `fm/ha-prd-inc004-herdr-s1` (commit `4bafcbe`), worktree
`/Users/ema/.treehouse/hermes-agenda-ab0f06/1/hermes-agenda`.

All Herdr lifecycle work used **only** the generated named lab sessions and the guarded helper
`firstmate/bin/fm-herdr-lab.sh` (`provision` / `run` / `viewer` / `teardown`), never the live
`default` fleet session; every teardown re-verified the fleet-state tripwire (**intact** in both
runs). Every Agenda CLI/TUI invocation — including read-only listings and the doctor probe —
carried an explicit temporary `AGENDA_DIR` (plus temp `HERMES_HOME` and `AGENDA_TUI_CONFIG`).
**The real personal store was never read or written.** No global Herdr configuration was modified;
the plugin was unlinked/uninstalled at the end of each run (registration is user-global on 0.9.5,
and the manifest declares no startup/event hooks, so it is inert until invoked).

Scripts and full logs: `firstmate/data/ha-prd-inc004-herdr-s1/`
(`smoke-link.sh` / `smoke-link.log`, `smoke-install.sh` / `smoke-install.log`).

---

## 1. Automated suite (canonical command)

`python -m unittest discover -s tests -t .`

| Interpreter | Result |
|---|---|
| venv Python 3.15.2 + Textual 8.2.8 | **278 tests — OK** (214 pre-existing + 63 Herdr adapter + 1 new TUI path-scope regression) |
| system Python 3.15.2, no Textual | **234 tests — OK, 2 module skips** (the Textual-gated UI modules) |

The Herdr tests use a fake `herdr` executable (argv recorded, scripted responses mirroring the
real 0.9.5 response shapes) and the **real** `bin/agenda` against temporary stores; no real Herdr
session is needed. They cover context/scope resolution, the CLI resolution chain, config/state
handling, open-or-focus/close decisions, ownership verification, pane-exec delegation (argv/env),
the manifest contract, and a regression test launching the manifest command from a foreign cwd.

## 2. Link smoke (worktree adapter) — ALL-PASS, 30 checks

Lab `fm-lab-ha-prd-inc004-he-94285-22617`, temp base `/private/tmp/agenda-herdr-smoke.8yrWFO`.
Seeded temp store: 1 personal item, 1 named-project item, 1 item in a temp git repo
(`git@github.com:example/wsrepo.git`). `herdr plugin link <worktree>/adapters/herdr`.

| Check | Result |
|---|---|
| 6 actions registered (`plugin action list`) | ✅ |
| `doctor` report: herdr 0.9.5 reachable, plugin enabled, core 1.4.0 schema 2 storage ok, store = temp `AGENDA_DIR`, textual 8.2.8 in permanent venv, config/state dirs | ✅ PASS (read-only) |
| `panel` opens a split pane; renders `📋 AGENDA`, compact tab strip, `filters: project:all`, all 3 seeded items | ✅ |
| second `panel` invoke → `"result": "focused"`, **no duplicate pane** | ✅ |
| `dashboard` opens a tab; full layout (sidebar views + detail sections) | ✅ |
| second `dashboard` invoke → focused | ✅ |
| `workspace` from a repo-cwd workspace: header/chips show the literal path scope; **only** the repo item listed (personal + named-project items absent) | ✅ |
| second `workspace` invoke → focused (per-workspace scope key) | ✅ |
| `close` → all three plugin panes closed (`pane get` → not found), state pruned | ✅ |
| `capture` popup opens (viewer attached); process is `agenda tui --capture`; process env carries temp `AGENDA_DIR` **and** `AGENDA_HERDR_PROJECT=<repo>` (workspace prefill) | ✅ |
| popup closes when its process exits; re-open succeeds (no `ui_busy`) | ✅ |
| capture entrypoint opened with the documented `--placement split` override: form renders, project prefilled (path shown truncated), typed title + `ctrl+s` via `pane send-text`/`send-keys` → **item saved to the temp store in the repo project**, pane exited after save | ✅ |
| guarded teardown, fleet tripwire intact | ✅ |

Panel read (headless 120×40, excerpt):

```text
 📋 AGENDA   Open: 3   Today: 0   Overdue: 0   Archived:
 Overview  Today  Inbox  Upcoming  All Tasks  Backlog  Wa
 filters: project:all  (c clear)   sort: priority ↑
```

Workspace read (path scope rendered literally — see §4):

```text
 📋 AGENDA  [/private/tmp/agenda-herdr-smoke.8yrWFO/wsre…
 filters: project:/private/tmp/agenda-herdr-smoke.8yrWFO/wsrepo  (c clear)
```

## 3. Distribution smoke (fork-only install/update/uninstall) — ALL-PASS

Lab `fm-lab-ha-prd-inc004-he-*` (install run), temp base `/private/tmp/agenda-herdr-install.4s9Kvs`.

```bash
herdr plugin install oureyes/hermes-agenda/adapters/herdr --ref fm/ha-prd-inc004-herdr-s1 --yes
```

| Check | Result |
|---|---|
| `plugin list --json` source: `kind=github, owner=oureyes, repo=hermes-agenda, subdir=adapters/herdr`, `resolved_commit=4bafcbe…` (the pushed HEAD) | ✅ |
| managed checkout is the **whole repo**: `plugin_root=…/checkout/adapters/herdr`, sibling `bin/agenda` present → canonical CLI resolution works from the managed install (with temp `HERMES_HOME`, i.e. independent of the Hermes installation) | ✅ |
| `doctor` PASS via the managed install | ✅ |
| `panel` opens/renders the temp-store item; second invoke focuses | ✅ |
| `plugin update oureyes/hermes-agenda/adapters/herdr --yes` → “agenda is already up to date.” (unchanged commit skipped), registration kept | ✅ |
| `plugin uninstall oureyes/hermes-agenda/adapters/herdr` → registration removed (`plugins: []`); **config dir preserved** (`~/.config/herdr/plugins/config/agenda`) | ✅ |
| guarded teardown, fleet tripwire intact | ✅ |

## 4. Bugs found by the smoke and fixed in this PR

1. **cwd-dependent manifest commands.** `plugin pane open --cwd <workspace>` overrides the
   default plugin-root working directory, so the manifest's relative `agenda.py` was not found
   and the pane exited instantly. Commands now resolve the script through `HERDR_PLUGIN_ROOT`
   (`sh -c 'exec python3 "${HERDR_PLUGIN_ROOT:-.}/agenda.py" …'`). Regression test launches the
   real manifest command from a foreign cwd.
2. **Canonical TUI crash on filesystem-path scopes** (the preflight's parser-only `--project`
   gap): the dashboard header rendered `[/tmp/…]` as Rich markup — a closing tag — raising
   `MarkupError` (exit 1). Header/chips and the settings/form error lines now render as literal
   `Text`; a Textual Pilot regression test covers full + compact layouts with a real git-repo
   path scope. This fix is in the canonical TUI (`tui/`), not worked around in the adapter.
3. Adapter response-shape fixes verified against live 0.9.5: bare JSON responses
   (`status server --json`), `plugin_pane.pane.pane_id` in the open response, and pane **label**
   (not `title`) for owned-pane recovery. The test fake mirrors these shapes.

## 5. Limits not verified (honest residual)

- **Popup keystroke input via the API:** Herdr 0.9.5 exposes no documented CLI to send keys to a
  popup (no pane id) or to close it (`popup.close` is raw-socket only). The popup was verified
  open + process/env + close-on-exit; the capture **save roundtrip** was driven through the same
  entrypoint with the documented `--placement split` override. Standalone popup capture was
  already PTY-verified in the INC-004 preflight (`ha-inc004-tui-smoke-s1/report.md`).
- Live Telegram → Hermes → store roundtrip while a Herdr pane is open (needs the personal bot);
  the TUI's live-refresh/conflict behavior is covered by the automated suite instead.
- Multi-client focus races, pane rename recovery beyond the verified title/process match, and
  Windows (not a declared platform; WSL per the core requirement).
- `--ref` install was exercised at the task branch; a tag/main install uses the same mechanism.
