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
