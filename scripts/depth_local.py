#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = [
#   "torch>=2.5.0",
#   "transformers>=4.46.0",
#   "pillow>=10.4.0",
#   "numpy>=1.26.0",
#   "opencv-python-headless>=4.10.0",
#   "tqdm>=4.66.0",
# ]
# ///
"""Self-contained local Depth-Anything-V2 video extractor (Route C).

Run anywhere via:
  uv run scripts/depth_local.py -i input.mp4 -o depth.mp4 --model-size small
Automatically selects CUDA -> Apple Silicon MPS -> CPU, detects shot cuts,
applies anti-flicker normalization, and encodes grayscale H.264 MP4 via ffmpeg.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
if os.getenv("HF_ENDPOINT"):
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

import cv2
import numpy as np
import torch
from PIL import Image
from tqdm import tqdm
from transformers import AutoImageProcessor, AutoModelForDepthEstimation

MODEL_IDS = {
    "small": "depth-anything/Depth-Anything-V2-Small-hf",
    "base": "depth-anything/Depth-Anything-V2-Base-hf",
    "large": "depth-anything/Depth-Anything-V2-Large-hf",
}


def _select_device(pref: str) -> str:
    p = pref.strip().lower()
    if p != "auto":
        return p
    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _probe_video(path: Path) -> tuple[int, int, float, int]:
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
    nb = vs.get("nb_frames")
    frames = int(nb) if (nb and str(nb).isdigit()) else max(1, int(round(dur * fps)))
    return w, h, fps, frames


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


def run_depth(
    input_video: Path,
    output_video: Path,
    *,
    model_size: str = "small",
    device: str = "auto",
    batch_size: int | None = None,
    invert: bool = False,
    gamma: float = 1.0,
) -> None:
    w, h, fps, est_frames = _probe_video(input_video)
    out_w, out_h = w - (w % 2), h - (h % 2)
    resolved_dev = _select_device(device)
    bs = batch_size or (8 if resolved_dev in ("cuda", "mps") else 2)
    model_id = MODEL_IDS.get(model_size.lower(), model_size)

    processor = AutoImageProcessor.from_pretrained(model_id)
    model = AutoModelForDepthEstimation.from_pretrained(model_id).to(resolved_dev)
    model.eval()

    cap = cv2.VideoCapture(str(input_video))
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video: {input_video}")

    depth_fp16: list[np.ndarray] = []
    lows: list[float] = []
    highs: list[float] = []
    cuts: list[int] = []
    prev_thumb: np.ndarray | None = None
    batch_imgs: list[Image.Image] = []
    idx = 0

    def _flush() -> None:
        if not batch_imgs:
            return
        inputs = processor(images=batch_imgs, return_tensors="pt")
        pv = inputs["pixel_values"].to(resolved_dev)
        with torch.inference_mode():
            preds = model(pixel_values=pv).predicted_depth.detach().float().cpu().numpy()
        for pred in preds:
            lo, hi = np.percentile(pred, [1.0, 99.0])
            lows.append(float(lo))
            highs.append(float(hi))
            depth_fp16.append(pred.astype(np.float16))

    pbar = tqdm(total=est_frames, desc=f"Depth [{model_size}/{resolved_dev}]", unit="frame")
    try:
        while True:
            ok, bgr = cap.read()
            if not ok:
                break
            thumb = cv2.resize(bgr, (64, 36), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
            if prev_thumb is not None and float(np.mean(np.abs(thumb - prev_thumb))) >= 0.22:
                cuts.append(idx)
            prev_thumb = thumb
            batch_imgs.append(Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)))
            idx += 1
            if len(batch_imgs) >= bs:
                _flush()
                pbar.update(len(batch_imgs))
                batch_imgs.clear()
        if batch_imgs:
            _flush()
            pbar.update(len(batch_imgs))
            batch_imgs.clear()
    finally:
        cap.release()
        pbar.close()

    if not depth_fp16:
        raise RuntimeError(f"No frames read from {input_video}")

    lo_b, hi_b = _stabilize_bounds(np.asarray(lows, dtype=np.float32), np.asarray(highs, dtype=np.float32), cuts)
    output_video.parent.mkdir(parents=True, exist_ok=True)
    ff_cmd = [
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
        f"{fps:.6f}",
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
    proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for i, d16 in enumerate(depth_fp16):
            d = d16.astype(np.float32)
            norm = np.clip((d - float(lo_b[i])) / max(float(hi_b[i] - lo_b[i]), 1e-5), 0.0, 1.0)
            if invert:
                norm = 1.0 - norm
            if gamma != 1.0:
                norm = np.power(norm, gamma)
            g = np.clip(np.round(norm * 255.0), 0, 255).astype(np.uint8)
            if g.shape[1] != out_w or g.shape[0] != out_h:
                g = cv2.resize(g, (out_w, out_h), interpolation=cv2.INTER_CUBIC)
            proc.stdin.write(g.tobytes())
    finally:
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"ffmpeg encoding failed (code={ret}): {err[-800:]}")
    print(f"Success! Local depth video written to: {output_video} (frames={len(depth_fp16)}, cuts={len(cuts)}, device={resolved_dev})")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Self-contained local Depth-Anything-V2 extractor (MPS/CUDA/CPU)")
    p.add_argument("-i", "--input", required=True)
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--model-size", choices=["small", "base", "large"], default="small")
    p.add_argument("--device", default="auto")
    p.add_argument("--batch-size", type=int, default=None)
    p.add_argument("--invert", action="store_true")
    p.add_argument("--gamma", type=float, default=1.0)
    args = p.parse_args(argv)
    try:
        run_depth(
            Path(args.input),
            Path(args.output),
            model_size=args.model_size,
            device=args.device,
            batch_size=args.batch_size,
            invert=args.invert,
            gamma=args.gamma,
        )
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
