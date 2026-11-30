#!/usr/bin/env python3
"""Stage 1 of the AAP pipeline: split an Agent Action Plan into addressable fragments.

Stdlib only. Fence-aware: headings and tables inside ``` / ~~~ blocks are never
recognised. Every line of the source belongs to exactly one fragment (invariant F1).

Usage: aap_fragment.py <plan.md> --out <dir>
Writes <dir>/fragments/NNN-<slug>.md and <dir>/document.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

SCHEMA_VERSION = 2

FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*([\w+-]*)")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
NUMBER_RE = re.compile(r"^(?:§\s*)?(\d+(?:\.\d+)*)\.?\s+(.*)$")
TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


@dataclass
class Table:
    id: str
    fragment: str
    start: int
    end: int
    headers: list[str]
    rows: list[list[str]]
    width_mismatches: int = 0


@dataclass
class CodeBlock:
    fragment: str
    start: int
    end: int
    lang: str
    lines: list[str] = field(repr=False)


@dataclass
class Fragment:
    id: str
    index: int
    title: str
    number: str | None
    level: int
    slug: str
    slug_path: str
    parent: str | None
    start: int
    end: int
    file: str = ""
    tables: list[str] = field(default_factory=list)
    code_blocks: int = 0


def slugify(text: str) -> str:
    text = re.sub(r"`([^`]*)`", r"\1", text).lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:60].rstrip("-") or "untitled"


def split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells, buf, in_code, i = [], [], False, 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
        if ch == "|" and not in_code:
            cells.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def scan(lines: list[str]):
    """Yield (kind, payload) events: heading, table, code. Line numbers are 1-based."""
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        m = FENCE_RE.match(line)
        if m:
            marker, lang = m.group(1), m.group(2)
            j = i + 1
            close = re.compile(r"^ {0,3}" + re.escape(marker[0]) + "{" + str(len(marker)) + r",}\s*$")
            while j < n and not close.match(lines[j]):
                j += 1
            yield "code", (i + 1, min(j, n - 1) + 1, lang.lower(), lines[i + 1:j])
            i = j + 1
            continue
        h = HEADING_RE.match(line)
        if h:
            yield "heading", (i + 1, len(h.group(1)), h.group(2))
            i += 1
            continue
        if "|" in line and i + 1 < n and TABLE_SEP_RE.match(lines[i + 1]) and "|" in lines[i + 1]:
            headers = split_row(line)
            rows, j, mismatches = [], i + 2, 0
            while j < n and lines[j].strip().startswith("|"):
                cells = split_row(lines[j])
                if len(cells) != len(headers):
                    mismatches += 1
                    if len(cells) > len(headers):
                        cells = cells[: len(headers) - 1] + [" | ".join(cells[len(headers) - 1:])]
                    else:
                        cells += [""] * (len(headers) - len(cells))
                rows.append(cells)
                j += 1
            yield "table", (i + 1, j, headers, rows, mismatches)
            i = j
            continue
        i += 1


def fragment(path: Path) -> dict:
    raw = path.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    n = len(lines)

    fragments: list[Fragment] = []
    tables: list[Table] = []
    code_blocks: list[CodeBlock] = []
    stack: list[Fragment] = []
    seen_paths: dict[str, int] = {}
    fenced_hash_lines = 0

    def open_fragment(start: int, level: int, title: str) -> Fragment:
        num_m = NUMBER_RE.match(title)
        number, bare = (num_m.group(1), num_m.group(2)) if num_m else (None, title)
        while stack and stack[-1].level >= level:
            stack.pop()
        parent = stack[-1] if stack else None
        slug = slugify(bare)
        # H1 containers ("Technical Specification", "0. Agent Action Plan") do not prefix paths.
        parent_path = parent.slug_path if parent and parent.level > 1 else ""
        slug_path = f"{parent_path}/{slug}" if parent_path and level > 1 else slug
        if slug_path in seen_paths:
            seen_paths[slug_path] += 1
            slug_path = f"{slug_path}-{seen_paths[slug_path]}"
        else:
            seen_paths[slug_path] = 1
        frag = Fragment(
            id=f"F{len(fragments):03d}", index=len(fragments), title=bare.strip(), number=number,
            level=level, slug=slug, slug_path=slug_path, parent=parent.id if parent else None,
            start=start, end=start,
        )
        if fragments:
            fragments[-1].end = start - 1
        fragments.append(frag)
        stack.append(frag)
        return frag

    open_fragment(1, 0, "Preamble")
    stack.clear()
    for kind, payload in scan(lines):
        if kind == "heading":
            line_no, level, title = payload
            open_fragment(line_no, level, title)
        elif kind == "table":
            start, end, headers, rows, mismatches = payload
            t = Table(f"T{len(tables):03d}", fragments[-1].id, start, end, headers, rows, mismatches)
            tables.append(t)
            fragments[-1].tables.append(t.id)
        elif kind == "code":
            start, end, lang, body = payload
            fenced_hash_lines += sum(1 for b in body if HEADING_RE.match(b))
            code_blocks.append(CodeBlock(fragments[-1].id, start, end, lang, body))
            fragments[-1].code_blocks += 1
    fragments[-1].end = n
    if len(fragments) > 1 and fragments[0].end < fragments[0].start:
        fragments.pop(0)  # empty preamble: the document starts with a heading
        for k, f in enumerate(fragments):
            f.index = k

    # Invariant F1: fragments are contiguous, disjoint, and cover [1, n].
    f1_errors = []
    expected = 1
    for f in fragments:
        if f.start != expected:
            f1_errors.append(f"{f.id} starts at L{f.start}, expected L{expected}")
        expected = f.end + 1
    if n and expected != n + 1:
        f1_errors.append(f"last fragment ends at L{expected - 1}, document has {n} lines")

    return {
        "schema_version": SCHEMA_VERSION,
        "source": str(path),
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "total_lines": n,
        "fragments": [asdict(f) for f in fragments],
        "tables": [asdict(t) for t in tables],
        "code_blocks": [asdict(c) for c in code_blocks],
        "invariants": {
            "F1_coverage": {"ok": not f1_errors, "errors": f1_errors},
            "F2_fence_aware": {"ok": True, "fenced_heading_like_lines_ignored": fenced_hash_lines},
        },
        "_lines": lines,
    }


def write_fragments(doc: dict, out: Path) -> None:
    frag_dir = out / "fragments"
    frag_dir.mkdir(parents=True, exist_ok=True)
    for old in frag_dir.glob("*.md"):
        old.unlink()
    lines = doc["_lines"]
    for f in doc["fragments"]:
        name = f"{f['index']:03d}-{f['slug']}.md"
        f["file"] = f"fragments/{name}"
        header = (f"<!-- aap-fragment id={f['id']} path={f['slug_path']} number={f['number'] or '-'} "
                  f"source-lines={f['start']}-{f['end']} -->\n")
        (frag_dir / name).write_text(header + "\n".join(lines[f["start"] - 1:f["end"]]) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    src = Path(args.file).expanduser()
    if not src.is_file():
        print(f"error: AAP file not found: {src}", file=sys.stderr)
        return 2
    if src.stat().st_size == 0:
        print(f"error: AAP file is empty: {src}", file=sys.stderr)
        return 2
    out = Path(args.out).expanduser()
    doc = fragment(src)
    write_fragments(doc, out)
    doc.pop("_lines")
    for c in doc["code_blocks"]:
        c.pop("lines")
    (out / "document.json").write_text(json.dumps(doc, indent=1))
    inv = doc["invariants"]
    print(f"{len(doc['fragments'])} fragments, {len(doc['tables'])} tables, "
          f"{len(doc['code_blocks'])} code blocks; F1 {'ok' if inv['F1_coverage']['ok'] else 'FAILED'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
