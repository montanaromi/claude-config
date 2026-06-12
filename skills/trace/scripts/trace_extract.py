#!/usr/bin/env python3
"""
Trace artifact extractor for Blitzy agentic coding pipeline traces.

Extracts concrete artifacts from LangSmith JSON trace exports:
  - Screenshots (base64 PNGs from browser tool calls)
  - Source files (recovered from create/write/cat tool calls)
  - Spec conflicts (contradictions in agent reasoning)
  - QA verdicts (checkpoint pass/fail with blockers)
  - Self-healing events (agent installing missing tools)
  - Environment/config discovery (env vars, auth patterns)
  - Cross-trace pattern search with deduplication

Usage:
    python3 trace_extract.py screenshots <trace> --output ./screenshots/
    python3 trace_extract.py source-files <trace> --output ./recovered/
    python3 trace_extract.py spec-conflicts <trace>
    python3 trace_extract.py qa-verdicts <trace>
    python3 trace_extract.py self-healing <trace>
    python3 trace_extract.py env-config <trace>
    python3 trace_extract.py search <trace> --pattern "border-radius"

<trace> can be a .json file or a directory of .json files (fleet mode).
"""

import argparse
import base64
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ScreenshotResult:
    content_hash: str
    data_bytes: bytes
    run_index: int
    context: str
    trace_file: str = ""


@dataclass
class SourceFileResult:
    path: str
    content: str
    operation: str  # create, str_replace, cat
    run_index: int
    trace_file: str = ""


@dataclass
class SpecConflict:
    description: str
    run_index: int
    content_hash: str
    trace_file: str = ""


@dataclass
class QAVerdict:
    checkpoint: str
    verdict: str
    context: str
    run_index: int
    trace_file: str = ""


@dataclass
class SelfHealEvent:
    problem: str
    solution: str
    run_index: int
    trace_file: str = ""


@dataclass
class EnvConfig:
    key: str
    value: str
    context: str
    source_type: str  # env_var, auth_pattern, config_file
    run_index: int
    trace_file: str = ""


@dataclass
class SearchResult:
    match_text: str
    context: str
    trace_file: str
    run_index: int
    msg_index: int
    content_hash: str


# ---------------------------------------------------------------------------
# Detection patterns
# ---------------------------------------------------------------------------

_BASE64_PNG_RE = re.compile(r"iVBOR[A-Za-z0-9+/=]{100,}")

_SCREENSHOT_MARKER_RE = re.compile(
    r"(?:take_screenshot|screenshot|'type':\s*'image')", re.IGNORECASE
)

_CREATE_FILE_RE = re.compile(
    r"'command':\s*'create'.*?'path':\s*'([^']+)'",
    re.DOTALL,
)

_FILE_TEXT_RE = re.compile(
    r"'file_text':\s*'(.*?)(?:'\s*\}|'\s*,\s*')",
    re.DOTALL,
)

_STR_REPLACE_RE = re.compile(
    r"'command':\s*'str_replace'.*?'path':\s*'([^']+)'",
    re.DOTALL,
)

_CAT_CMD_RE = re.compile(r"cat\s+([^\s|>&;]+)")

_CONFLICT_RE = re.compile(
    r"(mismatch|discrepancy|contradicts?|the prompt says|spec says|"
    r"structural data shows|but the .{3,40}(?:defines|specifies|shows)|"
    r"the .{3,40}conflicts? with|authoritative .{3,30}reference|"
    r"the caller mentioned .{3,40}but|trust the structural data|"
    r"I should follow .{3,40}and use|design token manifest defines|"
    r"I'll trust the|contradicted by)",
    re.IGNORECASE,
)

_VERDICT_RE = re.compile(
    r"(NOT\s+APPROVED|APPROVED|FAIL\s*/?\s*NO-GO|NO-GO|VERDICT:\s*FAIL|VERDICT:\s*PASS|"
    r"QA\s+(?:Result|Verdict|Status)\s*:\s*\w+)",
    re.IGNORECASE,
)

_CHECKPOINT_RE = re.compile(
    r"(CP\d+|checkpoint\s*\d+|code\s*review|acceptance|final)",
    re.IGNORECASE,
)

