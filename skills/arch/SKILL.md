---
name: arch
description: Extract mermaid diagrams from markdown tech specs, edit them visually in /preview, then export through /z to generate architecture-grounded Blitzy prompts
allowed-tools: [Read, Write, Edit, "Bash(find:*)", "Bash(python3:*)", "Bash(open:*)", "Bash(xdg-open:*)", "Bash(cat:*)", "Bash(wc:*)", "Bash(uname:*)", "Bash(curl:*)", Skill]
---

# Arch — Mermaid Diagram Editor & Prompt Generator

Extract mermaid diagrams from a markdown file, edit them visually in the `/preview` split-pane UI, then export through `/z` to generate a Blitzy prompt grounded in your architecture diagrams.

## Arguments

`$ARGUMENTS` may contain:

| Arg | Effect |
|-----|--------|
| `<filepath>` | Path to markdown file containing mermaid diagrams — extract and open in preview |
| `edit <instruction>` | Conversational diagram editing — find a diagram, scroll preview to it, modify mermaid source |
| `export` | Export edited diagrams from the current working document through `/z` |
| *(empty)* | Ask: "Provide the path to a markdown file containing mermaid diagrams." |

## Phase 1 — Extract (when `<filepath>` is provided)

### Step 1: Validate the source file

1. Verify the file exists using `Read`. If not: "File not found: `<path>`."
2. Read the full file content.

### Step 2: Extract mermaid blocks

