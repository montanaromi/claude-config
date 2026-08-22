---
name: jay
description: Batch-create journal todos with metadata (due date, description, priority) and optionally sync them to a configurable Jira board via jira-sync
allowed-tools: [Read, Write, Edit, Glob, Grep, "Bash(cat:*)", "Bash(python3:*)", "Bash(source:*)", "Bash(security:*)"]
user_invocable: true
---

# Tasks — Batch Todo Creator with Jira Sync

Parse a list of tasks from the user's input, create them in today's journal, and optionally push them to a configurable Jira board via jira-sync. Supports metadata: due date, description, priority, and assignee. Also handles Jira sync operations across multiple days.

## Configuration

Jay uses `jira-sync` to connect to Jira. Before first use, the user must configure their board and credentials.

### Required Setup

1. **Set the Jira board/project key** — defaults to `OSMR` if not configured:
   ```bash
   # Option 1: environment variable
   export JIRA_PROJECT_KEY="YOUR-PROJECT"

   # Option 2: jira-sync config file at ~/bin/.jira-sync.json
   # { "project_key": "YOUR-PROJECT", "base_url": "https://your-org.atlassian.net" }
   ```

2. **Set the API key** — stored securely in the macOS Keychain (or env var on Linux):
   ```bash
   # macOS: jira-sync stores credentials in Keychain automatically
   python3 ~/bin/jira-sync setup

   # Linux/CI: use environment variables
   export JIRA_API_TOKEN="your-api-token"
   export JIRA_USER_EMAIL="you@company.com"
   export JIRA_BASE_URL="https://your-org.atlassian.net"
   ```

If `jira-sync setup` has not been run, Jay creates journal entries locally and prompts: "Jira sync is not configured. Run `python3 ~/bin/jira-sync setup` to connect your board and API key."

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
| `--ticket` | Ticket-writing mode — generates a short imperative title and a proper ticket description with acceptance criteria, then copies the description to the clipboard. See "Ticket Mode" below. |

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
2. For each target day, run `python3 ~/bin/jira-sync sync --date <date>` sequentially
3. Report results and skip to Phase 5 (Summary). Do NOT proceed to task creation phases.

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

## Phase 2: Generate Descriptions

For every task that does **not** already have a user-supplied description (via `--` or `desc:`), generate a brief description (1-3 sentences) using three voices. Before generating, read the agent reference files:
- `~/.claude/skills/style/references/vonnegut-agent.md`
- `~/.claude/skills/style/references/eb-white-agent.md`
- `~/.claude/skills/stackoverflow/references/linus-agent.md`

Each voice contributes one perspective to form a single merged description:

- **Vonnegut** asks: What is the human cost if this doesn't get done? Who benefits? Say it plainly.
- **White** asks: What exactly needs to change, and where? Be specific, concrete, no wasted words.
- **Linus** asks: What is the simplest description of the actual problem? What data or structure is wrong?

Synthesize all three into one concise description (not three separate paragraphs — one unified blurb). The description should be actionable and specific enough that someone unfamiliar with the task could start working on it.

Example input: `Update prompt guide/template in archie-docs repository`
Example generated description: `The prompt guide in archie-docs is stale — it doesn't reflect the current template structure or field requirements. Update the guide to match the latest prompt schema so new contributors aren't guessing at format.`

Store the generated description as the sub-bullet line and pass it to Jira as the issue description.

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

Otherwise, ask: "Create these tasks?" (If the user provided `--jira`, note that Jira issues will also be created.)

## Phase 4: Create

### Journal entries

1. Read today's journal file (create it if it doesn't exist using the `_journal_file` pattern from `~/.shell-config.d/journal.sh`)
2. For each task, append a todo line to the journal file in this format:

**Basic format (no metadata beyond status):**
```
- [TODO] Fix login bug
```

**With metadata — use an extended format that preserves all fields:**
```
- [TODO] Fix login bug {due:2026-05-16, p:critical, @mike}
```

The metadata block `{...}` goes at the end of the line after the title. Only include fields that have non-default values:
- `due:YYYY-MM-DD` — only if a due date was specified
- `p:low|high|critical` — only if priority is not `medium` (skip `p:medium` to reduce noise)
- `@username` — only if an assignee was specified

**Description** is stored as a sub-bullet on the next line:
```
- [TODO] Fix login bug {due:2026-05-16, p:critical, @mike}
  - Auth callback returns 500 on SSO
```

This format is compatible with the existing `todos` shell function (it still matches the `- [STATUS]` grep pattern) and with `jira-sync` (it detects Jira keys after the status bracket).

### Jira sync

If `--jira` flag is set or user confirms Jira sync:

1. Run `python3 ~/bin/jira-sync push` to create Jira issues for all unlinked todos

```bash
python3 ~/bin/jira-sync push
```

After push, the journal lines will have Jira keys embedded:
```
- [TODO] PROJ-47: Fix login bug {due:2026-05-16, p:critical, @mike}
  - Auth callback returns 500 on SSO
```

If `jira-sync` is not set up (no credentials), warn the user and skip Jira sync. The journal entries are still created.

#### Multi-day and cross-day sync

