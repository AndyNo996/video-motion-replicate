---
name: video-motion-replicate
description: >-
  跨平台、不限视频模型的视频动作复刻 Agent Skill（支持 Windows / macOS / Linux，有无独显、有无 API 均可使用）。
  不绑定单一厂商——只要用户提供任意视频生成模型的 API Key 并告诉 Agent，即可按统一流水线接入（已内置 MAGI-2 / 火山 Seedance /
  可灵 Kling / 自定义网关开箱模板，无 API 亦可走网页协作）。全自动覆盖：环境体检、抽帧看视频自动写提示词、6 级自适应动作与深度捕捉（含普通
  Windows 纯 CPU 轻量 ONNX 深度提取、云端深度 API、原生免深度图模型、即梦网页导出）、5 秒省费试跑与超 30 秒分段拼接、无损回填原视频
  BGM 及三轨同步抽帧质检。当用户说“复刻视频动作”“换角色重拍视频”“动作迁移”或发来参考视频与角色图时触发。
  Model-agnostic cross-OS Agent Skill for video motion replication—bring any video model API key and let the agent wire it up end-to-end.
---

# Video Motion Replicate（全平台多模型视频动作复刻）

## Overview

A **100% self-contained, cross-OS (Windows / macOS / Linux), cross-Agent skill** that works even on an **ordinary Windows laptop with no GPU and no API keys yet**:

- **Model-Agnostic Onboarding (Bring Any Video API Key)**: Automatically checks environment (`doctor`), guides missing `ffmpeg`/`Python` installation (`winget`/`brew`/`apt`), and **asks which video model/API the user wants to use**. Built-in zero-setup adapters cover `magi2`, `seedance`, `kling-fal`, and `custom-ref`/`aggregator`—and if the user brings an API key for **any other video generation platform** (e.g. Vidu, Hailuo/MiniMax, Runway, Veo, Wan, internal proxy), the Agent wires it up directly and still runs the exact same depth, prompt, BGM muxing, and 3-track QA pipeline (plus a `web-manual` zero-API fallback).
- **Zero-Dead-End Depth / Motion Capture (Windows No-GPU Friendly)**: Supports 6 adaptive paths—including **native no-depth models** (Kling Motion Control / Seedance / Jimeng), **lightweight CPU-only ONNX depth** (`depth_onnx.py`, ~15 MB `onnxruntime`, no PyTorch/GPU needed), **cloud depth API** (`fal-ai/depth-anything-video`), **local GPU/MPS depth**, **web depth export**, or **direct-video fallback**.
- **Zero Third-Party Dependencies for Core CLI**: [magi2_tool.py](./scripts/magi2_tool.py) runs on pure Python 3 stdlib + `ffmpeg`/`ffprobe` (use `python` or `py -3` on Windows, `python3` on macOS/Linux).
- **Strict Cost-Saving Guard**: Defaults to a **5-second test clip** + frame QA before full length, balances >30s videos into 4–30s segments, and losslessly restores original BGM audio.

## Dependencies

- **Installed Skills**: None required.
- **Required on Host**: Python 3.10+ and `ffmpeg` / `ffprobe` on `PATH` (if missing on Windows, guide `winget install Gyan.FFmpeg` and `winget install Python.Python.3.12`).
- **Optional**: `uv` (only needed for local `depth_onnx.py`, `depth_local.py`, or `clean_watermark.py`; all declare PEP 723 inline dependencies).
- **References**:
  - Multi-provider APIs, signup links, setup & rate limits: [magi2-api-and-limits.md](./references/magi2-api-and-limits.md)
  - 6-tier depth/motion routing (especially plain Windows without GPU): [depth-routes.md](./references/depth-routes.md)
  - Watching-video-to-prompt playbook & pitfalls: [prompt-playbook.md](./references/prompt-playbook.md)

## Quick Start

Let `<PY>` be `python` (or `py -3`) on Windows, and `python3` on macOS/Linux. Let `<TOOL>` = `<PY> <SKILL_DIR>/scripts/magi2_tool.py`.

1. Run diagnostics first:
   ```bash
   <TOOL> doctor
   ```
2. Save API keys via chat (user pastes key → agent saves safely into user config `~/.config/video-motion-replicate/.env`, i.e. `%USERPROFILE%\.config\video-motion-replicate\.env` on Windows):
   ```bash
   <TOOL> setup --default-provider magi2 --magi2-key "<USER_KEY>"
   ```

## Workflow

