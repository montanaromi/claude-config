#!/usr/bin/env python3
"""Stage 2 of the AAP pipeline: classify fragments and tables by role, extract
entities, and run deterministic checks.

Reads <out>/document.json from aap_fragment.py plus the source markdown.
Writes <out>/index.json, <out>/entities.json, <out>/findings.json, <out>/summary.md.
Classification knowledge lives in roles.json beside this script.
"""
from __future__ import annotations

import fnmatch
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROLE_THRESHOLD = 0.5

ACTION_RE = re.compile(r"^(CREATE|MODIFY|UPDATE|EDIT|DELETE|REMOVE|REFERENCE|RENAME|MOVE)\b(.*)", re.I)
ACTION_CANON = {"UPDATE": "MODIFY", "EDIT": "MODIFY", "REMOVE": "DELETE", "MOVE": "RENAME"}
BACKTICK_RE = re.compile(r"`([^`]+)`")
SEMVER_RE = re.compile(r"(?<![\w.])v?(\d+\.\d+(?:\.\d+)?(?:[-+][\w.]+)?)(?![\w.])")
EXACT_RE = re.compile(r"^\d+\.\d+\.\d+")
ID_TOKEN_RE = re.compile(r"^(?:`)?([A-Za-z]{1,4})-?(\d{1,3})([a-z]?)(?:`)?\b")
ID_ROLES = {"escalation", "halt", "id_definitions", "criteria", "rules", "checkpoints", "directives"}
ID_HEADER_TOKENS = {"id", "label", "rule", "criterion", "symbol", "checkpoint", "step", "#", "goal"}
TECH_TOKEN_RE = re.compile(r"^(?:[iuf](?:8|16|32|64|128|size)|i18n|l10n|a11y|e2e|k8s|s3|ec2|utf8|utf16|h[1-6]|sha\d+|md5|v\d+)$", re.I)
CONVENTIONAL_SUBDIRS = {"src", "tests", "test", "benches", "examples", "migrations", "queries", "bin", "e2e", "scripts", "compat"}
TREE_RE = re.compile(r"^((?:[│| ]   |    )*)[├└]── (.*)$")
LANG_EXT = {
    "frontend": {".tsx", ".ts", ".jsx", ".js", ".mjs", ".cjs", ".css", ".scss", ".html", ".vue", ".svelte"},
    "migrations": {".sql"},
    "config": {".toml", ".json", ".yaml", ".yml", ".conf", ".ini", ".lock", ".env", ".example", ".cfg", ".xml"},
    "docs": {".md", ".mdx", ".rst", ".txt"},
}


# ---------------------------------------------------------------- normalising

def norm_tokens(text: str) -> list[str]:
    text = BACKTICK_RE.sub(r"\1", text).lower()
    text = re.sub(r"[·/|()\[\]:,→—–\-_.\"'?]", " ", text)
    return [t for t in re.split(r"\s+", text) if t]


def phrase_in(phrase: str, tokens: list[str]) -> bool:
    toks = norm_tokens(phrase)
    if len(toks) == 1:
        return toks[0] in tokens
    joined = " " + " ".join(tokens) + " "
    return (" " + " ".join(toks) + " ") in joined


def strip_md(text: str) -> str:
    return re.sub(r"[*_]{1,2}([^*_]+)[*_]{1,2}", r"\1", BACKTICK_RE.sub(r"\1", text)).strip()


# ---------------------------------------------------------------- classification

def classify_sections(fragments: list[dict], reg: dict) -> None:
    by_id = {f["id"]: f for f in fragments}
    for f in fragments:
        toks = norm_tokens(f["title"])
        best, best_len = None, 0
        for role, phrases in reg["section_roles"].items():
            for p in phrases:
                if phrase_in(p, toks) and len(norm_tokens(p)) > best_len:
                    best, best_len = role, len(norm_tokens(p))
        if best:
            f["role"], f["role_source"] = best, "title"
        else:
            parent = by_id.get(f["parent"]) if f["parent"] else None
            f["role"] = parent["role"] if parent and parent.get("role") not in (None, "unknown", "container") else ("container" if f["level"] <= 1 else "unknown")
            f["role_source"] = "inherited" if parent and f["role"] not in ("unknown", "container") else "none"


def ancestors_roles(frag: dict, by_id: dict) -> list[str]:
    roles, cur = [], frag
    while cur:
        roles.append(cur.get("role"))
        cur = by_id.get(cur["parent"]) if cur["parent"] else None
    return roles


