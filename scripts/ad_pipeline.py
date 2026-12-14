#!/usr/bin/env python3
"""Reusable CLI pipeline for Netflix-style Movie Audio Description.

Subcommands:
  inspect           Inspect video metadata, ffmpeg, GPU, Ollama models, and TTS voices.
  detect-dialogue   Run Silero VAD + faster-whisper word-level dialogue protection.
  plan-cues         Run black-frame filtering + OpenCV scene-cut cue planning.
  describe-visuals  Run spoiler-free A-rated uncensored vision pass via Ollama.
  fetch-story       Fetch public YouTube story recap captions (rate-limited) or read text.
  render-audio      Synthesize TTS, enforce 0 dialogue overlap, duck & export MP3 + SRT.
  audit             Audit script purity, 0 dialogue overlap, and final MP3 durations.
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from urllib import error as urllib_error
from urllib import request as urllib_request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


class RateLimitError(Exception):
    """Raised when an external API rate limit (HTTP 429) is exceeded."""


class FileLockRateLimiter:
    """Cross-process file-lock rate limiter using time.monotonic()."""

    def __init__(self, lock_name="movie_ad_http.lock", requests_per_second=1.0):
        self.delay = 1.0 / max(0.01, float(requests_per_second))
        self.lock_path = os.path.join(tempfile.gettempdir(), lock_name)
        self.state_path = self.lock_path + ".ts"
        self.last_mono = 0.0

    def wait(self):
        # Acquire simple atomic lock file with stale-lock guard
        deadline = time.monotonic() + 30.0
        while True:
            try:
                fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                break
            except FileExistsError:
                if time.monotonic() > deadline:
                    try:
                        os.remove(self.lock_path)
                    except OSError:
                        pass
                time.sleep(0.05)
        try:
            now_wall = time.time()
            last_wall = 0.0
            if os.path.exists(self.state_path):
                try:
                    with open(self.state_path, "r", encoding="utf-8") as sf:
                        last_wall = float(sf.read().strip() or "0")
                except (OSError, ValueError):
                    last_wall = 0.0
            wait_s = max(
                self.delay - (now_wall - last_wall),
                self.delay - (time.monotonic() - self.last_mono),
            )
            if wait_s > 0:
                time.sleep(wait_s)
            self.last_mono = time.monotonic()
            with open(self.state_path, "w", encoding="utf-8") as sf:
                sf.write(f"{time.time():.6f}")
        finally:
            try:
                os.remove(self.lock_path)
            except OSError:
                pass


def find_ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    candidates = [
        r"C:\Program Files (x86)\DAISY\WordToEPUB\ffmpeg.exe",
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


def write_json(data, output_file):
    try:
        parent = os.path.dirname(os.path.abspath(output_file))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"Success! Data written to: {output_file}")
    except (OSError, TypeError) as e:
        print(f"Error writing to file {output_file}: {e}", file=sys.stderr)
        sys.exit(1)


def fmt_srt(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = min(999, int(round((sec - int(sec)) * 1000)))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def ensure_winrt_tts(build_dir):
    """Compile bundled winrt_tts.cs into winrt_tts.exe via Windows .NET csc.exe."""
    exe_path = os.path.join(build_dir, "winrt_tts.exe")
    if os.path.exists(exe_path):
        return exe_path
    os.makedirs(build_dir, exist_ok=True)
    cs_src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "winrt_tts.cs")
    net_dir = r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319"
    csc = os.path.join(net_dir, "csc.exe")
    if not os.path.exists(csc):
        raise RuntimeError(f"Windows .NET csc.exe not found at {csc}")
    cmd = [
        csc, "/nologo", "/target:exe", f"/out:{exe_path}",
        f"/r:{os.path.join(net_dir, 'System.Runtime.dll')}",
        f"/r:{os.path.join(net_dir, 'System.Runtime.InteropServices.WindowsRuntime.dll')}",
        r"/r:C:\Windows\System32\WinMetadata\Windows.Media.winmd",
        r"/r:C:\Windows\System32\WinMetadata\Windows.Storage.winmd",
        r"/r:C:\Windows\System32\WinMetadata\Windows.Foundation.winmd",
        cs_src,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"Failed compiling winrt_tts.cs: {r.stdout} {r.stderr}")
    return exe_path


# ---------------------------------------------------------------------------
# Subcommand: inspect
# ---------------------------------------------------------------------------
def cmd_inspect(args):
    ffmpeg = find_ffmpeg()
    info = {
        "video": os.path.abspath(args.video),
        "video_exists": os.path.exists(args.video),
        "video_bytes": os.path.getsize(args.video) if os.path.exists(args.video) else 0,
        "ffmpeg": ffmpeg,
        "python": sys.executable,
        "gpu": None,
        "ollama_models": [],
        "windows_onecore_voices": [],
        "video_streams": [],
        "duration": None,
    }
    if ffmpeg and os.path.exists(args.video):
        r = subprocess.run([ffmpeg, "-i", args.video], capture_output=True, text=True, encoding="utf-8", errors="replace")
        for line in r.stderr.splitlines():
            s = line.strip()
            if s.startswith("Duration:"):
                info["duration"] = s
            elif s.startswith("Stream #"):
                info["video_streams"].append(s)

    nvidia = shutil.which("nvidia-smi")
    if nvidia:
        r = subprocess.run([nvidia, "--query-gpu=name,memory.total", "--format=csv,noheader"], capture_output=True, text=True)
        if r.returncode == 0:
            info["gpu"] = r.stdout.strip()

    ollama_bin = shutil.which("ollama")
    if ollama_bin:
        r = subprocess.run([ollama_bin, "list"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode == 0:
            lines = [l.strip() for l in r.stdout.splitlines()[1:] if l.strip()]
            info["ollama_models"] = [l.split()[0] for l in lines]

    if os.name == "nt":
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens")
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(key, i)
                    skey = winreg.OpenKey(key, sub)
                    attrs = winreg.OpenKey(skey, "Attributes")
                    vname, _ = winreg.QueryValueEx(attrs, "Name")
                    lang, _ = winreg.QueryValueEx(attrs, "Language")
                    info["windows_onecore_voices"].append({"name": vname, "lang_hex": lang, "token": sub})
                    i += 1
                except OSError:
                    break
        except Exception as e:
            info["windows_voice_error"] = str(e)

    write_json(info, args.output)


# ---------------------------------------------------------------------------
# Subcommand: detect-dialogue
# ---------------------------------------------------------------------------
def cmd_detect_dialogue(args):
    import numpy as np
    from faster_whisper import WhisperModel
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        print("Error: ffmpeg not found.", file=sys.stderr)
        sys.exit(1)

    state_dir = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(state_dir, exist_ok=True)
    wav_16k = os.path.join(state_dir, "movie_16k_mono.wav")

    if not os.path.exists(wav_16k) or os.path.getsize(wav_16k) < 10000:
        r = subprocess.run([
            ffmpeg, "-y", "-i", args.video,
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav_16k,
        ], capture_output=True, text=True)
        if r.returncode != 0:
            print(f"Error extracting 16k WAV: {r.stderr[-500:]}", file=sys.stderr)
            sys.exit(1)

    with wave.open(wav_16k, "rb") as w:
        sr = w.getframerate()
        nframes = w.getnframes()
        total_dur = nframes / sr
        raw = w.readframes(nframes)
    audio16 = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

    # 1. Silero VAD in 10-minute chunks
    vad_opts = VadOptions(threshold=0.28, min_speech_duration_ms=100, min_silence_duration_ms=300, speech_pad_ms=200)
    vad_segs = []
    chunk_len = 600 * sr
    for off in range(0, len(audio16), chunk_len):
        for c in get_speech_timestamps(audio16[off:off + chunk_len], vad_opts, sampling_rate=sr):
            s = (off + c["start"]) / sr
            e = (off + c["end"]) / sr
            if vad_segs and s - vad_segs[-1][1] < 0.25:
                vad_segs[-1][1] = max(vad_segs[-1][1], e)
            else:
                vad_segs.append([round(s, 3), round(e, 3)])

    # 2. Whisper word-level transcription (CUDA -> CPU auto-fallback)
    device_used = "cpu"
    try:
        model = WhisperModel(args.whisper_model, device="cuda", compute_type="int8_float16")
        list(model.transcribe(audio16[:min(len(audio16), 160000)], language=args.language, word_timestamps=True)[0])
        device_used = "cuda"
    except Exception as ex:
        print(f"CUDA unavailable ({str(ex)[:120]}), falling back to CPU int8...", file=sys.stderr)
        model = WhisperModel(args.whisper_model, device="cpu", compute_type="int8", cpu_threads=8)

    w_spans = []
    w_text = []
    for off_sec in range(0, int(total_dur) + 1, 600):
        s_idx = off_sec * sr
        e_idx = min(len(audio16), (off_sec + 600) * sr)
        if e_idx - s_idx < sr:
            continue
        segs_iter, _ = model.transcribe(
            audio16[s_idx:e_idx],
            language=args.language,
            word_timestamps=True,
            vad_filter=True,
            vad_parameters=dict(threshold=0.28, min_silence_duration_ms=300),
        )
        for s in segs_iter:
            txt = s.text.strip()
            if txt:
                w_text.append({"start": round(off_sec + s.start, 3), "end": round(off_sec + s.end, 3), "text": txt})
            if s.words:
                cur_s = off_sec + s.words[0].start
                cur_e = off_sec + s.words[0].end
                for wd in s.words[1:]:
                    ws_t = off_sec + wd.start
                    we_t = off_sec + wd.end
                    if ws_t - cur_e <= 1.0:
                        cur_e = max(cur_e, we_t)
                    else:
                        w_spans.append([round(cur_s, 3), round(cur_e, 3)])
                        cur_s, cur_e = ws_t, we_t
                w_spans.append([round(cur_s, 3), round(cur_e, 3)])
            else:
                w_spans.append([round(off_sec + s.start, 3), round(off_sec + s.end, 3)])

    pad = args.pad
    all_sp = [[max(0.0, s - pad), min(total_dur, e + pad)] for s, e in vad_segs + w_spans]
    all_sp.sort()
    merged_sp = []
    for s, e in all_sp:
        if merged_sp and s <= merged_sp[-1][1] + 0.15:
            merged_sp[-1][1] = max(merged_sp[-1][1], e)
        else:
            merged_sp.append([round(s, 3), round(e, 3)])

    gaps = []
    prev = 0.0
    for s, e in merged_sp:
        if s - prev >= args.min_gap:
            gaps.append([round(prev, 3), round(s, 3), round(s - prev, 3)])
        prev = max(prev, e)
    if total_dur - prev >= args.min_gap:
        gaps.append([round(prev, 3), round(total_dur, 3), round(total_dur - prev, 3)])

    out = {
        "total_duration": round(total_dur, 3),
        "device_used": device_used,
        "pad_seconds": pad,
        "min_gap_seconds": args.min_gap,
        "vad_count": len(vad_segs),
        "whisper_span_count": len(w_spans),
        "merged_protected_speech": merged_sp,
        "safe_gaps": gaps,
        "dialogue_transcript": w_text,
    }
    write_json(out, args.output)


# ---------------------------------------------------------------------------
# Subcommand: plan-cues
# ---------------------------------------------------------------------------
def cmd_plan_cues(args):
    import cv2
    import numpy as np

    with open(args.dialogue_json, "r", encoding="utf-8") as f:
        s1 = json.load(f)
    gaps = s1["safe_gaps"]
    os.makedirs(args.frames_dir, exist_ok=True)
    cap = cv2.VideoCapture(args.video)

    def is_black_frame(frame):
        h = frame.shape[0]
        roi = frame[:int(h * 0.85), :]
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        return float(np.mean(gray)) < 12.0 and float(np.std(gray)) < 12.0

    def detect_subcues(g_start, g_end):
        dur = g_end - g_start
        # Always run scene-cut detection even on short gaps (>= 3.0s) so we never mix two different shots into one cue!
        step = 0.25 if dur <= 12.0 else (0.5 if dur <= 30.0 else 0.75)
        samples = []
        t = g_start
        while t < g_end - 0.15:
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, frame = cap.read()
            if not ok:
                break
            blk = is_black_frame(frame)
            hsv = cv2.cvtColor(cv2.resize(frame[:int(frame.shape[0] * 0.85), :], (160, 90)), cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
            cv2.normalize(hist, hist)
            samples.append((t, blk, hist))
            t += step
        if not samples:
            return []
        active_runs = []
        cur_start = None
        for idx_s, (_, blk, _) in enumerate(samples):
            if not blk and cur_start is None:
                cur_start = idx_s
            elif blk and cur_start is not None:
                active_runs.append((cur_start, idx_s - 1))
                cur_start = None
        if cur_start is not None:
            active_runs.append((cur_start, len(samples) - 1))

        cues = []
        beat = args.max_gap_beat
        for r_start, r_end in active_runs:
            a = samples[r_start][0]
            b = min(g_end, samples[r_end][0] + step)
            if b - a < 2.2:
                continue
            cuts = [a]
            prev_hist = samples[r_start][2]
            for k in range(r_start + 1, r_end + 1):
                ts, _, hist = samples[k]
                corr = cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL)
                if corr < 0.70 and (ts - cuts[-1]) >= 2.4 and (b - ts) >= 2.2:
                    cuts.append(ts)
                prev_hist = hist
            cuts.append(b)
            # For short gaps with multiple rapid cuts, keep individual shots >= 2.2s (never merge two shots across a cut)
            for i in range(len(cuts) - 1):
                ca, cb = cuts[i], cuts[i + 1]
                if cb - ca < 2.2:
                    continue
                if cb - ca <= beat + 2.0:
                    cues.append([ca, cb, i == 0])
                else:
                    cur = ca
                    first = True
                    while cur < cb:
                        nxt = min(cb, cur + beat)
                        if cb - nxt < 3.0:
                            nxt = cb
                        cues.append([cur, nxt, first])
                        first = False
                        cur = nxt

        refined = []
        for idx, (a, b, is_cut) in enumerate(cues):
            sa = a + (0.25 if idx > 0 and abs(a - cues[idx - 1][1]) < 0.1 else 0.0)
            sb = b - (0.25 if idx < len(cues) - 1 and abs(b - cues[idx + 1][0]) < 0.1 else 0.0)
            if sb - sa >= 2.1:
                refined.append([round(sa, 2), round(sb, 2), is_cut])
        return refined

    planned = []
    idx_counter = 0
    for ga, gb, _ in gaps:
        if args.start is not None and gb < args.start:
            continue
        if args.end is not None and ga > args.end:
            continue
        ga_c = max(ga, args.start) if args.start is not None else ga
        gb_c = min(gb, args.end) if args.end is not None else gb
        if gb_c - ga_c < 2.2:
            continue
        for ca, cb, is_cut in detect_subcues(ga_c, gb_c):
            slot = round(cb - ca, 3)
            max_speak = round(max(1.8, slot - 0.15), 3)
            target_words = max(5, min(16, int(max_speak * 2.0)))
            # Sample inside the single cut-free shot (center frame for short slots, 35% & 65% for longer shots)
            ts_list = [ca + 0.5 * slot] if slot < 4.5 else [ca + 0.35 * slot, ca + 0.65 * slot]
            paths = []
            for k, t_pos in enumerate(ts_list):
                cap.set(cv2.CAP_PROP_POS_MSEC, t_pos * 1000.0)
                ok, frame = cap.read()
                if ok and not is_black_frame(frame):
                    h, w = frame.shape[:2]
                    nw = 560
                    nh = int(h * nw / w)
                    p = os.path.join(args.frames_dir, f"cue_{idx_counter:04d}_{k}.jpg")
                    cv2.imwrite(p, cv2.resize(frame, (nw, nh)), [cv2.IMWRITE_JPEG_QUALITY, 88])
                    paths.append(p)
            if paths:
                planned.append({
                    "idx": idx_counter,
                    "ca": ca,
                    "cb": cb,
                    "slot": slot,
                    "max_speak": max_speak,
                    "target_words": target_words,
                    "is_cut": is_cut,
                    "frames": paths,
                })
                idx_counter += 1

    cap.release()
    write_json(planned, args.output)


# ---------------------------------------------------------------------------
# Subcommand: describe-visuals
# ---------------------------------------------------------------------------
def cmd_describe_visuals(args):
    import ollama

    with open(args.cues_json, "r", encoding="utf-8") as f:
        planned = json.load(f)

    done_map = {}
    if os.path.exists(args.output):
        with open(args.output, "r", encoding="utf-8") as f:
            for item in json.load(f):
                done_map[item["idx"]] = item

    spoiler_free_prompt = (
        "You are writing an official Netflix Audio Description accessibility track for blind adults watching a movie. "
        "Look closely at these 1-2 sequential frames (ignore any small corner site watermark). "
        "RULES:\n"
        "1. Describe ONLY what is literally visible in these frames—do NOT invent off-screen events.\n"
        "2. Do NOT soften, censor, or euphemize physical violence, fighting, punches, strangling, stabbing, gunshots, blood, dead bodies, "
        "OR romantic/intimate/bedroom actions (kissing, embracing, undressing, lying together). State the exact visible action objectively.\n"
        "3. Avoid vague words like 'something' or 'an object' if identifiable (pistol, rifle, knife, scissors, axe, syringe, oil lamp/diya, watch, glass).\n"
        "4. Write ONE concise, vivid present-tense English sentence (max 16 words). Do NOT say 'In this image' or 'We see'."
    )

    processed = 0
    for item in planned:
        idx = item["idx"]
        if idx in done_map and done_map[idx].get("eng"):
            continue
        eng_text = ""
        for attempt in range(3):
            try:
                r = ollama.chat(
                    model=args.model,
                    messages=[{"role": "user", "content": spoiler_free_prompt, "images": item["frames"]}],
                    options={"num_predict": 60, "temperature": 0.15, "repeat_penalty": 1.15},
                )
                cand = r["message"]["content"].strip().replace("\n", " ")
                if cand:
                    eng_text = cand
                    break
            except Exception as e:
                print(f"Ollama retry {attempt + 1}/3 for cue {idx}: {e}", file=sys.stderr)
                time.sleep(2 ** attempt)
        rec = dict(item)
        rec["eng"] = eng_text
        done_map[idx] = rec
        processed += 1
        if processed % args.batch_checkpoint == 0:
            ordered = [done_map[p["idx"]] for p in planned if p["idx"] in done_map]
            with open(args.output, "w", encoding="utf-8") as f:
                json.dump(ordered, f, ensure_ascii=False, indent=2)

    final_list = [done_map[p["idx"]] for p in planned if p["idx"] in done_map and done_map[p["idx"]].get("eng")]
    # Deduplicate consecutive visually static shots inside the same continuous beat
    deduped = []
    stopwords = {"a", "an", "the", "in", "on", "with", "at", "and", "of", "by", "to", "is", "are", "from", "into", "near"}
    for item in final_list:
        if deduped and not item.get("is_cut", True):
            w1 = set(re.findall(r"[a-z]+", deduped[-1]["eng"].lower())) - stopwords
            w2 = set(re.findall(r"[a-z]+", item["eng"].lower())) - stopwords
            if w1 and w2 and (len(w1 & w2) / max(1, min(len(w1), len(w2)))) >= 0.65:
                continue
        deduped.append(item)

    subprocess.run(["ollama", "stop", args.model], capture_output=True)
    write_json(deduped, args.output)


# ---------------------------------------------------------------------------
# Subcommand: fetch-story (rate-limited YouTube / local text)
# ---------------------------------------------------------------------------
def _extract_yt_id(url):
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url)
    return m.group(1) if m else None


def _http_get_with_retry(url, limiter, retries=3):
    for attempt in range(retries):
        limiter.wait()
        try:
            req = urllib_request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib_request.urlopen(req, timeout=20) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib_error.HTTPError as e:
            if e.code == 429:
                wait = 2 ** attempt
                print(f"Rate limited (429) on {url}, retrying in {wait}s...", file=sys.stderr)
                if attempt == retries - 1:
                    raise RateLimitError(f"HTTP 429 from {url} (limit: 1 req/s) after {retries} retries.") from e
                time.sleep(wait)
                continue
            if e.code >= 500:
                wait = 2 ** attempt
                print(f"Server error {e.code} on {url}, retrying in {wait}s...", file=sys.stderr)
                if attempt == retries - 1:
                    raise RuntimeError(f"Server error {e.code} from {url}") from e
                time.sleep(wait)
                continue
            body = e.read().decode("utf-8", errors="replace")[:1000]
            raise RuntimeError(f"HTTP {e.code} from {url}: {body}") from e
        except urllib_error.URLError as e:
            if attempt == retries - 1:
                raise RuntimeError(f"Failed to connect to {url}: {e}") from e
            time.sleep(2 ** attempt)
    raise RuntimeError(f"Failed fetching {url}")


def cmd_fetch_story(args):
    if args.text_file:
        with open(args.text_file, "r", encoding="utf-8") as f:
            text = f.read().strip()
        write_json({"source": args.text_file, "title": os.path.basename(args.text_file), "chars": len(text), "text": text}, args.output)
        return

    if not args.url:
        print("Error: Provide either --url or --text-file.", file=sys.stderr)
        sys.exit(1)

    vid_id = _extract_yt_id(args.url)
    if not vid_id:
        print(f"Error: Could not parse YouTube video ID from {args.url}", file=sys.stderr)
        sys.exit(1)

    limiter = FileLockRateLimiter("movie_ad_youtube.lock", requests_per_second=1.0)
    watch_url = f"https://www.youtube.com/watch?v={vid_id}"
    html = _http_get_with_retry(watch_url, limiter)
    tm = re.search(r"<title>(.*?)</title>", html)
    title = tm.group(1) if tm else vid_id

    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        print("Error: youtube-transcript-api is not installed. Ask user to install or paste story text.", file=sys.stderr)
        sys.exit(1)

    limiter.wait()
    ytt = YouTubeTranscriptApi()
    try:
        tlist = ytt.list(vid_id)
        try:
            data = ytt.fetch(vid_id, languages=["hi", "en", "en-IN"])
        except Exception:
            data = next(iter(tlist)).fetch()
        text = " ".join(s.text for s in data).strip()
    except Exception as e:
        print(f"Error fetching YouTube transcript for {vid_id}: {e}", file=sys.stderr)
        sys.exit(1)

    write_json({"source": watch_url, "video_id": vid_id, "title": title, "chars": len(text), "text": text}, args.output)


# ---------------------------------------------------------------------------
# Subcommand: render-audio
# ---------------------------------------------------------------------------
def cmd_render_audio(args):
    import numpy as np

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        print("Error: ffmpeg not found.", file=sys.stderr)
        sys.exit(1)

    with open(args.dialogue_json, "r", encoding="utf-8") as f:
        s1 = json.load(f)
    with open(args.script_json, "r", encoding="utf-8") as f:
        cues_in = json.load(f)

    protected_speech = s1["merged_protected_speech"]
    state_dir = os.path.dirname(os.path.abspath(args.script_json))
    tts_dir = os.path.join(state_dir, f"tts_{args.prefix}")
    os.makedirs(tts_dir, exist_ok=True)
    os.makedirs(args.out_dir, exist_ok=True)

    winrt_exe = None
    if args.tts_engine == "winrt":
        winrt_exe = ensure_winrt_tts(state_dir)

    def synth_wav(text, out_wav, rate):
        if args.tts_engine == "winrt":
            txt_file = out_wav + ".txt"
            with open(txt_file, "w", encoding="utf-8") as f:
                f.write(text)
            r = subprocess.run([winrt_exe, args.voice, out_wav, txt_file, str(rate)], capture_output=True, text=True, encoding="utf-8")
            if r.returncode != 0:
                raise RuntimeError(r.stderr)
        elif args.tts_engine == "edge-tts":
            mp3_tmp = out_wav.replace(".wav", "_edge.mp3")
            pct = int(round((rate - 1.0) * 100))
            rate_str = f"{pct:+d}%"
            r = subprocess.run([sys.executable, "-m", "edge_tts", "--voice", args.voice, "--rate", rate_str, "--text", text, "--write-media", mp3_tmp], capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(r.stderr)
            subprocess.run([ffmpeg, "-y", "-i", mp3_tmp, "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", out_wav], capture_output=True, check=True)
        else:
            raise ValueError(f"Unsupported tts_engine: {args.tts_engine}")

        trimmed = out_wav.replace(".wav", "_trim.wav")
        subprocess.run([
            ffmpeg, "-y", "-i", out_wav,
            "-af", "silenceremove=start_periods=1:start_duration=0:start_threshold=-45dB:detection=peak,areverse,silenceremove=start_periods=1:start_duration=0:start_threshold=-45dB:detection=peak,areverse",
            "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", trimmed,
        ], capture_output=True, check=True)
        with wave.open(trimmed, "rb") as wf:
            dur = wf.getnframes() / wf.getframerate()
        return trimmed, dur

    def speed_fit_wav(in_wav, out_wav, factor):
        subprocess.run([ffmpeg, "-y", "-i", in_wav, "-af", f"atempo={factor:.4f}", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", out_wav], capture_output=True, check=True)
        with wave.open(out_wav, "rb") as wf:
            return wf.getnframes() / wf.getframerate()

    final_cues = []
    skipped = 0
    for item in cues_in:
        idx = item["idx"]
        ca, cb = float(item["ca"]), float(item["cb"])
        slot = cb - ca
        max_speak = max(1.5, slot - 0.15)
        text = (item.get("hi") or item.get("text") or "").strip()
        if len(text.strip("।. ")) < 2:
            skipped += 1
            continue
        raw_wav = os.path.join(tts_dir, f"cue_{idx:04d}.wav")
        trim_wav, tts_dur = synth_wav(text, raw_wav, args.rate)
        if tts_dur > max_speak:
            ratio = tts_dur / max_speak
            if ratio <= 1.25:
                fit_wav = os.path.join(tts_dir, f"cue_{idx:04d}_fit.wav")
                tts_dur = speed_fit_wav(trim_wav, fit_wav, min(1.25, ratio * 1.02))
                trim_wav = fit_wav
            else:
                trim_wav2, tts_dur2 = synth_wav(text, os.path.join(tts_dir, f"cue_{idx:04d}_f.wav"), min(1.3, args.rate + 0.15))
                if tts_dur2 <= max_speak:
                    trim_wav, tts_dur = trim_wav2, tts_dur2
                elif tts_dur2 / max_speak <= 1.20:
                    fit_wav = os.path.join(tts_dir, f"cue_{idx:04d}_fit2.wav")
                    tts_dur = speed_fit_wav(trim_wav2, fit_wav, (tts_dur2 / max_speak) * 1.02)
                    trim_wav = fit_wav
                else:
                    skipped += 1
                    continue

        if tts_dur > slot or tts_dur < 0.2:
            skipped += 1
            continue

        cue_start = ca + max(0.05, min(0.25, (slot - tts_dur) / 2.0))
        cue_end = cue_start + tts_dur
        if cue_end > cb:
            cue_start = max(ca, cb - tts_dur)
            cue_end = cue_start + tts_dur

        if any(cue_start < sp_e and cue_end > sp_s for sp_s, sp_e in protected_speech):
            skipped += 1
            continue

        final_cues.append({"idx": idx, "start": round(cue_start, 3), "end": round(cue_end, 3), "text": text, "wav": trim_wav})

    manifest_path = os.path.join(state_dir, f"stage5_{args.prefix}_manifest.json")
    write_json(final_cues, manifest_path)

    full_orig_wav = os.path.join(state_dir, "orig_44k_stereo.wav")
    if not os.path.exists(full_orig_wav):
        subprocess.run([ffmpeg, "-y", "-i", args.video, "-vn", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", full_orig_wav], check=True, capture_output=True)

    mixed_wav = os.path.join(state_dir, f"{args.prefix}_mixed_44k.wav")
    adonly_wav = os.path.join(state_dir, f"{args.prefix}_adonly_44k.wav")
    duck_gain = 10 ** (args.duck_db / 20.0)
    sr44 = 44100
    fade_sec = args.fade_ms / 1000.0

    with wave.open(full_orig_wav, "rb") as wf_in, wave.open(mixed_wav, "wb") as wf_mix, wave.open(adonly_wav, "wb") as wf_ad:
        nframes = wf_in.getnframes()
        wf_mix.setnchannels(2); wf_mix.setsampwidth(2); wf_mix.setframerate(sr44)
        wf_ad.setnchannels(2); wf_ad.setsampwidth(2); wf_ad.setframerate(sr44)

        chunk_frames = int(300.0 * sr44)
        offset_frames = 0
        while offset_frames < nframes:
            read_n = min(chunk_frames, nframes - offset_frames)
            orig_pcm = np.frombuffer(wf_in.readframes(read_n), dtype=np.int16).reshape(-1, 2).astype(np.float32) / 32768.0
            t_cs = offset_frames / sr44
            t_ce = (offset_frames + read_n) / sr44
            gain_env = np.ones(read_n, dtype=np.float32)
            ad_track = np.zeros((read_n, 2), dtype=np.float32)

            for c in final_cues:
                cs, ce = c["start"], c["end"]
                if ce + fade_sec < t_cs or cs - fade_sec > t_ce:
                    continue
                with wave.open(c["wav"], "rb") as cwf:
                    c_pcm = np.frombuffer(cwf.readframes(cwf.getnframes()), dtype=np.int16).reshape(-1, 2).astype(np.float32) / 32768.0
                c_abs_s = int(round(cs * sr44))
                c_abs_e = c_abs_s + len(c_pcm)
                ov_s = max(offset_frames, c_abs_s)
                ov_e = min(offset_frames + read_n, c_abs_e)
                if ov_e > ov_s:
                    ad_track[ov_s - offset_frames:ov_e - offset_frames] += c_pcm[ov_s - c_abs_s:ov_e - c_abs_s] * 1.25

                fade_n = int(fade_sec * sr44)
                d_s = c_abs_s - fade_n
                d_e = c_abs_e + fade_n
                fl_s, fl_e = max(offset_frames, c_abs_s), min(offset_frames + read_n, c_abs_e)
                if fl_e > fl_s:
                    gain_env[fl_s - offset_frames:fl_e - offset_frames] = np.minimum(gain_env[fl_s - offset_frames:fl_e - offset_frames], duck_gain)
                ri_s, ri_e = max(offset_frames, d_s), min(offset_frames + read_n, c_abs_s)
                if ri_e > ri_s and fade_n > 0:
                    pos = np.arange(ri_s, ri_e) - d_s
                    ramp = 1.0 - (1.0 - duck_gain) * 0.5 * (1.0 - np.cos(np.pi * pos / fade_n))
                    gain_env[ri_s - offset_frames:ri_e - offset_frames] = np.minimum(gain_env[ri_s - offset_frames:ri_e - offset_frames], ramp.astype(np.float32))
                ro_s, ro_e = max(offset_frames, c_abs_e), min(offset_frames + read_n, d_e)
                if ro_e > ro_s and fade_n > 0:
                    pos = np.arange(ro_s, ro_e) - c_abs_e
                    ramp = duck_gain + (1.0 - duck_gain) * 0.5 * (1.0 - np.cos(np.pi * pos / fade_n))
                    gain_env[ro_s - offset_frames:ro_e - offset_frames] = np.minimum(gain_env[ro_s - offset_frames:ro_e - offset_frames], ramp.astype(np.float32))

            mixed_chunk = orig_pcm * gain_env[:, None] + ad_track
            if np.max(np.abs(mixed_chunk)) > 0.98:
                mixed_chunk = np.tanh(mixed_chunk * 0.95) / 0.95
            wf_mix.writeframes(np.clip(mixed_chunk * 32767.0, -32768, 32767).astype(np.int16).tobytes())
            wf_ad.writeframes(np.clip(ad_track * 32767.0, -32768, 32767).astype(np.int16).tobytes())
            offset_frames += read_n

    mixed_mp3 = os.path.join(args.out_dir, f"{args.prefix}_with_AD.mp3")
    adonly_mp3 = os.path.join(args.out_dir, f"{args.prefix}_AD_only.mp3")
    srt_out = os.path.join(args.out_dir, f"{args.prefix}_AD.srt")

    subprocess.run([ffmpeg, "-y", "-i", mixed_wav, "-codec:a", "libmp3lame", "-b:a", "192k", mixed_mp3], check=True, capture_output=True)
    subprocess.run([ffmpeg, "-y", "-i", adonly_wav, "-codec:a", "libmp3lame", "-b:a", "192k", adonly_mp3], check=True, capture_output=True)

    with open(srt_out, "w", encoding="utf-8") as f:
        for i, c in enumerate(final_cues, 1):
            f.write(f"{i}\n{fmt_srt(c['start'])} --> {fmt_srt(c['end'])}\n{c['text']}\n\n")

    if args.mux_mp4:
        mp4_out = os.path.join(args.out_dir, f"{args.prefix}_with_AD.mp4")
        subprocess.run([
            ffmpeg, "-y", "-i", args.video, "-i", mixed_mp3,
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", mp4_out,
        ], check=True, capture_output=True)
        print(f"Muxed synced MP4 -> {mp4_out}")

    print(f"Rendered {len(final_cues)} cues ({skipped} skipped) -> {mixed_mp3}, {adonly_mp3}, {srt_out}")


# ---------------------------------------------------------------------------
# Subcommand: audit
# ---------------------------------------------------------------------------
def cmd_audit(args):
    ffmpeg = find_ffmpeg()
    with open(args.dialogue_json, "r", encoding="utf-8") as f:
        s1 = json.load(f)
    with open(args.script_json, "r", encoding="utf-8") as f:
        cues = json.load(f)

    protected = s1["merged_protected_speech"]
    overlaps = 0
    latin_cues = 0
    refusals = 0
    shirt_spam = 0
    unsupported_actions = []
    refusal_words = ["sorry", "cannot", "inappropriate", "माफ़", "क्षमा", "असमर्थ", "अनुचित"]
    action_checks = [
        ("murder/kill", ["हत्या", "मार डालता", "मार डालती", "जान से मार"], ["kill", "murder", "dead", "corpse", "shoot", "shot", "stab", "strangl", "chok"]),
        ("gun/shoot", ["गोली चला", "गोली मार", "पिस्तौल", "बंदूक", "राइफल"], ["gun", "pistol", "rifle", "revolver", "shoot", "shot", "weapon", "firearm"]),
        ("blood", ["खून", "लहूलुहान"], ["blood", "bleed", "wound", "scar", "injur"]),
    ]

    for c in cues:
        s = float(c.get("start", c.get("ca", 0)))
        e = float(c.get("end", c.get("cb", 0)))
        txt = (c.get("text") or c.get("hi") or "").strip()
        eng_low = (c.get("eng") or "").lower()
        if any(s < sp_e and e > sp_s for sp_s, sp_e in protected):
            overlaps += 1
        if args.language.lower().startswith("hi") and re.search(r"[A-Za-z]", txt):
            latin_cues += 1
        if any(rw in txt.lower() for rw in refusal_words):
            refusals += 1
        if any(sw in txt for sw in ["शर्ट में", "पैंट में", "कमीज़ में", "जैकेट में"]):
            shirt_spam += 1
        if eng_low:
            for label, hi_kws, en_kws in action_checks:
                if any(hk in txt for hk in hi_kws) and not any(ek in eng_low for ek in en_kws):
                    unsupported_actions.append({"idx": c.get("idx"), "time": s, "issue": label, "eng": c.get("eng"), "text": txt})

    def probe_mp3(path):
        if not path or not os.path.exists(path):
            return None
        dur = None
        if ffmpeg:
            r = subprocess.run([ffmpeg, "-i", path], capture_output=True, text=True, encoding="utf-8", errors="replace")
            for line in r.stderr.splitlines():
                if "Duration:" in line:
                    dur = line.strip()
                    break
        return {"path": os.path.abspath(path), "bytes": os.path.getsize(path), "duration": dur}

    report = {
        "total_cues": len(cues),
        "dialogue_overlaps": overlaps,
        "latin_char_cues": latin_cues,
        "refusal_cues": refusals,
        "shirt_pant_spam_cues": shirt_spam,
        "unsupported_action_mismatches": len(unsupported_actions),
        "unsupported_action_samples": unsupported_actions[:15],
        "mixed_mp3": probe_mp3(args.mixed_mp3),
        "adonly_mp3": probe_mp3(args.adonly_mp3),
    }
    write_json(report, args.output)


def main():
    parser = argparse.ArgumentParser(description="Movie Audio Description CLI Pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ins = sub.add_parser("inspect", help="Inspect video & local environment")
    p_ins.add_argument("--video", required=True)
    p_ins.add_argument("--output", required=True)

    p_dlg = sub.add_parser("detect-dialogue", help="Detect dialogue with Silero VAD + faster-whisper")
    p_dlg.add_argument("--video", required=True)
    p_dlg.add_argument("--language", required=True)
    p_dlg.add_argument("--pad", type=float, default=0.45)
    p_dlg.add_argument("--min-gap", type=float, default=2.2)
    p_dlg.add_argument("--whisper-model", default="small")
    p_dlg.add_argument("--output", required=True)

    p_plan = sub.add_parser("plan-cues", help="Plan non-black scene-cut AD cues")
    p_plan.add_argument("--video", required=True)
    p_plan.add_argument("--dialogue-json", required=True)
    p_plan.add_argument("--frames-dir", required=True)
    p_plan.add_argument("--max-gap-beat", type=float, default=9.5)
    p_plan.add_argument("--start", type=float, default=None)
    p_plan.add_argument("--end", type=float, default=None)
    p_plan.add_argument("--output", required=True)

    p_vis = sub.add_parser("describe-visuals", help="Spoiler-free A-rated Ollama visual pass")
    p_vis.add_argument("--cues-json", required=True)
    p_vis.add_argument("--model", default="qwen2.5vl:7b")
    p_vis.add_argument("--batch-checkpoint", type=int, default=15)
    p_vis.add_argument("--output", required=True)

    p_st = sub.add_parser("fetch-story", help="Fetch YouTube story recap or read local text")
    p_st.add_argument("--url", default=None)
    p_st.add_argument("--text-file", default=None)
    p_st.add_argument("--output", required=True)

    p_ren = sub.add_parser("render-audio", help="Synthesize TTS, duck & export MP3s + SRT")
    p_ren.add_argument("--video", required=True)
    p_ren.add_argument("--dialogue-json", required=True)
    p_ren.add_argument("--script-json", required=True)
    p_ren.add_argument("--tts-engine", default="winrt", choices=["winrt", "edge-tts"])
    p_ren.add_argument("--voice", required=True)
    p_ren.add_argument("--rate", type=float, default=1.1)
    p_ren.add_argument("--duck-db", type=float, default=-8.0)
    p_ren.add_argument("--fade-ms", type=int, default=150)
    p_ren.add_argument("--out-dir", required=True)
    p_ren.add_argument("--prefix", required=True)
    p_ren.add_argument("--mux-mp4", action="store_true", help="Also mux the mixed AD track into a playable MP4 video")

    p_aud = sub.add_parser("audit", help="Audit final script and MP3 outputs")
    p_aud.add_argument("--script-json", required=True)
    p_aud.add_argument("--dialogue-json", required=True)
    p_aud.add_argument("--mixed-mp3", default=None)
    p_aud.add_argument("--adonly-mp3", default=None)
    p_aud.add_argument("--language", required=True)
    p_aud.add_argument("--output", required=True)

    args = parser.parse_args()
    dispatch = {
        "inspect": cmd_inspect,
        "detect-dialogue": cmd_detect_dialogue,
        "plan-cues": cmd_plan_cues,
        "describe-visuals": cmd_describe_visuals,
        "fetch-story": cmd_fetch_story,
        "render-audio": cmd_render_audio,
        "audit": cmd_audit,
    }
    try:
        dispatch[args.command](args)
    except RateLimitError as e:
        print(f"RateLimitError: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error running {args.command}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
