# Movie Audio Description Skill (`movie-audio-description`)

An agent skill that produces **broadcast-grade, Netflix-style Audio Description (AD)** tracks for blind and low-vision viewers from local movie or video files (`.mp4`, `.mkv`, etc.) in any language (Nepali, Hindi, English, and more) — **100% offline capable**.

## Key Features

- **Interactive 6-Step Workflow:** Guides the user step-by-step for voice, language, sync buffers, ducking level, story input, and mandatory script verification before rendering final audio.
- **Zero-Overlap Dialogue Protection:** Uses **Silero VAD** + **`faster-whisper`** (`word_timestamps=True`) with configurable padding (`0.18s–0.45s`) and mathematical overlap guards (`0` pause-dialogue collisions).
- **Dense V2 Pacing & Dialogue-Bridge Option:** Supports both strict pause-only AD (`-8 dB` cosine ducking) and optional brief 3–5 word `-5.5 dB` dialogue-bridge cues during long uninterrupted dialogue stretches (`>26s`).
- **Spoiler-Free Visual Observation + Story Alignment:** Separates visual frame inspection from story/character alignment so small VLMs never hallucinate plot lines onto logos, credits, or calm shots.
- **Uncensored A-Rated Accessibility:** Describes action, violence, and romantic/intimate scenes objectively without skipping or euphemizing.
- **100% Offline Voice Synthesis:**
  - **Piper ONNX Neural TTS** (`onnxruntime` + `espeak-ng`, e.g., Nepali `ne_NP-google-medium`)
  - **Windows OneCore TTS** (`scripts/winrt_tts.cs` + `.NET csc.exe`, e.g., `Microsoft Kalpana`, `Hemant`, `Zira`, `David`)
- **Production Audio & Delivery:** Memory-safe 300-second streaming chunk mixing with smooth cosine ducking, soft peak limiting, `192 kbps` MP3 export (full movie + AD-only + optional 30-minute parts), and synchronized `.srt` + `.txt` scripts.

## Repository Structure

```text
movie-audio-description/
├── SKILL.md                         # Main agent skill instructions (6-step workflow)
├── README.md                        # Documentation & quick start
├── LICENSE                          # MIT License
├── .gitignore
├── references/
│   └── netflix_ad_style.md          # Netflix-style AD writing & language purity rules
└── scripts/
    ├── ad_pipeline.py               # Modular CLI pipeline (inspect, detect, plan, vision, render, audit)
    └── winrt_tts.cs                 # Offline Windows OneCore TTS helper (C#)
```

## Installation

Clone this skill into your agent's skills directory:

```bash
# Antigravity / Gemini global skills directory
git clone https://github.com/anmol-gairhe/movie-audio-description.git ~/.gemini/config/skills/movie-audio-description
```

Or copy the folder into your project's `.agent/skills/movie-audio-description/` directory.

## Dependencies

- **Python 3.10+** with `numpy`, `scipy`, `opencv-python`, `torch` (Silero VAD), `faster-whisper`, `onnxruntime`, `ollama` (optional: `youtube-transcript-api`, `edge-tts`)
- **`ffmpeg`** on `PATH`
- **Local Vision Model** (optional, e.g., Ollama `qwen2.5vl:7b`) or direct frame contact-sheet verification
- **Offline TTS:** Piper ONNX voice model + `espeak-ng` (cross-platform) or Windows OneCore TTS

## Pipeline CLI Quick Start

```bash
# 1. Inspect video & environment
python scripts/ad_pipeline.py inspect --video movie.mp4 --output state/inspect.json

# 2. Detect protected speech & safe non-dialogue gaps
python scripts/ad_pipeline.py detect-dialogue --video movie.mp4 --language hi --pad 0.45 --min-gap 2.2 --output state/stage1_dialogue.json

# 3. Plan non-black scene-cut cues & extract frames
python scripts/ad_pipeline.py plan-cues --video movie.mp4 --dialogue-json state/stage1_dialogue.json --frames-dir state/frames --max-gap-beat 9.5 --output state/stage2_cues.json

# 4. Run spoiler-free visual pass
python scripts/ad_pipeline.py describe-visuals --cues-json state/stage2_cues.json --model qwen2.5vl:7b --batch-checkpoint 15 --output state/stage3_vision.json

# 5. Synthesize offline TTS, duck & export MP3 + SRT
python scripts/ad_pipeline.py render-audio --video movie.mp4 --dialogue-json state/stage1_dialogue.json --script-json state/stage4_script.json --voice Kalpana --rate 1.1 --duck-db -8 --fade-ms 150 --out-dir "." --prefix "movie_AD"

# 6. Final audit
python scripts/ad_pipeline.py audit --script-json state/stage5_manifest.json --dialogue-json state/stage1_dialogue.json --mixed-mp3 movie_AD_with_AD.mp3 --adonly-mp3 movie_AD_AD_only.mp3 --language hi --output state/audit.json
```

## License

MIT License — see [LICENSE](./LICENSE).
