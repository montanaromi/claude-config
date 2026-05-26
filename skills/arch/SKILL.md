---
name: arch
description: Extract mermaid diagrams from markdown tech specs, edit them visually in /preview, then export through /z to generate architecture-grounded Blitzy prompts
allowed-tools: [Read, "Bash(find:*)", "Bash(python3:*)", "Bash(open:*)", "Bash(xdg-open:*)", "Bash(cat:*)", "Bash(wc:*)", "Bash(uname:*)", Skill]
---

# Arch — Mermaid Diagram Editor & Prompt Generator

Extract mermaid diagrams from a markdown file, edit them visually in the `/preview` split-pane UI, then export through `/z` to generate a Blitzy prompt grounded in your architecture diagrams.

## Arguments

`$ARGUMENTS` may contain:

| Arg | Effect |
|-----|--------|
| `<filepath>` | Path to markdown file containing mermaid diagrams — extract and open in preview |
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

        ## 1. {label from nearest heading}

        ```mermaid
        {mermaid source}
        ```

        ## 2. {label from nearest heading}

        ```mermaid
        {mermaid source}
        ```

        (repeat for all extracted diagrams)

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

## Edge Cases

- **Source file has no mermaid blocks:** Report clearly and exit. Do not create a working document.
- **Working document already exists:** Overwrite it. The user is re-extracting.
- **Export with no working document:** Guide user to run `/arch <filepath>` first.
- **Mermaid block with no preceding heading:** Use "Diagram N" as the label.
- **Source file is not markdown:** Check extension. If not `.md`, warn but proceed if the file contains mermaid blocks.
- **Working document has been manually edited with non-mermaid content:** Preserve all content. Only the mermaid blocks and the Generated Prompt section are managed by this skill.
- **`/z` produces a multi-batch directive set:** Append all batches to the Generated Prompt section.

## Composability

- After final review: "Run `/commit` to stage the deliverable."
- To validate the prompt: "Run `/chuck` on the generated prompt section."
- To review the architecture: "Run `/architects` for a design critique."
- To validate a full tech spec: "Run `/tech-spec` on the source file."