### 0. First-Run Onboarding & Model Selection (MANDATORY)
1. Always run `<TOOL> doctor` first to check OS, `ffmpeg`/`ffprobe`, `uv`, GPU, and configured provider keys.
2. **If `ffmpeg` or Python is missing**: Give the user the exact 1-line install command from `doctor`'s `install_and_setup_hints` (Windows: `winget install Gyan.FFmpeg`; macOS: `brew install ffmpeg`; Linux: `sudo apt install -y ffmpeg`) and pause until ready.
3. **Ask the user which video generation model / API they want to use** whenever not yet specified in their prompt:
   - **Bring Any Model / API Key**: Tell the user they are **not limited to a fixed model list**—whichever video generation model they have an API key for (or want to use), they just tell the Agent the platform name + API key (plus endpoint/doc link if custom), and the Agent will save the key safely and wire it up automatically.
   - **Built-in Ready-to-Run Adapters** (zero extra integration work):
     - **`magi2`（MAGI-2 中国版官方 `https://www.sandai.cn` 或自定义 `ref`/聚合网关）**：1080p、4–30s、约 ¥0.5/秒，推荐配合黑白深度视频（也支持 `--direct-video` 降级）。
     - **`seedance`（火山引擎豆包 Seedance `https://console.volcengine.com/ark`）**：多模态参考，支持原视频或深度视频。
     - **`kling-fal`（可灵 Motion Control via `https://fal.ai`）**：原生免深度图，直接传原视频 + 角色图迁移运动。
   - **Any Other Video Model API** (e.g. Vidu, MiniMax/海螺, Runway, Veo, Wan, private relay): Do **not** reject it or force the user to switch! Save the user's key into `~/.config/video-motion-replicate/.env`, inspect that provider's API spec (or use `--api-mode custom-ref|aggregator` if compatible), judge whether that model benefits from a depth video or takes raw RGB video natively, invoke it with the same 5-second cost-saving guard, and feed its output straight into Step 4 (`mux-audio`) & Step 5 (`frames` QA).
   - **Zero-API Web Handoff (`web-manual`)**: If the user has **no API key at all**, offer seamless web collaboration: the Agent watches the video to craft the prompt, trims a 5s clip, cleans corner watermarks (and optionally extracts depth), the user pastes them into any web video generator (即梦 / 可灵 / MAGI 官网等), and sends the generated clip back to the Agent for BGM muxing & 3-track QA.
4. Once the user shares an API key for a built-in provider, save it immediately via `<TOOL> setup --magi2-key ...` / `--ark-key ...` / `--fal-key ...` (or store custom provider env vars in `~/.config/video-motion-replicate/.env`; never write keys inside the Skill directory).

