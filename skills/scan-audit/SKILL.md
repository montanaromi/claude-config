---
name: scan-audit
description: Analyze security scan findings (JSON), categorize by severity/CWE, identify false positives, rate scanner competency, and compare multiple scan configs
allowed-tools:
  - Read
  - Glob
  - Grep
  - "Bash(python3:*)"
  - "Bash(wc:*)"
  - "Bash(file:*)"
---

# Scan Audit — Security Findings Analyzer

Analyze security scan output in JSON format. Categorize findings by severity, CWE, and theme. Identify likely false positives. Rate the scanner's competency. When given multiple reports, compare coverage and produce a merged prioritized view. **Never modify source scan files.**

## Arguments

| Arg | Required | Description |
|-----|----------|-------------|
| `<path>` | Yes | Path to a JSON findings file, or a directory containing multiple findings files |
| `--compare` | No | Compare all JSON files found at `<path>` (default if directory contains 2+ files) |
| `--codebase <path>` | No | Path to the scanned codebase for false-positive verification via grep |
| `--focus <category>` | No | Limit analysis to a CWE category: `xss`, `injection`, `crypto`, `deps`, `secrets`, `config` |
| `--self-audit` | No | Append a self-audit section critiquing the analysis itself |

If `<path>` is empty, ask: "Provide the path to a security findings JSON file or directory."

## Phase 1 — Inject Data

### Step 1: Locate Files

If `<path>` is a directory, Glob for `*.json` files. If `--compare` is set or 2+ JSON files exist, enter **compare mode**. Otherwise analyze the single file.

If no JSON files found: "No JSON findings files found at `<path>`."

### Step 2: Validate Structure

Read each file. Verify it contains a JSON array of objects. Each object must have at minimum:
- `file` (string) — source file path
- `severity` (string) — severity rating
- `description` (string) — finding description

Optional fields: `line` (integer), `cwe` (string), `rule` (string).

If a file fails validation, report: "File `<name>` is not a valid findings array. Expected `[{file, severity, description}, ...]`." Skip that file and continue with remaining files.

### Step 3: Detect Scanner Profile

Infer the scanner type from finding patterns to calibrate false-positive analysis:

| Signal | Likely Scanner Type | Characteristics |
|--------|-------------------|-----------------|
| CVE references in descriptions, version-pinned deps | Dependency/config auditor (Trivy, Snyk, Grype) | Low false-positive rate, narrow scope, good CWE specificity |
| Pattern-match language ("Detected use of", "Found X with Y") | SAST pattern matcher (Semgrep, Bandit, CodeQL) | Broader scope, higher false-positive rate, may lack reachability analysis |
| Request/response data, endpoint references | DAST scanner (ZAP, Burp) | Runtime-validated, lower false-positive rate, limited to exposed surface |
| Mixed or unclear | Unknown | Apply no scanner-specific calibration |

Record the inferred type per file for use in Phase 3.

**Gate:** At least one valid findings file parsed with 1+ finding.

## Phase 2 — Parse

### Step 1: Normalize Severity

Map all severity values to a 4-tier scale:

| Input variants | Normalized |
|---------------|------------|
| critical, crit, P0 | Critical |
| high, error, P1 | High |
| medium, med, warning, P2 | Medium |
| low, info, note, P3 | Low |

If a severity value doesn't match, map to Medium and warn.

### Step 2: Categorize by CWE

Group findings into thematic categories:

| Category | CWEs |
|----------|------|
| Injection (SQLi, XSS, CMDi) | CWE-78, CWE-79, CWE-89, CWE-94, CWE-611 |
| Cryptographic | CWE-327, CWE-328, CWE-295 |
| Credentials & Secrets | CWE-256, CWE-798, CWE-522 |
| Dependencies | CWE-1104 |
| Configuration | CWE-614, CWE-1275, CWE-319, CWE-22 |
| Other / Unknown | CWE-Unknown, unlisted, missing |

For findings with no CWE, infer category from description keywords (e.g., "SHA1" -> Cryptographic, "shell=True" -> Injection).

### Step 3: Build Summary Tables

Produce:
1. **Severity distribution** — count and percentage per tier
2. **CWE frequency** — count per CWE, sorted descending
3. **Category breakdown** — count per thematic category
4. **File hotspots** — files with 3+ findings, sorted by count

**Gate:** Summary tables generated.

## Phase 3 — Analyze

### Pass 1: Thematic Clustering

Group findings into narrative themes beyond raw CWE categories. Identify composite exploit chains where multiple findings combine into a higher-impact attack path. For each theme:
- Name the theme (e.g., "DB Manager Default Password Takeover")
- List the constituent findings
- Assess composite severity (may be higher than individual findings)
- State the attack narrative in 1-2 sentences

### Pass 2: False Positive Assessment

Flag likely false positives using these heuristics:

| Heuristic | Example |
|-----------|---------|
| Logger string flagged as hardcoded secret but logs metadata, not the secret value | "Password reset email sent for user X" |
| Algorithm usage mandated by protocol spec | SHA1 in WebAuthn, MD5 in legacy protocol compliance |
| `exec()` in standard packaging contexts | `setup.py`, build scripts |
| Internal-only code paths flagged for user-input vulnerabilities | xmlrpc on internal RPC, shell=True with hardcoded args |
| Test/fixture files flagged as production credentials | `test_key.pem`, `fixtures/` |

If `--codebase` is provided, verify up to 10 suspected false positives by grepping the actual source to check reachability and context.

Estimate false positive rate as a percentage of total findings.