def classify_table(table: dict, frag_roles: list[str], reg: dict) -> tuple[str, float, list]:
    header_tokens = [norm_tokens(h) for h in table["headers"]]
    flat = [t for h in header_tokens for t in h]
    scored = []
    for role, spec in reg["table_roles"].items():
        groups = spec["columns"]
        hit = sum(1 for g in groups if any(any(phrase_in(p, h) for h in header_tokens) for p in g))
        col = hit / len(groups)
        sect = 1.0 if any(r in spec.get("sections", []) for r in frag_roles) else 0.0
        probe = col
        if "probe" in spec and table["rows"]:
            rx = re.compile(spec["probe"]["any_column"], re.I)
            ncols = len(table["headers"])
            best_col = max(
                sum(1 for r in table["rows"] if rx.search(strip_md(r[c] if c < len(r) else ""))) / len(table["rows"])
                for c in range(ncols)
            )
            probe = 1.0 if best_col >= 0.5 else 0.0
            if probe == 0.0 and "first_column" in spec["probe"]:
                rx0 = re.compile(spec["probe"]["first_column"])
                probe = 1.0 if sum(1 for r in table["rows"] if rx0.search(r[0])) / len(table["rows"]) >= 0.5 else 0.0
        score = round(0.65 * col + 0.25 * sect + 0.10 * probe, 3)
        if col >= 0.5:
            scored.append((score, role))
    scored.sort(reverse=True)
    unseen = [t for t in flat if not any(t in norm_tokens(p) for spec in reg["table_roles"].values() for g in spec["columns"] for p in g)]
    if scored and scored[0][0] >= ROLE_THRESHOLD:
        return scored[0][1], scored[0][0], unseen
    guess = scored[0] if scored else (0.0, None)
    table["best_guess"] = {"role": guess[1], "score": guess[0]}
    return "unknown", guess[0], unseen


def detect_template(fragments: list[dict], reg: dict) -> tuple[str, dict]:
    present = {f["role"] for f in fragments if f["level"] in (2, 3)}
    scores = {}
    for name, spec in reg["templates"].items():
        sig = spec["signals"]
        scores[name] = round(sum(1 for s in sig if s in present) / len(sig), 2)
    best = max(scores, key=scores.get)
    return (best if scores[best] >= 0.34 else "unknown"), scores


# ---------------------------------------------------------------- paths

def normalize_braces(s: str) -> str:
    """`{a.rs, b.rs (generated)}` -> `{a.rs,b.rs}` so the group reads as one path token."""
    def fix(m):
        alts = [re.sub(r"\s*\([^)]*\)", "", a).strip() for a in m.group(1).split(",")]
        return "{" + ",".join(a for a in alts if a) + "}"
    return re.sub(r"\{([^{}]*)\}", fix, s)


def brace_expand(s: str) -> list[str]:
    m = re.search(r"\{([^{}]*)\}", s)
    if not m:
        return [s]
    out = []
    for alt in m.group(1).split(","):
        out.extend(brace_expand(s[: m.start()] + alt.strip() + s[m.end():]))
    return out


def looks_like_path(s: str) -> bool:
    s = s.strip()
    if not s or " " in s or (len(s) > 200 and "{" not in s) or s.startswith(("-", "$", "http")) or "=" in s:
        return False
    if re.match(r"^(GET|POST|PUT|PATCH|DELETE)\b", s):
        return False
    return "/" in s or bool(re.search(r"\.[A-Za-z0-9]{1,6}$", s)) or s.startswith(".")


def package_root(anchor: str) -> str:
    parts = anchor.split("/")
    for i, seg in enumerate(parts[:-1]):
        if seg in CONVENTIONAL_SUBDIRS and i > 0:
            return "/".join(parts[:i])
    return "/".join(parts[:-1]) if not anchor.endswith("/") else anchor.rstrip("/")


def expand_cell(cell: str, roots: set[str]) -> list[str]:
    """A file cell is a small expression: backticked paths, brace groups, globs, and
    relative paths that inherit the first path's package root."""
    spans = [s for s in BACKTICK_RE.findall(cell)] or [p.strip() for p in re.split(r",|;|\s+and\s+", strip_md(cell))]
    spans = [normalize_braces(re.sub(r":\d+(?:[-–]\d+)?$", "", s.strip()).rstrip(",")) for s in spans]
    spans = [s for s in spans if looks_like_path(s)]
    out, anchor = [], None
    for s in spans:
        s = s.lstrip("./") if s.startswith("./") else s
        first = s.split("/")[0]
        relative = anchor is not None and first != anchor.split("/")[0] and (
            "/" not in s or first in CONVENTIONAL_SUBDIRS) and first not in roots
        if relative:
            base = package_root(anchor) if "/" in s else anchor.rsplit("/", 1)[0] if "/" in anchor else ""
            s = f"{base}/{s}" if base else s
        elif anchor is None:
            anchor = s
        out.extend(brace_expand(s))
    return out


def glob_to_re(pattern: str) -> re.Pattern:
    rx = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            rx += ".*"
            i += 2
            if i < len(pattern) and pattern[i] == "/":
                i += 1
        elif pattern[i] == "*":
            rx += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            rx += "[^/]"
            i += 1
        else:
            rx += re.escape(pattern[i])
            i += 1
    return re.compile("^" + rx + "/?$")


def glob_literal(p: str) -> str:
    return re.split(r"[*?\[]", p)[0].rstrip("/")


def is_glob(p: str) -> bool:
    return any(c in p for c in "*?[")


