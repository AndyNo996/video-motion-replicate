---
name: video-motion-replicate
description: >-
  Universal, self-contained workflow for replicating motion, choreography, camera
  movement, and framing from a reference video onto a new character and optional
  new scene using MAGI-2 (1080p) with original BGM preserved and synchronized
  frame QA. Works on any OS, device, or agent—with or without a local GPU/model—by
  automatically routing Step-1 depth extraction across existing depth videos,
  cloud depth APIs (fal-ai/depth-anything-video), local Depth-Anything-V2
  (CUDA/MPS/CPU), web tools (Jimeng/RunningHub), or direct-video fallback. Use
  when the user asks to "复刻视频动作", "换角色重拍视频", "动作迁移", or provides
  a reference video plus character image to recreate the motion.
---

# Video Motion Replicate（跨设备通用视频动作复刻）

## Overview

A **100% self-contained, portable skill** that works on any device (Mac / Linux / Windows / cloud container, with or without GPU) and any AI agent (Antigravity, Claude Code, Codex, Gemini CLI, OpenCode):

- **Zero third-party dependencies for the core CLI**: [magi2_tool.py](./scripts/magi2_tool.py) uses only Python 3 stdlib + `ffmpeg`/`ffprobe`.
- **No hardcoded paths or secrets**: Credentials are resolved automatically from process env vars (`MAGI2_API_KEY`, optional `FAL_KEY`) → `./.env` → `~/.config/video-motion-replicate/.env`.
- **5-Tier Adaptive Depth Routing**: Automatically picks the best Step-1 motion-capture route for the current machine—never stuck if the device has no local model or GPU.
- **Strict Cost-Saving Guard**: Defaults to a **5-second test clip** (~¥2.50) + frame-by-frame QA before running full length, with balanced 4–30s auto-segmentation for videos >30s and lossless original BGM audio muxing.

## Dependencies

- **Installed Skills**: None required.
- **Required on Host**: Python 3.10+ and `ffmpeg` / `ffprobe` on `PATH`.
- **Optional (only for Route C local GPU/CPU depth or corner watermark cleanup)**: `uv` (scripts declare PEP 723 inline dependencies and self-bootstrap automatically with `uv run`).
- **References**:
  - 5-tier depth extraction routing (no-local-model devices included): [depth-routes.md](./references/depth-routes.md)
  - MAGI-2 API protocol, credentials & rate limits: [magi2-api-and-limits.md](./references/magi2-api-and-limits.md)
  - Watching-video-to-prompt playbook & pitfalls: [prompt-playbook.md](./references/prompt-playbook.md)

## Quick Start

Run `doctor` first to inspect machine capabilities (`ffmpeg`, GPU, `uv`, `MAGI2_API_KEY`, `FAL_KEY`) and see the recommended Step-1 depth route:

```bash
python3 <SKILL_DIR>/scripts/magi2_tool.py doctor
```

Configure credentials once on any machine (either export env vars or create `~/.config/video-motion-replicate/.env`):

```dotenv
MAGI2_API_MODE=sandai-native
MAGI2_API_BASE_URL=https://api.sandai.cn
MAGI2_API_KEY=your_magi2_key
MAGI2_MODEL=magi-2
# Optional: enable zero-GPU cloud depth extraction via fal-ai/depth-anything-video
# FAL_KEY=your_fal_key
# Optional: China Hugging Face mirror for Route C local depth extraction
# HF_ENDPOINT=https://hf-mirror.com
```

## Workflow

Let `<TOOL>` = `python3 <SKILL_DIR>/scripts/magi2_tool.py`.

### 1. Environment Check & Input Pre-check
1. Run `<TOOL> doctor` to detect hardware, credentials, and the recommended depth route.
   - If `MAGI2_API_KEY` is missing, ask the user to set it via env var or `~/.config/video-motion-replicate/.env` (never write secrets inside the Skill directory).
