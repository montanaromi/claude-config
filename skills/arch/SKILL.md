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
| `change <goal>` | Intent-driven editing — state a goal, system identifies affected diagrams, modifies them, presents diffs for review |
| `export` | Export edited diagrams to a prompt file and add it to the preview |
| *(empty)* | Ask: "Provide the path to a markdown file containing mermaid diagrams." |

## Preview Integration

The `/preview` skill runs a Python HTTP server with a split-pane markdown editor. Key integration points:

- **Adding files:** Use the CLI flag to add a file to a running preview server:
      python3 ~/.claude/skills/preview/scripts/server.py --add <filepath>
- **Scroll to anchor:** POST to the scroll endpoint:
      curl -s -X POST http://127.0.0.1:<PORT>/api/scroll -H 'Content-Type: application/json' -d '{"anchor":"<slug>"}'
- **Server info:** Read `~/.claude/skills/preview/.preview-server.json` for `{"pid": ..., "port": ..., "files": [...]}`.
- **Check server health:** `kill -0 <pid>` to verify the process is alive.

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
        To undo all changes, re-run `/arch <filepath>` to reset from the original spec.
        When you're done editing, run `/arch export` to generate a Blitzy prompt from your diagrams.

## Phase 2 — Export (when `export` is provided)

### Step 1: Find the working document

1. Search for `.arch.md` files in the current directory and up to 3 levels deep:
      find . -maxdepth 3 -name '*.arch.md' -not -path './.git/*' -type f
   Also check the directory of the most recently used `.arch.md` from the preview server's file list.
2. If zero found: "No `.arch.md` working document found. Run `/arch <filepath>` first to extract diagrams."
3. If one found: use it.
4. If multiple found: list them and ask the user to choose.

### Step 2: Read the working document

1. Read the `.arch.md` file with `Read`.
2. Extract all mermaid code blocks from it (these are the edited versions).

### Step 3: Gather context from the user

Ask: "What should this prompt accomplish? What kind of work should the diagrams drive?"

Wait for the user's response. This becomes the initial request for `/z`.

If this export follows a `/arch change` session, suggest the user's change goal as the starting point.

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

### Step 5: Write prompt to a separate file

1. After `/z` produces the final prompt (DRL or directive set), write it to a new file:
   - Filename: `{source-name-without-extension}.prompt.md` in the same directory as the `.arch.md` file
   - Example: `tech_spec.arch.md` → `tech_spec.prompt.md`
   - If the file already exists, overwrite it.

