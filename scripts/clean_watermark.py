#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "opencv-python-headless>=4.10.0",
#   "numpy>=1.26.0",
# ]
# ///
"""Self-contained corner watermark cleaner for character/scene reference images.

Run anywhere via:
  uv run scripts/clean_watermark.py -i character.jpg -o character_clean.png
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np


def clean_corner_watermark(
    input_path: Path,
    output_path: Path,
    *,
    corner: str = "bottom-right",
    width: int = 205,
    height: int = 65,
    margin: int = 10,
    radius: float = 7.0,
) -> Path:
    if not input_path.exists():
        raise FileNotFoundError(f"Input image not found: {input_path}")

    img = cv2.imread(str(input_path))
    if img is None:
        raise RuntimeError(f"OpenCV failed to read image: {input_path}")

    img_h, img_w = img.shape[:2]
    box_w = min(width, img_w)
    box_h = min(height, img_h)

    if corner == "bottom-right":
        y1, y2 = max(0, img_h - margin - box_h), max(0, img_h - margin)
        x1, x2 = max(0, img_w - margin - box_w), max(0, img_w - margin)
    elif corner == "bottom-left":
        y1, y2 = max(0, img_h - margin - box_h), max(0, img_h - margin)
        x1, x2 = min(img_w, margin), min(img_w, margin + box_w)
    elif corner == "top-right":
        y1, y2 = min(img_h, margin), min(img_h, margin + box_h)
        x1, x2 = max(0, img_w - margin - box_w), max(0, img_w - margin)
    elif corner == "top-left":
        y1, y2 = min(img_h, margin), min(img_h, margin + box_h)
        x1, x2 = min(img_w, margin), min(img_w, margin + box_w)
    else:
        raise ValueError(f"Unsupported corner={corner!r}")

    mask = np.zeros((img_h, img_w), dtype=np.uint8)
    mask[y1:y2, x1:x2] = 255
    cleaned = cv2.inpaint(img, mask, radius, cv2.INPAINT_TELEA)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output_path), cleaned):
        raise RuntimeError(f"Failed to write cleaned image: {output_path}")
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clean corner platform watermark from a reference image")
    parser.add_argument("-i", "--input", required=True)
    parser.add_argument("-o", "--output", required=True)
    parser.add_argument(
        "--corner",
        choices=["bottom-right", "bottom-left", "top-right", "top-left"],
        default="bottom-right",
    )
    parser.add_argument("--width", type=int, default=205)
    parser.add_argument("--height", type=int, default=65)
    parser.add_argument("--margin", type=int, default=10)
    parser.add_argument("--radius", type=float, default=7.0)
    args = parser.parse_args(argv)
    try:
        out = clean_corner_watermark(
            Path(args.input),
            Path(args.output),
            corner=args.corner,
            width=args.width,
            height=args.height,
            margin=args.margin,
            radius=args.radius,
        )
        print(f"Success! Cleaned image written to: {out}")
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
