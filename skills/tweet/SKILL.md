---
name: tweet
description: Generate algorithm-optimized X/Twitter posts from a topic or idea, validated against the 19-signal portfolio and pre-post checklist
allowed-tools: [Read]
---

# Tweet — X Algorithm-Optimized Post Generator

Generate tweet drafts that survive Phoenix's filtering pipeline, score well across the 19-signal portfolio, and reach both followers and strangers. Every draft is validated against a pre-post checklist before delivery.

**Scope:** Draft generation and signal-portfolio validation only. Does not post, schedule, or manage an X account.

**Not in scope:** Account management, analytics review, thread scheduling, image/video creation.

## Arguments

| Argument | Effect |
|----------|--------|
| `<topic or idea>` | The subject to write about (required) |
| `--thread` | Generate a 3-5 post thread instead of a single post |
| `--contrarian` | Force the Reasoned Contrarian pattern |
| `--useful` | Force the Quietly Useful Thread pattern |
| `--niche <audience>` | Optimize for a specific audience (shifts DM-shareability and insider calibration) |
| `--drafts <N>` | Number of draft variations to produce (default: 3, max: 5) |
| *(empty)* | Ask: "What topic or idea should I write about?" Stop until answered. |

If `<topic or idea>` is a file path (contains `/` or ends in a known extension), read the file and use its content as the topic source material.

## The Three Caveats

Every draft must respect these system-level constraints:

1. **NEG_INFINITY** — A missing score means invisible. Survive filters first. No policy violations, no spam patterns, no broken formatting.
2. **Inheritance** — Retweets use the original post's score. Write standalone posts that make sense without your bio attached.
3. **Hidden Dial** — Signal weights change without notice. Optimize for a portfolio of signals, never a single one.

## The 19 Signals

Each draft targets at least 4 of these. The checklist (Phase 3) verifies this.

| Category | Signals |
|----------|---------|
| Positive (5) | `favorite`, `reply`, `repost`, `quote`, `follow_author` |
| Amplification (3) | `share`, `share_via_dm`, `share_via_copy_link` |
| Media (2) | `photo_expand`, `vqv` (gated by MIN_VIDEO_DURATION_MS) |
| Discovery (5) | `click`, `profile_click`, `quoted_click`, `dwell`, `dwell_time` |
| Negative (4) | `not_interested`, `block_author`, `mute_author`, `report` |

**Score formula:** `Score = SUM(weight * P(action)) * AuthorDiversityDecay * OON_WEIGHT_FACTOR`

## Phase 1: Analyze the Topic

1. Parse the topic from arguments.
2. Classify the topic's natural strength:
   - **Opinion/take** — strong on `reply`, `quote`, `favorite`. Use Reasoned Contrarian or Concrete Image pattern.
   - **How-to/reference** — strong on `share_via_copy_link`, `dwell_time`, `favorite`-as-bookmark. Use Quietly Useful Thread pattern.
   - **Story/experience** — strong on `dwell`, `dwell_time`, `share_via_dm`, `follow_author`. Use Open Loop or Specific Number pattern.
   - **News/reaction** — strong on `repost`, `quote`, `reply`. Use Concrete Image pattern. Risk: high volume drives `mute_author`.
3. If `--niche` is set, note the audience and calibrate insider references accordingly — lean into domain language but keep the first sentence universally legible (OON rule).
4. Select the language pattern(s) to apply. If a `--contrarian` or `--useful` flag overrides, use that pattern.

**Output:** Topic classification, signal targets, selected pattern(s).

## Phase 2: Generate Drafts

Produce N drafts (default 3). Each draft must follow these construction rules:

### Language Patterns

| Pattern | Structure | Best for |
|---------|-----------|----------|
| **Specific Number** | "N things that [insight] after [credential]" | How-to, experience. Drives `dwell_time`, `dwell`, `profile_click`. |
| **Concrete Image** | Vivid simile or metaphor anchoring an abstract idea | Opinions, observations. Drives `favorite`, `repost`, `reply`. |
| **Reasoned Contrarian** | "Conventional wisdom says X. Data says Y. Here is why." | Takes, analysis. Drives `reply`, `quote`, `dwell_time`, `profile_click`. |
| **Open Loop** | "I made the same mistake N times. Here is what it was: ..." | Stories, lessons. Drives `dwell_time`. Must deliver the payoff or trains `not_interested`. |
| **Quietly Useful Thread** | "Save this. N things about [topic]:" with numbered list | Reference content. Drives `share_via_copy_link`, `favorite`, `dwell_time`. |

### Construction Rules