_INSTALL_CMD_RE = re.compile(
    r"(npm install -g|apt-get install|pip install|"
    r"dotnet-install|curl.*install|wget.*install|"
    r"brew install|snap install|corepack enable)",
    re.IGNORECASE,
)

_SELF_HEAL_REASON_RE = re.compile(
    r"(not found|missing|command not found|need to install|"
    r"prerequisite|setting up|configuring|is not installed|"
    r"No such file|cannot find|unable to locate)",
    re.IGNORECASE,
)

_ENV_VAR_RE = re.compile(
    r"(VITE_[A-Z_]{2,50}|NEXT_PUBLIC_[A-Z_]{2,50}|"
    r"REACT_APP_[A-Z_]{2,50}|"
    r"import\.meta\.env\.[A-Za-z_]{2,50}|"
    r"process\.env\.[A-Za-z_]{2,50})"
)

_AUTH_PATTERN_RE = re.compile(
    r"(auth.*bypass|mock.*user|dev.*mode|BYPASS_AUTH|DEV_MODE|"
    r"VITE_AUTH_BYPASS|default.*user|fake.*auth|stub.*auth)",
    re.IGNORECASE,
)

_DOTENV_RE = re.compile(r"\.env(?:\.(local|development|production|test))?")


# ---------------------------------------------------------------------------
# Core extractor
# ---------------------------------------------------------------------------