When the user asks to sync specific days (e.g., "sync yesterday and today", "sync this week"), use the `--date` flag:

```bash
python3 ~/bin/jira-sync sync --date yesterday
python3 ~/bin/jira-sync sync --date 2026-05-14
python3 ~/bin/jira-sync sync --date today
```

The `sync` command automatically carries forward open (non-DONE) todos from the past 7 days into today's journal before pulling/pushing. This ensures tickets that were on previous days but not yet in today's journal appear without manual intervention.

To carry forward without a full Jira sync:
```bash
python3 ~/bin/jira-sync carry-forward
python3 ~/bin/jira-sync carry-forward --days 14
```

**When the user says "sync" without specifying days**, run `python3 ~/bin/jira-sync sync` (defaults to today with carry-forward). When they mention specific days, run sync for each day sequentially.

## Phase 5: Summary

Output a concise summary:

```
Created N tasks in ~/notes/2026/05/2026-05-14.md
Synced to Jira: N issues created (or "skipped — run `jira-sync setup` to configure your board and API key")

Run `todos` to see your list, `jsync` to sync later.
```

## Edge Cases

- **Empty input**: Ask for tasks. Don't create anything.
- **Single task**: Works fine — just creates one entry.
- **Duplicate titles**: Warn but create anyway — the user may intend duplicates across different days.
- **Past due dates**: Warn: "Due date 2026-05-10 is in the past — creating anyway."
- **Invalid date**: Report and skip the date, create the task without a due date.
- **No journal file**: Create it using the standard template (date header, `## Notes`, `## Todos`).
- **jira-sync not installed or not configured**: Create journal entries, skip Jira, prompt: "Run `python3 ~/bin/jira-sync setup` to configure your Jira board and API key."
- **Very long task list (>20)**: Warn about overload, suggest splitting across days, but proceed if confirmed.
- **Tasks with Jira keys already** (e.g., `PROJ-42: Fix bug`): Recognize the key, don't create a duplicate issue — just add to journal with the key.

## Ticket Mode (`--ticket`)

When `--ticket` is set, Jay skips journal creation and instead produces clipboard-ready ticket copy. This mode is for when the user needs a title and description to paste into Jira, Linear, GitHub Issues, or a planning doc.

### How ticket mode differs from default

Default mode generates a *journal description* — a brief blurb explaining what the task is. Ticket mode generates a *ticket* — a document someone could pick up and know what to do and when they're done.

A journal description says what something is. A ticket says what to do, why, and what done looks like.

### Ticket structure

1. **Title**: Short imperative phrase, under 70 characters. Starts with a verb. No project name padding, no status words.
   - Good: `Generate SAST sink detection rule library`
   - Bad: `SAST sink inventory rule generation run on archie-platform`

2. **Description**: 2-4 sentences covering:
   - **What** needs to happen (the deliverable, not the background)
   - **Why** it matters (one sentence, not a paragraph)
   - **How** at the level of key constraints or approach (only if non-obvious)

3. **Acceptance criteria**: 3-6 bullet points. Each one is a testable assertion — someone can look at the output and say yes or no. Derived from the actual codebase, config, or conversation context when possible (reference real file paths, real gate names, real thresholds).

### Writing rules

- **No status updates.** "Currently at 990 rules (5%)" is a status update. "All rules pass the 16 validation gates" is an acceptance criterion.
- **No architecture lectures.** Don't explain how the system works. Say what the ticket's output is.
- **Specific over general.** Name the config file, the script, the gate. "Coverage minimums are met" is vague. "Tier 1 languages cover all 30 categories per `config/coverage-policy.yaml`" is specific.
- **Imperative voice.** "Build the rule library" not "The rule library should be built."

### Example

Input: `write a ticket for the SAST sink inventory run`

Output:
```
Title: Generate SAST sink detection rule library

Description:
Build the OpenGrep detection rule library that powers the scanning
product's sink identification. Each rule must ship with a test fixture
carrying both a ruleid: (true positive) and ok: (true negative)
annotation. Tier 1 languages (JavaScript, Python, Java) require
taint-mode rules with framework-aware sources, sinks, and sanitizers.
Tier 2 and 3 languages require baseline pattern coverage across the 30
target vulnerability categories defined in config/coverage-policy.yaml.

Acceptance criteria:
- All rules pass the 16 validation gates in scripts/validate.sh
- 1:1 rule-to-fixture parity (gate G6 bijection check passes)
- Tier 1 languages cover all 30 categories with confidence: HIGH taint rules
- config/manifest-baseline.csv and config/accepted-content-index.csv
  updated to reflect final state
```

### Workflow

1. Parse the task from `$ARGUMENTS` (strip the `--ticket` flag)
2. Read codebase context — config files, scripts, docs, conversation history — to find real acceptance criteria. Don't invent generic criteria when specific ones exist.
3. Generate the title and description following the rules above
4. Present the ticket for confirmation
5. On confirmation, copy the description to the clipboard via `pbcopy` (macOS) or `xclip` (Linux)
6. Do NOT create a journal entry or sync to Jira unless the user also passed `--jira` or explicitly asks

## Composability

- To sync later: "Run `jsync` to push to Jira."
- To review: "Run `todos` to see today's full list."