def covered(path: str, pool: dict) -> bool:
    """pool: {'files': set, 'dirs': set, 'globs': [(pattern, regex)]}."""
    if path in pool["files"] or path.rstrip("/") in pool["dirs"]:
        return True
    if any(path.startswith(d + "/") for d in pool["dirs"]):
        return True
    if is_glob(path):
        literal = re.split(r"[*?\[]", path)[0].rstrip("/")
        return any(f.startswith(literal) for f in pool["files"]) or any(
            d.startswith(literal) or literal.startswith(d) for d in pool["dirs"]) or any(
            g == path or fnmatch.fnmatch(literal, g) or glob_literal(g).startswith(literal)
            or literal.startswith(glob_literal(g)) for g, _ in pool["globs"])
    return any(rx.match(path) for _, rx in pool["globs"])


def parse_trees(code_blocks: list[dict], lines: list[str]) -> tuple[list[dict], set[str]]:
    entries, roots = [], set()
    for cb in code_blocks:
        body = lines[cb["start"]:cb["end"] - 1]
        if not any(TREE_RE.match(b) for b in body):
            continue
        root = ""
        for b in body:
            first = b.split()[0] if b.strip() else ""
            if first and not TREE_RE.match(b):
                root = "" if first in (".", "./") else first.rstrip("/") + "/" if first.endswith("/") else ""
                break
        stack: list[str] = []
        for offset, b in enumerate(body):
            m = TREE_RE.match(b)
            if not m:
                continue
            depth = len(m.group(1)) // 4
            text = normalize_braces(m.group(2).strip())
            tok = r"(?:\{[^{}\s]*\}|[^\s,{])+"
            lead = re.match(rf"((?:{tok},\s)*{tok})", text)
            name = lead.group(1) if lead else ""
            names = [n.strip().strip("`") for n in normalize_braces(name).split(", ")]
            name = names[0]
            if not name or any(" " in n for n in names):
                continue
            stack = stack[:depth]
            prefix = root + "".join(stack)
            for n in names:
                for p in brace_expand(prefix + n):
                    entries.append({"path": p.rstrip("/"), "dir": n.endswith("/"), "line": cb["start"] + 1 + offset,
                                    "fragment": cb["fragment"]})
            if name.endswith("/"):
                stack.append(name)
        if root:
            roots.add(root.rstrip("/"))
    return entries, roots


def split_listing(text: str) -> list[str]:
    toks, buf, depth = [], [], 0
    for ch in text:
        depth += ch == "{"
        depth -= ch == "}"
        if ch.isspace() and depth == 0:
            if buf:
                toks.append("".join(buf))
            buf = []
        elif not (ch.isspace() and depth > 0 and buf and buf[-1] in ",{"):
            buf.append(ch)
    if buf:
        toks.append("".join(buf))
    return toks


def parse_listings(code_blocks, lines, frag_ids, tree_entries):
    """Flat path listings (`crates/x/src/{a.rs, b.rs}` with wrapped continuation lines)
    inside structure sections. Paths inherit the tree root when their first segment is
    a directory under it."""
    root_dirs = {}
    for e in tree_entries:
        parts = e["path"].split("/")
        if len(parts) >= 2:
            root_dirs.setdefault(parts[1], parts[0])
    entries = []
    for cb in code_blocks:
        if cb["fragment"] not in frag_ids or cb["lang"] not in ("", "text", "txt", "plain"):
            continue
        body = lines[cb["start"]:cb["end"] - 1]
        if any(TREE_RE.match(b) for b in body):
            continue
        logical = []
        for off, b in enumerate(body):
            if logical and (b.startswith((" ", "\t")) or logical[-1][1].count("{") > logical[-1][1].count("}")):
                logical[-1][1] += " " + b.strip()
            elif b.strip():
                logical.append([cb["start"] + 1 + off, b.strip()])
        for ln, text in logical:
            for tok in split_listing(normalize_braces(re.sub(r"\s#.*$", "", text))):
                tok = tok.strip("`,")
                if not looks_like_path(tok) or "/" not in tok:
                    continue
                first = tok.split("/")[0]
                if first in root_dirs:
                    tok = f"{root_dirs[first]}/{tok}"
                for p in brace_expand(tok):
                    entries.append({"path": p.rstrip("/"), "dir": p.endswith("/"), "line": ln, "fragment": cb["fragment"]})
    return entries


# ---------------------------------------------------------------- extraction

def col_index(headers: list[str], phrases: list[str], default: int | None = None) -> int | None:
    for p in phrases:
        for i, h in enumerate(headers):
            if phrase_in(p, norm_tokens(h)):
                return i
    return default


def extract_file_map(tables, roots, default_action):
    entries = []
    for t in tables:
        h = t["headers"]
        ti = col_index(h, ["target file", "target", "file", "path"], 0)
        ai = col_index(h, ["transformation", "action", "change type", "operation", "mode"])
        si = col_index(h, ["source file", "source"])
        ki = col_index(h, ["key changes", "changes", "change", "purpose", "description"])
        for r_i, row in enumerate(t["rows"]):
            raw_action = strip_md(row[ai]) if ai is not None else ""
            m = ACTION_RE.match(raw_action)
            action = ACTION_CANON.get(m.group(1).upper(), m.group(1).upper()) if m else (default_action if not raw_action else raw_action.split()[0].upper())
            qualifier = m.group(2).strip(" ()") if m else ""
            paths = expand_cell(row[ti], roots)
            entries.append({
                "table": t["id"], "line": t["start"] + 2 + r_i, "cell": row[ti], "paths": paths,
                "action": action, "generated": "generat" in qualifier.lower(), "qualifier": qualifier,
                "source": row[si] if si is not None and si != ti else "",
                "purpose": row[ki] if ki is not None and ki not in (ti, ai) else "",
            })
    return entries