class TraceExtractor:
    def __init__(self, verbose: bool = False, context_chars: int = 200):
        self.verbose = verbose
        self.context_chars = context_chars

    def load_trace(self, path: Path) -> dict:
        print(f"Loading {path.name} ({path.stat().st_size / 1024 / 1024:.1f}MB)...",
              file=sys.stderr)
        with open(path) as f:
            return json.load(f)

    def iter_messages(self, data: dict) -> Iterator[tuple[int, int, str, str]]:
        for run_idx, run in enumerate(data.get("runs", [])):
            inputs = run.get("inputs", {})
            outputs = run.get("outputs", {})
            messages = run.get("messages", [])

            if messages:
                for msg_idx, msg in enumerate(messages):
                    role = msg.get("role", "")
                    content = msg.get("content", "")
                    if isinstance(content, str) and content.strip():
                        yield run_idx, msg_idx, role, content
            else:
                for section_name, section in [("inputs", inputs), ("outputs", outputs)]:
                    s = json.dumps(section) if isinstance(section, dict) else str(section)
                    if s and len(s) > 10:
                        yield run_idx, 0, section_name, s

    def iter_raw_content(self, data: dict) -> Iterator[tuple[int, str]]:
        for run_idx, run in enumerate(data.get("runs", [])):
            messages = run.get("messages", [])
            if messages:
                for msg in messages:
                    content = msg.get("content", "")
                    if isinstance(content, str) and len(content) > 10:
                        yield run_idx, content
            for section in [run.get("inputs", {}), run.get("outputs", {})]:
                if isinstance(section, dict) and section:
                    s = json.dumps(section)
                    if len(s) > 10:
                        yield run_idx, s

    # -----------------------------------------------------------------------
    # Screenshots
    # -----------------------------------------------------------------------

    def extract_screenshots(self, data: dict) -> list[ScreenshotResult]:
        seen_hashes: set[str] = set()
        results: list[ScreenshotResult] = []
        total_blobs = 0

        for run_idx, content in self.iter_raw_content(data):
            for match in _BASE64_PNG_RE.finditer(content):
                total_blobs += 1
                b64_str = match.group(0)
                padding = 4 - len(b64_str) % 4
                if padding != 4:
                    b64_str += "=" * padding
                try:
                    img_bytes = base64.b64decode(b64_str)
                except Exception:
                    continue
                h = hashlib.sha256(img_bytes).hexdigest()
                if h not in seen_hashes:
                    seen_hashes.add(h)
                    start = max(0, match.start() - 200)
                    ctx = content[start:match.start()]
                    results.append(ScreenshotResult(
                        content_hash=h,
                        data_bytes=img_bytes,
                        run_index=run_idx,
                        context=ctx[-200:],
                    ))

        print(f"Found {len(results)} unique screenshots from {total_blobs} total blobs",
              file=sys.stderr)
        return results

    # -----------------------------------------------------------------------
    # Source files
    # -----------------------------------------------------------------------

    def extract_source_files(self, data: dict) -> list[SourceFileResult]:
        files: dict[str, SourceFileResult] = {}

        for run_idx, content in self.iter_raw_content(data):
            for m in _CREATE_FILE_RE.finditer(content):
                path = m.group(1)
                ft_match = _FILE_TEXT_RE.search(content[m.start():m.start() + 50000])
                if ft_match:
                    file_text = ft_match.group(1)
                    file_text = self._unescape_python_str(file_text)
                    norm_path = self._normalize_path(path)
                    files[norm_path] = SourceFileResult(
                        path=norm_path,
                        content=file_text,
                        operation="create",
                        run_index=run_idx,
                    )

            for m in _CAT_CMD_RE.finditer(content):
                cat_path = m.group(1)
                if cat_path.endswith(('.tsx', '.ts', '.cs', '.json', '.conf', '.yaml', '.yml',
                                      '.py', '.js', '.jsx', '.css', '.html', '.md', '.sql',
                                      '.xml', '.csproj', '.sln', '.slnx', '.props')):
                    norm_path = self._normalize_path(cat_path)
                    if norm_path not in files:
                        tool_start = content.find('[stdout]', m.end())
                        if tool_start > 0 and tool_start - m.end() < 500:
                            tool_end = content.find('"},', tool_start)
                            if tool_end < 0:
                                tool_end = min(len(content), tool_start + 100000)
                            file_content = content[tool_start + 9:tool_end]
                            file_content = self._unescape_python_str(file_content)
                            if len(file_content) > 20:
                                files[norm_path] = SourceFileResult(
                                    path=norm_path,
                                    content=file_content,
                                    operation="cat",
                                    run_index=run_idx,
                                )

        print(f"Recovered {len(files)} source files", file=sys.stderr)
        return list(files.values())

    @staticmethod
    def _normalize_path(path: str) -> str:
        prefixes = [
            "/tmp/blitzy/",
            "/workspace/",
            "/home/user/",
        ]
        for prefix in prefixes:
            idx = path.find(prefix)
            if idx >= 0:
                remainder = path[idx + len(prefix):]
                slash = remainder.find("/")
                if slash >= 0:
                    return remainder[slash + 1:]
        return path.lstrip("/")

    @staticmethod
    def _unescape_python_str(s: str) -> str:
        s = s.replace("\\n", "\n")
        s = s.replace("\\t", "\t")
        s = s.replace("\\'", "'")
        s = s.replace('\\"', '"')
        s = s.replace("\\\\", "\\")
        return s

    # -----------------------------------------------------------------------
    # Spec conflicts
    # -----------------------------------------------------------------------

    def extract_spec_conflicts(self, data: dict) -> list[SpecConflict]:
        seen: set[str] = set()
        results: list[SpecConflict] = []

        for run_idx, content in self.iter_raw_content(data):
            for m in _CONFLICT_RE.finditer(content):
                start = max(0, m.start() - 300)
                end = min(len(content), m.end() + 500)
                para_start = content.rfind("\\n\\n", start, m.start())
                if para_start < 0:
                    para_start = start
                else:
                    para_start += 4
                para_end = content.find("\\n\\n", m.end())
                if para_end < 0 or para_end > end:
                    para_end = end

                excerpt = content[para_start:para_end].strip()
                excerpt = self._unescape_python_str(excerpt)
                if len(excerpt) < 30:
                    continue

                h = hashlib.sha256(excerpt[:200].encode()).hexdigest()[:16]
                if h not in seen:
                    seen.add(h)
                    results.append(SpecConflict(
                        description=excerpt[:800] if not self.verbose else excerpt,
                        run_index=run_idx,
                        content_hash=h,
                    ))

        print(f"Found {len(results)} spec conflict excerpts", file=sys.stderr)
        return results

    # -----------------------------------------------------------------------
    # QA verdicts
    # -----------------------------------------------------------------------

    def extract_qa_verdicts(self, data: dict) -> list[QAVerdict]:
        seen: set[str] = set()
        results: list[QAVerdict] = []

        for run_idx, content in self.iter_raw_content(data):
            for m in _VERDICT_RE.finditer(content):
                verdict_text = m.group(0).strip()

                start = max(0, m.start() - 500)
                end = min(len(content), m.end() + 1000)
                ctx = content[start:end]
                ctx = self._unescape_python_str(ctx)

                cp_match = _CHECKPOINT_RE.search(ctx)
                checkpoint = cp_match.group(0) if cp_match else "unknown"

                h = hashlib.sha256(
                    f"{checkpoint}:{verdict_text}".encode()
                ).hexdigest()[:16]

                if h not in seen:
                    seen.add(h)
                    results.append(QAVerdict(
                        checkpoint=checkpoint,
                        verdict=verdict_text,
                        context=ctx[:1000] if not self.verbose else ctx,
                        run_index=run_idx,
                    ))

        print(f"Found {len(results)} QA verdicts", file=sys.stderr)
        return results

    # -----------------------------------------------------------------------
    # Self-healing
    # -----------------------------------------------------------------------

    def extract_self_healing(self, data: dict) -> list[SelfHealEvent]:
        seen: set[str] = set()
        results: list[SelfHealEvent] = []

        problems: list[tuple[int, str]] = []
        solutions: list[tuple[int, str]] = []

        for run_idx, content in self.iter_raw_content(data):
            for m in _SELF_HEAL_REASON_RE.finditer(content):
                start = max(0, m.start() - 200)
                end = min(len(content), m.end() + 300)
                excerpt = self._unescape_python_str(content[start:end])
                problems.append((run_idx, excerpt))

            for m in _INSTALL_CMD_RE.finditer(content):
                start = max(0, m.start() - 100)
                end = min(len(content), m.end() + 300)
                excerpt = self._unescape_python_str(content[start:end])
                solutions.append((run_idx, excerpt))

        for sol_idx, (sol_run, sol_text) in enumerate(solutions):
            best_problem = ""
            for prob_run, prob_text in problems:
                if prob_run <= sol_run:
                    best_problem = prob_text

            h = hashlib.sha256(sol_text[:100].encode()).hexdigest()[:16]
            if h not in seen:
                seen.add(h)
                results.append(SelfHealEvent(
                    problem=best_problem[:500] if best_problem else "(no preceding problem detected)",
                    solution=sol_text[:500],
                    run_index=sol_run,
                ))

        print(f"Found {len(results)} self-healing events", file=sys.stderr)
        return results

    # -----------------------------------------------------------------------
    # Env/config discovery
    # -----------------------------------------------------------------------

    def extract_env_config(self, data: dict) -> list[EnvConfig]:
        seen: set[str] = set()
        results: list[EnvConfig] = []

        for run_idx, content in self.iter_raw_content(data):
            for m in _ENV_VAR_RE.finditer(content):
                key = m.group(0)
                if key in seen:
                    continue
                seen.add(key)
                start = max(0, m.start() - 150)
                end = min(len(content), m.end() + 200)
                ctx = self._unescape_python_str(content[start:end])

                value = ""
                val_match = re.search(
                    re.escape(key) + r"""\s*[=:]\s*['"]?([^'"\\n]{1,100})""",
                    ctx,
                )
                if val_match:
                    value = val_match.group(1).strip()

                results.append(EnvConfig(
                    key=key,
                    value=value,
                    context=ctx[:400],
                    source_type="env_var",
                    run_index=run_idx,
                ))

            for m in _AUTH_PATTERN_RE.finditer(content):
                key = m.group(0)
                norm = key.lower().strip()
                if norm in seen:
                    continue
                seen.add(norm)
                start = max(0, m.start() - 200)
                end = min(len(content), m.end() + 300)
                ctx = self._unescape_python_str(content[start:end])
                results.append(EnvConfig(
                    key=key,
                    value="",
                    context=ctx[:500],
                    source_type="auth_pattern",
                    run_index=run_idx,
                ))

        print(f"Found {len(results)} env/config entries", file=sys.stderr)
        return results

    # -----------------------------------------------------------------------
    # Pattern search with deduplication
    # -----------------------------------------------------------------------

    def search_pattern(self, data: dict, pattern: str,
                       trace_file: str = "") -> list[SearchResult]:
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as e:
            print(f"Invalid regex pattern: {e}", file=sys.stderr)
            return []

        seen: set[str] = set()
        results: list[SearchResult] = []

        for run_idx, msg_idx, role, content in self.iter_messages(data):
            for m in regex.finditer(content):
                start = max(0, m.start() - self.context_chars)
                end = min(len(content), m.end() + self.context_chars)
                match_text = m.group(0)
                ctx = content[start:end]
                ctx = self._unescape_python_str(ctx)

                h = hashlib.sha256(ctx[:200].encode()).hexdigest()[:16]
                if h not in seen:
                    seen.add(h)
                    results.append(SearchResult(
                        match_text=match_text,
                        context=ctx,
                        trace_file=trace_file,
                        run_index=run_idx,
                        msg_index=msg_idx,
                        content_hash=h,
                    ))

        return results

    def search_pattern_streaming(self, path: Path, pattern: str) -> list[SearchResult]:
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as e:
            print(f"Invalid regex pattern: {e}", file=sys.stderr)
            return []

        seen: set[str] = set()
        results: list[SearchResult] = []
        chunk_size = 1024 * 1024  # 1MB
        overlap = 2000

        with open(path) as f:
            buffer = ""
            chunk_idx = 0
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                buffer = buffer[-overlap:] + chunk if buffer else chunk
                for m in regex.finditer(buffer):
                    if m.start() < overlap and chunk_idx > 0:
                        continue
                    start = max(0, m.start() - self.context_chars)
                    end = min(len(buffer), m.end() + self.context_chars)
                    ctx = buffer[start:end]
                    ctx_clean = self._unescape_python_str(ctx)
                    h = hashlib.sha256(ctx_clean[:200].encode()).hexdigest()[:16]
                    if h not in seen:
                        seen.add(h)
                        results.append(SearchResult(
                            match_text=m.group(0),
                            context=ctx_clean,
                            trace_file=str(path),
                            run_index=-1,
                            msg_index=-1,
                            content_hash=h,
                        ))
                chunk_idx += 1

        return results