1. Scan the file for all fenced code blocks with the `mermaid` language tag (` ```mermaid `).
2. For each mermaid block, capture:
   - The mermaid source code (everything between the opening and closing fences)
   - The nearest heading above the block (any `#`, `##`, `###`, etc.) — used as the diagram's label
   - If no heading is found above a block before another mermaid block or the start of the file, use "Diagram N" as the label
3. If zero mermaid blocks are found: "No mermaid diagrams found in `<path>`. The file must contain fenced code blocks with the `mermaid` language tag."

### Step 3: Generate the working document

1. Construct a markdown document with this structure:

        # Architecture Diagrams — {basename of source file}

        **Diagrams ({N} total):**
        - [1. {label}](#1-{slug})
        - [2. {label}](#2-{slug})
        - ...

        ---

        ## 1. {label from nearest heading}

        ```mermaid
        {mermaid source}
        ```

        ## 2. {label from nearest heading}

        ```mermaid
        {mermaid source}
        ```

        (repeat for all extracted diagrams)

   The table of contents at the top links to each diagram heading via anchor. Generate the slug by lowercasing the full heading text (e.g., `## 5. Authentication Flow` → `#5-authentication-flow`), replacing spaces with hyphens, and removing special characters. This enables in-browser navigation and is used by `/arch edit` to scroll the preview to a specific diagram.

2. Write this file as `{source-name-without-extension}.arch.md` in the same directory as the source file.
   - Example: `/specs/system-design.md` → `/specs/system-design.arch.md`
3. Report: "Extracted {N} mermaid diagrams from `<source>` → `<working-doc>`"

### Step 4: Open in preview

1. Invoke `/preview` with the working document path.
2. After preview opens, report:

        {N} diagrams ready for editing in the preview.

        Edit the mermaid source on the left — rendered diagrams update live on the right.
        When you're done editing, run `/arch export` to generate a Blitzy prompt from your diagrams.

## Phase 2 — Export (when `export` is provided)

### Step 1: Find the working document

1. Search for `.arch.md` files in the current directory and up to 3 levels deep:
   ```bash
   find . -maxdepth 3 -name '*.arch.md' -not -path './.git/*' -type f
   ```
2. If zero found: "No `.arch.md` working document found. Run `/arch <filepath>` first to extract diagrams."
3. If one found: use it.
4. If multiple found: list them and ask the user to choose.

### Step 2: Read the working document

1. Read the `.arch.md` file with `Read`.
2. Extract all mermaid code blocks from it (these are the edited versions).
3. If the file contains a `## Generated Prompt` section already, warn: "This document already has a generated prompt. Continuing will replace it."

### Step 3: Gather context from the user

Ask: "What should this prompt accomplish? What kind of work should the diagrams drive?"

Wait for the user's response. This becomes the initial request for `/z`.

### Step 4: Invoke /z with diagram context

Invoke the `/z` skill with a composed message that includes:

1. The user's context/annotation as the primary request
2. All mermaid source blocks formatted as an architecture reference section:

        The following mermaid diagrams represent the authoritative target architecture.
        Use these as the technical specification — do not generate alternative architectures.

        {for each diagram:}
        ### {diagram label}
        ```mermaid
        {mermaid source}
        ```

3. Let `/z` run its normal conversational flow — the user answers categorization and refinement questions as usual.

### Step 5: Append prompt to working document

1. After `/z` produces the final prompt (DRL or directive set), read the current content of the `.arch.md` file.
2. If a `## Generated Prompt` section exists, replace everything from that heading to the end of the file.
3. If not, append a horizontal rule and the section:

        ---

        ## Generated Prompt

        {the complete prompt output from /z}

4. Write the updated file back to disk.

### Step 6: Refresh preview

1. Invoke `/preview` with the working document path (this adds it as a channel or refreshes if already open).
2. Report:

        Prompt appended to `<working-doc>`.
        Preview updated — you can see your diagrams and the generated prompt together.
        Edit either in the split pane. Cmd+S saves to disk.

        The file is your deliverable: diagrams + prompt in one document.

## Phase 3 — Edit (when `edit <instruction>` is provided)

Conversational diagram editing. The user describes what to change in natural language. You find the diagram, scroll the preview to it, modify the mermaid source, and write the file back.

### Step 1: Find the working document

Same as Phase 2, Step 1 — locate the `.arch.md` file.

### Step 2: Parse the instruction

The instruction may reference a diagram by:
- **Number:** "edit diagram 5" or "update #5"
- **Name/label:** "edit the authentication flow" or "update parser architecture"
- **Description:** "the diagram that shows the data model" or "the one with the API gateway"

Read the working document, extract the list of diagram headings (from `## N. Label` lines), and resolve the user's reference to a specific diagram number. If ambiguous, list the candidates and ask.

### Step 3: Scroll preview to the diagram

1. Compute the anchor slug from the heading: lowercase, replace spaces with hyphens, remove special characters.
   - Example: `## 5. Authentication Flow` → `5-authentication-flow`
2. Call the preview server's scroll endpoint:
   ```bash
   curl -s -X POST http://127.0.0.1:<PORT>/api/scroll -H 'Content-Type: application/json' -d '{"anchor":"<slug>"}'
   ```
   To find the port, read `~/.claude/skills/preview/.preview-server.json` which contains `{"pid": ..., "port": ..., "files": [...]}`.
3. Tell the user: "Scrolled preview to diagram {N}: {label}."

### Step 4: Apply the edit

1. Parse the user's edit instruction. Common operations:
   - **Add a node:** "add a Redis cache between X and Y"
   - **Remove a node:** "remove the monitoring service"
   - **Add/change an edge:** "add a connection from A to B" or "make that edge dashed"
   - **Rename:** "rename Auth Service to Identity Provider"
   - **Restructure:** "move X above Y" or "group X and Y into a subgraph"

2. Read the specific mermaid code block for diagram N from the working document.
3. Modify the mermaid source to implement the requested change.
4. Write the updated working document back to disk (preserving all other diagrams and content).
5. Report: "Updated diagram {N}: {label}. Hit **Sync** in the preview to see the change."

### Step 5: Follow-up edits

After an edit, the user may send follow-up instructions without re-invoking `/arch edit`. Use conversation history to resolve references:
- "make that connection dashed" → the connection just added
- "now add a label to it" → the element just modified
- "do the same thing to diagram 8" → apply a similar edit pattern

If the follow-up is ambiguous, ask. Otherwise, repeat Steps 3-4 for the referenced diagram.

## Edge Cases

- **Source file has no mermaid blocks:** Report clearly and exit. Do not create a working document.
- **Working document already exists:** Overwrite it. The user is re-extracting.
- **Export with no working document:** Guide user to run `/arch <filepath>` first.
- **Mermaid block with no preceding heading:** Use "Diagram N" as the label.
- **Source file is not markdown:** Check extension. If not `.md`, warn but proceed if the file contains mermaid blocks.
- **Working document has been manually edited with non-mermaid content:** Preserve all content. Only the mermaid blocks and the Generated Prompt section are managed by this skill.
- **`/z` produces a multi-batch directive set:** Append all batches to the Generated Prompt section.
- **Edit with no preview server running:** Warn: "Start the preview first with `/arch <filepath>` or `/preview <working-doc>`."
- **Ambiguous diagram reference:** List matching candidates with their numbers and labels. Ask the user to clarify.
- **Edit produces invalid mermaid syntax:** Write it anyway — the preview will show the mermaid error message inline, letting the user see what went wrong and request a fix.

## Composability

- After final review: "Run `/commit` to stage the deliverable."
- To validate the prompt: "Run `/chuck` on the generated prompt section."
- To review the architecture: "Run `/architects` for a design critique."
- To validate a full tech spec: "Run `/tech-spec` on the source file."
