---
name: movie-audio-description
description: >-
  Creates Netflix-style Audio Description (AD) for blind and low-vision viewers
  from local movie/video files (.mp4, .mkv) in any language (Hindi, Nepali,
  English, etc.). Guides the user interactively at every step: environment &
  offline neural/OneCore voice setup, zero-overlap dialogue detection (Silero
  VAD + faster-whisper), black-screen & scene-cut cue planning (with optional
  brief dialogue-bridge mode for nonstop dialogue stretches), uncensored
  A-rated visual observation, optional YouTube/text story & character
  alignment, natural Netflix script writing with mandatory user verification &
  rating before audio synthesis, and final -8 dB ducked MP3 + 30-min parts +
  SRT export.
---

# Movie Audio Description (Netflix-Style, Zero-Overlap, Interactive)

## Overview

This skill produces broadcast-grade, Netflix-style Audio Description (AD) tracks for blind and low-vision viewers from any local movie or video file (`.mp4`, `.mkv`, etc.) in any target language (Hindi, English, etc.).

Core guarantees built into this workflow:
- **Ask the user at every step** using `ask_question` for preferences, story input, script verification, and filename confirmation.
- **Zero dialogue overlap:** Combines Silero VAD + `faster-whisper` (`word_timestamps=True`) with configurable safety padding (default `0.45s`) and a mathematical overlap check before placing every cue.
- **Natural, story-aligned script:** Uses spoiler-free visual observation followed by story/character alignment and scene-batch rewriting (`run-workflow`) to avoid clothing-color spam (`"एक आदमी लाल शर्ट में"`), double-labels (`"कालीन भैया, एक आदमी"`), and logo/credit hallucinations.
- **Uncensored A-rated accessibility:** Describes fighting, gunfire, blood, murders, and factual romantic/intimate scenes objectively without skipping or softening.
- **Mandatory script verification gate:** Always exports a readable `.txt` + `.srt` script, spot-checks real frames, provides an honest `/10` rating, and pauses for user approval **before** synthesizing final audio.

## Dependencies

- **`run-workflow`** (built-in skill): Required during Steps 4 & 5 for parallel 5-minute story-to-movie alignment and scene-batch natural script rewriting (`wave_size=4`, checkpointed).
- **Local media & AI tools** (auto-detected by `scripts/ad_pipeline.py inspect`):
  - `ffmpeg` (video/audio extraction, `atempo`, MP3 encoding)
  - Python 3.10+ with `numpy`, `opencv-python`, `faster-whisper`, `ollama` (optional: `youtube-transcript-api`, `edge-tts`)
  - Local Ollama Vision model (e.g., `qwen2.5vl:7b`)
  - **Offline TTS Engines:**
    - **Piper ONNX Neural TTS (100% offline, multilingual):** e.g., Nepali `ne_NP-google-medium.onnx` via `onnxruntime` + bundled `espeak-ng.dll` phonemizer (`ctypes`), or any Piper ONNX voice.
    - **Windows OneCore TTS (100% offline):** via `scripts/winrt_tts.cs` + `.NET csc.exe` (e.g., `Microsoft Kalpana` / `Microsoft Hemant` / `Microsoft Zira` / `Microsoft David`).
    - Optional cloud fallback: `edge-tts`.

## Quick Start

1. Inspect the workspace video and local environment:
   ```bash
   python "<skill_dir>/scripts/ad_pipeline.py" inspect --video "<video_path>" --output "<state_dir>/inspect.json"
   ```
   *(If `uv` is available on PATH, prefer `uv run`; on Windows machines where PowerShell fails or `uv` is absent, run via the Python interpreter containing `faster-whisper`/`cv2`/`ollama` inside `run_workflow`.)*
2. Follow the **Interactive 6-Step Workflow** below, asking the user before advancing each stage.

## Interactive 6-Step Workflow

