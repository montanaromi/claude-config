---
name: jay
description: Batch-create journal todos with metadata (due date, description, priority), sync them to a configurable Jira board via jira-sync, and optionally open one cmux workspace per ticket in the left sidebar
allowed-tools: [Read, Write, Edit, Glob, Grep, "Bash(cat:*)", "Bash(python3:*)", "Bash(source:*)", "Bash(security:*)", "Bash(command:*)", "Bash(date:*)", "Bash(cmux:*)", "Bash(/Applications/cmux.app/Contents/Resources/bin/cmux:*)", mcp__claude_ai_Atlassian_Rovo]
user_invocable: true
---

# Tasks — Batch Todo Creator with Jira Sync

Parse a list of tasks from the user's input, create them in today's journal, optionally push them to a configurable Jira board, and optionally open one cmux workspace per resulting ticket. Supports metadata: due date, description, priority, and assignee. Also handles Jira sync operations across multiple days.

**Scope:** today's journal file, Jira issues for those tasks, and cmux workspaces named for those tickets. Jay does not modify repository code, does not manage pre-existing workspaces, and does not write to the user's cmux todo checklist.

## Configuration

Jay reaches Jira through either the Atlassian MCP connector or the `jira-sync` CLI. Pick the backend first (below), then configure whichever one you land on.

### Resolving the jira-sync CLI

**Never hardcode the jira-sync path.** Installations differ. Resolve it once at the start of any phase that touches Jira, in this order, and store the result as `$JIRA_SYNC` for the rest of the run:

```bash
command -v jira-sync || ls ~/.local/bin/jira-sync ~/bin/jira-sync 2>/dev/null | head -1
```

Fallback order: `$PATH` → `~/.local/bin/jira-sync` → `~/bin/jira-sync`. If none resolve, treat Jira as unconfigured (see Graceful degradation below) — do not guess a path and do not fail the run. Every `python3 "$JIRA_SYNC" <cmd>` below assumes this resolution already happened.

### Choosing a Jira backend

Two paths reach Jira. They are not equivalent — pick per operation, not per session.

| Backend | Use it for | Why |
|---------|-----------|-----|
| **Atlassian MCP** (`mcp__claude_ai_Atlassian_Rovo__*`) | Creating issues, reading issue state, searching, commenting | Talks to the Jira REST API directly. No local script, no Keychain setup, returns the real issue key and URL in the tool result. |
| **jira-sync CLI** | Writing keys back into journal markdown, `carry-forward`, multi-day `sync` | Knows the `~/notes/YYYY/MM/YYYY-MM-DD.md` format and rewrites `- [TODO]` lines in place. The MCP cannot touch local files. |

**Detection order at the start of any Jira phase:**

1. Check whether Atlassian MCP tools are present in the session. If they are, prefer them for issue creation and read the returned keys from the tool results.
2. If only `authenticate` / `complete_authentication` are exposed, the connector is **connected but not authorized**. It is a claude.ai connector, so its `authenticate` tool cannot complete the flow — it only returns an instruction. Tell the user: "Atlassian MCP is connected but not authenticated. Run `/mcp`, select `claude.ai Atlassian Rovo`, and authorize — or continue with jira-sync." Then continue with jira-sync rather than blocking.
3. Fall back to the jira-sync CLI (resolution above).
4. Neither available → journal-only mode.

**When both are available**, use the MCP to create issues and then write the returned keys into the journal lines yourself (the Phase 4 format), reserving jira-sync for `carry-forward` and multi-day `sync`. This avoids double-creating the same issue through two paths — never run an MCP create and `jira-sync push` over the same task list.

### Required Setup

The setup below applies to the **jira-sync CLI path only**. The MCP path needs no local config — authorization is handled by the connector.

1. **Set the Jira board/project key.** Resolve it in this order, never from a hardcoded default:
   1. `JIRA_PROJECT_KEY` env var, or `project_key` in the config file next to the resolved binary (e.g. `~/.local/bin/.jira-sync.json`, containing `{ "project_key": "YOUR-PROJECT", "base_url": "https://your-org.atlassian.net" }`).
   2. The prefix of the current cmux workspace name, when it looks like a ticket key — `PROJ-135` → `PROJ`. This is the strongest signal that the user is already working in a project.
   3. With the MCP authorized, `getVisibleJiraProjects` and ask which to use. Do not guess from a project list of 30+ entries.
   4. No key resolvable → journal-only mode. Ask rather than inventing one.

