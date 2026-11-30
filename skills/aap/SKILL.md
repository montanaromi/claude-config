---
name: aap
description: Audit Blitzy Agent Action Plan (AAP) documents through a fragment → parse → report pipeline. It splits the plan into addressable sections, classifies tables by role despite format drift, runs deterministic cross-reference checks, and writes a cited 7-section review with an LoC estimate.
allowed-tools: [Read, Write, Glob, Grep, "Bash(python3:*)"]
---

# AAP: Agent Action Plan Auditor

Audit one Blitzy Agent Action Plan for implementation readiness. The work is split into three stages, and each stage owns one job:

| Stage | Owner | Job | Output (in the pipeline dir) |
|-------|-------|-----|------------------------------|
| 1. Fragmenter | `scripts/aap_fragment.py` | Split the plan into fragments addressed by title slug, not section number. Fence-aware. | `fragments/NNN-slug.md`, `document.json` |
| 2. Parser | `scripts/aap_parse.py` + `scripts/roles.json` | Classify sections and tables by role, extract entities, run deterministic checks, report drift | `index.json`, `entities.json`, `findings.json` |
| 3. Reporter | **you** | Judge what code can't: ambiguity, feasibility, risk. Annotate findings and write the review. | the review (chat or `review.md`) |

**Scope:** reviewing one AAP, or comparing two. Don't edit the AAP. Don't critique Blitzy's section naming or ordering. Don't count rows or diff path sets by hand when the parser already has; cite its finding instead.

## Arguments

| Flag | Effect |
|------|--------|
| *(none)* or `latest` | Review the most recently downloaded `agent_action_plan*.md` in `~/Downloads` (falls back to the newest `.md` there) |
| `<N>` | Shorthand for `~/Downloads/agent_action_plan (N).md`; `0` means `agent_action_plan.md`. Avoids quoting the space in the filename |
| `<file-path>` | Any AAP markdown file |
| `--compare <file-path\|N\|latest>` | Also run a second plan and append what changed between them (sections, file map, pins, finding counts) |
| `--focus AREA` | Weight the review toward `scope`, `deps`, `rules`, `integration`, `frontend`, `backend`, `verification`, or `bugfix` |
| `--loc-create N` / `--loc-modify N` | Override the per-file LoC baseline for source files and MODIFY rows (defaults 250 / 50) |
| `--out DIR` | Pipeline dir (default `~/.cache/aap/<stem>-<sha8>/`, regenerated every run) |
| `--max-per-check N` | Findings listed per check in the summary (default 8; all are in `findings.json`) |

Empty `$ARGUMENTS` reviews the latest download, and the summary's first line names the file it chose. Confirm that name with the user before acting on the review only if it isn't an `agent_action_plan*.md`.

Examples: `/aap` (latest) · `/aap 4` · `/aap 5 --compare 4` · `/aap ~/plans/feature.md --focus deps`

## Injected Pipeline Output

```
!`python3 ~/.claude/skills/aap/scripts/aap.py $ARGUMENTS`
```

If the block above starts with `AAP-ERROR`, follow **Error Paths** before doing anything else.

## Phase 1: Orient (gate: section map and tier recorded)

1. Read the summary header: template, complexity tier, invariants, finding counts.
2. **Invariants.** If F1 coverage FAILED, a line belongs to no fragment or to two. Report it first as `[CRITICAL]` and read the affected range from the source file. Don't trust fragment boundaries near it.
3. **Template** (`refactor`, `bugfix`, `feature`, `unknown`) sets which sections are expected. Judge completeness against the detected template only. A bug-fix plan with no Dependency Inventory isn't defective.
4. **Tier.** Small (< 50 expanded paths): keep the review light. Medium (50–200): run all 7 sections at full depth. Large (> 200), or more than 30 globs: weight feasibility, internal consistency, and risk. Flag it if there's no checkpoint or execution-order section.
5. **Project type,** from the section map and file map. Web app (API plus frontend plus migrations): weight integration and dependencies. CLI or library: weight scope and tests. Infrastructure (Docker, K8s, Terraform, CI): weight feasibility and dependency conflicts.
6. **Drift.** Read the Drift block. `DRIFT-TABLE` in a critical section means the parser couldn't understand a table that matters, such as a file map, dependencies, criteria, escalations, or rules. Read that fragment directly and cover it yourself, and add "parser did not classify T0xx" to the review's Pipeline Notes.

## Phase 2: Gather evidence (gate: every section you'll judge has been read or queried)

Read fragments selectively instead of the whole plan. Use the Section Map's fragment paths:

