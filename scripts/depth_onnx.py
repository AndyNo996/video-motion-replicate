#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = [
#   "onnxruntime>=1.19.0",
#   "numpy>=1.26.0",
#   "pillow>=10.4.0",
#   "huggingface-hub>=0.25.0",
#   "tqdm>=4.66.0",
# ]
# ///
"""Lightweight CPU-friendly local depth video extractor (Route C-Lite).

Designed for ordinary Windows/macOS/Linux laptops WITHOUT an NVIDIA GPU or PyTorch.
Uses ONNX Runtime (~15 MB) + onnx-community/depth-anything-v2-small (int8 ~25 MB or fp32 ~99 MB),
decodes & encodes via ffmpeg (zero OpenCV / zero PyTorch required), detects shot cuts,
and applies anti-flicker normalization.

Run anywhere via:
  uv run scripts/depth_onnx.py -i clip5s.mp4 -o depth.mp4
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

if os.getenv("HF_ENDPOINT"):
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

import numpy as np
import onnxruntime as ort
from huggingface_hub import hf_hub_download
from PIL import Image
from tqdm import tqdm

REPO_ID = "onnx-community/depth-anything-v2-small"
PRECISION_FILES = {
    "int8": "onnx/model_int8.onnx",
    "fp16": "onnx/model_fp16.onnx",
    "fp32": "onnx/model.onnx",
}


def _probe_video(path: Path) -> tuple[int, int, float, float]:
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {res.stderr.strip()}")
    data = json.loads(res.stdout)
    vs = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if vs is None:
        raise ValueError(f"No video stream in {path}")

    w, h = int(vs["width"]), int(vs["height"])
    rot = 0
    tags = vs.get("tags") or {}
    if "rotate" in tags:
        try:
            rot = abs(int(float(tags["rotate"]))) % 360
        except ValueError:
            pass
    for sd in vs.get("side_data_list") or []:
        if "rotation" in sd:
            try:
                rot = abs(int(float(sd["rotation"]))) % 360
            except ValueError:
                pass
    if rot in (90, 270):
        w, h = h, w

    rate = vs.get("avg_frame_rate") or vs.get("r_frame_rate", "25/1")
    if "/" in rate:
        n, d = rate.split("/", 1)
        fps = float(n) / float(d) if float(d) else 25.0
    else:
        fps = float(rate) or 25.0
    dur = float(vs.get("duration") or (data.get("format") or {}).get("duration") or 0.0)
    return w, h, fps, dur


def _gaussian_smooth_1d(values: np.ndarray, sigma: float) -> np.ndarray:
    n = len(values)
    if n <= 1 or sigma <= 0:
        return values.copy()
    r = max(1, int(round(3.0 * sigma)))
    x = np.arange(-r, r + 1, dtype=np.float64)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    k /= k.sum()
    return np.convolve(np.pad(values.astype(np.float64), r, mode="edge"), k, mode="valid")


def _stabilize_bounds(
    lows: np.ndarray,
    highs: np.ndarray,
    cuts: list[int],
    global_weight: float = 0.7,
    sigma: float = 8.0,
) -> tuple[np.ndarray, np.ndarray]:
    n = len(lows)
    bounds = sorted({0, *[c for c in cuts if 0 < c < n], n})
    out_lo = np.empty(n, dtype=np.float32)
    out_hi = np.empty(n, dtype=np.float32)
    for st, ed in zip(bounds[:-1], bounds[1:]):
        sl, sh = lows[st:ed], highs[st:ed]
        shot_lo, shot_hi = float(np.percentile(sl, 10)), float(np.percentile(sh, 90))
        blo = global_weight * shot_lo + (1.0 - global_weight) * _gaussian_smooth_1d(sl, sigma)
        bhi = global_weight * shot_hi + (1.0 - global_weight) * _gaussian_smooth_1d(sh, sigma)
        min_span = max((shot_hi - shot_lo) * 0.15, 1e-4)
        bhi = np.where((bhi - blo) < min_span, blo + min_span, bhi)
        out_lo[st:ed] = blo.astype(np.float32)
        out_hi[st:ed] = bhi.astype(np.float32)
    return out_lo, out_hi


def run_onnx_depth(
    input_video: Path,
    output_video: Path,
    *,
    precision: str = "int8",
    target_fps: float | None = None,
    long_edge: int = 518,
    invert: bool = False,
    gamma: float = 1.0,
) -> None:
    orig_w, orig_h, src_fps, dur = _probe_video(input_video)
    out_w, out_h = orig_w - (orig_w % 2), orig_h - (orig_h % 2)
    work_fps = min(src_fps, target_fps) if target_fps else src_fps
    est_frames = max(1, int(round(dur * work_fps))) if dur > 0 else None

    # Compute ViT-compatible input dimensions (multiples of 14)
    scale = long_edge / max(orig_w, orig_h)
    in_w = max(14, int(round(orig_w * scale / 14.0) * 14))
    in_h = max(14, int(round(orig_h * scale / 14.0) * 14))

    filename = PRECISION_FILES.get(precision, PRECISION_FILES["int8"])
    model_path = hf_hub_download(repo_id=REPO_ID, filename=filename)

    available = ort.get_available_providers()
    providers = [p for p in ("CUDAExecutionProvider", "DmlExecutionProvider", "CoreMLExecutionProvider", "CPUExecutionProvider") if p in available]
    if not providers:
        providers = ["CPUExecutionProvider"]

    sess_opts = ort.SessionOptions()
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    session = ort.InferenceSession(model_path, sess_options=sess_opts, providers=providers)
    active_provider = session.get_providers()[0]
    input_name = session.get_inputs()[0].name

    # Decode frames via ffmpeg already scaled to (in_w, in_h) RGB24
    vf_parts = []
    if target_fps and target_fps < src_fps:
        vf_parts.append(f"fps={work_fps:.6f}")
    vf_parts.append(f"scale={in_w}:{in_h}:flags=bicubic")
    dec_cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(input_video),
        "-vf",
        ",".join(vf_parts),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "pipe:1",
    ]
    dec_proc = subprocess.Popen(dec_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert dec_proc.stdout is not None

    frame_bytes = in_w * in_h * 3
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(1, 1, 3)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(1, 1, 3)

    depth_fp16: list[np.ndarray] = []
    lows: list[float] = []
    highs: list[float] = []
    cuts: list[int] = []
    prev_thumb: np.ndarray | None = None
    idx = 0

    pbar = tqdm(total=est_frames, desc=f"ONNX Depth [{precision}/{active_provider}]", unit="frame")
    try:
        while True:
            raw = dec_proc.stdout.read(frame_bytes)
            if len(raw) < frame_bytes:
                break
            rgb = np.frombuffer(raw, dtype=np.uint8).reshape(in_h, in_w, 3)
            # Cheap shot-cut detection via strided subsampling
            thumb = rgb[:: max(1, in_h // 32), :: max(1, in_w // 32), :].astype(np.float32) / 255.0
            if prev_thumb is not None and float(np.mean(np.abs(thumb - prev_thumb))) >= 0.22:
                cuts.append(idx)
            prev_thumb = thumb

            norm_in = (rgb.astype(np.float32) / 255.0 - mean) / std
            tensor = np.transpose(norm_in, (2, 0, 1))[None, ...]  # NCHW
            pred = session.run(None, {input_name: tensor})[0]
            depth_2d = np.squeeze(pred).astype(np.float32)

            lo, hi = np.percentile(depth_2d, [1.0, 99.0])
            lows.append(float(lo))
            highs.append(float(hi))
            depth_fp16.append(depth_2d.astype(np.float16))
            idx += 1
            pbar.update(1)
    finally:
        dec_proc.stdout.close()
        dec_err = dec_proc.stderr.read().decode("utf-8", errors="replace") if dec_proc.stderr else ""
        dec_ret = dec_proc.wait()
        pbar.close()

    if dec_ret != 0:
        raise RuntimeError(f"ffmpeg decode failed (code={dec_ret}): {dec_err[-600:]}")
    if not depth_fp16:
        raise RuntimeError(f"No frames decoded from {input_video}")

    lo_b, hi_b = _stabilize_bounds(np.asarray(lows, dtype=np.float32), np.asarray(highs, dtype=np.float32), cuts)
    output_video.parent.mkdir(parents=True, exist_ok=True)
    enc_cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "-s",
        f"{out_w}x{out_h}",
        "-r",
        f"{work_fps:.6f}",
        "-i",
        "pipe:0",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output_video),
    ]
    enc_proc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert enc_proc.stdin is not None
    try:
        for i, d16 in enumerate(depth_fp16):
            d = d16.astype(np.float32)
            norm = np.clip((d - float(lo_b[i])) / max(float(hi_b[i] - lo_b[i]), 1e-5), 0.0, 1.0)
            if invert:
                norm = 1.0 - norm
            if gamma != 1.0:
                norm = np.power(norm, gamma)
            gray_small = np.clip(np.round(norm * 255.0), 0, 255).astype(np.uint8)
            pil_full = Image.fromarray(gray_small, mode="L").resize((out_w, out_h), Image.Resampling.BICUBIC)
            enc_proc.stdin.write(pil_full.tobytes())
    finally:
        enc_proc.stdin.close()
        enc_err = enc_proc.stderr.read().decode("utf-8", errors="replace") if enc_proc.stderr else ""
        enc_ret = enc_proc.wait()

    if enc_ret != 0:
        raise RuntimeError(f"ffmpeg encode failed (code={enc_ret}): {enc_err[-600:]}")
    print(
        f"Success! ONNX depth video written to: {output_video} "
        f"(frames={len(depth_fp16)}, cuts={len(cuts)}, provider={active_provider})"
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Lightweight CPU-friendly ONNX Depth-Anything-V2 extractor (no PyTorch/GPU needed)")
    p.add_argument("-i", "--input", required=True)
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--precision", choices=["int8", "fp16", "fp32"], default="int8", help="int8 (~25MB, fastest CPU) or fp32 (~99MB)")
    p.add_argument("--target-fps", type=float, default=None, help="Optional cap fps (e.g. 15) to speed up slow CPUs")
    p.add_argument("--long-edge", type=int, default=518, help="Inference long edge px (default 518; lower e.g. 392 for faster CPU)")
    p.add_argument("--invert", action="store_true")
    p.add_argument("--gamma", type=float, default=1.0)
    args = p.parse_args(argv)
    try:
        run_onnx_depth(
            Path(args.input),
            Path(args.output),
            precision=args.precision,
            target_fps=args.target_fps,
            long_edge=args.long_edge,
            invert=args.invert,
            gamma=args.gamma,
        )
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
