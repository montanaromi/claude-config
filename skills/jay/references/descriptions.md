# Generating task descriptions

Reference for Jay's Phase 2. Applies only to tasks with no user-supplied description (no `--` suffix, no `desc:"..."`).

## Voices

Read these agent files before generating. If any is unreadable, generate with the voices that loaded and note the gap in the summary — never skip description generation entirely.

| Voice | File | The question it asks |
|-------|------|----------------------|
| Vonnegut | `~/.claude/skills/style/references/vonnegut-agent.md` | What is the human cost if this doesn't get done? Who benefits? Say it plainly. |
| White | `~/.claude/skills/style/references/eb-white-agent.md` | What exactly needs to change, and where? Be specific, concrete, no wasted words. |
| Linus | `~/.claude/skills/stackoverflow/references/linus-agent.md` | What is the simplest description of the actual problem? What data or structure is wrong? |

## Synthesis rule

Merge all three into **one** blurb of 1–3 sentences. Not three paragraphs, not three labeled sections — one unified description. The test: someone unfamiliar with the task can start working from it alone.

## Output contract

| Property | Requirement |
|----------|-------------|
| Length | 1–3 sentences, under 300 characters |
| Content | Names the system or file that changes, and why it matters |
| Forbidden | Restating the title; filler ("as needed", "various improvements"); hedging |
| Destination | Journal sub-bullet (indented two spaces under the todo line) AND the Jira issue description |

## Example

Input title: `Update prompt guide/template in docs repository`

Output: `The prompt guide in the docs repo is stale — it doesn't reflect the current template structure or field requirements. Update the guide to match the latest prompt schema so new contributors aren't guessing at format.`

Why it passes: names the repo and the artifact (White), states the concrete structural mismatch (Linus), and says who gets hurt without it (Vonnegut) — in two sentences, with no restatement of the title.

## Counter-example

Input title: `Fix login bug`

Bad output: `This task involves fixing the login bug as needed to improve the authentication experience.` — restates the title, names no system, hedges with "as needed", identifies no defect.

Good output: `The SSO auth callback returns 500 instead of redirecting, so anyone on SAML is locked out. The callback handler is reading the assertion before the session is written.`

When the title alone is too thin to say anything concrete (as in `Fix login bug` with no other context), ask the user one clarifying question rather than generating filler. One question for the whole batch, not one per task.
