---
name: trace
description: Parse and analyze trace files (JSON or plain text) — reasoning analysis, screenshot extraction, source code recovery, spec conflict detection, QA verdict extraction, env/config discovery, and cross-trace pattern search
allowed-tools: [Read, Glob, Grep, "Bash(python3:*)", "Bash(mkdir:*)"]
---

# Trace — Agent Reasoning Analyzer + Artifact Extractor

You are analyzing a trace file from Blitzy's agentic coding pipeline. Two modes are available:

1. **Reasoning analysis** (default): surfaces the agent's decisions, task breakdowns, strategy shifts, and problem-solving narrative
2. **Artifact extraction** (`--extract`): pulls concrete artifacts out of traces — screenshots, source code, spec conflicts, QA verdicts, self-healing events, env/config, or pattern search results

The parser auto-detects format:
- **Plain text** (`~/.traces/*.txt`): `====`/`----` delimited runs with `[ROLE]` markers
- **LangSmith JSON**: exported via archie-tracing.py

## Arguments

### Reasoning Mode (default)

`$ARGUMENTS` may contain any combination of:

| Flag | Effect |
|------|--------|
| `<file-path>` | Path to the trace file — JSON or plain text (positional) |
| `--latest` | Use the most recently modified trace from `~/.traces/` (default when no path given) |
| `--verbose` | Show full untruncated text for all messages |
| `--focus AREA` | Focus output on a specific area: `decisions`, `todos`, `errors` |

### Extraction Mode

When `--extract <type>` is present, the skill switches to artifact extraction:

| Flag | Effect |
|------|--------|
| `--extract <type>` | Extraction type (see table below) |
| `<path>` | Path to .json trace file or directory of trace files (fleet mode) |
| `--output <dir>` | Output directory (required for `screenshots`, `source-files`) |
| `--pattern <regex>` | Search pattern (required for `search`) |
| `--context <int>` | Characters of context around matches (default: 200) |
| `--verbose` | Include full untruncated content |

## Injected Data

```
!`if echo "$ARGUMENTS" | grep -q -- '--extract'; then python3 ~/.claude/skills/trace/scripts/trace_extract.py $(echo "$ARGUMENTS" | sed 's/--extract //'); else python3 ~/.claude/skills/trace/scripts/trace_parser.py $ARGUMENTS; fi`
```

## Error Handling

- **If the file is not found**: The parser will report the error. Confirm the path with the user.
- **If JSON is malformed**: The parser will report a parse error with details.
- **If text format is unrecognized**: The parser falls back to JSON parsing. If that also fails, it reports both errors.
- **If the trace has no runs**: The parser will report an empty trace. This may indicate a failed export.
- **If `~/.traces/` is empty or missing**: The parser reports no traces found. Ask the user for a file path.

---

## Reasoning Analysis (default)

Using the reasoning extraction above, perform a review of **how the agent thought and worked** through the task. Structure your analysis around these 5 sections:

### 1. Task Understanding

- How did the agent interpret the assignment? What was its initial plan?
- Did it correctly identify what needed to be done, or did it misread the requirements?
- Look at the first few reasoning messages — do they show comprehension or confusion?

### 2. Approach & Decisions

- Identify key decision points where the agent chose a strategy
- Did it adapt when things didn't work? Look at messages tagged `[DECISION]` for strategy shifts
- Were the decisions well-reasoned or reactive/flailing?
- Note any moments where the agent committed too early or changed direction wisely

### 3. Problem Solving

- Review messages tagged `[AFTER-ERROR]` — how did the agent respond to failures?
- Did it diagnose root causes or just retry blindly?
- Were there moments of genuine insight vs. brute-force attempts?
- Assess the quality of debugging reasoning

### 4. Task Decomposition

- How did the agent break work into steps? Was the to-do list well-structured?
- Review the To-Do Snapshots — did the list evolve appropriately?
- Did the agent track its own progress effectively?
- Were subtasks at the right granularity (not too broad, not too micro)?

### 5. Verdict

- Overall assessment of the agent's reasoning quality
- Was the agent's approach efficient or wasteful?
- What was the biggest reasoning strength and weakness in this trace?
- One-line summary: would you trust this agent's judgment on a similar task?

## Output Format

Structure your review as a markdown document:

```
## 1. Task Understanding
[How the agent interpreted and planned the task]

## 2. Approach & Decisions
[Key decision points and strategy shifts]

## 3. Problem Solving
[Error handling quality and debugging reasoning]

## 4. Task Decomposition
[To-do structure and progress tracking]

## 5. Verdict
[1-2 paragraph overall assessment of reasoning quality]
```