- Always read the fragments with role `intent`, `scope_in`, `scope_out`, `execution`, `halts`, `escalations`, `criteria`, and `rules`.
- For each WARN check in the summary, open the cited evidence (`slug/path@Lnnn`) to confirm or dismiss it.
- Look up any ID, path, § number, or slug with `python3 ~/.claude/skills/aap/scripts/aap.py query <pipeline-dir> <term>`. It returns the definition row, every reference line, and the file-map rows.
- When the summary isn't enough, read `entities.json` (file map with per-path provenance, structure tree, dependencies, open items) and `findings.json`.

Don't read fragments the review won't cite. On a 250 KB plan this phase should touch 10–20 fragments, not all 70.

## Phase 3: Judge (gate: every parser WARN is confirmed, downgraded, or dismissed)

Apply the rubric in `references/review-rubric.md`. It maps each of the 7 review sections to the parser checks that feed it and to the judgment work the parser can't do.

The citation contract (each rule is checkable):

1. Every finding bullet cites a parser finding ID (`XREF-STRUCT-MAP-001`), a fragment address (`target-design/refactored-structure@L276`), or a source line (`L1258`).
2. Judgment findings, meaning no parser check backs them, are tagged `(judgment)`.
3. You may dismiss a parser finding only with a one-line reason, and it goes in the Dismissed Findings table. Never drop one silently.
4. Every finding states its fix: the action, the place in the plan, and who decides when it needs a human ("user must define g8 (E-18)").
5. Quote numbers (paths, deps, IDs, LoC) from the parser. When your own reading disagrees, say so and cite both.

## Phase 4: Report

Write the review in the format in `references/review-rubric.md` § Output Format. It opens with a Decision Brief of 250 words or fewer: the news first, then the Ready line, then a decision table with owners. A 7-section Scorecard follows. Findings come next, grouped by who acts: *Decide Before Launch*, *Fix in the Prompt*, and *Plan Edits*. Then LoC, Risks, and an Appendix holding navigability, verified-consistent items, dismissed findings, pipeline notes, and the pipeline dir for agents.

If the user asks for a file, write `review.md` in the pipeline dir and print its full absolute path. With `--compare`, add a "What Changed" section after the Scorecard.

## Error Paths

| Symptom | Recovery |
|---------|----------|
| `AAP-ERROR: no file given and no ... .md file in ~/Downloads` | Ask for the path. Show the example invocation. |
| `AAP-ERROR: file not found` / `file is empty` | Confirm the path with the user. An unquoted path with spaces splits into several arguments, so suggest the `N` shorthand or quotes. |
| `AAP-ERROR: pipeline crashed` | Report the traceback tail. If `fragments/` exists in the pipeline dir, review from the fragments. Otherwise read the plan with `Read` in 400-line chunks and do all 7 sections manually. Label the review "manual: parser unavailable". |
| `Invalid LoC override` / `Unknown focus area` notice | The run went ahead with defaults. Mention the notice once in Pipeline Notes. |
| Template `unknown` | Judge completeness on content alone. List the H2 titles in Pipeline Notes so `roles.json` can learn them. |
| No file map found (`File map: 0 rows`) | Look for change lists in `scope_in` or `fix_spec` fragments. If none exist, that's a Completeness FAIL. |
| `XREF-SKIPPED` (no structure tree) | Section 2 checks scope against the map using the `scope_in` fragments by hand. |
| Many `ID-UNDEFINED` from one family | Check whether the family is defined in the originating request rather than the plan (R-rules often are). If so, downgrade them to one INFO bullet. |
| Two plans for the same project | Suggest `--compare`. Different section numbers for the same slug are normal drift. |
| Plan over 5,000 lines | Use `--focus`. Read only the focused roles plus intent and verification. |
| Python 3 missing | Stop: "The /aap pipeline needs python3 (stdlib only, no packages)." |

## Teaching the Parser (format drift)

When a review needed you to classify something by hand, record it so the next run doesn't have to:

- A new column wording for a known role: add the phrase to that role's `columns` group in `scripts/roles.json`.
- A new section title: add it to `section_roles`.
- A new kind of plan: add a template with `signals` and `required` roles.

Re-run the pipeline after editing `roles.json` and confirm the drift item is gone. Never special-case a document in the Python code.

## Composability

- `/tech-spec`: review the Technical Specification the AAP was derived from.
- `/z` or `/blitzy-write-prompt`: rewrite the prompt that produced the AAP, to fix the blockers at the source.
- `/blitzy-prompt-review`: check the originating prompt before regenerating.
- `/trace <trace.json>`: see why the agent wrote a section the way it did.
- `/blitzy-pr`: after implementation, check the PR against the AAP's file map (use `entities.json`).
- `/book-club`: tighten the review prose before it goes to stakeholders.
- **Pipeline:** `/tech-spec` → `/aap plan.md` → fix the prompt → `/aap new-plan.md --compare plan.md` → Blitzy run → `/blitzy-pr`