1. **First sentence works for strangers.** No insider references without unpacking. No "following up on yesterday's thread." Front-load the universal value.
2. **One claim per post.** A single clear idea travels further than five tangled ones.
3. **Self-contained.** The post must make sense without your bio, without prior posts, without the thread it replies to.
4. **No spam signatures.** No emoji walls, no mass tags, no link-only posts, no engagement bait ("like if you agree").
5. **Vary the pattern across drafts.** If producing 3 drafts, use at least 2 different patterns.

### Anti-Patterns (never generate these)

| Anti-pattern | Why |
|--------------|-----|
| "If you don't agree, unfollow." | Drives `block_author`, `mute_author` |
| "Like and retweet if you..." | Drives `not_interested` |
| Hostile subtweeting | Drives `report`, `block_author` |
| Context-less self-promotion | Drives `not_interested` |
| Vague reactions ("lol same", "they really did it") | Scores near zero — content-free |
| Clickbait without payoff | Trains `not_interested` over time |

### Thread Mode (`--thread`)

When generating a thread:
- Post 1 is the hook — must stand alone and work for strangers (OON).
- Posts 2-4 deliver the substance — each adds a discrete point.
- Final post is the payoff or call to action.
- Each post in the thread should be self-contained enough that a retweet of any single post still makes sense (Inheritance rule).

**Output:** N draft posts (or threads), each with the pattern used labeled.

## Phase 3: Pre-Post Checklist

Run every draft through this checklist. A draft must pass all 5 gates to be delivered.

### Gate 1: Survival (Caveat #1)

- [ ] No policy violations (slurs, threats, doxxing, harassment)
- [ ] No spam-shaped patterns (emoji walls, mass tags, link-only, follow-back schemes)
- [ ] Parseable text, working links, clean formatting

**Fail action:** Rewrite to remove the offending element. If the entire concept is a policy violation, report: "This topic cannot be written about without risking filter removal. Reframe the angle."

### Gate 2: Inheritance (Caveat #2)

- [ ] A stranger could retweet this and it would still make sense
- [ ] The post holds up without the author's bio attached

**Fail action:** Remove insider references. Replace context-dependent phrases with self-contained ones.

### Gate 3: Portfolio (Caveat #3)

- [ ] The draft plausibly triggers at least 4 of the 19 signals
- [ ] The draft avoids all 4 negative signals

**Fail action:** Identify which signals are missing. Suggest a structural change to activate more signals (add a question for `reply`, add a list for `dwell_time`, make it more specific for `share_via_copy_link`).

### Gate 4: Diversity

- [ ] The drafts cover different angles (not repetitive)
- [ ] Each draft uses a distinct enough framing that posting multiple would not compound Author Diversity Decay

**Fail action:** Rewrite the redundant draft with a different pattern or angle.

### Gate 5: Stranger Reach (OON)

- [ ] First sentence makes sense to someone who has never heard of the author
- [ ] Value is visible without context

**Fail action:** Rewrite the opening. Move the universal claim or image to position one.

**Output:** Pass/fail per gate per draft. Failed drafts are revised before delivery.

## Phase 4: Deliver

For each passing draft, output:

```
### Draft [N] — [Pattern Name]

[Tweet text]

**Signals targeted:** [list of 4+ signals this draft activates]
**Checklist:** All 5 gates passed
```

If `--thread`, format each post in the thread as a numbered item within the draft.

After all drafts, append:

```
**Posting note:** Space these across different times. Posting all at once compounds Author Diversity Decay — each additional post exponentially dampens the score of every other post in the same user's candidate set.
```

## Edge Cases

- **Topic too broad** (e.g., "technology"): Ask: "Narrow the topic. What specific angle, claim, or experience about [topic] should the post cover?"
- **Topic is a question**: Treat it as the hook. Generate drafts that answer the question with a clear take.
- **Topic is controversial/political**: Generate drafts but warn: "Polarizing topics have high `reply` and `quote` potential but elevated risk of `block_author`, `report`, and `not_interested`. The portfolio is harder to balance."
- **Topic requires media**: Note: "This topic would benefit from an image or video. `photo_expand` and `vqv` signals are available but require the author to attach media. Draft the text; describe the ideal accompanying visual."
- **`--drafts` exceeds 5**: Cap at 5. Report: "Capped at 5 drafts — more would produce diminishing variation."
- **Topic is a URL or link**: Read the content at the URL if possible. If not, ask the user to paste the key points. Frame the link with context (never a naked link drop).
- **Thread requested but topic is too thin**: Generate a single strong post instead. Report: "This topic works better as a single post. A thread would pad with filler, which trains `not_interested`."

## Composability

- After drafting: "Run `/style --check` on a draft to tighten the prose."
- For multi-post planning: "Use `/tweet` once per topic. Space posts across hours to avoid Author Diversity Decay."
- For prompt-based content: "Run `/z` to generate the research prompt, then `/tweet` to package the output for X."