def split_top(text: str, sep: str) -> list[str]:
    """re.split that ignores separators inside (), [] or {}."""
    out, depth, last = [], 0, 0
    rx = re.compile(sep)
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(depth - 1, 0)
        elif depth == 0:
            m = rx.match(text, i)
            if m and m.end() > i:
                out.append(text[last:i])
                last = i = m.end()
                continue
        i += 1
    out.append(text[last:])
    return out


def split_name_version(name_cell: str, version_cell: str):
    """Cells pair positionally: `tower · 0.5 / tower-http · 0.6` with `0.5.3 / 0.6.11`, or
    `a, b, c` with `1.0.0, 2.0.0, 3.0.0`. A single version applies to every name."""
    name_txt = strip_md(name_cell)
    dev = bool(re.search(r"\(dev(?:dependenc(?:y|ies))?\)", name_txt, re.I))
    name_txt = re.sub(r"\s*\(dev(?:dependenc(?:y|ies))?\)", "", name_txt, flags=re.I)
    names = [n.strip() for n in split_top(name_txt, r"\s+/\s+(?=[A-Za-z@])|,\s+(?=[A-Za-z@])") if n.strip()]
    ver_txt = strip_md(version_cell)
    versions = [v.strip() for v in re.split(r"\s+/\s+|,\s+", ver_txt) if v.strip()]
    if len(names) != len(versions):
        versions = [ver_txt] * len(names)
    for n, v in zip(names, versions):
        name, _, request = n.partition(" · ")
        resolved = SEMVER_RE.findall(v.split("→")[-1]) or SEMVER_RE.findall(v)
        req = request.strip() or (v.split("→")[0].strip() if "→" in v else "")
        yield name.strip(), req, resolved[-1] if resolved else "", v, dev


def extract_deps(tables):
    deps = []
    for t in tables:
        h = t["headers"]
        ni = col_index(h, ["package", "name", "crate", "image", "tool", "library", "module"], 0)
        vi = col_index(h, ["exact version", "version", "exact tag", "tag", "pin"])
        ri = col_index(h, ["registry"])
        pi = col_index(h, ["purpose", "reason", "features", "why", "used by", "install"])
        if vi is None:
            continue
        for r_i, row in enumerate(t["rows"]):
            for name, req, resolved, raw, dev in split_name_version(row[ni], row[vi]):
                if not name:
                    continue
                major = re.search(r"(?<![\w.])v?(\d+)(?![\w.])", raw)
                status = ("exact" if EXACT_RE.match(resolved or "") else "range" if resolved
                          else "major-only" if major else "unpinned")
                resolved = resolved or (major.group(1) if major else "")
                deps.append({"name": name, "key": re.sub(r"[\s_]+", "-", name.lower()), "request": req,
                             "resolved": resolved, "raw_version": raw, "status": status, "dev": dev or "(dev)" in (row[ri] if ri is not None else ""),
                             "registry": strip_md(row[ri]) if ri is not None else "",
                             "purpose": row[pi] if pi is not None else "",
                             "table": t["id"], "line": t["start"] + 2 + r_i})
    return deps


def id_parts(cell: str):
    m = ID_TOKEN_RE.match(strip_md(cell).strip())
    if not m:
        return None
    fam = m.group(1)
    return fam, f"{fam}{int(m.group(2))}{m.group(3)}"


def extract_ids(tables, lines, code_ranges, reg):
    """An ID family is any short alpha prefix + number that heads the first column of
    a table in >= 60% of its rows. Families are discovered, not hard-coded."""
    defs: dict[str, dict] = {}
    fam_count: Counter = Counter()
    for t in tables:
        if not t["rows"]:
            continue
        parsed = [id_parts(r[0]) for r in t["rows"]]
        hits = [p for p in parsed if p]
        first_header = norm_tokens(t["headers"][0]) if t["headers"] else []
        if not hits or not (t.get("role") in ID_ROLES or set(first_header) & ID_HEADER_TOKENS):
            continue
        fams = Counter(p[0] for p in hits)
        id_shaped = len(hits) / len(t["rows"]) >= 0.6 and len(hits) >= 2
        accepted = {f for f, c in fams.items() if id_shaped or c >= 3}
        for r_i, p in enumerate(parsed):
            # A first cell that lists several IDs ("g1a, g1b") defines each of them.
            extra = [id_parts(x) for x in re.split(r",\s*|\s+and\s+", strip_md(t["rows"][r_i][0]))[1:]] if p else []
            for q in [x for x in extra if x and x[0] in accepted and x[1] not in defs]:
                defs[q[1]] = {"family": q[0], "table": t["id"], "line": t["start"] + 2 + r_i,
                              "text": strip_md(t["rows"][r_i][0])[:80], "role": t.get("role"),
                              "row": " | ".join(strip_md(c) for c in t["rows"][r_i][1:])[:300]}
                fam_count[q[0]] += 1
            if p and p[0] in accepted and p[1] not in defs:
                defs[p[1]] = {"family": p[0], "table": t["id"], "line": t["start"] + 2 + r_i,
                              "text": strip_md(t["rows"][r_i][0])[:80], "role": t.get("role"),
                              "row": " | ".join(strip_md(c) for c in t["rows"][r_i][1:])[:300]}
                fam_count[p[0]] += 1
    families = {f for f, c in fam_count.items() if c >= reg.get("id_families_min_defined", 2)}
    defs = {k: v for k, v in defs.items() if v["family"] in families}
    refs: dict[str, list[int]] = defaultdict(list)
    if families:
        fam_alt = "|".join(sorted(map(re.escape, families), key=len, reverse=True))
        rx = re.compile(rf"(?<![\w/.-])({fam_alt})-?(\d{{1,3}})([a-z]?)(?![\w-])")
        for ln, text in enumerate(lines, 1):
            if any(a <= ln <= b for a, b in code_ranges):
                continue
            for m in rx.finditer(text):
                ident = f"{m.group(1)}{int(m.group(2))}{m.group(3)}"
                if TECH_TOKEN_RE.match(m.group(0)) and ident not in defs:
                    continue
                refs[ident].append(ln)
    return defs, dict(refs), sorted(families)


