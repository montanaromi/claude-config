#!/usr/bin/env python3
"""AAP pipeline CLI: fragment -> parse -> summary for the reporter.

  aap.py run <plan.md> [--out DIR] [--loc-create N] [--loc-modify N] [--focus AREA] [--max-per-check N]
  aap.py query <plan.md|out-dir> <term>      # fragment id, section number, slug, ID (R18, E-12), or path
  aap.py compare <plan-a> <plan-b>           # two plans, or two out-dirs
Default out dir: ~/.cache/aap/<stem>-<sha8>/ (regenerated on every run).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import aap_fragment  # noqa: E402
import aap_parse  # noqa: E402

CACHE = Path.home() / ".cache" / "aap"
DOWNLOADS = Path.home() / "Downloads"


def resolve_input(arg: str | None) -> tuple[Path | None, str]:
    """No arg or `latest` -> newest AAP in ~/Downloads; `4` -> `agent_action_plan (4).md`;
    `0` -> `agent_action_plan.md`; anything else is a path. Returns (path, note)."""
    if arg is None or arg.lower() in ("latest", "last", "newest"):
        plans = sorted(DOWNLOADS.glob("agent_action_plan*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        pool = plans or sorted(DOWNLOADS.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not pool:
            return None, f"no agent_action_plan*.md or other .md file in {DOWNLOADS}"
        kind = "AAP" if plans else ".md file (no agent_action_plan*.md found)"
        return pool[0], f"> Using the most recently downloaded {kind}: `{pool[0]}`\n"
    if arg.isdigit():
        name = "agent_action_plan.md" if arg == "0" else f"agent_action_plan ({arg}).md"
        return DOWNLOADS / name, ""
    return Path(arg).expanduser(), ""
FOCUS = {
    "scope": {"scope", "scope_in", "scope_out", "source_inventory", "open_decisions"},
    "deps": {"dependencies"},
    "rules": {"rules", "special_instructions"},
    "integration": {"cross_cutting", "coverage", "cross_file", "structure"},
    "frontend": {"ui", "design_system"},
    "backend": {"structure", "patterns", "special_analysis", "coverage"},
    "verification": {"verification", "criteria", "bindings", "execution"},
    "bugfix": {"root_cause", "diagnostics", "fix_spec", "data_contract"},
}
FOCUS_CHECKS = {
    "scope": ("XREF", "MAP", "OPEN"), "deps": ("DEP",), "rules": ("ID", "PLACEHOLDER"),
    "integration": ("XREF", "COUNT"), "frontend": ("XREF", "COUNT"), "backend": ("XREF", "MAP", "COUNT"),
    "verification": ("ID", "OPEN", "COUNT"), "bugfix": ("MAP", "OPEN", "PLACEHOLDER"),
}


def default_out(src: Path) -> Path:
    sha = hashlib.sha256(src.read_bytes()).hexdigest()[:8]
    stem = re.sub(r"[^A-Za-z0-9]+", "-", src.stem).strip("-").lower()
    return CACHE / f"{stem}-{sha}"


def build(src: Path, out: Path, loc_create=None, loc_modify=None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    doc = aap_fragment.fragment(src)
    aap_fragment.write_fragments(doc, out)
    doc.pop("_lines")
    for c in doc["code_blocks"]:
        c.pop("lines")
    (out / "document.json").write_text(json.dumps(doc, indent=1))
    return aap_parse.run(out, loc_create, loc_modify)


def resolve_out(arg: str) -> Path:
    p = resolve_input(arg)[0] if (arg.isdigit() or arg.lower() in ("latest", "last", "newest")) else Path(arg).expanduser()
    if p.is_dir() and (p / "index.json").exists():
        return p
    if p.is_file():
        out = default_out(p)
        if not (out / "index.json").exists():
            build(p, out)
        return out
    sys.exit(f"AAP-ERROR: not an AAP file or pipeline output dir: {arg}")


# ---------------------------------------------------------------- summary

def summary(res: dict, out: Path, focus: str | None, max_per_check: int) -> str:
    idx, ent, findings, tables = res["index"], res["entities"], res["findings"], res["tables"]
    frags = idx["fragments"]
    sev = Counter(f["severity"] for f in findings)
    roles_tables = Counter(t["role"] for t in tables)
    fm = ent["file_map"]
    actions = Counter(e["action"] for e in fm for _ in e["paths"])
    n_paths = sum(len(e["paths"]) for e in fm)
    tier = "Small" if n_paths < 50 else "Medium" if n_paths <= 200 else "Large"
    L = []
    w = L.append
    w("# AAP Pipeline Output")
    w("")
    w(f"- **Source**: `{idx['source']}` ({idx['total_lines']:,} lines, sha256 `{idx['source_sha256'][:12]}`)")
    w(f"- **Pipeline dir**: `{out}`: `index.json`, `entities.json`, `findings.json`, `fragments/NNN-slug.md`")
    w(f"- **Template**: {idx['template']} (scores {idx['template_scores']})")
    w(f"- **Complexity tier**: {tier} ({n_paths} expanded file-map paths from {len(fm)} rows)")
    w(f"- **Fragments**: {len(frags)}; **tables**: {len(tables)} ({len(tables) - roles_tables.get('unknown', 0)} classified, "
      f"{roles_tables.get('unknown', 0)} unknown); **code blocks**: {len(res['doc']['code_blocks'])}")
    inv = res["doc"]["invariants"]
    w(f"- **Invariants**: F1 coverage {'ok' if inv['F1_coverage']['ok'] else 'FAILED'}; F2 fence-aware ok "
      f"({inv['F2_fence_aware']['fenced_heading_like_lines_ignored']} heading-like lines inside code ignored)")
    w(f"- **Findings**: {sev.get('CRITICAL', 0)} critical, {sev.get('WARN', 0)} warn, {sev.get('INFO', 0)} info")
    if focus:
        w(f"- **Focus**: `{focus}`: sections {sorted(FOCUS[focus])}, checks {FOCUS_CHECKS[focus]}")
    w("")
    w("## Section Map (role → address)")
    w("")
    w("| Role | § | Title | Lines | Fragment file | Tables (role:rows) |")
    w("|------|---|-------|-------|---------------|--------------------|")
    for f in frags:
        if (f["level"] > 3 and not f["tables"]) or f["role"] == "container":
            continue
        if focus and f["role"] not in FOCUS[focus] and f["level"] > 2:
            continue
        tb = ", ".join(f"{t['role']}:{t['rows']}" for t in f["tables"]) or ""
        role = f["role"] + ("*" if f["role_source"] == "inherited" else "")
        w(f"| {role} | {f['number'] or ''} | {f['title'][:48]} | {f['start']}–{f['end']} | `{f['file']}` | {tb} |")
    w("")
    w("`*` = role inherited from the parent section.")
    w("")
    w("## Entities")
    w("")
    deps = ent["dependencies"]
    dep_status = Counter(d["status"] for d in deps)
    w(f"- **File map**: {len(fm)} rows → {n_paths} paths ({', '.join(f'{k} {v}' for k, v in actions.most_common())}); "
      f"{sum(1 for e in fm for p in e['paths'] if aap_parse.is_glob(p))} globs")
    w(f"- **Structure tree**: {len(ent['structure_tree'])} entries; map∖tree {len(ent['xref']['map_not_in_structure'])}, "
      f"tree∖map {len(ent['xref']['structure_not_in_map'])}")
    w(f"- **Dependencies**: {len(deps)} ({', '.join(f'{k} {v}' for k, v in dep_status.items())}) across "
      f"{len({d['table'] for d in deps})} tables")
    fams = Counter(v["family"] for v in idx["ids"].values())
    w(f"- **ID families** (discovered): " + (", ".join(f"{k}×{v}" for k, v in sorted(fams.items())) or "none"))
    w(f"- **Open items**: {len(ent['open_items'])} ({', '.join(f'{k} {v}' for k, v in Counter(o['kind'] for o in ent['open_items']).items())})")
    w("")
    w("## Deterministic Findings")
    w("")
    by_check = defaultdict(list)
    for f in findings:
        by_check[f["check"]].append(f)
    w("| Check | Severity | Count | Examples (evidence) |")
    w("|-------|----------|-------|---------------------|")
    for check, items in by_check.items():
        if focus and not check.startswith(FOCUS_CHECKS[focus]) and items[0]["severity"] == "INFO":
            continue
        ex = "; ".join(f"{i['id']}: {i['message'][:90]} ({', '.join(i['evidence'][:2])})" for i in items[:2])
        w(f"| {check} | {items[0]['severity']} | {len(items)} | {ex.replace('|', '/')} |")
    w("")
    for check, items in by_check.items():
        if items[0]["severity"] == "INFO" or len(items) <= 2:
            continue
        if focus and not check.startswith(FOCUS_CHECKS[focus]):
            continue
        w(f"### {check} ({len(items)})")
        for i in items[:max_per_check]:
            w(f"- `{i['id']}` {i['message'][:160]}: {', '.join(i['evidence'][:3])}")
        if len(items) > max_per_check:
            w(f"- … {len(items) - max_per_check} more in `findings.json`")
        w("")
    w("## Drift")
    w("")
    drift = [f for f in findings if f["check"].startswith(("DRIFT", "TEMPLATE"))]
    if drift:
        for d in drift[:15]:
            w(f"- `{d['id']}` {d['message'][:160]} {', '.join(d['evidence'][:1])}")
    else:
        w("- No unknown sections or unclassified critical tables. Format matches `roles.json`.")
    novel = [t for t, c in res["drift_tokens"].most_common(12)]
    if novel:
        w(f"- Header tokens not in roles.json (top): {', '.join(novel)}")
    w("")
    w("## LoC Estimate (parser baseline)")
    w("")
    w("| Layer | CREATE | MODIFY | Globs | Est. LoC |")
    w("|-------|--------|--------|-------|----------|")
    for layer, v in sorted(ent["loc"]["layers"].items(), key=lambda kv: -kv[1]["loc"]):
        w(f"| {layer} | {v['CREATE']} | {v['MODIFY']} | {v['globs']} | {v['loc']:,} |")
    t = ent["loc"]["total"]
    w(f"| **Total** | | | | **{t:,}** (low {int(t * .6):,} / high {int(t * 1.6):,}) |")
    w("")
    w(f"Defaults per file: {ent['loc']['defaults']}. Each glob counts as ×{ent['loc']['defaults']['glob_multiplier']} files.")
    w("")
    w("## Navigation")
    w("")
    w(f"- Read one section: `Read {out}/<fragment file>` (paths in the Section Map)")
    w(f"- Look up an ID, path, § number or slug: `python3 ~/.claude/skills/aap/scripts/aap.py query {out} <term>`")
    w("- Full evidence: `findings.json` (stable check IDs), `entities.json` (file map with provenance, deps, tree)")
    return "\n".join(L)


# ---------------------------------------------------------------- query

def query(out: Path, term: str) -> str:
    idx = json.loads((out / "index.json").read_text())
    ent = json.loads((out / "entities.json").read_text())
    findings = json.loads((out / "findings.json").read_text())["findings"]
    lines = Path(idx["source"]).read_text(encoding="utf-8", errors="replace").splitlines()
    t = term.strip()
    res = []
    for f in idx["fragments"]:
        if t in (f["id"], f["number"]) or t.lower() == f["slug_path"] or (len(t) > 3 and t.lower() in f["slug_path"]):
            res.append(f"fragment {f['id']} §{f['number'] or '-'} {f['slug_path']} [{f['role']}] L{f['start']}–{f['end']} → {out}/{f['file']}")
    key = re.sub(r"^([A-Za-z]+)-?0*(\d+)([a-z]?)$", lambda m: f"{m.group(1)}{int(m.group(2))}{m.group(3)}", t)
    if key in idx["ids"]:
        d = idx["ids"][key]
        res.append(f"id {key} defined at L{d['line']} ({d['table']}): {lines[d['line'] - 1].strip()[:200]}")
        res.append(f"  referenced at: {', '.join('L' + str(l) for l in d['refs'][:30])}")
    for e in ent["file_map"]:
        if any(t in p for p in e["paths"]):
            res.append(f"file-map L{e['line']} {e['action']}{' (generated)' if e['generated'] else ''}: "
                       f"{', '.join(e['paths'])[:160]} | {aap_parse.strip_md(e['purpose'])[:160]}")
    for e in ent["structure_tree"]:
        if t in e["path"]:
            res.append(f"structure L{e['line']}: {e['path']}{'/' if e['dir'] else ''}")
    for d in ent["dependencies"]:
        if t.lower() == d["name"].lower() or t.lower() == d["key"]:
            res.append(f"dependency L{d['line']}: {d['name']} {d['resolved'] or d['raw_version']} ({d['status']}) {d['registry']}")
    for f in findings:
        if t == f["id"] or (len(t) > 3 and t in f["message"]):
            res.append(f"finding {f['id']} [{f['severity']}] {f['message'][:160]} {f['evidence'][:3]}")
    if not res:
        hits = [i for i, l in enumerate(lines, 1) if t in l][:15]
        res = [f"no structured match; text hits: {', '.join('L' + str(h) for h in hits) or 'none'}"]
    return "\n".join(res[:80])


# ---------------------------------------------------------------- compare

def compare(a: Path, b: Path) -> str:
    def load(o):
        return (json.loads((o / "index.json").read_text()), json.loads((o / "entities.json").read_text()),
                json.loads((o / "findings.json").read_text())["findings"])
    ia, ea, fa = load(a)
    ib, eb, fb = load(b)
    L = [f"# AAP Compare\n\n- A: `{ia['source']}` ({ia['template']}, {ia['total_lines']} lines)",
         f"- B: `{ib['source']}` ({ib['template']}, {ib['total_lines']} lines)", ""]
    sa = {f["slug_path"]: f for f in ia["fragments"]}
    sb = {f["slug_path"]: f for f in ib["fragments"]}
    L.append("## Sections")
    L.append(f"- Only in A: {', '.join(sorted(set(sa) - set(sb))[:30]) or 'none'}")
    L.append(f"- Only in B: {', '.join(sorted(set(sb) - set(sa))[:30]) or 'none'}")
    renum = [f"{k} (§{sa[k]['number']}→§{sb[k]['number']})" for k in sorted(set(sa) & set(sb))
             if sa[k]["number"] != sb[k]["number"] and sa[k]["level"] == 2]
    L.append(f"- Renumbered (same slug): {', '.join(renum) or 'none'}")
    pa = {p for e in ea["file_map"] for p in e["paths"]}
    pb = {p for e in eb["file_map"] for p in e["paths"]}
    pref = lambda s: Counter(p.split("/")[0] for p in s).most_common(1)[0][0] if s else ""
    ra, rb = pref(pa), pref(pb)
    strip = lambda p, r: p[len(r) + 1:] if r and p.startswith(r + "/") and r not in ("crates", "web", "docs") else p
    na, nb = {strip(p, ra) for p in pa}, {strip(p, rb) for p in pb}
    L += ["", "## File map", f"- A {len(pa)} paths, B {len(pb)} paths; shared (root-normalised) {len(na & nb)}",
          f"- Only in A (first 25): {', '.join(sorted(na - nb)[:25])}", f"- Only in B (first 25): {', '.join(sorted(nb - na)[:25])}"]
    da = {d["key"]: d["resolved"] for d in ea["dependencies"] if d["resolved"]}
    db = {d["key"]: d["resolved"] for d in eb["dependencies"] if d["resolved"]}
    diff = [f"{k}: {da[k]} → {db[k]}" for k in sorted(set(da) & set(db)) if da[k] != db[k]]
    L += ["", "## Dependencies", f"- Version differences ({len(diff)}): {'; '.join(diff[:40]) or 'none'}",
          f"- Only in A: {', '.join(sorted(set(da) - set(db))[:30]) or 'none'}",
          f"- Only in B: {', '.join(sorted(set(db) - set(da))[:30]) or 'none'}"]
    ca, cb = Counter(f["check"] for f in fa), Counter(f["check"] for f in fb)
    L += ["", "## Finding counts (A → B)"] + [f"- {c}: {ca.get(c, 0)} → {cb.get(c, 0)}" for c in sorted(set(ca) | set(cb))]
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description="AAP fragment → parse → summary pipeline")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("file", nargs="?", help="AAP path, a Downloads number (4 = 'agent_action_plan (4).md'), or omit for the latest")
    r.add_argument("--out")
    r.add_argument("--loc-create")
    r.add_argument("--loc-modify")
    r.add_argument("--focus")
    r.add_argument("--max-per-check", type=int, default=8)
    r.add_argument("--compare", help="second AAP file; appends a compare report")
    r.add_argument("--verbose", action="store_true", help="accepted for v1 compatibility; summary is always full")
    q = sub.add_parser("query")
    q.add_argument("target")
    q.add_argument("term")
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    argv = sys.argv[1:]
    if not argv or argv[0] not in ("run", "query", "compare", "-h", "--help"):
        argv = ["run"] + argv  # `aap.py plan.md` == `aap.py run plan.md`
    args = ap.parse_args(argv)
    if args.cmd == "run":
        src, note = resolve_input(args.file)
        if src is None:
            print(f"AAP-ERROR: no file given and {note}. Example: /aap path/to/plan.md")
            return 0
        if note:
            print(note)
        # Errors go to stdout with exit 0 so the skill's injected block shows them instead of failing to load.
        if not src.is_file():
            print(f"AAP-ERROR: file not found: {src}")
            return 0
        if src.stat().st_size == 0:
            print(f"AAP-ERROR: file is empty: {src}")
            return 0
        for flag in ("loc_create", "loc_modify"):
            v = getattr(args, flag)
            if v is not None and not (v.isdigit() and int(v) > 0):
                print(f"> Invalid LoC override `{v}` for --{flag.replace('_', '-')}: must be a positive integer. Using default.\n")
                v = None
            setattr(args, flag, int(v) if v else None)
        focus = args.focus
        if focus and focus not in FOCUS:
            print(f"> Unknown focus area `{focus}`. Valid: {', '.join(FOCUS)}. Proceeding unfocused.\n")
            focus = None
        out = Path(args.out).expanduser() if args.out else default_out(src)
        try:
            res = build(src, out, args.loc_create, args.loc_modify)
        except Exception as exc:  # noqa: BLE001 - surface any parser crash to the reporter
            import traceback
            print(f"AAP-ERROR: pipeline crashed ({type(exc).__name__}: {exc}). Fragments may still exist in {out}.\n")
            print("```\n" + traceback.format_exc()[-1500:] + "```")
            return 0
        text = summary(res, out, focus, args.max_per_check)
        if args.compare:
            other = resolve_input(args.compare)[0] or Path(args.compare)
            if other.is_file() and other.stat().st_size:
                other_out = default_out(other)
                build(other, other_out)
                text += "\n\n" + compare(out, other_out)
            else:
                text += f"\n\n> AAP-WARN: --compare file not found or empty: {other}"
        (out / "summary.md").write_text(text)
        print(text)
    elif args.cmd == "query":
        print(query(resolve_out(args.target), args.term))
    else:
        print(compare(resolve_out(args.a), resolve_out(args.b)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
