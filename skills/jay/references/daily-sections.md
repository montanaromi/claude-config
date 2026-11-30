# Daily task list sections

Reference for Jay's Phase 4. Every journal Jay creates is organized under four headers inside `## Todos`.

## The four sections

| Header | Parenthetical | What belongs here | The test |
|--------|---------------|-------------------|----------|
| `### Focused` | external pressure | Someone else is waiting, or a clock is. Reopened bugs, In Review items, prod breakage, anything blocking a teammate or customer. | If it slips a day, does someone notice and ask? |
| `### Creative` | freeflow | Authoring, design, demos, curriculum, narrative. Work whose quality depends on uninterrupted attention, not on a deadline. | Would doing this badly and fast be worse than not doing it today? |
| `### Meetings` | busy | Calendar-bound commitments, with times. Nothing else goes here. | Does it have a start time someone else set? |
| `### Misc` | private requests | Access requests, personal favors, small admin asks, one-off errands. Low stakes, named requester. | Did a specific person ask you for this directly? |

The parentheticals are part of the header text — write them. They are the reason the taxonomy holds up: the section names alone drift toward "important/unimportant", which is not what this sorts on.

## Classification rules

Sort on **where the pressure comes from**, not on priority field or project. A `Highest` ticket nobody is waiting on is Creative; a `Medium` one with a customer on the other end is Focused.

| Signal | Section |
|--------|---------|
| Status is Reopened, In Review, or Blocked | Focused — someone is waiting on the next move |
| `[Prod]` or `[QA]` in the summary | Focused |
| Summary starts with Write / Author / Plan / Design / Document | Creative |
| Status is Generating and the output feeds a demo or deck | Creative |
| Summary contains "Access Request", "Request -", or a person's name as the subject | Misc |
| Has a start time | Meetings |
| Nothing else fits | Misc, and say so in the summary rather than forcing a section |

**Ambiguous items go to Focused only if a name can be attached to the waiting party.** "This feels urgent" is not external pressure.

## Volume

Cap the list at what a day holds: **3–4 Focused, 2–3 Creative, every Meeting, 2–3 Misc.** A journal with 20 todos is a backlog, not a plan. When open tickets exceed the cap, select by most-recently-updated within each section and say in the summary how many were left out, with the JQL to see the rest.

Empty sections stay in the file with `- (none)` under them. Deleting a header hides the fact that nothing is scheduled there, which is itself information — a week with no Creative line is worth seeing.

## Template

```markdown
# 2026-10-27 - Tuesday

## Notes

## Todos

### Focused — external pressure
- [IN_PROGRESS] PROJ-6389: Codebase context page — repos missing until scrolled {p:high}
  - Description sub-bullet.

### Creative — freeflow
- [TODO] PROJ-142: Q4 dev docs content audit

### Meetings — busy
- [TODO] 16:00-16:30 UBT sync

### Misc — private requests
- [TODO] AINF-3049: Access Request - Irina Wulf - QA {p:high}
```

## Compatibility

The four headers are `###` *inside* `## Todos`, never replacing it. This keeps three things working:

| Consumer | Why it still works |
|----------|--------------------|
| `todos` shell function | Greps `^- \[` regardless of headers |
| `jira-sync` push / pull / carry-forward | Keys are detected after the status bracket; headers are invisible to it |
| `note` shell function | Inserts above the `## Todos` line, which still exists |

**One real break:** the `todo` shell function appends to the end of the file, so a todo added from the shell lands under `### Misc` whatever it is. Mention this once when creating the first sectioned journal; do not try to fix it from Jay.

**Carry-forward does not preserve sections.** `jira-sync carry-forward` appends recovered todos as a flat list. After running it, re-sort the carried items into the four sections before reporting the day as ready.
