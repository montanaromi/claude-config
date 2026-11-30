# AAP Review Rubric (Reporter Stage)

Each review section is fed by deterministic parser checks, which you confirm or dismiss, plus judgment work that no check can do. Severity tags are **[CRITICAL]**, **[WARNING]**, and **[INFO]**.

## Section status rules (feed the Scorecard)

- **FAIL:** an unresolved CRITICAL, or a confirmed blocker: "done" can't be reached, a gate contradicts the plan's own order, or a required section is missing for this template.
- **WARN:** at least one confirmed WARN finding, and no blockers.
- **PASS:** no confirmed findings above INFO.

## 1. Navigability

| Parser input | Your work |
|--------------|-----------|
| Invariants F1 and F2, template and scores, Section Map, `DRIFT-*`, `TEMPLATE-*` | Confirm that every content area (intent, file map, scope, deps, plan/execution, rules, verification) maps to a fragment, and use the plan's own § numbers in the rest of the review. Don't critique the structure. PASS unless a content area is missing or an invariant failed. |

## 2. Internal Consistency

| Parser input | Your work |
|--------------|-----------|
| `XREF-MAP-STRUCT`, `XREF-STRUCT-MAP` (map ↔ target tree, glob-aware) | Confirm each one by opening both lines. A path in the tree with no map row matters when the plan says nothing outside the map may be created. |
| `MAP-DUPLICATE`, `DEP-CONFLICT`, `DEP-MENTION` (pin vs prose version) | Decide which value is authoritative and name the line to fix. |
| `COUNT-UNVERIFIED` (stated N vs table rows) | Rows often group several items. Count the items and confirm or dismiss. |
| `ID-UNDEFINED` (referenced, never defined) | Decide whether the ID lives in the originating request or is a real gap. |
| *(judgment)* | Rules versus dependency edges (a forbidden crate edge that a test needs). Checkpoint order versus the files each gate needs. One ID used with two meanings. A route prefix or proxy that the frontend and API define differently. |

## 3. Completeness

| Parser input | Your work |
|--------------|-----------|
| `MAP-NO-PURPOSE`, `MAP-UNPARSED`, `MAP-ACTION` | Rows with no purpose, an unreadable path cell, or an unknown action. |
| `DEP-UNPINNED`, `DEP-LOOSE` | Major-only pins are fine when the plan says so (for example `.nvmrc`). Otherwise ask for an exact version. |
| `TEMPLATE-MISSING`, `SECTION-EMPTY` | An empty section whose substance lives elsewhere is INFO; say where it lives. One that's truly absent is a FAIL. |
| `MAP-WILDCARD` + `entities.json` globs | Wildcard rows with no enumerated file names leave the file count unbounded. List them. |
| *(judgment)* | A test for each major component. Module roots (`mod.rs`, `index.ts`, `__init__.py`) for every directory of modules. Generated artefacts and the command that generates each one. |

## 4. Feasibility

| Parser input | Your work |
|--------------|-----------|
| Tier, `MAP-WILDCARD`, LoC total | Is the scope realistic for one autonomous run? |
| `OPEN-HALT`, `OPEN-ITEM` | Items that need a human can block an unattended run. If the completion definition depends on them, it's a FAIL. |
| *(judgment)* | Environment preconditions: Docker, a live DB for compile-time SQL, toolchains. Checkpoint gates that need files from later checkpoints. Reviews that must happen before code. Version incompatibilities. |

## 5. Ambiguity

| Parser input | Your work |
|--------------|-----------|
| `PLACEHOLDER`, `OPEN-ITEM`, `ID-UNDEFINED`, `ID-HOLLOW` | Each one needs a named decision-maker and the place where the decision gets recorded. |
| *(judgment)* | Criteria with no pass condition. Checks that would fail correct code (for example a scan that matches a required test fixture). Scope items that could be read either way. Rules with no enforcement. |

## 6. LoC Estimate

Start from the parser's layer table. Refine it with what you read:

- Wildcard rows: replace ×4 with the count the plan implies ("one module per program (22)").
- Domain-heavy layers (business rules, codecs, handlers) run above baseline. Config and docs run below it.
- Generated files (lockfiles, OpenAPI, `.sqlx`) count as 0.
- Present it as Low / Mid / High, and compare it with any LoC figure the plan states.

## 7. Risk Summary

List the top 3–5 risks: `| # | Risk | Severity | Impact | Recommendation | Evidence |`. Every risk cites a finding ID or a line.

## Output Format

The review has three readers at three depths: stakeholders want go/no-go, the submitter needs decisions and fixes, and agents need addresses. Write in this order, and let each reader stop where they are done. Conclusions come first. Group findings by who acts, not by rubric section.

```
# AAP Review: <plan title or file stem>

## Decision Brief            (≤ 250 words; readable standing up)
<Sentence 1: the news, e.g. "An autonomous run cannot reach Done: six halts are BLOCKED and E29 needs a signature.">
<Sentence 2: what is strong, in one line, e.g. "Every stated count matches its table and the pins agree.">
**Ready:** X/7 PASS | **Warnings:** Y | **Blockers:** Z — <Address blockers / Ready with caveats / Ready>

| Decision needed before launch | Owner | Where in the plan | Default if unanswered |
|------|------|------|------|
(more than 6 rows is itself a finding: say so)

## Scorecard
| # | Section | Status | One-line reason |
(the 7 rubric sections: Navigability, Internal Consistency, Completeness, Feasibility, Ambiguity, LoC, Risk)

## Decide Before Launch   (human decisions: halts, open escalations, undefined IDs the user owns)
## Fix in the Prompt, Then Regenerate   (systemic issues Blitzy would repeat)
## Plan Edits   (local fixes the executing agent or a reviewer can apply)
Each item, most severe first:
- **[SEVERITY] <problem in one sentence>.** Fix: <the one recommended fix>; alternative: <if the choice is the user's>.
  Evidence: "<≤ 12-word quote from the plan>" (L1058 · XREF-STRUCT-MAP-001)

## LoC Estimate
| Layer | CREATE | MODIFY | Low | Mid | High | Basis |

## Risks
| # | Risk | Severity | Impact | Recommendation | Evidence |

## Appendix
- A. Navigability: section map highlights and template
- B. Verified as consistent: counts that match, IDs that resolve, pins that agree (one line each)
- C. Dismissed Findings: | Finding ID | Reason |
- D. Pipeline Notes: drift handled by hand, roles.json suggestions
- E. Agent layer: pipeline dir path; index.json, findings.json, entities.json, fragments/
```

Wording rules:
- State the recommended fix first and name an alternative only when the choice belongs to the user.
- Humans get a short quote from the plan; line numbers and finding IDs go in parentheses for agents.
- Severity ranks items inside a group. Don't put a badge on every line of the appendix.
- Parser internals never appear above the Appendix.

## Parser check reference

| Check | Meaning |
|-------|---------|
| `INV-F1` | Fragment coverage broken |
| `TEMPLATE-MISSING` / `TEMPLATE-UNKNOWN` | An expected role is absent / no template matched |
| `DRIFT-SECTION` / `DRIFT-TABLE` | A section title or a critical-section table matched no role |
| `SECTION-EMPTY` | A critical section has no body |
| `MAP-*` | File-map row problems (unparsed, no purpose, unknown action, duplicate, wildcard) |
| `XREF-*` | File map vs target structure tree |
| `DEP-UNPINNED` / `DEP-LOOSE` / `DEP-CONFLICT` / `DEP-MENTION` | Dependency pin problems |
| `ID-HOLLOW` | ID row exists but its definition says "not defined" (counts as undefined) |
| `ID-UNDEFINED` / `ID-UNREFERENCED` | ID family integrity (families are discovered from ID-shaped table columns) |
| `COUNT-UNVERIFIED` | Stated count differs from table rows and items |
| `PLACEHOLDER`, `OPEN-ITEM`, `OPEN-HALT` | Unresolved text and decisions |
| `TABLE-WIDTH` | Row cell count differs from the header |