# ---------------------------------------------------------------------------
# Output formatters
# ---------------------------------------------------------------------------

def write_screenshots(results: list[ScreenshotResult], output_dir: Path) -> str:
    output_dir.mkdir(parents=True, exist_ok=True)
    lines = [f"# Screenshots Extracted ({len(results)} unique)\n"]
    for i, r in enumerate(results, 1):
        fname = f"screenshot-{i:03d}.png"
        fpath = output_dir / fname
        with open(fpath, "wb") as f:
            f.write(r.data_bytes)
        size_kb = len(r.data_bytes) / 1024
        lines.append(f"- **{fname}** ({size_kb:.0f}KB) — Run {r.run_index}")
        if r.trace_file:
            lines.append(f"  Trace: `{Path(r.trace_file).stem}`")
    lines.append(f"\nOutput directory: `{output_dir}`")
    return "\n".join(lines)


def write_source_files(results: list[SourceFileResult], output_dir: Path) -> str:
    output_dir.mkdir(parents=True, exist_ok=True)
    lines = [f"# Source Files Recovered ({len(results)} files)\n"]
    for r in results:
        fpath = output_dir / r.path
        fpath.parent.mkdir(parents=True, exist_ok=True)
        with open(fpath, "w") as f:
            f.write(r.content)
        line_count = r.content.count("\n") + 1
        lines.append(f"- **{r.path}** ({line_count} lines, {r.operation}) — Run {r.run_index}")
        if r.trace_file:
            lines.append(f"  Trace: `{Path(r.trace_file).stem}`")
    lines.append(f"\nOutput directory: `{output_dir}`")
    return "\n".join(lines)