### Pass 3: Gap Analysis

Identify vulnerability classes absent from the report that would be expected for the codebase type:

| If the codebase has... | Expect findings in... |
|------------------------|-----------------------|
| Web endpoints / routes | XSS, CSRF, SSRF, auth bypass |
| Database access | SQL injection, IDOR |
| File upload/download | Path traversal, unrestricted upload |
| User-defined templates | Template injection |
| API layer (RPC, REST) | Auth, rate limiting, mass enumeration |
| Payment/financial logic | Business logic, price tampering |

List missing categories with a confidence qualifier ("likely gap" vs "possibly out of scope").

### Pass 4: Competency Rating

Score the scanner output on these dimensions (1-10):

| Dimension | What 10 looks like |
|-----------|--------------------|
| Accuracy | Zero false positives, correct CWE classification on every finding |
| Breadth | Covers all OWASP Top 10 categories relevant to the codebase |
| Depth | Follows data flows, validates reachability, identifies composite chains |
| Severity calibration | Severity distribution is realistic; composite risks rated appropriately |
| Actionability | Each finding includes remediation, CVSS, and proof-of-concept indicators |
| False positive discipline | <5% false positive rate with specific CWEs on every finding |

Provide a one-line justification per dimension. Compute an overall average.

**Gate:** All four passes completed.

## Phase 4 — Report

### Single Report Mode

```
## Security Scan Analysis: <filename>

**Findings:** <count> | **Scanner type:** <inferred> | **Estimated FP rate:** <N%>

### Severity Distribution

| Severity | Count | % |
|----------|-------|---|

### CWE Breakdown

| CWE | Category | Count |
|-----|----------|-------|

### Themes

**1. <Theme name> — <composite severity>**
<Attack narrative. Constituent findings listed.>

**2. <Theme name> — <composite severity>**
...

### Likely False Positives (<count>)

| # | File | Finding | Reason |
|---|------|---------|--------|

### Coverage Gaps

<Missing vulnerability classes with confidence qualifier>

### Competency Rating

| Dimension | Score | Note |
|-----------|-------|------|

**Overall: <avg>/10**

### Recommended Prioritization

| Priority | Category | Findings | Action |
|----------|----------|----------|--------|
| P0 — Immediate | ... | ... | ... |
| P1 — Urgent | ... | ... | ... |
| P2 — Plan fix | ... | ... | ... |
| P3 — Backlog | ... | ... | ... |
```

### Compare Mode

Produce the single-report analysis for each file, then append:

```
## Comparative Analysis

### Overlap

| Finding | <Config A> severity | <Config B> severity |
|---------|-------|-------|

### Exclusive to <Config A>

| Category | Count | Notable |
|----------|-------|---------|

### Exclusive to <Config B>

| Category | Count | Notable |
|----------|-------|---------|

### Merged Prioritization

| Priority | Category | True Findings | Source |
|----------|----------|---------------|--------|
| P0 | ... | ... | A only / B only / Both |

### Scanner Comparison

| Dimension | <Config A> | <Config B> |
|-----------|------------|------------|

**Estimated true positives after merge and triage: <N>**
```

### Self-Audit (if `--self-audit`)

Append a section that critiques the analysis itself:
- Claims made without evidence (e.g., codebase size estimates, coverage percentages)
- CVE references accepted without verification
- Gap analysis based on generic knowledge vs. actual codebase inspection
- Severity judgments that differ from the scanner's without stated justification
- Confidence level in the false positive assessment (verified vs. heuristic-only)

## Edge Cases

- **Non-JSON file provided:** Detect with `file` command. Report: "File is not JSON. Supported format: JSON array of finding objects." Stop.
- **Findings array is empty (`[]`):** Report: "Scan produced zero findings. Either the codebase is clean or the scanner was misconfigured. Cannot assess competency from zero findings."
- **Extremely large report (1000+ findings):** Warn "Large report — analysis truncated to top 200 by severity. Use `--focus` to drill into a category." Analyze top 200 by severity.
- **All findings same severity:** Flag in competency rating as poor severity calibration. Note: "Uniform severity distribution suggests the scanner lacks granular risk assessment."
- **No CWE fields on any finding:** Infer categories from descriptions. Dock competency score for CWE specificity. Note: "No CWE identifiers — categories inferred from descriptions."
- **Duplicate findings (same file, line, description):** Deduplicate before analysis. Report: "Removed N exact duplicates."
- **Findings reference files outside the codebase:** If `--codebase` is set and a finding's file path doesn't exist, flag: "Finding references non-existent path — possible stale scan or wrong codebase version."
- **Compare mode with 5+ files:** Warn: "Comparing N files. Pairwise analysis limited to unique-coverage and merged prioritization to keep output manageable."
- **Mixed scanner types in compare mode:** Note which scanner produced which file. Weight competency comparison by acknowledging different tool purposes.
- **Truncated descriptions:** Some scanners truncate long descriptions. If a description ends mid-sentence, note it but analyze what's available.

## Composability

- **To investigate a specific finding:** Run `/investigate "<finding description>"` with `--context <file-path>` for hypothesis-driven follow-up.
- **To locate vulnerable code:** Run `/triage` with the finding description to narrow the faulty code path.
- **To verify fixes:** Re-run the scan and run `/scan-audit` again to compare before/after.
- **To commit the report:** Run `/commit` to stage the analysis output.
- **Full security review pipeline:** `/scan-audit <findings.json>` -> `/investigate` (deep dives) -> fix -> `/scan-audit --compare` (verify remediation)