### 1. Gather & Pre-check Inputs
- Required inputs: **source reference video** + **character reference image** (optional: **scene reference image**; if omitted, preserve source video's background style).
- Run `<TOOL> probe --video <source.mp4> --character <char.png>` to verify duration, orientation, segment plan (>30s), and estimated cost.
- Inspect `<char.png>` visually; if a corner watermark exists on a blurred/clean corner and `uv` is available, clean a separate copy via `uv run <SKILL_DIR>/scripts/clean_watermark.py -i <char.png> -o <out_dir>/character_clean.png`.
- **Stop & Ask Gate**: Pause and warn if video vs character orientation conflicts (portrait vs landscape; 1:1 square is fine) or resolution <512px.

### 2. Watch Video & Draft Prompt
1. Extract 8–16 uniform keyframes via pure ffmpeg:
   ```bash
   <TOOL> frames --source <source.mp4> --frames 12 -o <out_dir>/source_frames.png
   ```
2. View `<out_dir>/source_frames.png` and `<char.png>` to draft a detailed prompt following [prompt-playbook.md](./references/prompt-playbook.md):
   - No fuzzy timestamps (avoid "前两秒…" if the actual cut is at 2.6s); specify exact cut beats or explicitly defer cut timing frame-by-frame to the reference/depth video.
   - Lock character & accessory details across main subject and any clones; forbid corner vignetting, text, and watermarks.
3. Default audio mode: pass `--no-audio` to the model and restore original BGM via `mux-audio` for music/dance/beat-synced videos unless the user wants AI-generated audio.

### 3. Step 1 — Motion / Depth Video Strategy (6-Tier Adaptive Routing)
- **Default Strict Cost-Saving Policy**: Unless the user explicitly requests running full length right away, trim a **5-second test clip** first:
  ```bash
  <TOOL> trim -i <source.mp4> -o <out_dir>/source_clip.mp4 --start 0 --duration 5
  ```
- Pick the cleanest motion-source route for the chosen provider & machine (details in [depth-routes.md](./references/depth-routes.md)):
  - **Route 0 — Native No-Depth Model**: If the user chose `kling-fal` (Kling Motion Control), `seedance` (direct RGB mode), or `web-manual` (即梦动作模仿), **skip depth extraction completely** and pass `<source_clip.mp4>` directly via `--direct-video`!
  - **Route A — Reuse Existing Depth Video**: User already supplied a depth video → use it directly.
  - **Route B — Cloud Depth API (`FAL_KEY` set, zero local GPU)**:
    ```bash
    <TOOL> depth-cloud -i <out_dir>/source_clip.mp4 -o <out_dir>/depth.mp4 --model VDA-Large --colormap grayscale
    ```
  - **Route C — Local GPU/MPS Depth (`depth_local.py`)**: Apple Silicon MPS or NVIDIA CUDA + `uv`:
    ```bash
    uv run <SKILL_DIR>/scripts/depth_local.py -i <out_dir>/source_clip.mp4 -o <out_dir>/depth.mp4 --model-size small
    ```
  - **Route C-Lite — Plain Windows/Mac/Linux CPU-Only ONNX Depth (`depth_onnx.py`)**: **No NVIDIA GPU & no PyTorch required!** Only ~15 MB `onnxruntime` + ~25 MB `int8` model; runs locally & free on any ordinary Windows CPU (use `--target-fps 15` on slow CPUs):
    ```bash
    uv run <SKILL_DIR>/scripts/depth_onnx.py -i <out_dir>/source_clip.mp4 -o <out_dir>/depth.mp4 --precision int8
    ```
  - **Route D — Web Depth Export**: No `uv` & no `FAL_KEY` → guide user to export grayscale depth via **即梦（Dreamina）深度动作捕捉** or **RunningHub ComfyUI**, then resume at Route A.
  - **Route E — MAGI-2 Direct RGB Fallback**: If depth extraction is unavailable on MAGI-2, warn the user clearly about potential appearance/background leakage, get explicit consent, and use `--direct-video` on a 5-second test clip first.
- **Visual Verification Gate** (Routes A–D): Run `<TOOL> frames --source <source_clip.mp4> --depth <depth.mp4> --frames 6 -o <out_dir>/depth_preview.png` and visually verify clean silhouettes & zero severe flicker before paying for video generation.

### 4. Step 2 — Generate Video & Mux Original BGM
1. Present estimated cost and drafted prompt clearly before paid submission.
2. Invoke `<TOOL> generate --provider <magi2|seedance|kling-fal>` (or hand off assets + prompt under `web-manual`):
   - With depth video (MAGI-2 recommended): `--depth-video <out_dir>/depth.mp4`
   - With original video (Kling Motion Control / Seedance / confirmed MAGI-2 Route E): `--direct-video <out_dir>/source_clip.mp4`
   - For videos >30s: run `<TOOL> segments --video <source.mp4>`, process each balanced 4–30s segment, then splice via `<TOOL> concat`.
3. Restore original BGM losslessly:
   ```bash
   <TOOL> mux-audio --video <out_dir>/generated_no_bgm.mp4 --audio-source <out_dir>/source_clip.mp4 -o <out_dir>/final.mp4
   ```
4. **Failure Handling**: On HTTP 401/403, `RateLimitError`, moderation failure, or timeout, keep all intermediate files and `api_logs/` and pause to report full error details.

### 5. Step 3 — Multi-Track Frame QA & Iteration
1. Generate synchronized comparison sheet via `<TOOL> frames --source ... --depth ... --generated ... --frames 8 -o <out_dir>/inspection_sheet.png` (omit `--depth` if Route 0 / Route E was used).
2. Visually inspect `inspection_sheet.png` and report an honest 3-point audit (**Motion & Cut Timing**, **Character & Accessory Fidelity**, **Artifacts**), then ask whether to proceed to the full-length video with any prompt tweaks.

## Utility Scripts

- **[scripts/magi2_tool.py](./scripts/magi2_tool.py)**: Pure Python 3 stdlib + `ffmpeg` CLI (`doctor`, `setup`, `probe`, `trim`, `segments`, `concat`, `mux-audio`, `frames`, `depth-cloud`, `generate`). Zero pip installs required.
- **[scripts/depth_onnx.py](./scripts/depth_onnx.py)**: Lightweight PEP 723 CPU-friendly ONNX `Depth-Anything-V2-Small` extractor (no GPU/PyTorch/OpenCV needed; ideal for ordinary Windows laptops).
- **[scripts/depth_local.py](./scripts/depth_local.py)**: PEP 723 GPU/MPS `Depth-Anything-V2` (`small`/`base`/`large`) extractor via PyTorch.
- **[scripts/clean_watermark.py](./scripts/clean_watermark.py)**: PEP 723 corner watermark cleaner via OpenCV inpainting.

## Rate Limiting

Implemented natively in [magi2_tool.py](./scripts/magi2_tool.py) across MAGI-2, Volcengine Ark, and fal.ai:
- **Cross-process rate lock**: `fcntl.flock` (Unix/macOS, safe no-op fallback on Windows) + `time.monotonic()` enforces a minimum 1.0s interval between API requests.
- **Polling intervals**: 10s default for MAGI-2 & Seedance (`--poll-interval 20` for concurrent jobs), 5s default for fal.ai queues.
- **429 / 5xx retries**: Up to 5 attempts honoring `Retry-After` or jittered exponential backoff with stderr logs; raises `RateLimitError` with URL and response body when exhausted.

## Common Mistakes

1. **Running `python3` on Windows**: Windows often redirects `python3` to the Microsoft Store; always use `python` or `py -3` on Windows.
2. **Assuming ordinary Windows PCs cannot extract depth locally**: `depth_onnx.py` runs `int8` Depth-Anything-V2 on plain CPU with ~15 MB `onnxruntime` (no NVIDIA GPU, no PyTorch), and native models like `kling-fal` / `seedance` / Jimeng web don't even require a depth video.
3. **Hardcoding MAGI-2 without asking**: Always inspect configured providers via `doctor` and let the user pick their preferred model (or zero-API web handoff if they have no key yet).
4. **Fuzzy timestamps in prompts**: Saying "前两秒…" when the cut occurs at 2.6s causes early cuts and off-beat BGM.