def format_spec_conflicts(results: list[SpecConflict]) -> str:
    lines = [f"# Spec Conflicts Detected ({len(results)})\n"]
    for i, r in enumerate(results, 1):
        lines.append(f"## Conflict {i} (Run {r.run_index})")
        if r.trace_file:
            lines.append(f"Trace: `{Path(r.trace_file).stem}`\n")
        lines.append(f"> {r.description}\n")
    return "\n".join(lines)


def format_qa_verdicts(results: list[QAVerdict]) -> str:
    lines = [f"# QA Verdicts ({len(results)})\n"]
    lines.append("| Checkpoint | Verdict | Run | Trace |")
    lines.append("|---|---|---|---|")
    for r in results:
        trace_stem = Path(r.trace_file).stem if r.trace_file else ""
        lines.append(f"| {r.checkpoint} | **{r.verdict}** | {r.run_index} | `{trace_stem}` |")
    lines.append("")
    for i, r in enumerate(results, 1):
        lines.append(f"## {i}. {r.checkpoint}: {r.verdict}\n")
        lines.append(f"```\n{r.context[:800]}\n```\n")
    return "\n".join(lines)


def format_self_healing(results: list[SelfHealEvent]) -> str:
    lines = [f"# Self-Healing Events ({len(results)})\n"]
    for i, r in enumerate(results, 1):
        lines.append(f"## Event {i} (Run {r.run_index})")
        if r.trace_file:
            lines.append(f"Trace: `{Path(r.trace_file).stem}`\n")
        lines.append(f"**Problem:** {r.problem[:300]}\n")
        lines.append(f"**Solution:** {r.solution[:300]}\n")
    return "\n".join(lines)