2. Run `<TOOL> probe --video <source.mp4> --character <char.png>` to inspect duration, aspect ratio, orientation warnings, segment plan (>30s), and full-length cost estimate.
3. Inspect `<char.png>` visually. If a corner platform watermark exists (e.g. bottom-right AI generator label on a clean/blurred edge) and `uv` is available, clean a copy with `uv run <SKILL_DIR>/scripts/clean_watermark.py -i <char.png> -o <out_dir>/character_clean.png` (never mutate the original).
4. **Stop & Ask Gate**: Pause and warn the user if the video and character image have conflicting orientations (portrait vs landscape; 1:1 square is acceptable) or character resolution <512px.

### 2. Watch Video & Draft Prompt
1. Extract 8–16 uniform keyframes via pure ffmpeg:
   ```bash
   <TOOL> frames --source <source.mp4> --frames 12 -o <out_dir>/source_frames.png
   ```
2. View `<out_dir>/source_frames.png` and `<char.png>` (plus optional scene image) directly to identify every motion beat, shot cut, camera angle, and distinctive character trait/accessory.
3. Follow [prompt-playbook.md](./references/prompt-playbook.md):
   - Put motion-alignment constraints first; never write fuzzy timestamps (like "前两秒…") that drift from actual cut frames.
   - Lock all visual traits across both the main subject and any clones/edge appearances.
   - Explicitly forbid corner vignetting, text, and watermarks.
4. Default audio mode: pass `--no-audio` to MAGI-2 and restore original BGM via `mux-audio` for music/dance/beat-synced videos unless the user asks for AI-generated audio.

### 3. Step 1 — Adaptive Depth Video Extraction (5-Tier Route)
- **Default Strict Cost-Saving Policy**: Unless the user explicitly requests running the full video right away, trim a **5-second test clip** first:
  ```bash
  <TOOL> trim -i <source.mp4> -o <out_dir>/source_clip.mp4 --start 0 --duration 5
  ```
- Choose the Step-1 depth route automatically based on `doctor` output and user inputs (full details in [depth-routes.md](./references/depth-routes.md)):
  - **Route A — Reuse Existing Depth Video**: User already provided a depth video (e.g. exported from 即梦 / ComfyUI) → use it directly.
  - **Route B — Cloud Depth API (Best when NO local GPU/model)**: `FAL_KEY` is configured → run zero-GPU cloud `Video Depth Anything`:
    ```bash
    <TOOL> depth-cloud -i <out_dir>/source_clip.mp4 -o <out_dir>/depth.mp4 --model VDA-Large --colormap grayscale
    ```
  - **Route C — Local Depth Extraction (Free on GPU/MPS/CPU machines)**: Machine has Apple Silicon MPS / NVIDIA CUDA (or fast CPU for short clips) and `uv`:
    ```bash
    uv run <SKILL_DIR>/scripts/depth_local.py -i <out_dir>/source_clip.mp4 -o <out_dir>/depth.mp4 --model-size small
    ```
    *(Use `--model-size base` or `large` for complex human hands/occlusion; set `HF_ENDPOINT=https://hf-mirror.com` in mainland China.)*
  - **Route D — Web Tool Handoff (No GPU & No `FAL_KEY`)**: Guide the user (or use a browser agent if available and user-approved) to generate the grayscale depth video via **即梦 (Dreamina) 深度动作捕捉** or **RunningHub 云端 ComfyUI**, then continue from Route A with the exported file.
  - **Route E — Direct RGB Video Fallback (Emergency / Zero-Extra-Tool)**: Pass the trimmed RGB reference video directly to MAGI-2 via `--direct-video` with strong appearance-replacement prompt constraints. **Must warn the user first** about possible appearance/background leakage and get explicit confirmation before spending credits.
- **Visual Verification Gate** (Routes A–D): Generate `<TOOL> frames --source <source_clip.mp4> --depth <depth.mp4> --frames 6 -o <out_dir>/depth_preview.png` and visually verify clean silhouettes, stripped textures/watermarks, and zero severe flicker before spending MAGI-2 credits. If broken, stop and report.

### 4. Step 2 — Call MAGI-2 API & Mux Original BGM
1. Present estimated cost (`duration × ¥0.50/s`) and drafted prompt clearly before paid submission (if not already confirmed in this turn).
2. For videos ≤30s (or 5s test clip):
   ```bash
   <TOOL> generate \
     --depth-video <out_dir>/depth.mp4 \
     --character <char_clean_or_orig> \
     --prompt "<crafted_prompt>" \
     --duration 5 --aspect-ratio <ratio> --resolution 1080p \
     --no-audio -y -o <out_dir>/generated_no_bgm.mp4
   ```
   *(Use `--direct-video <source_clip.mp4>` only under confirmed Route E; add `--dry-run` to preview payload without billing.)*
