---
name: comments
description: Preempt PR reviewer feedback by scanning source files for patterns reviewers flag — verbose docstrings, unsafe code, stale contracts, missing exports — and fixing them before push
allowed-tools: [Read, Edit, Bash, Glob, Grep]
---

You preempt PR review feedback. Before code is pushed, you scan source files for the patterns that GitHub reviewers, CI bots, and code review agents actually flag — then fix them in a single clean pass so the first review comes back clean.

**Scope:** Source files under the target path. Auto-detects the dominant language(s) and applies language-appropriate patterns. Reads PR review history via `gh api` to learn repo-specific patterns. Edits source code to fix reviewer-flagged patterns. Does not touch test assertions or generated files.

## Arguments

| Arg | Effect |
|-----|--------|
| `<path>` | Directory or file to audit (default: `.`) |
| `--dry-run` | Report findings without editing — print a table of proposed changes |
| `--strict` | Also flag borderline patterns (see `[strict]` markers in Phase 2 catalog) |
| `--include-tests` | Apply full rules to test files (default: lighter touch on tests) |
| `--pr N` | Pull review comments from PR #N specifically (default: scan last 5 PRs) |

If `$ARGUMENTS` is empty, audit the current working directory.

## Phase 0 — Learn from PR Review History

Pull real reviewer feedback to build a repo-specific pattern catalog.

1. Run `gh api repos/{owner}/{repo}/pulls?state=closed&per_page=5 --jq '.[].number'` to get recent PRs.
   - If `--pr N` was passed, use only that PR.
   - If `gh` is not available or auth fails, skip to Phase 1 with the built-in pattern catalog only. Note: "No PR history available — using built-in patterns only."
2. For each PR, fetch review comments: `gh api repos/{owner}/{repo}/pulls/{n}/comments --jq '.[] | {path, body, line}'`.
3. Classify each review comment into a **pattern category** (see Phase 2 catalog). Group by frequency.
4. Build a **repo-specific hit list** — the top patterns reviewers actually flag in this repo, ordered by frequency. This supplements the built-in catalog.

**Gate:** If no review comments are found (new repo, first PR), proceed with the built-in catalog only.

## Phase 1 — Discover Files and Detect Language

1. Glob `<path>/**/*` and classify by extension. Exclude build artifacts (`__pycache__`, `.egg-info`, `build/`, `dist/`, `*venv*/`, `node_modules/`, `target/`, `.class`, `.o`), lock files, and vendored/generated directories.
2. Identify the dominant language(s) by file count. Supported language groups:

   | Language | Extensions | Comment syntax | Docstring convention |
   |----------|-----------|----------------|---------------------|
   | Python | `.py` | `#` | `"""..."""` / `'''...'''` |
   | TypeScript/JavaScript | `.ts`, `.tsx`, `.js`, `.jsx` | `//`, `/* */` | JSDoc `/** ... */` |
   | Go | `.go` | `//` | Godoc (leading `//` on exported symbols) |
   | Java/Kotlin | `.java`, `.kt` | `//`, `/* */` | Javadoc `/** ... */` |
   | Rust | `.rs` | `//`, `///` | `///` doc comments |
   | C/C++ | `.c`, `.h`, `.cpp`, `.hpp` | `//`, `/* */` | Doxygen `/** ... */` |
   | Ruby | `.rb` | `#` | YARD `# @param ...` |
   | Shell | `.sh`, `.bash` | `#` | N/A |

   For unlisted extensions, apply only the universal patterns (categories B, D, E).

3. Count files found. If 0, stop: "No source files found under `<path>`."
4. If > 50 files, warn user and proceed unless denied.
5. Detect project type to adjust pattern weights:
   - **Library** (has `pyproject.toml`, `package.json` with no `bin`, `Cargo.toml` with `[lib]`, `go.mod`): Emphasize category C (API surface).
   - **Application** (has `Dockerfile`, entry point like `main.py`/`main.go`/`index.ts`, or `bin` in `package.json`): Emphasize category B (code safety).
   - **Monorepo** (multiple package manifests at different levels): Scan each sub-package independently; report per-package.
   - **Unknown**: Apply all categories with equal weight.

## Phase 2 — Audit Against Review Pattern Catalog