def format_env_config(results: list[EnvConfig]) -> str:
    env_vars = [r for r in results if r.source_type == "env_var"]
    auth = [r for r in results if r.source_type == "auth_pattern"]

    lines = [f"# Environment & Config Discovery ({len(results)} entries)\n"]

    if env_vars:
        lines.append(f"## Environment Variables ({len(env_vars)})\n")
        lines.append("| Variable | Value | Run |")
        lines.append("|---|---|---|")
        for r in env_vars:
            val = r.value if r.value else "(see context)"
            lines.append(f"| `{r.key}` | `{val}` | {r.run_index} |")
        lines.append("")

    if auth:
        lines.append(f"## Auth Patterns ({len(auth)})\n")
        for r in auth:
            lines.append(f"- **{r.key}** (Run {r.run_index})")
            lines.append(f"  > {r.context[:300]}\n")

    return "\n".join(lines)


def format_search_results(results: list[SearchResult]) -> str:
    lines = [f"# Search Results ({len(results)} unique matches)\n"]
    for i, r in enumerate(results, 1):
        trace_info = f" — `{Path(r.trace_file).stem}`" if r.trace_file else ""
        run_info = f"Run {r.run_index}" if r.run_index >= 0 else "streaming"
        lines.append(f"## Match {i} ({run_info}{trace_info})")
        lines.append(f"**Matched:** `{r.match_text}`\n")
        lines.append(f"```\n{r.context[:600]}\n```\n")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Fleet mode
# ---------------------------------------------------------------------------

def find_trace_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if path.is_dir():
        files = sorted(path.glob("*.json"), key=lambda p: p.stat().st_size, reverse=True)
        if not files:
            print(f"No .json files found in {path}", file=sys.stderr)
        return files
    print(f"Path not found: {path}", file=sys.stderr)
    return []