### Step 1: Environment Check & User Preferences
1. Run `ad_pipeline.py inspect --video <video> --output <state_dir>/inspect.json`.
2. Summarize the detected video (duration, resolution, audio) and available voices/GPU/Ollama models.
3. **Ask the user (`ask_question`):**
   - Scope: Start with a 2–3 minute preview first, or process the full movie?
   - Target AD language (e.g., Hindi, English).
   - Narrator voice engine & voice (e.g., offline Windows OneCore `Microsoft Kalpana` / `Microsoft Hemant` / `David` / `Zira`, or neural `edge-tts`) and speaking speed (default `1.1x`).
   - Output files: Full mixed MP3 + AD-only MP3 + SRT/TXT, and optional muxed MP4.

### Step 2: Dialogue Detection & Sync Settings
1. Run `ad_pipeline.py detect-dialogue --video <video> --language <lang_code> --pad 0.45 --min-gap 2.2 --output <state_dir>/stage1_dialogue.json`.
   - Always enable `word_timestamps=True` so Whisper never bridges silent/music gaps into one false speech block.
   - Auto-fallback silently from CUDA to CPU `int8` if CUDA libraries are missing.
2. Report the count of protected speech blocks and safe non-dialogue gaps.
3. **Ask the user (`ask_question`):**
   - Dialogue safety buffer (default `0.45s` before & after speech).
   - Background ducking level (default `-8 dB` with `150 ms` smooth cosine fades; alternatives `-12 dB` or `-4 dB`).
   - Long-gap pacing (scene-cut beats every ~7–10s vs. lighter atmosphere pacing) and **Dense V2 coverage** (lower `min-gap` to `1.35s` with `0.18s` pad + optional brief 3–5 word `-5.5 dB` dialogue-bridge cues on `>26s` nonstop dialogue stretches if the user wants fewer blank stretches).
   - Output delivery: single full-movie MP3, optional **30-minute split MP3 + time-shifted SRT parts** (`ffmpeg -c copy`), or preview window first.

### Step 3: Scene-Cut Cue Planning & Spoiler-Free Visual Pass
1. Run `ad_pipeline.py plan-cues --video <video> --dialogue-json <state_dir>/stage1_dialogue.json --frames-dir <state_dir>/frames --max-gap-beat 9.5 --output <state_dir>/stage2_cues.json`.
   - Automatically skips pure black frames (ignoring bottom 15% corner watermarks).
2. Run `ad_pipeline.py describe-visuals --cues-json <state_dir>/stage2_cues.json --model qwen2.5vl:7b --batch-checkpoint 15 --output <state_dir>/stage3_vision.json`.
   - **CRITICAL:** Keep the vision prompt **100% spoiler-free** (never inject story plot summaries into the VLM prompt, or it will hallucinate plot events onto logos and calm shots).
   - Include explicit A-rated accessibility instructions so fights, blood, weapons, deaths, and romantic/intimate actions are described objectively without softening.
3. **Ask the user (`ask_question`):**
   - Do you have a **story recap URL (e.g., YouTube)** or **character/story guide text** so the script can use real character names and exact plot context?
   - Confirm any A-rated content rules (e.g., keep fighting, murder, and factual romantic/intimate descriptions uncensored).