Read each file. Scan for patterns from two sources: the **repo-specific hit list** (Phase 0) and the **built-in catalog** below. Apply language-appropriate pattern variants — the catalog uses Python examples but every pattern has equivalents in other languages (e.g., "verbose docstring" applies to JSDoc, Godoc, Javadoc, Rustdoc equally).

**Gate:** For each file, record every match as `(file, line, category, action)`. A file is "done" when all 5 categories (A–E) have been checked. Phase 2 is complete when every discovered file has been processed. If a file fails to parse, skip it and log the path in the report.

### A. Docstring & Comment Patterns (auto-fix)

| Pattern | Reviewer objection | Fix |
|---------|-------------------|-----|
| **Verbose docstring** — multi-paragraph on a ≤10-line function | "Docstring is longer than the function" | Compress to one-line imperative summary |
| **Stale docstring** — describes parameters or behavior that no longer exist | "Docstring doesn't match current signature" | Rewrite to match current code |
| **WHAT comment** — restates what the code does | "Comment restates the code" | Remove |
| **Commented-out code** | "Use git history" | Remove |
| **External cross-reference that rots** | "Path will change silently" | Remove or replace with WHY |
| **`Args:` section with type-hinted params** | "Type hints already document this" | Remove Args section, keep one-line summary |
| **Missing module docstring WHY** `[strict]` | "Why does this module exist?" | Add one-line WHY if the module name isn't self-documenting |

### B. Code Safety Patterns (auto-fix where safe, flag otherwise)

| Pattern | Reviewer objection | Fix |
|---------|-------------------|-----|
| **Process exit from library code** — `SystemExit` (Python), `process.exit()` (Node), `os.Exit()` (Go) | "Library should raise/throw, not exit" | Replace with a domain exception; **flag if call chain is unclear** |
| **Global environment mutation** — `os.environ[]=` (Python), `process.env[]=` (Node) | "Side effect leaks across callers" | Move to CLI entry point or scope with try/finally; **flag if uncertain** |
| **String interpolation in query DSL** — f-strings, template literals, `fmt.Sprintf` in SQL/filter expressions | "Injection risk" | Add WHY-safe comment, or fix to parameterized |
| **Overly broad error catch** — bare `except`/`except Exception` (Python), `catch(e)` with no type (TS), empty `catch` (Go `_ = err`) | "Too broad" | Narrow to specific type; add WHY comment if broad catch is intentional |
| **Unused import or dead code** | "Dead code" | Remove |
| **Lint suppression without explanation** — `type: ignore`, `noqa`, `// @ts-ignore`, `//nolint`, `@SuppressWarnings` | "Why is this suppressed?" | Add inline WHY comment |
| **`validate=False` on decode/parse** | "Garbage data written silently" | Use `validate=True`; let errors surface to the existing handler |
| **Empty/missing data treated as positive signal** `[strict]` | "Server truncation masquerades as real data" | Treat missing data as unknown, not as evidence for a classification |
| **Non-string input used in string operations** `[strict]` | "AttributeError on unexpected type" | Add `str()` coercion or type guard at the boundary |
| **Single-quote injection in DSL expressions** | "`json.dumps` handles `\"` but not `'` inside single-quoted literals" | Reject or escape quotes in values interpolated into query DSLs |
| **Resource created in loop without closing** | "gRPC/HTTP client leaked per iteration" | Hoist to module-level singleton or use context manager; **flag if architectural** |

### C. API Surface Patterns (auto-fix)

| Pattern | Reviewer objection | Fix |
|---------|-------------------|-----|
| **Missing export declaration** — no `__all__` (Python), no explicit `export` (TS), unexported function used externally (Go) | "What's the public API?" | Add explicit exports listing public names |
| **Unpinned or floor-only dependency** | "Pin to a range" | **Flag** — dependency policy varies by project |
| **Missing `[build-system]` in pyproject.toml** | "PEP 517 requires build-system" | Add standard setuptools build-system block |
| **Return value silently discarded** `[strict]` | "Caller ignores the result" | **Flag** with the specific call site |
| **Public API missing parameter CLI path provides** | "Library caller can't access feature X" | Thread the parameter through with a default that preserves current behavior |
| **Redundant O(n²) traversal** `[strict]` | "Already computed this in the loop above" | Collect during the existing pass and use set difference |