## Focus Mode

If `--focus AREA` was specified, concentrate the output on that area:

- `decisions` — Only strategy-shift messages. Analyze whether the agent made good calls at each pivot point.
- `todos` — Only to-do list snapshots and progression. Assess task decomposition quality.
- `errors` — Only error→response pairs. Evaluate debugging reasoning quality.

When a focus mode is active, still produce all 5 analysis sections, but weight heavily toward the focus area and draw most examples from the focused data.

---

## Extraction Mode

When `--extract <type>` is used, the skill extracts concrete artifacts from traces instead of performing reasoning analysis.

### Extraction Types

| Type | What It Extracts | Output |
|------|-----------------|--------|
| `screenshots` | Base64 PNG images from browser tool calls | PNG files to `--output` dir |
| `source-files` | Source code from create/write/cat tool calls | Files preserving directory structure |
| `spec-conflicts` | Specification contradictions in agent reasoning | Markdown to stdout |
| `qa-verdicts` | QA checkpoint verdicts (APPROVED/FAIL/NO-GO) | Markdown table to stdout |
| `self-healing` | Agent self-repair events (tool installs, env fixes) | Markdown to stdout |
| `env-config` | Environment variables, auth patterns, config files | Categorized list to stdout |
| `search` | Pattern search with deduplication across traces | Markdown results to stdout |
| `report` | All extractors combined into a findings report | Markdown report to stdout (+ files if `--output`) |

### Examples

```
/trace --extract screenshots ~/traces/019e421e.json --output ./screenshots/
/trace --extract source-files ~/traces/ --output ./recovered/
/trace --extract spec-conflicts ~/traces/019dc1d7.json
/trace --extract qa-verdicts ~/traces/
/trace --extract self-healing ~/traces/019ea90b.json
/trace --extract env-config ~/traces/019d3d2a.json
/trace --extract search ~/traces/ --pattern "border-radius"
/trace --extract report ~/traces/
/trace --extract report ~/traces/ --output ./findings/
```

### Fleet Mode

When the path argument is a directory, the extractor processes all `.json` files in it. Results are deduplicated across traces by content hash. Progress is reported to stderr.

### After Extraction

For file extractions (`screenshots`, `source-files`): report what was extracted, file counts, deduplication stats. Offer to open or preview the output.

For text extractions, analyze the results:
- **spec-conflicts**: assess severity and recommend which side to choose
- **qa-verdicts**: summarize pass/fail trend across checkpoints
- **self-healing**: assess whether environment provisioning needs fixing
- **env-config**: flag any secrets or security concerns in discovered config
- **search**: summarize patterns found and their significance
- **report**: Synthesize the extracted data into a narrative findings brief. Structure the output as:
  1. **Executive Summary**: scale stats (traces, runs, files, tests), overall pipeline assessment
  2. **Spec Conflicts**: group by type (design-level vs structural), quote agent reasoning, explain that conflicts originate in inputs not code
  3. **Fix Trajectory**: analyze QA verdicts chronologically to show convergence (structural → pixel-perfect → polish)
  4. **QA Rejections**: frame each rejection as the quality gate working — cite specific blockers
  5. **Self-Healing**: detail agent autonomy in resolving environment issues — evidence of resilience
  6. **Summary**: remaining blockers, actionable items, overall pipeline assessment
  7. **Evidence Index**: preserve the structured evidence table with trace references
  Write for a technical audience evaluating pipeline quality. Frame QA rejections as the system catching issues that would otherwise reach production. If `--output` was used, note that screenshots and source files were written to the output directory.

---

## Formatting Rules

- Use markdown headers and bullet points
- Reference specific run numbers (e.g., "Run 14") when citing reasoning
- Quote the agent's own words when they illustrate a point — use blockquotes
- Keep findings specific to this trace, not generic advice
- Be direct about reasoning quality — call out both strong and weak moments
- Use severity indicators for problems: **[STRONG]**, **[WEAK]**, **[NOTABLE]**

## After Analysis

Based on the verdict, suggest relevant next actions:
- If reasoning quality was poor → "Consider reviewing the agent prompt or system instructions."
- If the agent got stuck on errors → "Run `/skill-writer` on the skill that produced this trace to improve error handling."
- If task decomposition was weak → "Consider adding explicit task-planning instructions to the agent's system prompt."
- To share findings → "Run `/commit` to save any changes prompted by this analysis."
