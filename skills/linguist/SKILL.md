---
name: linguist
description: Text-to-speech and speech-to-text pipeline for Claude Code. Speaks TL;DR summaries of skill output aloud via pyttsx3, transcribes audio via faster-whisper. Use when any skill finishes and the user wants to hear results, or to capture voice input.
allowed-tools: ["Bash(cd /Users/mmontanaro-blitzy/Lab/Work/Sandbox/linguist && source .venv/bin/activate && python main.py:*)", "Bash(afplay:*)", "Bash(ls /Users/mmontanaro-blitzy/Lab/Work/Sandbox/linguist:*)", "Bash(file /Users/mmontanaro-blitzy/Lab/Work/Sandbox/linguist:*)", "Read"]
---

# Linguist — TTS & STT for Claude Code

Give Claude Code a voice. This skill condenses output into a spoken summary — it does not read verbatim — and transcribes voice input back to text. Designed as a composable output layer for debate skills (`/book-club`, `/architects`, `/stackoverflow`, `/poetry`) and any other skill that produces text.

**Scope:** Convert text to speech (TL;DR) or speech to text via the Linguist CLI at `/Users/mmontanaro-blitzy/Lab/Work/Sandbox/linguist`.

## Arguments

| Argument | Effect |
|----------|--------|
| `--speak <text or skill output>` | Condense the input into a TL;DR (2-4 sentences max), then synthesize to speech |
| `--listen` | Record audio from the microphone, transcribe it, return the text |
| `--listen <duration>` | Record for the specified duration in seconds (default: 10) |
| `--voice <name>` | Select a system voice by name (e.g., "samantha", "alex") |
| `--tag <name>` | Name the output file (default: datetime stamp) |
| `--verbatim` | Skip TL;DR condensation — speak the full text as-is |
| `--transcribe <path>` | Transcribe an existing audio file without recording |
| *(empty)* | Ask: "What should I speak or listen to? Use `--speak` with text or `--listen` to record." |

## Phase 1: Pre-flight

1. Verify the Linguist venv exists at `/Users/mmontanaro-blitzy/Lab/Work/Sandbox/linguist/.venv/bin/activate`. If missing, stop: "Linguist venv not found. Run `python3 -m venv .venv && pip install -r requirements.txt` in `/Users/mmontanaro-blitzy/Lab/Work/Sandbox/linguist`."
2. Determine the mode from arguments:
   - `--speak` present → **SPEAK mode**
   - `--listen` present → **LISTEN mode**
   - `--transcribe` present → **TRANSCRIBE mode**
   - No flag → ask the user
3. For SPEAK mode: if the input text is empty or missing, stop: "Nothing to speak. Provide text after `--speak`."
4. For LISTEN mode: parse duration (default 10 seconds, max 120 seconds).
5. For TRANSCRIBE mode: verify the audio file exists at the given path.

## Phase 2: Execute

### SPEAK Mode

1. **Detect input shape and condense.** Unless `--verbatim` is set, classify the input and apply the matching condensation strategy:

   | Input shape | Detection heuristic | Condensation strategy |
   |-------------|---------------------|-----------------------|
   | Debate output | Contains "Verdict", "one-line:", or agent names (Linus/Sid/Lamport/Vogels/Kleppmann/Vonnegut/Asimov/White) | Extract verdict one-liners + top consensus fix |
   | Numbered/bulleted list | Lines start with `- `, `* `, or `1. ` | Speak count + top 3 items |
   | Checklist | Lines contain `[ ]` or `[x]` | Speak done/total count + next incomplete item |
   | Markdown table | Lines contain `|` delimiters | Convert first 3 data rows to prose |
   | Code block | Contains triple backticks or 4-space indented blocks | Strip code, condense surrounding prose only |
   | Short text | Under 2 sentences | Skip condensation, speak verbatim regardless of `--verbatim` flag |
   | Prose / question | Default | Condense to the core point in 2-4 sentences |

   **Maximum spoken text: 4 sentences. Cut ruthlessly.**
2. **Generate a tag** if `--tag` was not provided: use the current datetime.
3. **Run the CLI to generate the audio:**
   ```
   cd /Users/mmontanaro-blitzy/Lab/Work/Sandbox/linguist && source .venv/bin/activate && python main.py speak --text "<condensed_text>" --tag "<tag>" [--speaker "<voice>"]
   ```
4. **Play the audio aloud** so the user actually hears it:
   ```
   afplay /Users/mmontanaro-blitzy/Lab/Work/Sandbox/linguist/archive/<tag>.wav
   ```
5. **Report:** "Spoke: `<condensed_text>` → `archive/<tag>.wav`"

### LISTEN Mode

