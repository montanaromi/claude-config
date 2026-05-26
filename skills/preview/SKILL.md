---
name: preview
description: Open a recently generated markdown or MDX report as a live, editable web page in the browser with split editor/preview panes and Blitzy theming
allowed-tools: [Read, "Bash(find:*)", "Bash(wc:*)", "Bash(file:*)", "Bash(python3:*)", "Bash(open:*)", "Bash(xdg-open:*)", "Bash(uname:*)", "Bash(lsof:*)", "Bash(kill:*)", "Bash(ps:*)", "Bash(echo:*)"]
---

# Preview — Live Markdown Editor in Browser

You are opening a markdown report as a live, editable web page in the default browser. Locate the file, launch a local preview server, and open the page. The user can edit markdown on the left and see rendered output on the right in real time, then save changes back to disk.

## Arguments

`$ARGUMENTS` may contain:

| Arg | Effect |
|-----|--------|
| `<path>` | Explicit path to the markdown file to preview |
| `--recent` | Auto-detect the most recently modified `.md` file (default when no path given) |
| `--pick` | List recent markdown candidates and let the user choose |
| `--stop` | Kill any running preview server and exit |
| *(empty)* | Same as `--recent` |

## Phase 1 — Locate the Report

### If `--stop` flag:

1. Find running preview servers: `lsof -ti :3900-3999 2>/dev/null` or check for python3 processes running `server.py`.
2. Kill them. Report: "Preview server stopped."
3. Exit — no further phases.

### If an explicit path is provided:

1. Verify the file exists using `Read`. If not: "File not found: `<path>`. Check the path and try again."
2. Verify it has a `.md` extension or contains markdown content. Check with `file --mime <path>` if uncertain. If binary: "File `<path>` appears to be binary, not markdown."
3. Proceed to Phase 2.

### If no path is provided (auto-detect):

1. Search for recently modified markdown files (macOS):
   ```bash
   find . -maxdepth 3 -name '*.md' -not -path './.git/*' -not -path './node_modules/*' -not -path './.next/*' -type f -exec stat -f '%m %N' {} + 2>/dev/null | sort -rn | head -10
   ```
   On Linux (has `-printf`):
   ```bash
   find . -maxdepth 3 -name '*.md' -not -path './.git/*' -not -path './node_modules/*' -not -path './.next/*' -type f -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -10
   ```
2. Exclude common non-report files from auto-detection: `README.md`, `CHANGELOG.md`, `LICENSE.md`, `CONTRIBUTING.md`, `CLAUDE.md`, `MEMORY.md`, `CODE_OF_CONDUCT.md`, `PROJECT_GUIDE.md`, files under `.claude/`.
3. If **zero candidates** remain, expand to depth 5 and include excluded files. If still zero: "No markdown files found in the working directory."
4. If **one candidate**: use it.
5. If **multiple candidates**:
   - Default: pick the most recently modified. Show: "Opening `<path>` (modified <time-ago>). Run `/preview --pick` to choose a different file."
   - `--pick`: list the top 5 with modification times and ask the user to choose.

**Gate:** Exactly one file selected before proceeding.

## Phase 2 — Validate

1. Read the file with `Read` to confirm it is accessible.
2. Check line count with `wc -l`. If empty (0 lines): "File `<path>` is empty — nothing to preview. Edit it first or choose a different file."
3. Confirm `python3` is available. If not: "Python 3 is required for the preview server. Install it or use `mdcat <path>` for terminal rendering."
4. **Detect display environment:**
   - Check if running over SSH: `echo $SSH_TTY $SSH_CONNECTION`. If either is set and `DISPLAY` is unset, the environment is headless.
   - Check `uname -s` for platform. On Linux, verify `DISPLAY` or `WAYLAND_DISPLAY` is set.
   - If headless: skip Phase 3. Fall back to `mdcat <path>` if available, otherwise render via `Read` directly in the terminal. Report: "No display detected (SSH/headless). Rendering in terminal instead."
   - On macOS, `open` always works — no display check needed.