2. Structure the prompt file:

        # {Goal or title} — Generated Prompt

        **Goal:** {user's stated goal or context}

        **Diagrams referenced:** {list of diagram numbers/labels that informed the prompt}

        ---

        ## Architecture Reference

        {For each relevant diagram, include a summary and the mermaid source so the prompt is self-contained}

        ---

        ## Directives

        {the complete prompt output from /z}

### Step 6: Add prompt file to preview

1. Add the prompt file to the running preview server:
      python3 ~/.claude/skills/preview/scripts/server.py --add <prompt-file-path>
2. If no preview server is running, invoke `/preview` with the prompt file path.
3. Report:

        Prompt written to `<prompt-file>`.
        Added to preview — switch tabs to see diagrams and prompt side by side.

        Two files in your preview:
        - `{name}.arch.md` — your architecture diagrams (editable)
        - `{name}.prompt.md` — the generated prompt (your deliverable)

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
      curl -s -X POST http://127.0.0.1:<PORT>/api/scroll -H 'Content-Type: application/json' -d '{"anchor":"<slug>"}'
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

## Phase 4 — Change (when `change <goal>` is provided)

Intent-driven editing. The user states a high-level goal. You identify which diagrams are affected, modify them, and present only the changes for review — then export to a prompt file added to the preview.

### Step 1: Find the working document

Same as Phase 2, Step 1 — locate the `.arch.md` file.

### Step 2: Analyze the goal against all diagrams

1. Read the full working document.
2. Extract every diagram's number, label, and mermaid source.
3. Evaluate the user's goal against each diagram. For each, determine:
   - **Affected:** the diagram contains elements that must change to fulfill the goal
   - **Unaffected:** the diagram is irrelevant to the goal
4. Produce an impact summary listing only affected diagrams:

        **Goal:** {user's goal}

        **{N} diagrams affected:**
        - #{num} {label} — {one-line description of what changes}
        - #{num} {label} — {one-line description of what changes}
        - ...

        **{M} diagrams unchanged.**

5. Ask: "Proceed with these changes?"

### Step 3: Apply changes and present diffs

For each affected diagram, in order:

1. Save the original mermaid source (before).
2. Modify the mermaid source to implement the goal for this diagram.
3. Write the updated working document back to disk.
4. Scroll the preview to this diagram (same as Phase 3, Step 3).
5. Present the change:

        ### #{num} {label}

        **Change:** {what was modified and why}

        **Before:**
        ```mermaid
        {original source — abbreviated to the changed section if large}
        ```

        **After:**
        ```mermaid
        {new source — abbreviated to the changed section if large}
        ```

6. After presenting all changes, ask: "Accept all, reject all, or review individually?"

### Step 4: Handle review

- **Accept all:** Keep all changes as written. Proceed to Step 5.
- **Reject all:** Revert all diagrams to their original source. Write the reverted document. Stop. (For a full reset, the user can re-run `/arch <filepath>` to re-extract from the original spec.)
- **Review individually:** For each changed diagram, ask "Keep, revert, or modify?" If modify, enter a conversational edit loop (Phase 3, Steps 4-5) for that diagram. After all diagrams are reviewed, proceed to Step 5.

### Step 5: Export through /z and add to preview

After changes are accepted, invoke `/z` to generate a refined prompt — same quality gate as Phase 2 export. The user's change goal is the starting context.

1. Compose the `/z` invocation with:
   - The user's change goal as the primary request
   - Only the **changed** diagrams as the architecture reference (not all diagrams):

            The following mermaid diagrams represent architecture changes made to fulfill the goal: "{user's goal}".
            Use these as the technical specification for the implementation.

            {for each changed diagram:}
            ### #{num} {label}
            {One-line summary of what changed}

            ```mermaid
            {the updated mermaid source}
            ```

2. Let `/z` run its normal conversational flow — the user answers categorization and refinement questions as usual.

3. After `/z` produces the final prompt, write it to a separate file:
   - Filename: `{source-name-without-extension}.prompt.md` in the same directory as the `.arch.md` file
   - If the file already exists, overwrite it.
   - Structure:

            # {user's goal} — Generated Prompt

            **Goal:** {user's goal}

            **Diagrams changed:** {list of changed diagram numbers and labels}

            ---

            ## Architecture Reference

            {For each changed diagram, include:}
            ### #{num} {label}
            {One-line summary of what changed and why}

            ```mermaid
            {the updated mermaid source}
            ```

            ---

            ## Directives

            {the complete prompt output from /z}

4. Add the prompt file to the running preview server:
      python3 ~/.claude/skills/preview/scripts/server.py --add <prompt-file-path>

5. Report:

        {N} diagrams updated. Prompt written to `<prompt-file>`.

        Two files in your preview:
        - `{name}.arch.md` — your architecture diagrams (edited)
        - `{name}.prompt.md` — the generated prompt (your deliverable)

        Switch tabs to review.

## Edge Cases

- **Source file has no mermaid blocks:** Report clearly and exit. Do not create a working document.
- **Working document already exists:** Overwrite it. The user is re-extracting. This is also the undo mechanism — re-running `/arch <filepath>` resets all diagrams to the original spec.
- **Export with no working document:** Guide user to run `/arch <filepath>` first.
- **Mermaid block with no preceding heading:** Use "Diagram N" as the label.
- **Source file is not markdown:** Check extension. If not `.md`, warn but proceed if the file contains mermaid blocks.
- **Working document has been manually edited with non-mermaid content:** Preserve all content. Only the mermaid blocks are managed by this skill.
- **`/z` produces a multi-batch directive set:** Include all batches in the prompt file's Directives section.
- **Edit with no preview server running:** Warn: "Start the preview first with `/arch <filepath>` or `/preview <working-doc>`."
- **Ambiguous diagram reference:** List matching candidates with their numbers and labels. Ask the user to clarify.
- **Edit produces invalid mermaid syntax:** Write it anyway — the preview will show the mermaid error message inline, letting the user see what went wrong and request a fix.
- **Change goal affects zero diagrams:** Report: "No diagrams are affected by this goal. The architecture may already reflect this, or the goal may require new diagrams rather than changes to existing ones."
- **Change goal affects many diagrams (>10):** Present the impact summary but warn: "This is a broad change. Consider narrowing the goal or reviewing in batches." Group affected diagrams by theme if possible.
- **Change goal is ambiguous:** Ask for clarification before analyzing. "Make it better" is not actionable — "make authentication provider-agnostic" is.
- **Partial accept during review:** Some kept, some reverted, some modified — all valid. Write the final state to disk after review completes.
- **Change contradicts the source spec's architecture:** Warn: "This change diverges from the source spec's approach in [specific section]. Proceed anyway?" The user may be intentionally evolving the architecture.
- **Prompt file already exists:** Overwrite it. Each export or change produces a fresh prompt.
- **Preview server died between operations:** Restart it with the working document, then add the prompt file.

## Composability

- After final review: "Run `/commit` to stage the deliverable."
- To validate the prompt: "Run `/chuck` on the generated prompt file."
- To review the architecture: "Run `/architects` for a design critique."
- To validate a full tech spec: "Run `/tech-spec` on the source file."
- To refine the prompt through conversational Q&A: "Run `/arch export` to go through `/z`'s full flow."
