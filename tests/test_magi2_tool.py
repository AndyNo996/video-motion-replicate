"""Zero-dependency unittest suite for universal scripts/magi2_tool.py."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

SKILL_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import magi2_tool  # noqa: E402


def _make_video(path: Path, width: int = 320, height: int = 180, duration: float = 2.0, fps: int = 10) -> Path:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={width}x{height}:rate={fps}:duration={duration}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(res.stderr)
    return path


class TestMagi2Tool(unittest.TestCase):
    def test_compute_segments_even_balancing(self) -> None:
        s12 = magi2_tool.compute_segments(12.2)
        self.assertEqual(len(s12), 1)
        self.assertEqual(s12[0]["magi2_duration"], 12)

        # 32s splits evenly into two 16s segments instead of 30s + 2s (<4s invalid tail)
        s32 = magi2_tool.compute_segments(32.0, max_sec=30)
        self.assertEqual(len(s32), 2)
        self.assertTrue(all(4 <= seg["magi2_duration"] <= 30 for seg in s32))
        self.assertAlmostEqual(sum(seg["duration"] for seg in s32), 32.0, places=2)

    def test_config_priority_and_masking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / "custom.env"
            env_file.write_text(
                "MAGI2_API_KEY=file_secret_12345678\nMAGI2_API_MODE=custom-ref\nFAL_KEY=fal_secret_abcdef\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"MAGI2_API_KEY": "env_override_999999"}, clear=False):
                cfg = magi2_tool.load_config(env_file)
                self.assertEqual(cfg.api_key, "env_override_999999")
                self.assertEqual(cfg.api_mode, "custom-ref")
                self.assertTrue(cfg.has_fal_key())
                self.assertEqual(cfg.mask("abcdefgh1234"), "abcd...1234")

    def test_rate_limiter_and_429_exhaustion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lock_path = Path(td) / "rate.lock"
            t0 = time.monotonic()
            magi2_tool._acquire_rate_slot(min_interval=0.12, lock_path=lock_path)
            magi2_tool._acquire_rate_slot(min_interval=0.12, lock_path=lock_path)
            self.assertGreaterEqual(time.monotonic() - t0, 0.10)

            def _raise_429(*_args, **_kwargs):
                raise urllib.error.HTTPError(
                    url="https://api.sandai.cn/v2/generations/1",
                    code=429,
                    msg="Too Many Requests",
                    hdrs={"Retry-After": "0"},
                    fp=io.BytesIO(b'{"error":"rate_limit_exceeded"}'),
                )

            with mock.patch("urllib.request.urlopen", side_effect=_raise_429):
                with self.assertRaises(magi2_tool.RateLimitError) as ctx:
                    magi2_tool._http_request(
                        "GET",
                        "https://api.sandai.cn/v2/generations/1",
                        min_interval=0.0,
                        max_attempts=2,
                        lock_path=lock_path,
                    )
                self.assertIn("rate_limit_exceeded", str(ctx.exception))

    def test_probe_trim_frames_and_dry_runs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vid = _make_video(root / "src.mp4", width=320, height=180, duration=2.0, fps=10)
            info = magi2_tool.probe_media(vid)
            self.assertEqual(info["width"], 320)
            self.assertEqual(info["nearest_aspect_ratio"], "16:9")

            # Trim + pure ffmpeg frames sheet
            trimmed = root / "trim.mp4"
            self.assertEqual(
                magi2_tool.main(["trim", "-i", str(vid), "-o", str(trimmed), "--start", "0", "--duration", "1.5"]),
                0,
            )
            self.assertTrue(trimmed.exists())

            sheet = root / "sheet.png"
            self.assertEqual(
                magi2_tool.main(
                    ["frames", "--source", str(vid), "--depth", str(trimmed), "--frames", "4", "-o", str(sheet)]
                ),
                0,
            )
            self.assertTrue(sheet.exists())
            self.assertGreater(sheet.stat().st_size, 1000)

            # Dry-run cloud depth + MAGI-2 all modes & direct-video fallback
            self.assertEqual(
                magi2_tool.main(["depth-cloud", "-i", str(vid), "-o", str(root / "d.mp4"), "--dry-run"]),
                0,
            )
            for mode in ("sandai-native", "custom-ref", "aggregator"):
                rc = magi2_tool.main(
                    [
                        "generate",
                        "--depth-video",
                        str(vid),
                        "--character",
                        str(sheet),
                        "--prompt",
                        "test",
                        "--duration",
                        "5",
                        "--api-mode",
                        mode,
                        "--dry-run",
                        "-o",
                        str(root / f"{mode}.mp4"),
                    ]
                )
                self.assertEqual(rc, 0)

            rc_direct = magi2_tool.main(
                [
                    "generate",
                    "--direct-video",
                    str(vid),
                    "--character",
                    str(sheet),
                    "--prompt",
                    "direct fallback",
                    "--duration",
                    "5",
                    "--dry-run",
                    "-o",
                    str(root / "direct.mp4"),
                ]
            )
            self.assertEqual(rc_direct, 0)

            # Multi-provider dry runs: seedance & kling-fal
            for provider in ("seedance", "kling-fal"):
                rc_p = magi2_tool.main(
                    [
                        "generate",
                        "--provider",
                        provider,
                        "--direct-video",
                        str(vid),
                        "--character",
                        str(sheet),
                        "--prompt",
                        f"test {provider}",
                        "--duration",
                        "5",
                        "--dry-run",
                        "-o",
                        str(root / f"{provider}.mp4"),
                    ]
                )
                self.assertEqual(rc_p, 0)

    def test_setup_and_multi_provider_doctor(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / "user.env"
            rc = magi2_tool.main(
                [
                    "--env-file",
                    str(env_path),
                    "setup",
                    "--default-provider",
                    "seedance",
                    "--ark-key",
                    "ark_secret_12345678",
                    "--fal-key",
                    "fal_secret_abcdefgh",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(env_path.exists())

            doc_out = Path(td) / "doctor.json"
            with mock.patch.dict(os.environ, {"MAGI2_API_KEY": "", "ARK_API_KEY": "", "FAL_KEY": ""}, clear=False):
                rc_doc = magi2_tool.main(["--env-file", str(env_path), "doctor", "-o", str(doc_out)])
            self.assertEqual(rc_doc, 0)
            data = json.loads(doc_out.read_text(encoding="utf-8"))
            self.assertEqual(data["default_provider"], "seedance")
            self.assertTrue(data["providers"]["seedance"]["configured"])
            self.assertTrue(data["providers"]["kling-fal"]["configured"])
            self.assertIn("Route B", data["recommended_depth_route"])


if __name__ == "__main__":
    unittest.main()