3. For videos >30s: run `<TOOL> segments --video <source.mp4>` to get balanced 4–30s intervals (never leaving <4s tail segments), trim + extract depth + generate each segment (optionally with fixed `--seed`), then splice seamlessly via `<TOOL> concat -i seg1.mp4 seg2.mp4 ... -o <out_dir>/generated_no_bgm.mp4`.
4. Mux original BGM back losslessly (when source has audio and user wants BGM preserved):
   ```bash
   <TOOL> mux-audio --video <out_dir>/generated_no_bgm.mp4 --audio-source <out_dir>/source_clip.mp4 -o <out_dir>/final.mp4
   ```
5. **Failure Handling**: On HTTP 401/403, `RateLimitError`, moderation failure, or timeout, keep all intermediate files and `api_logs/` and pause to report full error details to the user.

### 5. Step 3 — Multi-Track Frame QA & Iteration
1. Generate a 3-row synchronized comparison sheet:
   ```bash
   <TOOL> frames --source <out_dir>/source_clip.mp4 --depth <out_dir>/depth.mp4 --generated <out_dir>/final.mp4 --frames 8 -o <out_dir>/inspection_sheet.png
   ```
2. Visually inspect `inspection_sheet.png` and deliver a concise 3-point audit:
   - **Motion & Cut Timing**: alignment of choreography, framing, and cut timestamps.
   - **Character & Accessory Fidelity**: consistency of face, colors, and distinctive items across subject and clones.
   - **Artifacts**: extra limbs, morphing, corner vignetting, or watermark leaks.
3. After the 5-second preview is approved, offer to run the full video with exact cost estimate and any prompt refinements discovered during QA.

## Utility Scripts

- **[scripts/magi2_tool.py](./scripts/magi2_tool.py)**: Pure Python 3 stdlib + `ffmpeg` CLI (`doctor`, `probe`, `trim`, `segments`, `concat`, `mux-audio`, `frames`, `depth-cloud`, `generate`). Runs anywhere with zero pip installs.
- **[scripts/depth_local.py](./scripts/depth_local.py)**: Self-contained PEP 723 local `Depth-Anything-V2` extractor (CUDA / Apple MPS / CPU, shot-cut anti-flicker, H.264 output). Run via `uv run`.
- **[scripts/clean_watermark.py](./scripts/clean_watermark.py)**: Self-contained PEP 723 corner watermark cleaner via OpenCV inpainting. Run via `uv run`.

## Rate Limiting

Implemented natively in [magi2_tool.py](./scripts/magi2_tool.py) for both MAGI-2 and fal.ai requests:
- **Cross-process file lock**: `fcntl.flock` (Unix/macOS) + `time.monotonic()` enforces a minimum 1.0s interval between API requests across concurrent agent processes.
- **Polling intervals**: 10s default for MAGI-2 (`--poll-interval 20` when running concurrent jobs), 5s default for fal.ai depth queue.
- **429 / 5xx retries**: Up to 5 attempts honoring `Retry-After` or jittered exponential backoff with stderr logs; raises `RateLimitError` with URL and response body when exhausted.

## Common Mistakes

1. **Assuming every device has a GPU or PyTorch**: Always run `doctor` first and route cleanly via Routes A–E instead of trying to install PyTorch on a CPU-only container or thin client.
2. **Fuzzy time words in prompts**: Writing "前两秒…" when the actual cut is at 2.6s causes early cuts and off-beat BGM. Use exact timestamps or defer cut timing strictly to the depth video.
3. **Blindly masking full bars on source videos**: Semi-transparent platform watermarks often overlap foreground subjects near frame edges; inspect `depth_preview.png` first because depth models naturally ignore faint flat overlays.
4. **Tail segments <4 seconds**: MAGI-2 rejects durations outside 4–30s; always use `segments` for even splitting.