**Gate:** File is non-empty, readable, python3 is available, and display environment is determined.

## Phase 3 — Launch or Join Preview Server

The server supports multiple files as switchable channels. Check for a running server before starting a new one.

### Step 1: Check for existing server

1. Try adding the file to a running server:
   ```bash
   python3 ~/.claude/skills/preview/scripts/server.py --add "<absolute-path-to-file>"
   ```
2. If it prints a URL, a server is already running. The file has been added as a new channel. Open the URL in the browser to switch to it. Report: "Added `<filename>` to existing preview (channel <N> of <total>). Switch files via the dropdown in the toolbar."
3. If it prints `NO_SERVER` or exits non-zero, proceed to Step 2.

### Step 2: Start a new server

1. Start the server in the background:
   ```bash
   python3 ~/.claude/skills/preview/scripts/server.py "<absolute-path-to-file>" > /tmp/preview-url.txt 2>&1 &
   ```
2. Wait 1 second, then read the URL from `/tmp/preview-url.txt`.

3. Open the URL in the default browser:
   - macOS: `open <url>`
   - Linux: `xdg-open <url>` (if available; if not, print the URL for manual opening)

4. Report to the user:
   ```
   Opened live preview: <url>
   File: <path>
   
   The editor has three modes (Split / Edit / Preview) and saves back to disk with Cmd+S.
   Add more files with `/preview <another-file>` — they appear as channels in the dropdown.
   Run `/preview --stop` to shut down the server when done.
   ```

## Phase 4 — Follow-up

After launching, suggest relevant next actions based on file content:

- Generated report (tables, scores): "After editing, run `/commit` to stage changes or `/style` to refine prose."
- Technical spec or plan: "Run `/tech-spec` to validate or `/architects` for design review."
- Prompt or skill file: "Run `/chuck` to validate or `/skill-writer <name>` to improve."
- PR description: "Run `/pr` to create the pull request."
- Default: "Run `/commit` to stage changes when done editing."

## Edge Cases

- **Path is a directory:** "`<path>` is a directory. Provide a file path or run `/preview` to auto-detect."
- **Binary file:** Report the MIME type. Suggest the correct viewer.
- **Permission denied:** Report the exact path and error.
- **python3 not found:** Fall back to suggesting `mdcat <path>` for terminal rendering or `npx marked <path>` if npx is available.
- **Port conflict:** The server picks a random free port — conflicts are unlikely. If the server fails to start, check stderr and report the error.
- **Server already running for this file:** Detect with `ps aux | grep server.py` or `lsof`. Reuse the existing URL instead of starting a second server.
- **Glob returns only excluded files:** Include them rather than returning "no files found."
- **macOS vs Linux detection:** Use `uname -s` to pick the correct `find` syntax and browser-open command.
- **CDN unreachable (marked.js):** The preview pane will show raw HTML. Note: "If preview rendering is broken, check your internet connection — the editor loads marked.js from a CDN."
- **Headless / SSH environment:** No browser available. Fall back to `mdcat` or terminal `Read`. Report: "No display detected — rendering in terminal."
- **`--stop` with no server running:** Check `ps aux | grep server.py` first. If no process found: "No preview server is running."
- **File deleted while server is running:** The server will return a 500 on next `/api/content` request. The skill does not need to handle this — the server's error is self-explanatory in the browser.
- **Symlinked markdown file:** Resolve with the file's real path before passing to the server. The server uses `os.path.abspath` which follows symlinks.
- **WSL (Windows Subsystem for Linux):** Use `wslview <url>` or `powershell.exe /c start <url>` to open the default Windows browser. Detect WSL via `uname -r` containing "microsoft".

## Composability

- After editing a report: "Run `/commit` to stage and commit."
- After editing a skill: "Run `/skill-writer <name> --review` to score it."
- After editing a prompt: "Run `/chuck` to validate against the quality rubric."
- After editing a tech spec: "Run `/tech-spec --review` to check completeness."
- To refine prose: "Run `/style` on the file."
- To generate a presentation: "Run `/blitzy-deck` with this content."