def process_fleet(paths: list[Path], subcommand: str, extractor: TraceExtractor,
                  output_dir: Path | None = None, pattern: str = "") -> str:
    all_screenshots: list[ScreenshotResult] = []
    all_source_files: list[SourceFileResult] = []
    all_conflicts: list[SpecConflict] = []
    all_verdicts: list[QAVerdict] = []
    all_healing: list[SelfHealEvent] = []
    all_env: list[EnvConfig] = []
    all_search: list[SearchResult] = []

    for i, path in enumerate(paths, 1):
        print(f"Processing trace {i}/{len(paths)}: {path.stem} "
              f"({path.stat().st_size / 1024 / 1024:.1f}MB)...",
              file=sys.stderr)

        if subcommand == "search":
            results = extractor.search_pattern_streaming(path, pattern)
            for r in results:
                r.trace_file = str(path)
            all_search.extend(results)
            continue

        try:
            data = extractor.load_trace(path)
        except json.JSONDecodeError as e:
            print(f"  Skipping {path.name}: JSON parse error: {e}", file=sys.stderr)
            continue
        except Exception as e:
            print(f"  Skipping {path.name}: {e}", file=sys.stderr)
            continue

        if subcommand == "screenshots":
            results = extractor.extract_screenshots(data)
            for r in results:
                r.trace_file = str(path)
            all_screenshots.extend(results)
        elif subcommand == "source-files":
            results = extractor.extract_source_files(data)
            for r in results:
                r.trace_file = str(path)
            all_source_files.extend(results)
        elif subcommand == "spec-conflicts":
            results = extractor.extract_spec_conflicts(data)
            for r in results:
                r.trace_file = str(path)
            all_conflicts.extend(results)
        elif subcommand == "qa-verdicts":
            results = extractor.extract_qa_verdicts(data)
            for r in results:
                r.trace_file = str(path)
            all_verdicts.extend(results)
        elif subcommand == "self-healing":
            results = extractor.extract_self_healing(data)
            for r in results:
                r.trace_file = str(path)
            all_healing.extend(results)
        elif subcommand == "env-config":
            results = extractor.extract_env_config(data)
            for r in results:
                r.trace_file = str(path)
            all_env.extend(results)

        del data

    if subcommand == "screenshots":
        seen: set[str] = set()
        deduped = []
        for r in all_screenshots:
            if r.content_hash not in seen:
                seen.add(r.content_hash)
                deduped.append(r)
        return write_screenshots(deduped, output_dir) if output_dir else f"{len(deduped)} unique screenshots found"
    elif subcommand == "source-files":
        seen_paths: set[str] = set()
        deduped_files = []
        for r in all_source_files:
            if r.path not in seen_paths:
                seen_paths.add(r.path)
                deduped_files.append(r)
        return write_source_files(deduped_files, output_dir) if output_dir else f"{len(deduped_files)} source files found"
    elif subcommand == "spec-conflicts":
        return format_spec_conflicts(all_conflicts)
    elif subcommand == "qa-verdicts":
        return format_qa_verdicts(all_verdicts)
    elif subcommand == "self-healing":
        return format_self_healing(all_healing)
    elif subcommand == "env-config":
        return format_env_config(all_env)
    elif subcommand == "search":
        seen_h: set[str] = set()
        deduped_search = []
        for r in all_search:
            if r.content_hash not in seen_h:
                seen_h.add(r.content_hash)
                deduped_search.append(r)
        return format_search_results(deduped_search)
    return ""


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Extract artifacts from Blitzy pipeline trace exports.",
    )
    parser.add_argument(
        "subcommand",
        choices=["screenshots", "source-files", "spec-conflicts",
                 "qa-verdicts", "self-healing", "env-config", "search"],
        help="extraction type",
    )
    parser.add_argument(
        "trace_path",
        help="path to .json trace file or directory of trace files",
    )
    parser.add_argument(
        "--output", "-o", type=str, default="",
        help="output directory (required for screenshots, source-files)",
    )
    parser.add_argument(
        "--pattern", "-p", type=str, default="",
        help="search pattern (required for search subcommand)",
    )
    parser.add_argument(
        "--context", "-c", type=int, default=200,
        help="characters of context around matches (default: 200)",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="include full untruncated content",
    )

    args = parser.parse_args()

    if args.subcommand in ("screenshots", "source-files") and not args.output:
        parser.error(f"--output is required for {args.subcommand}")
    if args.subcommand == "search" and not args.pattern:
        parser.error("--pattern is required for search")

    trace_path = Path(args.trace_path)
    paths = find_trace_files(trace_path)
    if not paths:
        sys.exit(1)

    output_dir = Path(args.output) if args.output else None
    extractor = TraceExtractor(verbose=args.verbose, context_chars=args.context)

    result = process_fleet(
        paths=paths,
        subcommand=args.subcommand,
        extractor=extractor,
        output_dir=output_dir,
        pattern=args.pattern,
    )
    print(result)


if __name__ == "__main__":
    main()