1. **Record audio** with the `--duration` flag to auto-stop after the specified seconds:
   ```
   cd /Users/mmontanaro-blitzy/Lab/Work/Sandbox/linguist && source .venv/bin/activate && python main.py listen --duration <duration> --tag "<tag>" 2>&1
   ```
   The CLI records in a background thread and auto-stops after the duration elapses. It then transcribes the recording and prints the result.

2. **If the transcript was not printed**, transcribe manually:
   ```
   cd /Users/mmontanaro-blitzy/Lab/Work/Sandbox/linguist && source .venv/bin/activate && python main.py transcribe --path "archive/<tag>.wav" --tag "<tag>_transcript"
   ```
3. **Return the transcribed text** to the conversation so other skills or the user can act on it.
4. **Report:** "Heard: `<transcribed text>` (recorded `<duration>s` → `archive/<tag>.wav`)"

### TRANSCRIBE Mode

1. **Run the CLI:**
   ```
   cd /Users/mmontanaro-blitzy/Lab/Work/Sandbox/linguist && source .venv/bin/activate && python main.py transcribe --path "<file_path>" --tag "<tag>"
   ```
2. **Return the transcribed text** to the conversation.
3. **Report:** "Transcribed: `<text>` from `<file_path>`"

## Phase 3: Confirm

1. **Verify output exists.** Check the archive directory for the expected file. If missing, report failure and the CLI's stderr.
2. **Verify output is valid.** For `.wav` files, confirm size > 0 bytes. For `.txt` transcripts, confirm non-empty content.
3. **Mode-specific success gates:**

   | Mode | Pass condition | Fail action |
   |------|---------------|-------------|
   | SPEAK | `.wav` file exists in `archive/`, is > 0 bytes, and `afplay` completed without error | Report stderr; suggest `--verbatim` if condensation may have produced empty text |
   | LISTEN | `.wav` recorded + transcription returned non-empty text | If empty transcription: "No speech detected in the recording. Try a longer duration with `--listen 30`." |
   | TRANSCRIBE | Non-empty text returned | Report the transcription error; suggest checking audio format (WAV 16-bit PCM expected) |

4. **Common failures and recovery:**

   | Error | Cause | Recovery |
   |-------|-------|----------|
   | `No module named 'pyttsx3'` | venv deps not installed | Run `pip install -r requirements.txt` in the Linguist directory |
   | `No module named 'faster_whisper'` | venv deps not installed | Same as above |
   | `Audio file not found` | wrong path for transcribe | Verify path; list `archive/` contents |
   | `portaudio` errors | pyaudio/portaudio not installed | Run `brew install portaudio && pip install pyaudio` |
   | Timeout with no output | microphone not available | Check System Settings → Privacy → Microphone permissions for terminal |
   | `Speech synthesis failed` | pyttsx3 engine error | Restart the Python process; macOS NSSpeechSynthesizer can stall after many calls |
   | Disk full / permission denied | archive directory not writable | Check disk space; verify `archive/` permissions |
   | Whisper model download stalls | first-run model download | Warn user; suggest `--whisper-model tiny` for faster download |

5. For SPEAK mode, show the condensed TL;DR so the user can verify what was spoken.

## Edge Cases

- **Very long input (>2000 words):** Condense aggressively. The TL;DR should still be 2-4 sentences regardless of input length.
- **Input is already short (<2 sentences):** Skip condensation, speak verbatim even without `--verbatim` flag.
- **Input contains code blocks:** Strip code blocks before condensation. Code is not speakable.
- **Input contains markdown tables:** Convert table data to prose before condensation.
- **Microphone not available (LISTEN mode):** Report the pyaudio error and suggest checking system audio permissions.
- **Voice not found:** Fall back to the default system voice. Report which voice was used.
- **Special characters in text:** Strip emoji and non-ASCII symbols that pyttsx3 cannot pronounce.
- **Empty transcription result:** Report "No speech detected in the recording."
- **Model not yet downloaded (first run):** faster-whisper downloads the model on first use. This may take 30-60 seconds. Warn the user.
- **Disagreement-heavy debate output:** If the source debate contains a substantive disagreement (agents split on a recommendation), speak the disagreement and the tension — not just the consensus fix. The disagreement is often the most valuable insight.

## Composability

After any skill that produces debate output or text analysis:
- `/book-club <text>` → `/linguist --speak <verdict>` — hear the verdict spoken aloud
- `/architects <design>` → `/linguist --speak <verdict>` — hear architecture recommendations
- `/stackoverflow <code>` → `/linguist --speak <verdict>` — hear the code review summary
- `/poetry <text>` → `/linguist --speak <output>` — hear the poetic rewrite

For voice-driven workflows:
- `/linguist --listen` → capture voice input → feed to any skill as text input
- `/linguist --listen` → `/linguist --speak <response>` — voice-in, voice-out loop

After speaking: "Run `/linguist --listen` to respond by voice, or review the audio at `archive/<tag>.wav`."