### Step 4: Story Alignment & Natural Netflix Script Rewrite (`run-workflow`)
1. If the user provides a YouTube URL or story file, run `ad_pipeline.py fetch-story --url <url> --output <state_dir>/story.json` (if blocked/failed, **pause and ask the user** to paste the story or continue without it).
2. Read [references/netflix_ad_style.md](./references/netflix_ad_style.md) for strict script rules.
3. Using the **`run-workflow`** skill (with `wave_size=4` and JSON checkpointing after every wave):
   - **Pass A (Story Decomposition):** Break the full story into chronological scenes with character names, visual traits, and events.
   - **Pass B (Untruncated Per-Cue Dialogue Anchoring):** NEVER truncate dialogue to the first N lines of a 5-minute window (`w_dial[:18]`), as that drops scene changes in the second half of windows. Instead, attach **each cue's own exact `±22s` BEFORE and AFTER spoken dialogue** directly next to its `visual` description.
   - **Pass C (Natural Netflix Rewrite with Strict Visual-Faithfulness):** Rewrite sequential 20–25 cue batches into natural, cinematic present-tense prose in the target language:
     - **NEVER invent actions (e.g., murder, shooting, attack) not explicitly present in that exact cue's `visual` observation!** If the frame only shows someone standing or approaching, describe that exact moment—do NOT narrate a murder before it appears!
     - **NEVER guess character names on unlisted/ambiguous shots:** Name a character ONLY when clearly supported by that cue's `visual` + immediate `±22s` BEFORE/AFTER dialogue; otherwise use natural Hindi/English nouns (`"एक महिला"`, `"एक आदमी"`, `"वह"`).
     - **Zero** clothing-color spam (`"लाल शर्ट में"`, `"काले शर्ट में"`, `"पैंट में"`) unless plot-critical.
     - **Zero** double-labels (`"कालीन भैया, एक आदमी"`).
     - **Zero** character names injected into opening studio logos or rolling end credits.
     - **100% target script purity** (e.g., Devanagari only for Hindi, keeping years like `2018`).
     - Respect every cue's `target_words` budget so TTS fits inside the non-dialogue gap.
4. Save `stage4_script.json`, readable `*_AD_script.txt`, and `*_AD_script.srt`.

### Step 5: Mandatory Script Verification & Rating Gate (STOP BEFORE AUDIO!)
1. Inspect multiple chapters of `*_AD_script.txt` (opening logos, dialogue transitions, action/fight scenes, romantic/intimate scenes, climax, and end credits) and spot-check 3–5 cues directly against extracted frames in `<state_dir>/frames/`.
2. Check metrics: total cues, named-character cue count, `0` shirt/pant spam, `0` double-labels, `0` stray Latin letters (for Hindi), `0` policy refusals.
3. Present clickable `file://` links to the `.txt` and `.srt` scripts and an **honest rating out of 10** (never exaggerate; note any real trade-offs).
4. **Ask the user (`ask_question`):**
   - Have you reviewed the script and approved it for audio generation, or do you want edits first?
   - Should the final MP3s be saved under new filenames (keeping older versions) or overwrite previous files?

### Step 6: Audio Synthesis, Ducking, Export & Final Audit
1. Run `ad_pipeline.py render-audio` using the approved script JSON, chosen voice/speed, and ducking settings:
   - Compiles `scripts/winrt_tts.cs` to `winrt_tts.exe` automatically when using Windows OneCore offline voices.
   - Trims leading/trailing TTS silence, fits slightly over-long lines with `atempo` (capped at `1.25x`), and mathematically drops/clamps any cue that would touch a protected speech block (`0` overlaps guaranteed).
   - Mixes in memory-safe streaming 300-second chunks with smooth cosine ducking and soft limiting, encoding `192 kbps` MP3s (`*_with_AD.mp3` and `*_AD_only.mp3`) plus synced `*.srt`.
2. Run `ad_pipeline.py audit` to verify exact MP3 durations via `ffmpeg`, `0` dialogue overlaps, and script purity.
3. Present clickable `file://` links, exact audit metrics, honest final `/10` score, and ask if the user wants preview cleanup or an optional MP4 video muxed with the new AD track.

## Utility Scripts

All commands live in `scripts/ad_pipeline.py` and write structured JSON/media outputs to files:

```bash
# 1. Inspect environment & video
python scripts/ad_pipeline.py inspect --video movie.mp4 --output state/inspect.json

# 2. Detect dialogue & safe gaps (Silero VAD + faster-whisper word timestamps)
python scripts/ad_pipeline.py detect-dialogue --video movie.mp4 --language hi --pad 0.45 --min-gap 2.2 --output state/stage1_dialogue.json

# 3. Plan non-black scene-cut cues & extract frames
python scripts/ad_pipeline.py plan-cues --video movie.mp4 --dialogue-json state/stage1_dialogue.json --frames-dir state/frames --max-gap-beat 9.5 --output state/stage2_cues.json

# 4. Run spoiler-free A-rated visual pass (Ollama VLM)
python scripts/ad_pipeline.py describe-visuals --cues-json state/stage2_cues.json --model qwen2.5vl:7b --batch-checkpoint 15 --output state/stage3_vision.json

# 5. Fetch YouTube story recap captions (rate-limited) or normalize local story text
python scripts/ad_pipeline.py fetch-story --url "https://youtu.be/VIDEO_ID" --output state/story.json

# 6. Synthesize TTS, verify 0 dialogue overlap, duck & export MP3s + SRT
python scripts/ad_pipeline.py render-audio --video movie.mp4 --dialogue-json state/stage1_dialogue.json --script-json state/stage4_script.json --voice Kalpana --rate 1.1 --duck-db -8 --fade-ms 150 --out-dir "." --prefix "movie_natural"

# 7. Final audit of script + MP3 durations
python scripts/ad_pipeline.py audit --script-json state/stage5_manifest.json --dialogue-json state/stage1_dialogue.json --mixed-mp3 movie_natural_with_AD.mp3 --adonly-mp3 movie_natural_AD_only.mp3 --language hi --output state/audit.json
```

## Rate Limiting

- **YouTube (`fetch-story`):** Enforces a cross-process **file-lock–based rate limiter** (`time.monotonic()`, default **1 request/second**), exponential backoff on HTTP 5xx, dedicated `RateLimitError` on HTTP 429, and full response body logging on 4xx.
- **Parallel Workflow Agents (`run-workflow`):** Always cap concurrency to **`wave_size=4`** and save a JSON checkpoint after every wave to prevent HTTP 429 quota exhaustion and enable instant resume after interruptions.

## Error Handling

- **Auto-fallback (log clearly & continue):**
  - `faster-whisper` CUDA missing (`cublas64_12.dll`) → auto-fallback to CPU `int8`.
  - Transient Ollama call timeout → retry up to 2 times.
  - TTS slightly longer than slot → `atempo` up to `1.25x`, else re-synthesize at `1.25x` rate; if still longer than slot, skip rather than ever overlapping dialogue.
- **Pause and ask user:**
  - Chosen TTS voice missing/uninstalled.
  - YouTube story fetch blocked or captions unavailable.
  - Changing AD language, voice gender, or overwriting existing MP3 files.

## Common Mistakes

1. **Injecting story spoilers into the Vision prompt (`qwen2.5vl:7b`):** Small VLMs will hallucinate story plot lines onto studio logos, title cards, and calm landscapes. Keep `describe-visuals` strictly spoiler-free and apply story/character alignment in Step 4.
2. **Omitting `word_timestamps=True` in `faster-whisper`:** Without word timestamps, Whisper can stretch a single speech segment across 60–90 seconds of instrumental music, erasing valid AD gaps.
3. **Putting concrete scene examples inside LLM prompts:** Small models (`4B–7B`) copy example phrases (like `"काली गाड़ियाँ धूल उड़ाती हुई"` or `"मोटे लाल अक्षरों में"`) into unrelated cues. State rules abstractly with zero concrete scene examples.
4. **Using small 4B local models to translate isolated single lines:** Produces shirt/pant repetition (`"एक आदमी काले शर्ट में"`) and awkward calques (`"हाथ से हाथ की लड़ाई"`). Always rewrite in coherent scene batches via `run-workflow` and verify before rendering audio.
5. **Skipping scene-cut detection inside short (`3–8.5s`) gaps or letting story rewriters invent unseen actions:** Mixing 2 different cuts into one VLM prompt or narrating a murder/character from a 5-minute summary before it appears on screen causes scene-to-audio desynchronization. Always run scene-cut detection on ALL gaps (`>= 3.0s`), run `audit` to verify `unsupported_action_mismatches == 0`, and optionally use `--mux-mp4` to verify locked video+audio sync.
