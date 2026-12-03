---
name: agenda
description: Your own todo list that lasts across sessions and agents. Use at the start of a session to see what's due, and whenever something comes up that you or the user must do later.
---

You have an `agenda` tool backed by a list that outlives this session and is shared with the user's other agents.

- At the start of a session, call `agenda` with `action: list` once and mention anything overdue or due today at a natural break.
- When you promise something for later, or the user asks to be reminded, `add` it with a `when` and a one-line `context` (why it matters, where it came from, the next step). Something not yet actionable? `add` it with just the title: it lands in the `inbox` and shows up in the backlog (`list` with `view: backlog`).
- Items move through states with the `state` action: `inbox`, `todo`, `in_progress`, `waiting`, `someday`; `done` and `cancelled` close them, and `reopen` brings one back with its id and history. Snooze hides an item until a time without touching its state.
- Set `priority` (P1-P3) only when the user asks for one; it is never assigned automatically. `due`, `scheduled`, `duration`, `review`, `description`, `tags` and `refs` are optional extras; `move` (top, bottom, before:<id>, after:<id>) saves a manual order.
- When something is resolved, `done` or `drop` it with a short `note`. If the user defers, `snooze` it.
- Some agents show you the due items automatically each turn as an `[agenda]` block; if you see one, you don't need to call `list` again.
- In a code project you see only that project's items, and new items go to it. Pass `project` only when the tool description asks for it, or to use another list (`personal`, `all`, a name or a path).

## Creating and editing items with the CLI

The `agenda` tool above stays the primary path: it runs the same core and picks the project for you, so keep using it whenever it is available. Reach for the CLI instead when the tool isn't available in this agent, when the user asks for a shell command or a scripted/structured result, or when an explicit request names the CLI — don't silently swap the tool guidance for a CLI detour in the ordinary case.

The CLI (`bin/agenda`, or `agenda` once the plugin is installed on PATH) uses the same store and project rules as the tool: it reads `$AGENDA_DIR`, else `$HERMES_HOME/agenda`, else `~/.hermes/agenda`. Run it with the same `AGENDA_DIR`/`HERMES_HOME` as the active Hermes profile, never with a temporary store override for real user actions, and never read or write the storage files (`open.json`, `archive.jsonl`, ...) directly — the CLI and the tool both go through the core, which locks the store and records history.

Create with `add`; only the title is required, and it lands in the `inbox`:

    agenda add "Ship the CLI docs update" --when tomorrow \
        --context "expand skills/agenda/SKILL.md; where it came from; next step" \
        --tags cli,docs --priority P2

`add` accepts `--when` (today, tomorrow, this week, next week, +2h, 14:30, 2026-11-20, 2026-11-20 14:30), `--due`, `--scheduled`, `--duration` (whole minutes), `--review`, `--priority P1|P2|P3` (only when the user asks), `--context`, `--description`, `--tags`/`--refs` (comma-separated), `--state` (inbox|todo|in_progress|waiting|someday), `--owner`, and `--project` (a path, a project name, or `personal`). `edit` takes `--text` plus the same time/priority/context/description/tags/refs/duration fields — but not `state`, which changes with `agenda state <id> <state>` — and `--project <path>` on edit moves the item to another list.

Find an existing item's id from `agenda list` (each line starts `- [<id>] ...`), or machine-read it from `agenda items`:

    agenda list
    # - [674c] P2 inbox | tomorrow ... | Ship the CLI docs update

Edit with `agenda edit <id> ...`; each optional field is cleared by passing the value `none`:

    agenda edit 674c --when "2026-11-20 14:30" --context "proofread the examples"
    agenda edit 674c --due none --tags none --priority none

Every write prints a confirmation carrying the id (`added [674c] ...`, `edited [674c]`), and `agenda list` then shows the change. For scripts, `agenda --json add|edit ...` returns `{"ok": true, "action": ..., "result": ..., "item": {...}}` — the committed item, with its `id` and new `rev`; passing `--rev N` on a write refuses it as a conflict if the item changed since you read it. A bad id is a tool error (`no open item '674x'`, exit 1), a bad time or priority fails with a message naming the accepted values, and bad usage exits 2.