2. **Set the API key.** On macOS run `python3 "$JIRA_SYNC" setup` — it stores credentials in the Keychain. On Linux/CI export `JIRA_API_TOKEN`, `JIRA_USER_EMAIL`, and `JIRA_BASE_URL` instead.

If `jira-sync setup` has not been run, Jay creates journal entries locally and prompts: "Jira sync is not configured. Run `jira-sync setup` to connect your board and API key."

## Arguments

`$ARGUMENTS` contains the user's task list. Accepted formats:

| Format | Example |
|--------|---------|
| Plain list | `Fix login bug, Write migration script, Update docs` |
| Numbered list | `1. Fix login bug 2. Write migration script` |
| Markdown list | `- Fix login bug\n- Write migration script` |
| Natural language | `I need to fix the login bug by Friday, write a migration script (high priority), and update the docs` |
| (empty) | Ask: "Give me a list of tasks. I'll create them in your journal and optionally push to Jira." |

### Flags

| Flag | Effect |
|------|--------|
| (none) | Create in journal only, ask about Jira sync after |
| `--jira` | Create in journal AND push to Jira immediately |
| `--sync` | Two-way sync with Jira (carry forward + pull + push) without creating new tasks. Supports date targets. |
| `--dry-run` | Show what would be created without writing anything |
| `--priority <level>` | Set default priority for all tasks: `low`, `medium`, `high`, `critical` (default: `medium`) |
| `--cmux` | After Jira push, open one cmux workspace per ticket in the left sidebar, named for the ticket key (see Phase 4.5). Implies `--jira`. |
| `--cmux-cwd <path>` | Working directory for the created workspaces (default: `~/Lab/Blitzy`) |
| `--cmux-group <name>` | Collect the new workspaces into a collapsible sidebar group (default: today's date, `YYYY-MM-DD`) |
| `--no-group` | Create the workspaces flat in the sidebar, no group |

**Flag precedence**, resolved in this order:

| Combination | Resolution |
|-------------|------------|
| `--dry-run` + anything | `--dry-run` wins. Nothing is written anywhere — journal, Jira, or cmux. |
| `--cmux` alone | Implies `--jira`; tickets must exist before workspaces can be named for them |
| `--cmux` + `--sync` | Sync runs first, then workspaces open for the keys the sync surfaced in today's journal |
| `--cmux-group` + `--no-group` | `--no-group` wins. Warn that `--cmux-group` was ignored. |
| `--sync` + a task list | Ambiguous. Ask which was meant; do not do both. |

**Natural-language triggers for `--cmux`:** treat phrasings like "add to my cmux workspace", "open workspace tabs", "tabs on the left named the ticket number", or "spin up a workspace per ticket" as `--cmux`. Workspaces are what cmux shows in the left sidebar — a cmux *tab* is a surface inside a workspace, so a request for left-side tabs named after tickets means workspaces, not tabs.

### Per-task metadata (inline)

Users can annotate individual tasks with metadata using these patterns:

| Annotation | Pattern | Example |
|------------|---------|---------|
| Due date | `due:YYYY-MM-DD`, `due:Friday`, `by Friday`, `by EOD`, `due:tomorrow` | `Fix bug due:2026-05-16` |
| Priority | `p:high`, `priority:critical`, `!` (high), `!!` (critical) | `Fix bug !! due:Friday` |
| Description | `-- <text>` or `desc:"<text>"` after the title | `Fix bug -- The auth callback returns 500 on SSO` |
| Assignee | `@username` | `Fix bug @mike` |
| Status | `status:in_progress`, `status:blocked` | `Fix bug status:in_progress` |

If no metadata is provided, defaults are: priority `medium`, status `TODO`, no due date, no assignee.

## Phase 0: Detect Sync-Only Requests

If `$ARGUMENTS` is a sync request (e.g., "sync with jira", "sync yesterday and today", "please sync", "pull from jira") rather than a task list:

1. Parse which days to sync from the request. Common patterns:
   - "sync" / "sync with jira" → today only
   - "sync yesterday" → yesterday only
   - "sync yesterday and today" → both days, sequentially
   - "sync this week" → last 7 days
   - "sync 2026-05-14" → that specific date
2. For each target day, run `python3 "$JIRA_SYNC" sync --date <date>` sequentially
3. Report results and skip to Phase 5 (Summary). Do NOT proceed to task creation phases.

**Gate:** every target day reports an exit status. A day that errors is named in the summary with its error — never silently dropped.

## Phase 1: Parse Input

1. Split `$ARGUMENTS` into individual tasks, stripping flags
2. For each task, extract:
   - **title**: The core task text (strip metadata annotations)
   - **status**: Default `TODO` unless overridden
   - **priority**: From inline `p:` / `!` / `!!` annotation or `--priority` flag
   - **due_date**: Parse relative dates (`Friday` → next Friday's date, `tomorrow` → tomorrow, `EOD` → today, `next week` → next Monday). Always resolve to `YYYY-MM-DD`
   - **description**: Text after `--` or in `desc:"..."`
   - **assignee**: From `@username`
3. Resolve relative dates using today's date from the system

**Gate:** task count is non-zero and every task has a non-empty title. A task that parses to an empty title after metadata stripping is reported and dropped, not created blank.

## Phase 2: Generate Descriptions

For every task with no user-supplied description (no `--`, no `desc:`), generate one by following `references/descriptions.md`. That file holds the three voices, the synthesis rule, the output contract, and worked examples.

**Gate:** every task has a description of 1–3 sentences that names a concrete system or file, or the task is explicitly marked `(no description)` because the title was too thin and the user declined to clarify.

## Phase 3: Confirm

Present the parsed tasks in a table for confirmation:

```
## Tasks to create

| # | Title | Status | Priority | Due | Assignee | Description |
|---|-------|--------|----------|-----|----------|-------------|
| 1 | Fix login bug | TODO | critical | 2026-05-16 | @mike | Auth callback returns 500 |
| 2 | Write migration | TODO | medium | — | — | — |

Journal: ~/notes/2026/05/2026-05-14.md
Jira sync: yes / no
```

If `--dry-run` is set, show the table and stop.

Otherwise, ask: "Create these tasks?" (If the user provided `--jira`, note that Jira issues will also be created; with `--cmux`, note the workspace count too.)

**Gate:** explicit user confirmation. Silence or an ambiguous reply is not consent — re-ask once, then stop.

## Phase 4: Create

### Journal entries

1. Read today's journal file (create it if it doesn't exist using the `_journal_file` pattern from `~/.shell-config.d/journal.sh`)
2. **Sort every task into one of four sections** under `## Todos`: `### Focused — external pressure`, `### Creative — freeflow`, `### Meetings — busy`, `### Misc — private requests`. The taxonomy, classification signals, per-section volume caps, and the compatibility notes are in `references/daily-sections.md` — read it before writing the file. Sort on where the pressure comes from, not on the Jira priority field.
3. Append each todo under its section in this format:

```
- [TODO] Fix login bug                                    <- no metadata
- [TODO] Fix login bug {due:2026-05-16, p:critical, @mike}
  - Auth callback returns 500 on SSO                      <- description sub-bullet
```

The `{...}` block goes at the end of the line, and carries only non-default fields: `due:YYYY-MM-DD` if a due date was given, `p:low|high|critical` if priority is not `medium` (skip `p:medium` — it is noise), `@username` if an assignee was given.

This format stays compatible with the `todos` shell function (still matches the `- [STATUS]` grep pattern) and with `jira-sync` (it detects Jira keys after the status bracket).

**Gate:** all four section headers are present (empty ones carry `- (none)`), and re-reading the file shows each new title exactly once. A silent write failure here loses the task entirely — Jira and cmux both key off these lines.

### Jira sync

If `--jira` flag is set or user confirms Jira sync:

1. Run `python3 "$JIRA_SYNC" push` to create Jira issues for all unlinked todos.

After push, the journal lines will have Jira keys embedded:
```
- [TODO] PROJ-47: Fix login bug {due:2026-05-16, p:critical, @mike}
  - Auth callback returns 500 on SSO
```

If `jira-sync` is not set up (no credentials), warn the user and skip Jira sync. The journal entries are still created.

#### Multi-day and cross-day sync

When the user asks to sync specific days (e.g., "sync yesterday and today", "sync this week"), use the `--date` flag:

```bash
python3 "$JIRA_SYNC" sync --date yesterday
python3 "$JIRA_SYNC" sync --date 2026-05-14
python3 "$JIRA_SYNC" sync --date today
```

The `sync` command automatically carries forward open (non-DONE) todos from the past 7 days into today's journal before pulling/pushing. This ensures tickets that were on previous days but not yet in today's journal appear without manual intervention.

To carry forward without a full Jira sync:
```bash
python3 "$JIRA_SYNC" carry-forward
python3 "$JIRA_SYNC" carry-forward --days 14
```

**When the user says "sync" without specifying days**, run `python3 "$JIRA_SYNC" sync` (defaults to today with carry-forward). When they mention specific days, run sync for each day sequentially.

## Phase 4.5: cmux Workspaces (`--cmux`)

Open one cmux workspace per ticket so each piece of today's work has its own sidebar entry, named for its Jira key. Runs only after Phase 4 produced ticket keys.

### Step 1 — Resolve the cmux CLI and confirm the app is live

```bash
command -v cmux || ls /Applications/cmux.app/Contents/Resources/bin/cmux
cmux ping    # expect: PONG
```

Export `CMUX_QUIET=1` for all calls to suppress deprecation notices. **Gate:** `ping` returns `PONG`. If the binary is missing or ping fails, skip this phase entirely, report "cmux not running — workspaces skipped", and still finish Phase 5. Journal entries and Jira issues are already committed; a dead socket never rolls them back.

### Step 2 — Collect ticket keys

Take the keys created or recognized in Phase 4 (`PROJ-142`, `PROJ-143`, …). One workspace per key, in the order the tasks were listed.

- **No keys at all** (Jira unconfigured, push skipped, or `--dry-run`): do not invent names. Warn: "No ticket keys — run with `--jira` to create issues first, or name workspaces manually." Skip the phase.
- **Partial keys**: create workspaces for the keys that exist, and list the unlinked tasks in the summary.

### Step 3 — Check for collisions before creating anything

Run `cmux workspace list --json` and match each key against existing `custom_title` values. If a workspace already carries that key, reuse it — do not create a duplicate. Report it as `reused` in the summary.

### Step 4 — Create the workspaces

For each ticket key, with the title as the sidebar description:

```bash
cmux new-workspace --name "PROJ-142" --description "<ticket title>" \
  --cwd "<resolved cwd>" --focus false
```

**Resolving the cwd**, in order:
1. `--cmux-cwd <path>` if given
2. `~/Lab/Blitzy` — the default work root
3. `$PWD` if `~/Lab/Blitzy` does not exist

A ticket whose repo is known (named in the task, or inferable from the description) is better served by its own repo path — `~/Lab/Work/your-repo` rather than the root. Pass `--cmux-cwd` per run when the whole batch shares a repo; for mixed batches, create at the root and let the user `cd`.

`--focus false` is mandatory: creating five workspaces with focus on would yank the user out of the session they are running Jay from. Focus stays where it is.

Do not parse the ref out of `new-workspace` stdout. After all creations, resolve refs by name:

```bash
cmux workspace list --json   # match custom_title == "<KEY>" → .ref
```

### Step 5 — Group them in the sidebar

Unless `--no-group` is set, collect the new workspaces under one collapsible group named for the day:

```bash
cmux workspace-group create --name "2026-10-18" --from workspace:3,workspace:4,workspace:5
```

Use the refs resolved in Step 4, comma-separated, no spaces.

**`create --from` spawns an extra workspace.** Every group is owned by an anchor workspace whose sidebar row *is* the group header, so with no existing anchor cmux creates one named after the group — `--from` with 3 refs yields a group of 4 members. This is intended: the result is a dated header row with the tickets nested under it. Report the ticket count, not the member count, so the extra anchor is not mistaken for a stray ticket. To avoid it, `set-anchor` a ticket workspace and close the generated one — at the cost of that ticket showing as the header instead of its own row.

If `workspace-group` is unavailable on the installed cmux build, leave the workspaces flat and note it — grouping is cosmetic, the named workspaces are the deliverable.

### What this phase must not do

- **Never touch `cmux todo`.** The per-workspace checklist belongs to the user; cmux's own CLI docs say agents must not write to it unprompted. Jay's task record is the journal file.
- **Never close, rename, or reorder pre-existing workspaces.** Create and group only.
- **Never pass `--command`** to auto-run anything in a new workspace unless the user explicitly asked for a startup command.

## Phase 5: Summary

Output a concise summary:

```
Created N tasks in ~/notes/2026/10/2026-10-18.md
Synced to Jira: N issues created via <MCP | jira-sync> (or "skipped — run `jira-sync setup` to configure your board and API key")
cmux workspaces: N created, N reused, grouped under "2026-10-18" (or "skipped — cmux not running")

| Ticket | Title | Issue URL | Workspace |
|--------|-------|-----------|-----------|
| PROJ-142 | Fix SSO callback 500 | https://your-org.atlassian.net/browse/PROJ-142 | created |
| PROJ-143 | Write migration script | https://your-org.atlassian.net/browse/PROJ-143 | reused |

Run `todos` to see your list, `jsync` to sync later.
```

**Always include the browse URL** — `<base_url>/browse/<KEY>`, from the MCP result or the configured `base_url`. A summary naming a ticket you cannot click is half a summary.

**Never report `workspace:<n>` refs.** Those are index-based and shift the moment any workspace closes, so a ref printed here is stale on arrival. Report `created` / `reused` / `skipped` and let the user find it by name in the sidebar.

Omit the Workspace column when `--cmux` was not requested.

## Edge Cases

- **Empty input**: Ask for tasks. Don't create anything.
- **Single task**: Works fine — just creates one entry.
- **Duplicate titles**: Warn but create anyway — the user may intend duplicates across different days.
- **Past due dates**: Warn: "Due date 2026-05-10 is in the past — creating anyway."
- **Invalid date**: Report and skip the date, create the task without a due date.
- **No journal file**: Create it using the standard template (date header, `## Notes`, `## Todos`).
- **jira-sync not installed or not configured**: Create journal entries, skip Jira, prompt: "Run `python3 "$JIRA_SYNC" setup` to configure your Jira board and API key."
- **Very long task list (>20)**: Warn about overload, suggest splitting across days, but proceed if confirmed.
- **More open tickets than the section caps allow**: Fill to the cap by most-recently-updated, then report the count left out plus the JQL to see the rest. Never pad a journal to 20 lines.
- **A task fits no section**: Put it in Misc and say so in the summary. Do not invent a fifth header.
- **Journal already exists with a flat `## Todos`**: Add the four headers and sort the existing lines into them. Never drop a line while re-sorting.
- **Tasks with Jira keys already** (e.g., `PROJ-42: Fix bug`): Recognize the key, don't create a duplicate issue — just add to journal with the key. With `--cmux`, still open a workspace for the pre-existing key.
- **jira-sync resolves to no path**: Report the three locations checked (`$PATH`, `~/.local/bin`, `~/bin`). Fall back to the MCP if present, otherwise journal-only.
- **Atlassian MCP present but unauthenticated**: Report the `/mcp` path and use jira-sync. The connector's `authenticate` tool cannot complete the flow itself.
- **Wrong or missing project key**: Never fall back to a hardcoded key — an invalid key fails the create with an opaque 400. Resolve per Required Setup step 1 or stay journal-only.
- **cmux binary missing or `ping` fails**: Skip Phase 4.5, keep journal and Jira results, report "cmux not running — workspaces skipped."
- **`--cmux` with no ticket keys**: Skip workspace creation rather than naming workspaces after task titles. Tell the user to re-run with `--jira`.
- **Workspace name already exists**: Reuse it, report `reused`. Never create a second workspace with the same ticket key.
- **`--cmux` with >8 tickets**: Warn that the sidebar gets unreadable past ~8 entries. Suggest grouping (the default) or splitting across days. Proceed if confirmed.
- **`--cmux-cwd` or the `~/Lab/Blitzy` default does not exist**: Report it and fall back to `$PWD` rather than letting cmux create a workspace in a dead directory. Verify with `ls -d` before the first `new-workspace` call, not per workspace.
- **`--cmux` with `--dry-run`**: List the workspace names and group that *would* be created. Create nothing.

## Composability

**Upstream — what feeds Jay:**
- `/triage` locates a bug → pipe its finding in as a task with the file path as the description
- `/code-review` or `/scan-audit` surfaces issues → batch the confirmed ones into one `/jay` call
- A standup or planning note → paste the list straight in; Jay parses prose

**Downstream — what Jay feeds:**
- To sync later: "Run `jsync` to push to Jira."
- To review: `todos` for the list, `cmux workspace list` / `cmux workspace-group list` for the sidebar.
- To start work in a ticket's workspace: `cmux workspace select <ref>`, then `/triage` or `/z` inside it.
- To turn a ticket into a Blitzy prompt: `/z` in that ticket's workspace, then `/chuck` to validate.
- After editing this skill: "Run `/skill-writer jay --review` to verify."