# ---------------------------------------------------------------- checks

class Findings:
    def __init__(self):
        self.items = []
        self.counter = Counter()

    def add(self, check, severity, message, evidence=None, data=None):
        self.counter[check] += 1
        self.items.append({"id": f"{check}-{self.counter[check]:03d}", "check": check, "severity": severity,
                           "message": message, "evidence": evidence or [], **({"data": data} if data else {})})


def loc_layer(path: str) -> str:
    p = path.lower()
    if re.search(r"(^|/)(tests?|e2e|__tests__|spec)(/|$)|[._-](test|spec)\.\w+$|_test\.\w+$", p):
        return "tests"
    ext = "." + p.rsplit(".", 1)[-1] if "." in p.rsplit("/", 1)[-1] else ""
    name = p.rsplit("/", 1)[-1]
    if name in (".gitignore", ".env.example", "dockerfile", "makefile") or name.startswith(".env"):
        return "config"
    for layer, exts in LANG_EXT.items():
        if ext in exts:
            return layer
    return "source"


def run(out: Path, loc_create: int | None, loc_modify: int | None) -> dict:
    reg = json.loads((HERE / "roles.json").read_text())
    doc = json.loads((out / "document.json").read_text())
    lines = Path(doc["source"]).read_text(encoding="utf-8", errors="replace").splitlines()
    frags, tables = doc["fragments"], doc["tables"]
    by_id = {f["id"]: f for f in frags}
    F = Findings()

    for name, inv in doc["invariants"].items():
        if not inv["ok"]:
            F.add("INV-" + name.split("_")[0], "CRITICAL", f"Fragment invariant {name} violated", inv.get("errors"))

    classify_sections(frags, reg)
    template, template_scores = detect_template(frags, reg)

    drift_tables, unseen_tokens = [], Counter()
    for t in tables:
        frag = by_id[t["fragment"]]
        roles = ancestors_roles(frag, by_id)
        t["role"], t["role_score"], unseen = classify_table(t, roles, reg)
        if t["role"] == "unknown":
            unseen_tokens.update(u for u in unseen if len(u) > 3 and not u.isdigit())
        if t["role"] == "unknown" and any(r in reg["critical_section_roles"] for r in roles):
            drift_tables.append(t)
        if t["width_mismatches"]:
            F.add("TABLE-WIDTH", "INFO", f"{t['id']} has {t['width_mismatches']} rows whose cell count differs from the header",
                  [f"{frag['slug_path']}@L{t['start']}"])

    # Critical sections with no body (heading present, content elsewhere or missing)
    for f in frags:
        if f["role"] in reg["critical_section_roles"] and f["level"] >= 2:
            body = [l for l in lines[f["start"]:f["end"]] if l.strip()]
            has_children = any(g["parent"] == f["id"] for g in frags)
            if sum(len(l.strip()) for l in body) < 120 and not has_children:
                F.add("SECTION-EMPTY", "WARN", f"Section '{f['title']}' ({f['role']}) has no content; its substance may live "
                      "in other sections", [f"{f['slug_path']}@L{f['start']}"])

    # Template completeness
    present_roles = {f["role"] for f in frags}
    if template != "unknown":
        for req in reg["templates"][template]["required"]:
            if req not in present_roles:
                F.add("TEMPLATE-MISSING", "WARN", f"Template '{template}' expects a '{req}' section; none was classified")
    else:
        F.add("TEMPLATE-UNKNOWN", "WARN", f"No template matched (scores {template_scores}); completeness judged on content only")

    # Drift
    unknown_sections = [f for f in frags if f["level"] in (2, 3) and f["role"] == "unknown"]
    for f in unknown_sections:
        F.add("DRIFT-SECTION", "INFO", f"Section '{f['title']}' matched no role in roles.json",
              [f"{f['slug_path']}@L{f['start']}"])
    for t in drift_tables:
        frag = by_id[t["fragment"]]
        F.add("DRIFT-TABLE", "WARN", f"Table in a critical section was not classified: headers {t['headers']}; "
              f"best guess {t.get('best_guess')}", [f"{frag['slug_path']}@L{t['start']}"])

    # Entities: structure trees, file map
    code_ranges = [(c["start"], c["end"]) for c in doc["code_blocks"]]
    tree_entries, tree_roots = parse_trees(doc["code_blocks"], lines)
    struct_frag_ids = {f["id"] for f in frags if f["role"] == "structure"}
    tree_entries = [e for e in tree_entries if e["fragment"] in struct_frag_ids] or tree_entries
    tree_entries += parse_listings(doc["code_blocks"], lines, struct_frag_ids, tree_entries)
    fm_tables = [t for t in tables if t["role"] == "file_map"]
    roots = {e["path"].split("/")[0] for e in tree_entries} | tree_roots
    for t in fm_tables:
        for row in t["rows"]:
            ps = BACKTICK_RE.findall(row[0])
            if ps:
                roots.add(ps[0].split("/")[0])
    default_action = "MODIFY" if template == "bugfix" else "UNSPECIFIED"
    file_map = extract_file_map(fm_tables, roots, default_action)

    for e in file_map:
        if not e["paths"]:
            F.add("MAP-UNPARSED", "WARN", f"File-map cell yielded no path: {e['cell'][:80]!r}", [f"{e['table']}@L{e['line']}"])
        if not strip_md(e["purpose"]) or strip_md(e["purpose"]) in ("—", "-"):
            F.add("MAP-NO-PURPOSE", "WARN", f"File-map row has no key changes/purpose: {e['cell'][:60]}", [f"L{e['line']}"])
        if e["action"] not in ("CREATE", "MODIFY", "DELETE", "REFERENCE", "RENAME"):
            F.add("MAP-ACTION", "WARN", f"Unrecognised or missing action {e['action']!r} for {e['cell'][:60]}", [f"L{e['line']}"])

    seen_paths: dict[str, list[int]] = defaultdict(list)
    for e in file_map:
        for p in e["paths"]:
            seen_paths[p].append(e["line"])
    for p, lns in seen_paths.items():
        if len(lns) > 1:
            F.add("MAP-DUPLICATE", "WARN", f"`{p}` appears in {len(lns)} file-map rows", [f"L{l}" for l in lns])

    map_globs = sorted({p for p in seen_paths if is_glob(p)})
    if map_globs:
        F.add("MAP-WILDCARD", "INFO", f"{len(map_globs)} file-map entries are globs; their file counts are unbounded by the map",
              data={"globs": map_globs})

    # Cross-reference: map <-> structure tree
    xref = {"structure_entries": len(tree_entries), "map_not_in_structure": [], "structure_not_in_map": []}
    if tree_entries and file_map:
        spool = {"files": {e["path"] for e in tree_entries if not e["dir"] and not is_glob(e["path"])},
                 "dirs": {e["path"] for e in tree_entries if e["dir"]},
                 "globs": [(e["path"], glob_to_re(e["path"])) for e in tree_entries if is_glob(e["path"])]}
        mpool = {"files": {p for p in seen_paths if not is_glob(p) and not p.endswith("/")},
                 "dirs": {p.rstrip("/") for p in seen_paths if p.endswith("/")},
                 "globs": [(p, glob_to_re(p)) for p in map_globs]}
        ref_paths = {p for e in file_map if e["action"] == "REFERENCE" for p in e["paths"]}
        for p, lns in seen_paths.items():
            if p not in ref_paths and not covered(p, spool):
                xref["map_not_in_structure"].append(p)
                F.add("XREF-MAP-STRUCT", "WARN", f"`{p}` is in the file map but not in the target structure tree", [f"L{lns[0]}"])
        for e in tree_entries:
            if not e["dir"] and not covered(e["path"], mpool):
                xref["structure_not_in_map"].append(e["path"])
                F.add("XREF-STRUCT-MAP", "WARN", f"`{e['path']}` is in the target structure tree but no file-map row covers it",
                      [f"L{e['line']}"])
    elif file_map:
        F.add("XREF-SKIPPED", "INFO", "No directory tree found in a structure section; map↔structure check skipped")

    # Dependencies
    deps = extract_deps([t for t in tables if t["role"] == "dependency"])
    by_dep = defaultdict(list)
    for d in deps:
        by_dep[d["key"]].append(d)
        if d["status"] == "major-only":
            F.add("DEP-LOOSE", "INFO", f"`{d['name']}` is pinned to a major version only: {d['raw_version'][:40]!r}", [f"L{d['line']}"])
        if d["status"] == "unpinned":
            F.add("DEP-UNPINNED", "WARN", f"Dependency `{d['name']}` has no version: {d['raw_version'][:40]!r}", [f"L{d['line']}"])
    for key, ds in by_dep.items():
        versions = {d["resolved"] for d in ds if d["status"] == "exact"}
        if len(versions) > 1:
            F.add("DEP-CONFLICT", "WARN", f"`{ds[0]['name']}` is pinned to different versions: {sorted(versions)}",
                  [f"L{d['line']}" for d in ds])
    # Prose mentions of a pinned package with a different exact version
    for key, ds in by_dep.items():
        pinned = {d["resolved"] for d in ds if d["status"] == "exact"}
        name = ds[0]["name"]
        if not pinned or len(name) < 3 or " " in name:
            continue
        pinned |= {v.split("-")[0] for v in pinned}
        rx = re.compile(rf"(?<![\w@-]){re.escape(name)}`?\s*(?:@|=|v|/|version\s+)?\s*`?(\d+\.\d+\.\d+)\b", re.I)
        dep_lines = {d["line"] for d in ds}
        mism = []
        for ln, text in enumerate(lines, 1):
            if ln in dep_lines:
                continue
            for m in rx.finditer(text):
                before = text[:m.start()]
                if before.endswith("/") and re.search(r"@[\w.-]+/$", before):
                    continue  # `@scope/name` is a different package
                if m.group(1) not in pinned:
                    mism.append((ln, m.group(1)))
        if mism:
            F.add("DEP-MENTION", "INFO", f"`{name}` is pinned to {sorted(pinned)} but prose mentions "
                  f"{sorted({v for _, v in mism})}", [f"L{ln}" for ln, _ in mism[:8]])

    # IDs
    defs, refs, families = extract_ids(tables, lines, code_ranges, reg)
    def_lines = {v["line"] for v in defs.values()}
    reserved = {f"{m.group(1)}{int(m.group(2))}" for ln in lines
                for m in re.finditer(r"\b([A-Za-z]{1,4})-?(\d{1,3})\s+(?:onward|onwards|and later|and up|next)\b", ln)}
    for ident, lns in sorted(refs.items()):
        if ident not in defs and ident not in reserved:
            fam = re.match(r"[A-Za-z]+", ident).group(0)
            F.add("ID-UNDEFINED", "WARN", f"`{ident}` is referenced but no table row in this plan defines it (may live in the originating request)",
                  [f"L{l}" for l in lns[:6]])
    hollow_rx = re.compile(r"\b(not defined|undefined|definition required|no definition|to be defined)\b", re.I)
    for ident, d in sorted(defs.items()):
        if hollow_rx.search(d["row"]):
            F.add("ID-HOLLOW", "WARN", f"`{ident}` has a table row but its definition reads as missing: {d['row'][:100]}",
                  [f"L{d['line']}"], data={"refs": len(refs.get(ident, []))})
    for ident, d in sorted(defs.items()):
        if not [l for l in refs.get(ident, []) if l != d["line"]]:
            F.add("ID-UNREFERENCED", "INFO", f"`{ident}` is defined but never referenced elsewhere", [f"L{d['line']}"])

    # Stated counts vs table rows (headings and the sentence right before a table)
    nouns = "|".join(reg["count_nouns"])
    count_rx = re.compile(rf"(?<![\d.§])\b(?:all\s+)?(\d{{1,4}})\s+(?:[A-Za-z-]+\s+){{0,2}}?({nouns})\b", re.I)
    children = defaultdict(list)
    for f in frags:
        if f["parent"]:
            children[f["parent"]].append(f["id"])

    def subtree_tables(fid):
        out_t = [t for t in tables if t["fragment"] == fid]
        for c in children[fid]:
            out_t += subtree_tables(c)
        return out_t

    claims = []
    for f in frags:
        for m in count_rx.finditer(f["title"]):
            claims.append((int(m.group(1)), m.group(2).lower(), f["start"], subtree_tables(f["id"]), "heading"))
    for t in tables:
        for ln in range(max(t["start"] - 3, 1), t["start"]):
            if lines[ln - 1].lstrip().startswith("#"):
                continue
            for m in count_rx.finditer(lines[ln - 1]):
                if not m.group(0).lower().startswith("all") or int(m.group(1)) > 999:
                    continue
                claims.append((int(m.group(1)), m.group(2).lower(), ln, [t], "intro"))
    noun_claims = defaultdict(set)
    for n_, noun, ln, ts, kind in claims:
        noun_claims[noun].add((n_, ln))
        if not ts:
            continue
        sizes = set()
        for t in ts:
            sizes.add(len(t["rows"]))
            items = sum(len([x for x in re.split(r",\s*", strip_md(r[0])) if x]) for r in t["rows"])
            sizes.add(items)
        if n_ not in sizes:
            F.add("COUNT-UNVERIFIED", "INFO", f"Text states {n_} {noun} but the table(s) below have {sorted(sizes)} rows/comma-items; "
                  "confirm whether rows group several items",
                  [f"L{ln}"] + [f"{t['id']}@L{t['start']}" for t in ts[:3]])

    # Placeholders and open items
    ph_rx = re.compile(reg["placeholder"])
    for ln, text in enumerate(lines, 1):
        if any(a <= ln <= b for a, b in code_ranges):
            continue
        m = ph_rx.search(text)
        if m:
            F.add("PLACEHOLDER", "WARN", f"Placeholder text {m.group(0)!r}", [f"L{ln}"])
    open_rx = re.compile(reg["open_status"], re.I)
    open_items = []
    for t in tables:
        if t["role"] not in ("escalation", "halt") and by_id[t["fragment"]]["role"] not in ("open_decisions", "escalations", "halts"):
            continue
        si = col_index(t["headers"], ["status", "resolution", "decision"])
        for r_i, row in enumerate(t["rows"]):
            cell = row[si] if si is not None else " ".join(row[1:])
            if t["role"] == "halt" or open_rx.search(strip_md(cell)) or (si is not None and not strip_md(cell)):
                open_items.append({"table": t["id"], "line": t["start"] + 2 + r_i, "id": strip_md(row[0])[:40],
                                   "status": strip_md(cell)[:120], "kind": t["role"]})
    halts = [o for o in open_items if o["kind"] == "halt"]
    if halts:
        F.add("OPEN-HALT", "WARN", f"{len(halts)} halt cases block their bindings until a human decides",
              [f"L{o['line']}" for o in halts], data={"ids": [o["id"] for o in halts]})
    for o in open_items:
        if o["kind"] != "halt":
            F.add("OPEN-ITEM", "WARN", f"{o['id']}: status reads as unresolved — {o['status'][:80]}", [f"L{o['line']}"])

    # Normative statements per section
    norm_rx = re.compile(r"\b(MUST(?: NOT)?|SHALL(?: NOT)?|NEVER|must not|must|forbidden|required)\b")
    normative = Counter()
    for f in frags:
        for ln in range(f["start"], f["end"] + 1):
            if norm_rx.search(lines[ln - 1]):
                normative[f["id"]] += 1

    # LoC estimate
    ld = dict(reg["loc_defaults"])
    if loc_create:
        ld["source"] = loc_create
    if loc_modify:
        ld["modify"] = loc_modify
    layers = defaultdict(lambda: {"CREATE": 0, "MODIFY": 0, "globs": 0, "loc": 0})
    for e in file_map:
        if e["action"] not in ("CREATE", "MODIFY"):
            continue
        for p in e["paths"]:
            layer = "generated" if e["generated"] or p.endswith(".lock") else loc_layer(p)
            mult = 1
            if is_glob(p):
                # A count stated in the row ("One module per program (22)") beats the default multiplier.
                stated = re.search(r"\((\d{1,3})\)|\b(\d{1,3})\s+(?:files|modules|programs|screens|pages|handlers|tests|tables)\b",
                                   strip_md(e["purpose"]))
                n_stated = int(stated.group(1) or stated.group(2)) if stated else 0
                mult = n_stated if 0 < n_stated < 200 and len(e["paths"]) == 1 else ld["glob_multiplier"]
            per = ld["modify"] if e["action"] == "MODIFY" else ld[layer]
            L = layers[layer]
            L[e["action"]] += 1
            L["globs"] += 1 if is_glob(p) else 0
            L["loc"] += per * mult
    loc_total = sum(v["loc"] for v in layers.values())

    # ---------------------------------------------------------------- write outputs
    frag_ids_by_line = []
    for f in frags:
        frag_ids_by_line.append((f["start"], f["end"], f["id"]))

    def frag_at(ln):
        for a, b, fid in frag_ids_by_line:
            if a <= ln <= b:
                return fid
        return None

    for item in F.items:
        resolved = []
        for ev in item["evidence"]:
            m = re.search(r"L(\d+)", ev)
            if m and "@" not in ev:
                fid = frag_at(int(m.group(1)))
                ev = f"{by_id[fid]['slug_path']}@L{m.group(1)}" if fid else ev
            resolved.append(ev)
        item["evidence"] = resolved

    index = {
        "schema_version": doc["schema_version"], "source": doc["source"], "source_sha256": doc["source_sha256"],
        "total_lines": doc["total_lines"], "template": template, "template_scores": template_scores,
        "fragments": [{k: f[k] for k in ("id", "number", "title", "level", "slug_path", "role", "role_source",
                                         "start", "end", "file", "parent")} |
                      {"tables": [{"id": t["id"], "role": t["role"], "score": t["role_score"], "rows": len(t["rows"]),
                                   "headers": t["headers"], "line": t["start"]} for t in tables if t["fragment"] == f["id"]],
                       "normative_lines": normative.get(f["id"], 0)} for f in frags],
        "roles": {r: [f["id"] for f in frags if f["role"] == r] for r in sorted({f["role"] for f in frags})},
        "ids": {k: v | {"refs": refs.get(k, [])} for k, v in sorted(defs.items())},
        "id_families": families,
    }
    entities = {
        "file_map": file_map, "structure_tree": tree_entries, "dependencies": deps, "open_items": open_items,
        "xref": xref, "loc": {"layers": dict(layers), "total": loc_total, "defaults": ld},
    }
    sev_order = {"CRITICAL": 0, "WARN": 1, "INFO": 2}
    F.items.sort(key=lambda i: (sev_order[i["severity"]], i["id"]))
    (out / "index.json").write_text(json.dumps(index, indent=1))
    (out / "entities.json").write_text(json.dumps(entities, indent=1))
    (out / "findings.json").write_text(json.dumps({"source_sha256": doc["source_sha256"], "findings": F.items}, indent=1))
    return {"doc": doc, "index": index, "entities": entities, "findings": F.items, "drift_tokens": unseen_tokens,
            "tables": tables, "frags": frags}