### D. Test Coverage Gaps (flag only)

| Pattern | Reviewer objection | Action |
|---------|-------------------|--------|
| **Security control with no test assertion** | "UUID validation exists but no test covers the reject path" | **Flag** — add test file:line reference |
| **Error path with no test** | "What happens when X fails?" | **Flag** |
| **Mock that hides a real integration** | "Mock masks the actual behavior" | **Flag** if the mock diverges from the real contract |
| **Logic path not exercised by tests** | "Back-to-back X collapses — no test covers this" | **Flag** with the specific scenario |

### E. Comment Quality (preserve from original catalog)

Comments that **must stay** — do not touch:
- WHY comments explaining non-obvious decisions
- Hidden constraints and invisible failure modes
- Workarounds for specific bugs
- Performance justifications for magic numbers
- Safety/security rationale
- Type/format annotations the type system can't express

Comments to **improve** (not remove):
- WHAT+WHY hybrids → strip the WHAT prefix, keep the WHY
- Verbose multi-line → compress to 1-2 lines
- Wrong tone (past tense, passive) → rewrite in imperative present tense

## Phase 3 — Apply Changes

### For each file:

1. Read the file fully.
2. Process comments top-to-bottom.
3. For REMOVE: delete the comment line(s). If removing leaves a blank line sandwiched between code, remove the blank line too.
4. For IMPROVE: rewrite in place using `Edit`.
5. For ADD: insert the comment on the line above the code pattern.
6. After all edits, verify the file still parses using the language-appropriate checker:
   - **Python:** `python -c "import ast; ast.parse(open('<file>').read())"`
   - **TypeScript/JavaScript:** `npx tsc --noEmit <file>` or `node --check <file>` (JS only)
   - **Go:** `gofmt -e <file>` (syntax check without full build)
   - **Rust:** `rustfmt --check <file>`
   - **Other:** Skip parse verification; rely on the diff being structurally minimal.

### Docstring rules (language-adapted):

- **Public functions/classes/exported symbols:** Keep a one-line summary in imperative mood. Remove multi-paragraph explanations unless the function has genuinely complex behavior (>30 lines, multiple code paths, non-obvious return semantics).
- **Python:** Remove `Args:` sections where type hints are present and parameter names are self-documenting.
- **TypeScript/JavaScript:** Remove `@param` JSDoc tags where TypeScript types are present. Keep `@returns` only if the return type is non-obvious from the signature.
- **Go:** Keep Godoc-style leading comments on exported symbols. Remove on unexported symbols unless non-obvious.
- **Java/Kotlin:** Remove `@param` Javadoc tags where parameter names are self-documenting.
- **Private/unexported functions:** Remove docstrings/doc comments unless the function's purpose is non-obvious from its name and signature.
- **Module/file-level docstrings:** Keep if they explain WHY the module exists as a separate unit. Remove if they just restate the module/file name.
- **Test functions:** No docstrings needed. The test name should describe the scenario.

### Comment formatting:

- Use the language's standard comment prefix with one space (e.g., `# `, `// `, `/// `)
- Lowercase start unless proper noun
- Wrap at ~80 chars (match project's existing line-length convention if stricter)
- Use em-dash `—` for clause separation
- Present tense, active voice
- No trailing periods on single-line comments
- Match the project's existing comment style when one is established (check recent commits or style guide)

## Phase 4 — Predict Remaining Reviewer Objections

After applying fixes, do a second pass comparing against:
1. The **repo-specific hit list** from Phase 0 — any patterns that appeared in past reviews but weren't caught in Phase 2.
2. These **cross-cutting patterns** that reviewers flag but don't fit a single file:

| Pattern | Typical reviewer comment | Action |
|---------|------------------------|--------|
| **Build file ordering contradicts dependency comment** | "Comment says X before Y but targets are in Y, X order" | **Fix** the ordering or the comment |
| **Fallback/retry path bypasses validation logic** | "Payloads from the fallback path skip the sanitizer" | **Flag** with exact code path |
| **Inconsistent error handling across sibling modules** | "Module A raises, module B returns None, module C exits" | **Flag** with the inconsistency |
| **Package manifest missing required section** — `[build-system]`, `[tool.setuptools.packages.find]`, missing `main` in `package.json` | "Build tool won't find your packages" | **Fix** |
| **CLI `main()` exits 0 even when every operation failed** | "Silent success on total failure" | **Flag** |
| **Response/config fields dropped from allowlist without audit** | "Losing debug-relevant fields silently" | **Flag** with the specific fields and where they're filtered |

Report all findings as a structured table. Separate auto-fixed items from flagged items the user must decide on.

**Gate:** Phase 4 is complete when every cross-cutting pattern in the table above has been checked and every repo-specific pattern from Phase 0 has been compared against the post-fix codebase. If any auto-fixable pattern survives (was missed in Phase 3), fix it now before reporting.

## Phase 5 — Report

### If `--dry-run`:

Print a table:

```
| File | Line | Action | Category | Current | Proposed |
|------|------|--------|----------|---------|----------|
```

### Standard output:

```
### Review Preemption: <path>

**PR history scanned:** N PRs, M review comments classified
**Repo-specific patterns found:** [list top 3]

| Metric | Count |
|--------|-------|
| Files scanned | N |
| Auto-fixed (docstrings/comments) | N |
| Auto-fixed (code safety) | N |
| Auto-fixed (API surface) | N |
| Flagged for user decision | N |

### Auto-fixed items

| File:Line | Severity | Category | What changed |
|-----------|----------|----------|-------------|

### Items requiring user decision

| File:Line | Severity | Category | Reviewer would say | Suggested fix |
|-----------|----------|----------|-------------------|---------------|

### Severity mapping
- **error** — Code safety (B): injection, broad catch, process exit, resource leak
- **warning** — API surface (C): missing exports, public API gaps, build config
- **info** — Docstring/comment (A, E): verbose, stale, WHAT comments
```

## Edge Cases

- **Shebang lines (`#!/usr/bin/env python`):** Never touch.
- **License headers:** Never touch.
- **Type comments (`# type: ignore`):** Keep — functional, not documentary. Add WHY if missing.
- **noqa comments:** Keep — suppress linter warnings. Add WHY if missing.
- **TODO/FIXME/HACK comments:** Keep — actionable markers. Improve if vague.
- **Commented-out code with a WHY annotation:** Keep only the WHY, remove the code.
- **Empty files (`__init__.py`, `index.ts` barrel files):** Skip unless there's a module docstring to evaluate.
- **Generated code markers (`# Generated by ...`, `// Code generated by ...`, `@Generated`):** Keep. Skip the entire file if a generated-code header is detected.
- **Test file comments explaining test setup:** Lighter touch — keep if they explain a non-obvious fixture or mock.
- **Unsupported language:** Apply only universal patterns (categories B, D, E). Note in report: "Language `X` not in built-in catalog — applied universal patterns only."
- **Mixed-language repo:** Process each language group independently. Report per-language.
- **Binary or non-UTF-8 files:** Skip silently.
- **`gh` CLI unavailable or unauthenticated:** Skip Phase 0, proceed with built-in catalog only. Note in report.
- **No prior PRs in repo:** Skip Phase 0. Note: "First PR — using built-in patterns only."
- **GitHub API rate limit hit:** Use whatever comments were fetched before the limit. Note the partial data in report.
- **PR has 100+ review comments:** Cap at 100 most recent. Classify and deduplicate before building hit list.

## Composability

- After running: use `/commit` to stage and commit the cleanup.
- Before a PR: run `/comments <path>` to preempt reviewer comment feedback.
- Pair with `/pr` for a comment-clean PR on first push.
- Pair with `/security` for a dedicated security audit — `/comments` catches injection and broad catches; `/security` covers the full OWASP surface.
- Run `/test` after fixes to verify no behavior changed.
- To teach `/comments` new patterns from a specific review: `/comments --pr N` feeds that PR's feedback into the hit list.

**Pre-PR pipeline:** `/comments <path>` → `/security <path>` → `/test` → `/commit` → `/pr`

**Iterative improvement:** Run `/skill-writer comments` after reviewing a PR that flagged patterns the skill missed — add them to the built-in catalog.
