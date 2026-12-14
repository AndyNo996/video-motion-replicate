#!/usr/bin/env python3
"""Universal, zero-dependency (Python 3 stdlib + ffmpeg) CLI for video motion replication.

Works on Windows, macOS, and Linux across any AI agent runtime without requiring
third-party Python packages, local GPUs, or hardcoded project directories.

Supported video generation providers (--provider):
  magi2       MAGI-2 China Native / custom-ref / aggregator (default)
  seedance    Volcengine Ark ByteDance Seedance 2.5 / 2.0 (native multimodal video ref)
  kling-fal   Kling v3 Pro / v2.6 Motion Control via fal.ai (native no-depth motion transfer)

Subcommands:
  doctor       Detect OS, ffmpeg, GPU/uv, configured provider keys, missing-tool install
               commands, and recommended depth & generation routes.
  setup        Cross-platform helper to save API keys into ~/.config/video-motion-replicate/.env
               (Windows: %USERPROFILE%\\.config\\video-motion-replicate\\.env) safely.
  probe        Inspect video metadata, character alignment, >30s segments & cost estimate.
  trim         Frame-accurate video trimming via ffmpeg.
  segments     Compute balanced 4-30s segments for videos longer than 30s.
  concat       Concatenate multiple generated video segments cleanly via ffmpeg.
  mux-audio    Losslessly mux original source BGM audio onto a generated video.
  frames       Build a synchronized multi-row frame contact sheet using pure ffmpeg.
  depth-cloud  Extract a grayscale depth video in the cloud via fal-ai/depth-anything-video
               (zero local GPU / zero local model weights required).
  generate     Call the selected video generation provider (magi2 / seedance / kling-fal)
               with cross-process rate limiting, 429 retry/backoff, cost guard, and dry-run.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import mimetypes
import os
import platform
import random
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import fcntl  # type: ignore[import-not-found]
except ImportError:
    fcntl = None  # Windows fallback


SUPPORTED_ASPECT_RATIOS: dict[str, float] = {
    "21:9": 21 / 9,
    "16:9": 16 / 9,
    "4:3": 4 / 3,
    "1:1": 1.0,
    "3:4": 3 / 4,
    "9:16": 9 / 16,
}

DEFAULT_RATE_LOCK = Path(tempfile.gettempdir()) / "video_motion_replicate_rate.lock"
DEFAULT_USER_ENV = Path.home() / ".config" / "video-motion-replicate" / ".env"

KLING_FAL_ENDPOINTS = {
    "v3-pro": "https://queue.fal.run/fal-ai/kling-video/v3/pro/motion-control",
    "v2.6-std": "https://queue.fal.run/fal-ai/kling-video/v2.6/standard/motion-control",
}


class RateLimitError(RuntimeError):
    """Raised when an API endpoint returns HTTP 429 and retries are exhausted."""


@dataclass
class Config:
    default_provider: str = ""
    # MAGI-2
    api_mode: str = "sandai-native"
    api_base_url: str = "https://api.sandai.cn"
    generate_endpoint: str | None = None
    poll_endpoint_template: str | None = None
    upload_endpoint: str | None = None
    api_key: str = ""
    model: str = "magi-2"
    price_per_sec: float = 0.5
    # Volcengine Ark / Seedance
    ark_api_key: str = ""
    ark_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    seedance_model: str = "doubao-seedance-2-5-260628"
    # Fal.ai (Cloud Depth + Kling Motion Control)
    fal_key: str = ""
    kling_variant: str = "v3-pro"
    # Mirror
    hf_endpoint: str | None = None
    loaded_env_files: list[str] | None = None

    def has_magi2_key(self) -> bool:
        return bool(self.api_key) and not self.api_key.startswith("your_")

    def has_ark_key(self) -> bool:
        return bool(self.ark_api_key) and not self.ark_api_key.startswith("your_")

    def has_fal_key(self) -> bool:
        return bool(self.fal_key) and not self.fal_key.startswith("your_")

    def configured_providers(self) -> list[str]:
        out: list[str] = []
        if self.has_magi2_key():
            out.append("magi2")
        if self.has_ark_key():
            out.append("seedance")
        if self.has_fal_key():
            out.append("kling-fal")
        return out

    def mask(self, value: str) -> str:
        if not value or value.startswith("your_"):
            return "(unset)"
        if len(value) <= 8:
            return "***"
        return f"{value[:4]}...{value[-4:]}"


def _parse_dotenv_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists() or not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def load_config(explicit_env_file: Path | None = None) -> Config:
    """Load config with universal priority:
    1. Process environment variables (highest)
    2. Explicit --env-file or $MOTION_REPLICATE_ENV_FILE
    3. Current working directory ./.env
    4. User global config ~/.config/video-motion-replicate/.env
    """
    candidates: list[Path] = []
    if explicit_env_file is not None:
        candidates.append(explicit_env_file)
    elif os.getenv("MOTION_REPLICATE_ENV_FILE"):
        candidates.append(Path(os.environ["MOTION_REPLICATE_ENV_FILE"]).expanduser())

    candidates.append(Path.cwd() / ".env")
    candidates.append(DEFAULT_USER_ENV)

    merged: dict[str, str] = {}
    loaded: list[str] = []
    seen: set[Path] = set()
    for p in reversed(candidates):
        resolved = p.expanduser().resolve()
        if resolved in seen or not resolved.exists():
            continue
        seen.add(resolved)
        merged.update(_parse_dotenv_file(resolved))
        loaded.append(str(resolved))

    def _get(name: str, default: str = "") -> str:
        env_val = os.getenv(name)
        if env_val is not None and env_val.strip() != "":
            return env_val.strip()
        return merged.get(name, default).strip()

    api_mode = _get("MAGI2_API_MODE", "sandai-native").lower()
    if api_mode not in ("sandai-native", "custom-ref", "aggregator"):
        raise ValueError(f"Unsupported MAGI2_API_MODE={api_mode!r}")

    return Config(
        default_provider=_get("DEFAULT_VIDEO_PROVIDER", "").lower(),
        api_mode=api_mode,
        api_base_url=_get("MAGI2_API_BASE_URL", "https://api.sandai.cn").rstrip("/"),
        generate_endpoint=_get("MAGI2_GENERATE_ENDPOINT") or None,
        poll_endpoint_template=_get("MAGI2_POLL_ENDPOINT_TEMPLATE") or None,
        upload_endpoint=_get("MAGI2_UPLOAD_ENDPOINT") or None,
        api_key=_get("MAGI2_API_KEY"),
        model=_get("MAGI2_MODEL", "magi-2") or "magi-2",
        price_per_sec=float(_get("MAGI2_PRICE_PER_SEC", "0.5")),
        ark_api_key=_get("ARK_API_KEY") or _get("VOLCENGINE_ARK_API_KEY"),
        ark_base_url=_get("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3").rstrip("/"),
        seedance_model=_get("SEEDANCE_MODEL", "doubao-seedance-2-5-260628") or "doubao-seedance-2-5-260628",
        fal_key=_get("FAL_KEY") or _get("FAL_API_KEY"),
        kling_variant=_get("KLING_FAL_VARIANT", "v3-pro") or "v3-pro",
        hf_endpoint=_get("HF_ENDPOINT") or None,
        loaded_env_files=loaded,
    )


def _acquire_rate_slot(min_interval: float = 1.0, lock_path: Path = DEFAULT_RATE_LOCK) -> None:
    if min_interval <= 0:
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lf:
        if fcntl is not None:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            lf.seek(0)
            raw = lf.read().strip()
            now = time.monotonic()
            if raw:
                try:
                    last = float(raw)
                    if last <= now:
                        wait = min_interval - (now - last)
                        if wait > 0:
                            time.sleep(wait)
                            now = time.monotonic()
                except ValueError:
                    pass
            lf.seek(0)
            lf.truncate()
            lf.write(f"{now:.6f}")
            lf.flush()
        finally:
            if fcntl is not None:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def _http_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: float = 120.0,
    min_interval: float = 1.0,
    max_attempts: int = 5,
    lock_path: Path = DEFAULT_RATE_LOCK,
) -> tuple[int, dict[str, str], bytes]:
    req_headers = dict(headers or {})
    for attempt in range(1, max_attempts + 1):
        _acquire_rate_slot(min_interval=min_interval, lock_path=lock_path)
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urllib.error.HTTPError as err:
            body = err.read()
            code = err.code
            resp_headers = dict(err.headers.items()) if err.headers else {}
            if code in (429, 502, 503, 504):
                if attempt < max_attempts:
                    retry_after = resp_headers.get("Retry-After") or resp_headers.get("retry-after")
                    if retry_after and retry_after.isdigit():
                        sleep_s = float(retry_after)
                    else:
                        sleep_s = min(60.0, (2.0**attempt) + random.uniform(0.5, 2.0))
                    print(
                        f"[retry {attempt}/{max_attempts}] HTTP {code} on {method} {url}; "
                        f"sleeping {sleep_s:.1f}s (min_interval={min_interval}s)",
                        file=sys.stderr,
                    )
                    time.sleep(sleep_s)
                    continue
                if code == 429:
                    raise RateLimitError(
                        f"HTTP 429 rate limit exceeded after {max_attempts} attempts "
                        f"(url={url}, min_interval={min_interval}s): "
                        f"{body.decode('utf-8', errors='replace')[:1000]}"
                    ) from err
            return code, resp_headers, body
        except urllib.error.URLError as err:
            if attempt < max_attempts:
                sleep_s = min(30.0, (2.0**attempt) + random.uniform(0.3, 1.5))
                print(
                    f"[retry {attempt}/{max_attempts}] Network error on {method} {url}: {err}; "
                    f"sleeping {sleep_s:.1f}s",
                    file=sys.stderr,
                )
                time.sleep(sleep_s)
                continue
            raise RuntimeError(f"Network error calling {method} {url}: {err}") from err
    raise RuntimeError(f"Unexpected retry loop exit for {url}")


def _build_multipart(field_name: str, file_path: Path) -> tuple[str, bytes]:
    boundary = f"----VideoMotionReplicate{uuid.uuid4().hex}"
    mime, _ = mimetypes.guess_type(str(file_path))
    mime = mime or "application/octet-stream"
    file_bytes = file_path.read_bytes()
    parts = [
        f"--{boundary}\r\n".encode("utf-8"),
        (
            f'Content-Disposition: form-data; name="{field_name}"; '
            f'filename="{file_path.name}"\r\n'
        ).encode("utf-8"),
        f"Content-Type: {mime}\r\n\r\n".encode("utf-8"),
        file_bytes,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


def _download_file(url: str, dest: Path, timeout: float = 300.0) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as out:
        shutil.copyfileobj(resp, out, length=1024 * 64)
    return dest


def _file_to_data_uri(path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(path))
    if not mime:
        mime = "video/mp4" if path.suffix.lower() in (".mp4", ".mov", ".webm") else "image/png"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _extract_first(data: dict[str, Any], candidates: list[tuple[str, ...]]) -> Any:
    for path in candidates:
        cur: Any = data
        ok = True
        for key in path:
            if isinstance(cur, dict) and key in cur:
                cur = cur[key]
            else:
                ok = False
                break
        if ok and cur not in (None, ""):
            return cur
    return None


def _extract_video_url(data: dict[str, Any]) -> str | None:
    url = _extract_first(
        data,
        [
            ("output", "videoUrl"),
            ("output", "video_url"),
            ("output", "url"),
            ("content", "video_url"),
            ("video", "url"),
            ("videoUrl",),
            ("video_url",),
            ("data", "output", "videoUrl"),
            ("data", "content", "video_url"),
            ("data", "video_url"),
            ("data", "url"),
            ("result", "video_url"),
        ],
    )
    if url:
        return str(url)
    outputs = _extract_first(data, [("outputs",), ("data", "outputs")])
    if isinstance(outputs, list) and outputs:
        first = outputs[0]
        if isinstance(first, str) and first.startswith("http"):
            return first
        if isinstance(first, dict):
            return _extract_video_url(first)
    return None


def _parse_fraction(val: str) -> float:
    if not val or val == "0/0":
        return 0.0
    if "/" in val:
        n, d = val.split("/", 1)
        den = float(d)
        return float(n) / den if den else 0.0
    return float(val)


def probe_media(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")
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
        raise RuntimeError(f"ffprobe failed for {path}: {res.stderr.strip()}")
    data = json.loads(res.stdout)
    streams = data.get("streams", [])
    vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if vstream is None:
        raise ValueError(f"No video/image stream found in {path}")

    width = int(vstream["width"])
    height = int(vstream["height"])
    rotation = 0
    tags = vstream.get("tags") or {}
    if "rotate" in tags:
        try:
            rotation = abs(int(float(tags["rotate"]))) % 360
        except ValueError:
            pass
    for side in vstream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                rotation = abs(int(float(side["rotation"]))) % 360
            except ValueError:
                pass
    if rotation in (90, 270):
        width, height = height, width

    fps = _parse_fraction(vstream.get("avg_frame_rate") or vstream.get("r_frame_rate", "25/1")) or 25.0
    fmt = data.get("format") or {}
    duration = float(vstream.get("duration") or fmt.get("duration") or 0.0)
    nb_frames_raw = vstream.get("nb_frames")
    frame_count = int(nb_frames_raw) if (nb_frames_raw and str(nb_frames_raw).isdigit()) else max(1, int(round(duration * fps)))
    ratio = width / height if height else 16 / 9
    orientation = "square(1:1)" if abs(ratio - 1.0) < 0.08 else ("landscape" if width > height else "portrait")
    nearest_ar = min(SUPPORTED_ASPECT_RATIOS, key=lambda k: abs(SUPPORTED_ASPECT_RATIOS[k] - ratio))

    return {
        "path": str(path),
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "duration": round(duration, 3),
        "frame_count": frame_count,
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
        "codec": str(vstream.get("codec_name", "unknown")),
        "aspect_ratio": round(ratio, 3),
        "nearest_aspect_ratio": nearest_ar,
        "orientation": orientation,
    }


def compute_segments(duration: float, max_sec: int = 30, min_sec: int = 4) -> list[dict[str, Any]]:
    if duration <= 0:
        raise ValueError(f"duration must be > 0, got {duration}")
    if duration <= max_sec:
        req_dur = max(min_sec, min(max_sec, int(round(duration))))
        return [{"index": 1, "start": 0.0, "duration": round(duration, 3), "magi2_duration": req_dur}]
    n = math.ceil(duration / max_sec)
    seg_len = duration / n
    out: list[dict[str, Any]] = []
    for i in range(n):
        st = round(i * seg_len, 3)
        end = round(duration if i == n - 1 else (i + 1) * seg_len, 3)
        dur = round(end - st, 3)
        out.append(
            {
                "index": i + 1,
                "start": st,
                "duration": dur,
                "magi2_duration": max(min_sec, min(max_sec, int(round(dur)))),
            }
        )
    return out


def _detect_local_accelerator() -> dict[str, Any]:
    sys_name = platform.system()
    machine = platform.machine().lower()
    nvidia_smi = shutil.which("nvidia-smi")
    has_nvidia = False
    if nvidia_smi:
        probe = subprocess.run([nvidia_smi, "-L"], capture_output=True, text=True, check=False)
        has_nvidia = probe.returncode == 0 and "GPU" in probe.stdout
    is_apple_silicon = sys_name == "Darwin" and machine in ("arm64", "aarch64")
    return {
        "os": sys_name,
        "arch": machine,
        "apple_silicon": is_apple_silicon,
        "nvidia_gpu": has_nvidia,
        "has_uv": bool(shutil.which("uv")),
    }


def _os_install_hints(sys_name: str, has_ffmpeg: bool, has_uv: bool) -> list[str]:
    hints: list[str] = []
    if not has_ffmpeg:
        if sys_name == "Windows":
            hints.append("安装 ffmpeg（PowerShell 运行后重开终端）：winget install Gyan.FFmpeg")
        elif sys_name == "Darwin":
            hints.append("安装 ffmpeg：brew install ffmpeg")
        else:
            hints.append("安装 ffmpeg：sudo apt-get update && sudo apt-get install -y ffmpeg")
    if not has_uv:
        if sys_name == "Windows":
            hints.append("（可选，用于本地轻量 CPU/GPU 深度提取）安装 uv：winget install astral-sh.uv")
        else:
            hints.append("（可选，用于本地轻量 CPU/GPU 深度提取）安装 uv：curl -LsSf https://astral.sh/uv/install.sh | sh")
    return hints


def _recommend_depth_route(cfg: Config, hw: dict[str, Any]) -> tuple[str, str]:
    if cfg.has_fal_key():
        return (
            "Route B: depth-cloud (fal-ai/depth-anything-video) 或直选原生免深度图的 kling-fal",
            "已配置 FAL_KEY，无需本地显卡或本地模型即可云端提取时序一致深度视频，或直接走可灵 Motion Control。",
        )
    if (hw["apple_silicon"] or hw["nvidia_gpu"]) and hw["has_uv"]:
        return (
            "Route C: local depth_local.py via uv run",
            "本机具备 GPU/MPS 加速与 uv，可免费本地运行 Depth-Anything-V2 生成深度视频。",
        )
    if hw["has_uv"]:
        return (
            "Route C-Lite: local CPU depth_onnx.py via uv run（无独显普通 Windows/Mac/Linux 可直接本地运行）",
            "本机无独立 GPU，但已安装 uv，可用轻量 ONNX Runtime (~15MB) + int8 深度模型在纯 CPU 上免费生成 5s 深度视频；或选免深度图的网页/Seedance/可灵方案。",
        )
    return (
        "Route D（即梦/RunningHub 网页导深度图）或安装 uv 走 Route C-Lite 纯 CPU ONNX，或选原生免深度图模型（kling-fal / seedance / 网页版 / --direct-video）",
        "未检测到本地 GPU、uv 或 FAL_KEY；普通 Windows 电脑可直接用即梦网页版免费出深度图/动作模仿，或装 uv 后用 depth_onnx.py 纯 CPU 提取。",
    )


def _write_json_or_print(data: dict[str, Any], output_json: str | None) -> None:
    if output_json:
        p = Path(output_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Success! JSON report written to: {p}")
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))


# ---------------- Subcommands ----------------


def cmd_doctor(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.env_file) if args.env_file else None)
    hw = _detect_local_accelerator()
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    route, reason = _recommend_depth_route(cfg, hw)
    configured = cfg.configured_providers()
    hints = _os_install_hints(hw["os"], bool(ffmpeg and ffprobe), hw["has_uv"])

    if not configured:
        hints.append(
            "尚未配置任何视频生成 API Key。请询问用户手头有哪家视频模型的 API Key（不限平台，告诉 Agent 即可现场接入；"
            "已内置 MAGI-2 / 火山豆包 Seedance / 可灵 Kling / 自定义网关开箱模板，暂无 API 也可走网页端协作）。"
        )

    report = {
        "python": sys.version.split()[0],
        "platform": hw,
        "ffmpeg": ffmpeg or None,
        "ffprobe": ffprobe or None,
        "env_files_loaded": cfg.loaded_env_files,
        "default_user_env": str(DEFAULT_USER_ENV),
        "default_provider": cfg.default_provider or None,
        "configured_providers": configured,
        "should_ask_user_for_provider": len(configured) != 1 or not cfg.default_provider,
        "providers": {
            "magi2": {
                "name": "MAGI-2 中国版官方 / 自定义网关",
                "configured": cfg.has_magi2_key(),
                "api_mode": cfg.api_mode,
                "api_base_url": cfg.api_base_url,
                "model": cfg.model,
                "key_masked": cfg.mask(cfg.api_key),
                "depth_video_required": "recommended (supports --direct-video fallback)",
                "signup_url": "https://www.sandai.cn",
            },
            "seedance": {
                "name": "火山引擎方舟 · 豆包 Seedance 2.5 / 2.0",
                "configured": cfg.has_ark_key(),
                "ark_base_url": cfg.ark_base_url,
                "model": cfg.seedance_model,
                "key_masked": cfg.mask(cfg.ark_api_key),
                "depth_video_required": "optional (accepts original video or depth video)",
                "signup_url": "https://console.volcengine.com/ark",
            },
            "kling-fal": {
                "name": "可灵 Kling v3 Pro / v2.6 Motion Control (via fal.ai)",
                "configured": cfg.has_fal_key(),
                "variant": cfg.kling_variant,
                "key_masked": cfg.mask(cfg.fal_key),
                "depth_video_required": "no (native motion transfer directly from original video)",
                "signup_url": "https://fal.ai/dashboard/keys",
            },
            "web-manual": {
                "name": "零 API 网页端协作（即梦 / 可灵 / MAGI 官网）",
                "configured": True,
                "depth_video_required": "optional (即梦动作模仿原生免深度图)",
            },
        },
        "cloud_depth": {
            "provider": "fal-ai/depth-anything-video",
            "fal_key_configured": cfg.has_fal_key(),
            "fal_key_masked": cfg.mask(cfg.fal_key),
        },
        "hf_endpoint": cfg.hf_endpoint,
        "recommended_depth_route": route,
        "recommended_depth_reason": reason,
        "install_and_setup_hints": hints,
    }
    _write_json_or_print(report, args.output)
    return 0 if (ffmpeg and ffprobe) else 1


def cmd_setup(args: argparse.Namespace) -> int:
    """Safely save API keys & defaults into cross-platform user config (~/.config/video-motion-replicate/.env)."""
    target = Path(args.env_file).expanduser() if args.env_file else DEFAULT_USER_ENV
    target.parent.mkdir(parents=True, exist_ok=True)
    existing = _parse_dotenv_file(target)

    updates: dict[str, str] = {}
    if args.default_provider:
        updates["DEFAULT_VIDEO_PROVIDER"] = args.default_provider
    if args.magi2_key:
        updates["MAGI2_API_KEY"] = args.magi2_key.strip()
    if args.magi2_mode:
        updates["MAGI2_API_MODE"] = args.magi2_mode.strip()
    if args.magi2_base_url:
        updates["MAGI2_API_BASE_URL"] = args.magi2_base_url.strip().rstrip("/")
    if args.magi2_model:
        updates["MAGI2_MODEL"] = args.magi2_model.strip()
    if args.ark_key:
        updates["ARK_API_KEY"] = args.ark_key.strip()
    if args.seedance_model:
        updates["SEEDANCE_MODEL"] = args.seedance_model.strip()
    if args.fal_key:
        updates["FAL_KEY"] = args.fal_key.strip()
    if args.hf_endpoint:
        updates["HF_ENDPOINT"] = args.hf_endpoint.strip()

    if not updates:
        print("Error: provide at least one setting (e.g. --magi2-key, --ark-key, --fal-key, --default-provider).", file=sys.stderr)
        return 1

    existing.setdefault("MAGI2_API_MODE", "sandai-native")
    existing.setdefault("MAGI2_API_BASE_URL", "https://api.sandai.cn")
    existing.setdefault("MAGI2_MODEL", "magi-2")
    existing.setdefault("MAGI2_PRICE_PER_SEC", "0.5")
    existing.update(updates)

    lines = [
        "# Auto-managed by video-motion-replicate setup (do NOT commit to Git)",
        *[f"{k}={v}" for k, v in sorted(existing.items())],
        "",
    ]
    target.write_text("\n".join(lines), encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass

    print(f"Success! Updated configuration at: {target}")
    print("Updated keys:", ", ".join(sorted(updates.keys())))
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    vinfo = probe_media(Path(args.video))
    warnings: list[str] = []
    if vinfo["duration"] < 4.0:
        warnings.append(f"Video duration {vinfo['duration']}s < 4s (MAGI-2 min duration is 4s).")

    char_info = None
    if args.character:
        char_info = probe_media(Path(args.character))
        if min(char_info["width"], char_info["height"]) < 512:
            warnings.append(
                f"Character image resolution is low ({char_info['width']}x{char_info['height']}); recommend >=720px short edge."
            )
        if (
            vinfo["orientation"] != char_info["orientation"]
            and not vinfo["orientation"].startswith("square")
            and not char_info["orientation"].startswith("square")
        ):
            warnings.append(
                f"Orientation mismatch: video is {vinfo['orientation']} ({vinfo['width']}x{vinfo['height']}) "
                f"vs character {char_info['orientation']} ({char_info['width']}x{char_info['height']})."
            )

    segs = compute_segments(vinfo["duration"], max_sec=args.max_segment)
    total_sec = sum(s["magi2_duration"] for s in segs)
    result = {
        "video": vinfo,
        "character": char_info,
        "segments": segs,
        "estimated_magi2_full_cost_rmb": round(total_sec * 0.5, 2),
        "warnings": warnings,
    }
    _write_json_or_print(result, args.output)
    return 0


def cmd_trim(args: argparse.Namespace) -> int:
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y"]
    if args.start > 0:
        cmd.extend(["-ss", f"{args.start:.3f}"])
    cmd.extend(["-i", str(args.input)])
    if args.duration is not None:
        cmd.extend(["-t", f"{args.duration:.3f}"])
    cmd.extend(["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart"])
    if args.strip_audio:
        cmd.append("-an")
    else:
        cmd.extend(["-c:a", "aac", "-b:a", "192k"])
    cmd.append(str(out))
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        print(f"Error trimming video: {res.stderr[-800:]}", file=sys.stderr)
        return 1
    print(f"Success! Trimmed video written to: {out}")
    return 0


def cmd_segments(args: argparse.Namespace) -> int:
    info = probe_media(Path(args.video))
    segs = compute_segments(info["duration"], max_sec=args.max_segment)
    _write_json_or_print({"duration": info["duration"], "segments": segs}, args.output)
    return 0


def cmd_concat(args: argparse.Namespace) -> int:
    inputs = [Path(p) for p in args.inputs]
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    if len(inputs) == 1:
        cmd = ["ffmpeg", "-y", "-i", str(inputs[0]), "-c", "copy", "-movflags", "+faststart", str(out)]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            print(f"Error copying video: {res.stderr[-800:]}", file=sys.stderr)
            return 1
        print(f"Success! Video written to: {out}")
        return 0

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        list_file = Path(f.name)
        for seg in inputs:
            escaped = str(seg.resolve()).replace("'", "'\\''")
            f.write(f"file '{escaped}'\n")
    try:
        all_audio = all(probe_media(p)["has_audio"] for p in inputs)
        cmd = [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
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
        ]
        cmd.extend(["-c:a", "aac", "-b:a", "192k"] if all_audio else ["-an"])
        cmd.append(str(out))
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            print(f"Error concatenating videos: {res.stderr[-800:]}", file=sys.stderr)
            return 1
    finally:
        list_file.unlink(missing_ok=True)
    print(f"Success! Concatenated video written to: {out}")
    return 0


def cmd_mux_audio(args: argparse.Namespace) -> int:
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-i", str(args.video)]
    if args.start > 0:
        cmd.extend(["-ss", f"{args.start:.3f}"])
    cmd.extend(
        [
            "-i",
            str(args.audio_source),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0?",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(out),
        ]
    )
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        print(f"Error muxing audio: {res.stderr[-800:]}", file=sys.stderr)
        return 1
    print(f"Success! Audio-muxed video written to: {out}")
    return 0


def cmd_frames(args: argparse.Namespace) -> int:
    """Pure-ffmpeg multi-track synchronized contact sheet (zero Pillow/OpenCV required)."""
    tracks: list[Path] = []
    for p in (args.source, args.depth, args.generated):
        if p and Path(p).exists():
            tracks.append(Path(p))
    if not tracks:
        print("Error: provide at least one existing video via --source / --depth / --generated", file=sys.stderr)
        return 1

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    cols = max(2, int(args.frames))
    tile_w = int(args.tile_width)

    with tempfile.TemporaryDirectory(prefix="vmr_frames_") as td:
        row_imgs: list[Path] = []
        for idx, vid in enumerate(tracks):
            info = probe_media(vid)
            dur = max(info["duration"], 0.1)
            fps_sample = max(cols / dur, 0.1)
            row_path = Path(td) / f"row_{idx}.png"
            vf = (
                f"fps={fps_sample:.6f},"
                f"scale={tile_w}:-2,"
                f"tile={cols}x1:padding=8:margin=8:color=0x16181d"
            )
            cmd = ["ffmpeg", "-y", "-i", str(vid), "-vf", vf, "-frames:v", "1", str(row_path)]
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if res.returncode != 0 or not row_path.exists():
                print(f"Error generating row strip for {vid}: {res.stderr[-600:]}", file=sys.stderr)
                return 1
            row_imgs.append(row_path)

        if len(row_imgs) == 1:
            shutil.copy2(row_imgs[0], out)
        else:
            cmd = ["ffmpeg", "-y"]
            for r in row_imgs:
                cmd.extend(["-i", str(r)])
            target_w = cols * tile_w + (cols + 1) * 8
            scale_chain = ";".join(f"[{i}:v]scale={target_w}:-2[r{i}]" for i in range(len(row_imgs)))
            stack_in = "".join(f"[r{i}]" for i in range(len(row_imgs)))
            fc = f"{scale_chain};{stack_in}vstack=inputs={len(row_imgs)}[out]"
            cmd.extend(["-filter_complex", fc, "-map", "[out]", str(out)])
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if res.returncode != 0:
                print(f"Error stacking contact sheet rows: {res.stderr[-600:]}", file=sys.stderr)
                return 1

    print(f"Success! Contact sheet written to: {out}")
    return 0


def _fal_upload_or_uri(file_path: Path, fal_key: str, min_interval: float = 1.0) -> str:
    """Upload local media to fal storage CDN, falling back to base64 data URI for small files."""
    mime, _ = mimetypes.guess_type(str(file_path))
    mime = mime or ("video/mp4" if file_path.suffix.lower() in (".mp4", ".mov", ".webm") else "image/png")
    init_body = json.dumps({"file_name": file_path.name, "content_type": mime}).encode("utf-8")
    code, _, body = _http_request(
        "POST",
        "https://rest.alpha.fal.ai/storage/upload/initiate",
        headers={"Authorization": f"Key {fal_key}", "Content-Type": "application/json"},
        data=init_body,
        timeout=60.0,
        min_interval=min_interval,
    )
    if 200 <= code < 300:
        data = json.loads(body.decode("utf-8"))
        upload_url = data.get("upload_url")
        file_url = data.get("file_url") or data.get("access_url")
        if upload_url and file_url:
            put_code, _, put_body = _http_request(
                "PUT",
                upload_url,
                headers={"Content-Type": mime},
                data=file_path.read_bytes(),
                timeout=300.0,
                min_interval=min_interval,
            )
            if 200 <= put_code < 300:
                return str(file_url)
            print(
                f"Warning: fal storage PUT failed (HTTP {put_code}), falling back to data URI: {put_body[:200]!r}",
                file=sys.stderr,
            )

    if file_path.stat().st_size > 20 * 1024 * 1024:
        raise RuntimeError(
            f"fal storage upload failed (HTTP {code}) and file {file_path.name} exceeds 20MB for base64 fallback."
        )
    return _file_to_data_uri(file_path)


def _submit_and_poll_fal(
    endpoint: str,
    payload: dict[str, Any],
    fal_key: str,
    out: Path,
    poll_interval: float,
    max_wait: float,
    audit_dir: Path | None = None,
) -> int:
    headers = {"Authorization": f"Key {fal_key}", "Content-Type": "application/json"}
    code, _, body = _http_request("POST", endpoint, headers=headers, data=json.dumps(payload).encode("utf-8"))
    if code >= 400:
        print(f"Error submitting fal task (HTTP {code}, url={endpoint}): {body.decode('utf-8', errors='replace')[:1000]}", file=sys.stderr)
        return 1

    submit_data = json.loads(body.decode("utf-8"))
    if audit_dir:
        audit_dir.mkdir(parents=True, exist_ok=True)
        (audit_dir / f"fal_submit_{out.stem}.json").write_text(json.dumps(submit_data, ensure_ascii=False, indent=2), encoding="utf-8")

    direct_url = _extract_video_url(submit_data)
    if direct_url:
        _download_file(direct_url, out)
        print(f"Success! Video written to: {out}")
        return 0

    req_id = submit_data.get("request_id")
    status_url = submit_data.get("status_url") or f"{endpoint}/requests/{req_id}/status"
    response_url = submit_data.get("response_url") or f"{endpoint}/requests/{req_id}"
    deadline = time.monotonic() + float(max_wait)

    while time.monotonic() < deadline:
        time.sleep(float(poll_interval))
        s_code, _, s_body = _http_request("GET", status_url, headers={"Authorization": f"Key {fal_key}"})
        if s_code >= 400:
            print(f"Error polling fal status (HTTP {s_code}): {s_body.decode('utf-8', errors='replace')[:600]}", file=sys.stderr)
            return 1
        s_data = json.loads(s_body.decode("utf-8"))
        status = str(s_data.get("status", "")).upper()
        if status == "COMPLETED":
            r_code, _, r_body = _http_request("GET", response_url, headers={"Authorization": f"Key {fal_key}"})
            if r_code >= 400:
                print(f"Error fetching fal result (HTTP {r_code}): {r_body.decode('utf-8', errors='replace')[:600]}", file=sys.stderr)
                return 1
            r_data = json.loads(r_body.decode("utf-8"))
            if audit_dir:
                (audit_dir / f"fal_result_{out.stem}.json").write_text(json.dumps(r_data, ensure_ascii=False, indent=2), encoding="utf-8")
            dl_url = _extract_video_url(r_data)
            if not dl_url:
                print(f"Error: fal completed without video URL: {r_data}", file=sys.stderr)
                return 1
            _download_file(dl_url, out)
            print(f"Success! Video written to: {out} (request_id={req_id})")
            return 0
        if status in ("FAILED", "CANCELLED", "ERROR"):
            print(f"Error: fal task {status}: {s_data}", file=sys.stderr)
            return 1

    print(f"Error: timed out waiting for fal job {req_id}", file=sys.stderr)
    return 1


def cmd_depth_cloud(args: argparse.Namespace) -> int:
    """Extract temporally consistent grayscale depth video via fal-ai/depth-anything-video."""
    cfg = load_config(Path(args.env_file) if args.env_file else None)
    src = str(args.input).strip()
    out = Path(args.output)
    endpoint = "https://queue.fal.run/fal-ai/depth-anything-video"

    if args.dry_run:
        preview = {
            "endpoint": endpoint,
            "payload": {
                "video_url": src if src.startswith(("http://", "https://")) else f"<FAL_UPLOAD:{Path(src).name}>",
                "model": args.model,
                "colormap": args.colormap,
                "resolution": args.resolution,
            },
        }
        print(json.dumps(preview, ensure_ascii=False, indent=2))
        return 0

    if not cfg.has_fal_key():
        print(
            "Error: FAL_KEY is not configured. Run `setup --fal-key <key>`, or use local `depth_onnx.py` (CPU) / "
            "`depth_local.py` (GPU/MPS) / Jimeng web / native no-depth provider (kling-fal or seedance).",
            file=sys.stderr,
        )
        return 1

    video_url = src if src.startswith(("http://", "https://")) else _fal_upload_or_uri(Path(src), cfg.fal_key)
    payload = {
        "video_url": video_url,
        "model": args.model,
        "colormap": args.colormap,
        "resolution": args.resolution,
    }
    return _submit_and_poll_fal(endpoint, payload, cfg.fal_key, out, args.poll_interval, args.max_wait)


# ---------------- Provider Adapters ----------------


def _resolve_magi2_endpoints(cfg: Config) -> tuple[str, str, str]:
    base = cfg.api_base_url.rstrip("/")
    if cfg.api_mode == "sandai-native":
        return (
            cfg.upload_endpoint or f"{base}/v1/assets",
            cfg.generate_endpoint or f"{base}/v2/generations",
            cfg.poll_endpoint_template or f"{base}/v2/generations/{{id}}",
        )
    if cfg.api_mode == "aggregator":
        gen = cfg.generate_endpoint or (base if base.endswith("/generateVideo") else f"{base}/api/v1/model/generateVideo")
        return (
            cfg.upload_endpoint or "",
            gen,
            cfg.poll_endpoint_template or f"{base}/api/v1/model/prediction/{{id}}",
        )
    gen = cfg.generate_endpoint or base
    return (
        cfg.upload_endpoint or "",
        gen,
        cfg.poll_endpoint_template or f"{gen.rstrip('/')}/{{id}}",
    )


def _upload_magi2_asset(cfg: Config, file_path: Path, upload_url: str) -> str:
    content_type, body = _build_multipart("file", file_path)
    code, _, resp_body = _http_request(
        "POST",
        upload_url,
        headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": content_type},
        data=body,
        timeout=300.0,
    )
    if code >= 400:
        raise RuntimeError(
            f"MAGI-2 asset upload failed ({file_path.name}, HTTP {code}, url={upload_url}): "
            f"{resp_body.decode('utf-8', errors='replace')[:800]}"
        )
    data = json.loads(resp_body.decode("utf-8"))
    ref = _extract_first(
        data,
        [("id",), ("assetId",), ("asset_id",), ("url",), ("data", "id"), ("data", "assetId"), ("data", "url")],
    )
    if not ref:
        raise RuntimeError(f"MAGI-2 upload response missing asset id/url: {data}")
    return str(ref)


def _prepare_magi2_media(cfg: Config, source: str, upload_url: str, *, dry_run: bool) -> dict[str, Any]:
    if source.startswith(("http://", "https://", "data:")):
        return {"url": source}
    p = Path(source)
    if not p.exists():
        raise FileNotFoundError(f"Reference file not found: {p}")
    if dry_run:
        if cfg.api_mode == "sandai-native":
            return {"assetId": f"<UPLOAD:{p.name}>"}
        if upload_url:
            return {"url": f"<UPLOAD_URL:{p.name}>"}
        return {"url": f"<BASE64_DATA_URI:{p.name} ({p.stat().st_size} bytes)>"}

    if cfg.api_mode == "sandai-native":
        return {"assetId": _upload_magi2_asset(cfg, p, upload_url)}
    if upload_url:
        return {"url": _upload_magi2_asset(cfg, p, upload_url)}
    return {"url": _file_to_data_uri(p)}


def _generate_seedance(cfg: Config, args: argparse.Namespace, motion_video: str, duration: int, aspect_ratio: str) -> int:
    endpoint = f"{cfg.ark_base_url}/contents/generations/tasks"
    poll_tpl = f"{cfg.ark_base_url}/contents/generations/tasks/{{id}}"
    model_id = args.model or cfg.seedance_model

    def _ref_url(src: str, dry: bool) -> str:
        if src.startswith(("http://", "https://", "data:")):
            return src
        p = Path(src)
        if not p.exists():
            raise FileNotFoundError(f"Reference file not found: {p}")
        if dry:
            return f"<DATA_URI_OR_PUBLIC_URL:{p.name}>"
        return _file_to_data_uri(p)

    def _build(dry: bool) -> dict[str, Any]:
        content: list[dict[str, Any]] = [
            {"type": "text", "text": args.prompt},
            {"type": "video_url", "video_url": {"url": _ref_url(motion_video, dry)}},
            {"type": "image_url", "role": "reference_image", "image_url": {"url": _ref_url(args.character, dry)}},
        ]
        if args.scene:
            content.append(
                {"type": "image_url", "role": "reference_image", "image_url": {"url": _ref_url(args.scene, dry)}}
            )
        body: dict[str, Any] = {
            "model": model_id,
            "content": content,
            "duration": duration,
            "ratio": aspect_ratio,
            "resolution": args.resolution,
            "generate_audio": not args.no_audio,
        }
        if args.seed is not None:
            body["seed"] = int(args.seed)
        return body

    if args.dry_run:
        print(
            json.dumps(
                {
                    "provider": "seedance",
                    "endpoint": endpoint,
                    "payload": _build(dry=True),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if not cfg.has_ark_key():
        print("Error: ARK_API_KEY is not configured. Run `setup --ark-key <key>`.", file=sys.stderr)
        return 1

    out = Path(args.output)
    audit_dir = out.parent / "api_logs"
    audit_dir.mkdir(parents=True, exist_ok=True)
    payload = _build(dry=False)
    (audit_dir / f"seedance_request_{out.stem}.json").write_text(
        json.dumps({"endpoint": endpoint, "payload": _build(dry=True)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    code, _, body = _http_request(
        "POST",
        endpoint,
        headers={"Authorization": f"Bearer {cfg.ark_api_key}", "Content-Type": "application/json"},
        data=json.dumps(payload).encode("utf-8"),
        timeout=120.0,
    )
    if code >= 400:
        print(f"Error submitting Seedance task (HTTP {code}, url={endpoint}): {body.decode('utf-8', errors='replace')[:1000]}", file=sys.stderr)
        return 1

    submit_data = json.loads(body.decode("utf-8"))
    (audit_dir / f"seedance_submit_{out.stem}.json").write_text(json.dumps(submit_data, ensure_ascii=False, indent=2), encoding="utf-8")
    task_id = _extract_first(submit_data, [("id",), ("task_id",), ("data", "id")])
    if not task_id:
        print(f"Error: Seedance response missing task id: {submit_data}", file=sys.stderr)
        return 1

    poll_url = poll_tpl.format(id=task_id)
    deadline = time.monotonic() + float(args.max_wait)
    while time.monotonic() < deadline:
        time.sleep(float(args.poll_interval))
        p_code, _, p_body = _http_request("GET", poll_url, headers={"Authorization": f"Bearer {cfg.ark_api_key}"})
        if p_code >= 400:
            print(f"Error polling Seedance task {task_id} (HTTP {p_code}): {p_body.decode('utf-8', errors='replace')[:800]}", file=sys.stderr)
            return 1
        p_data = json.loads(p_body.decode("utf-8"))
        status = str(_extract_first(p_data, [("status",), ("state",), ("data", "status")]) or "").lower()
        if status in ("succeeded", "completed", "success", "done"):
            (audit_dir / f"seedance_result_{out.stem}.json").write_text(json.dumps(p_data, ensure_ascii=False, indent=2), encoding="utf-8")
            dl_url = _extract_video_url(p_data)
            if not dl_url:
                print(f"Error: Seedance task {task_id} succeeded without video URL: {p_data}", file=sys.stderr)
                return 1
            _download_file(dl_url, out)
            print(f"Success! Seedance video written to: {out} (task_id={task_id})")
            return 0
        if status in ("failed", "canceled", "cancelled", "error"):
            (audit_dir / f"seedance_result_{out.stem}.json").write_text(json.dumps(p_data, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Error: Seedance task {task_id} ended with status={status}: {p_data}", file=sys.stderr)
            return 1

    print(f"Error: timed out polling Seedance task {task_id}", file=sys.stderr)
    return 1


def _generate_kling_fal(cfg: Config, args: argparse.Namespace, motion_video: str) -> int:
    variant = args.kling_variant or cfg.kling_variant
    endpoint = KLING_FAL_ENDPOINTS.get(variant, KLING_FAL_ENDPOINTS["v3-pro"])

    if args.dry_run:
        vid_disp = motion_video if motion_video.startswith(("http://", "https://")) else f"<FAL_UPLOAD:{Path(motion_video).name}>"
        img_disp = args.character if args.character.startswith(("http://", "https://")) else f"<FAL_UPLOAD:{Path(args.character).name}>"
        print(
            json.dumps(
                {
                    "provider": "kling-fal",
                    "endpoint": endpoint,
                    "note": "Native motion-control transfer; does NOT require a separate depth video.",
                    "payload": {
                        "video_url": vid_disp,
                        "image_url": img_disp,
                        "prompt": args.prompt,
                        "character_orientation": args.character_orientation,
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if not cfg.has_fal_key():
        print("Error: FAL_KEY is not configured. Run `setup --fal-key <key>`.", file=sys.stderr)
        return 1

    vid_url = motion_video if motion_video.startswith(("http://", "https://")) else _fal_upload_or_uri(Path(motion_video), cfg.fal_key)
    img_url = args.character if args.character.startswith(("http://", "https://")) else _fal_upload_or_uri(Path(args.character), cfg.fal_key)
    payload = {
        "video_url": vid_url,
        "image_url": img_url,
        "prompt": args.prompt,
        "character_orientation": args.character_orientation,
    }
    out = Path(args.output)
    return _submit_and_poll_fal(endpoint, payload, cfg.fal_key, out, args.poll_interval, args.max_wait, audit_dir=out.parent / "api_logs")


def cmd_generate(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.env_file) if args.env_file else None)
    if args.api_mode:
        cfg.api_mode = args.api_mode
    if args.api_base_url:
        cfg.api_base_url = args.api_base_url.rstrip("/")
    if args.model:
        cfg.model = args.model

    provider = (args.provider or cfg.default_provider or "magi2").lower()
    motion_video = args.depth_video or args.direct_video
    if not motion_video:
        print("Error: specify either --depth-video or --direct-video.", file=sys.stderr)
        return 1

    vinfo = probe_media(Path(motion_video)) if not motion_video.startswith(("http://", "https://")) else None
    duration = int(args.duration) if args.duration else (max(4, min(30, int(round(vinfo["duration"])))) if vinfo else 5)
    aspect_ratio = args.aspect_ratio or (vinfo["nearest_aspect_ratio"] if vinfo else "9:16")

    if provider == "seedance":
        return _generate_seedance(cfg, args, motion_video, duration, aspect_ratio)

    if provider == "kling-fal":
        return _generate_kling_fal(cfg, args, motion_video)

    if provider != "magi2":
        print(f"Error: unsupported --provider={provider!r}. Choose magi2 / seedance / kling-fal.", file=sys.stderr)
        return 1

    if not (4 <= duration <= 30):
        print(f"Error: MAGI-2 duration must be 4..30 integer seconds, got {duration}", file=sys.stderr)
        return 1
    est_cost = round(duration * cfg.price_per_sec, 2)
    upload_url, gen_url, poll_tpl = _resolve_magi2_endpoints(cfg)

    def _build_body(dry: bool) -> dict[str, Any]:
        vid_ref = _prepare_magi2_media(cfg, motion_video, upload_url, dry_run=dry)
        char_ref = _prepare_magi2_media(cfg, args.character, upload_url, dry_run=dry)
        scene_ref = _prepare_magi2_media(cfg, args.scene, upload_url, dry_run=dry) if args.scene else None

        if cfg.api_mode == "sandai-native":
            parts: list[dict[str, Any]] = [
                {"type": "text", "text": args.prompt},
                {"type": "reference_video", "video": vid_ref},
                {"type": "reference_image", "image": char_ref},
            ]
            if scene_ref:
                parts.append({"type": "reference_image", "image": scene_ref})
            body: dict[str, Any] = {
                "model": cfg.model,
                "parts": parts,
                "duration": duration,
                "aspectRatio": aspect_ratio,
                "resolution": args.resolution,
                "generateAudio": not args.no_audio,
            }
            if args.seed is not None:
                body["seed"] = int(args.seed)
            return body

        if cfg.api_mode == "aggregator":
            imgs = [char_ref["url"]] + ([scene_ref["url"]] if scene_ref else [])
            body = {
                "model": cfg.model,
                "prompt": args.prompt,
                "reference_videos": [vid_ref["url"]],
                "reference_images": imgs,
                "duration": duration,
                "aspect_ratio": aspect_ratio,
                "resolution": args.resolution,
                "generate_audio": not args.no_audio,
            }
            if args.seed is not None:
                body["seed"] = int(args.seed)
            return body

        refs = [{"type": "video", **vid_ref}, {"type": "image", **char_ref}]
        if scene_ref:
            refs.append({"type": "image", **scene_ref})
        body = {
            "model": cfg.model,
            "ref": refs,
            "prompt": args.prompt,
            "duration": duration,
            "resolution": args.resolution,
            "aspect_ratio": aspect_ratio,
        }
        if args.seed is not None:
            body["seed"] = int(args.seed)
        return body

    if args.dry_run:
        preview = {
            "provider": "magi2",
            "endpoint": gen_url,
            "api_mode": cfg.api_mode,
            "motion_source_type": "direct_rgb_fallback" if args.direct_video else "depth_video",
            "estimated_cost_rmb": est_cost,
            "payload": _build_body(dry=True),
        }
        print(json.dumps(preview, ensure_ascii=False, indent=2))
        return 0

    if not cfg.has_magi2_key():
        print(
            f"Error: MAGI2_API_KEY is not configured. Run `setup --magi2-key <key>` (saves to {DEFAULT_USER_ENV}).",
            file=sys.stderr,
        )
        return 1

    if not args.yes:
        print(f"Estimated MAGI-2 cost: {duration}s x ¥{cfg.price_per_sec:.2f}/s = ¥{est_cost:.2f}", file=sys.stderr)
        if not sys.stdin.isatty():
            print("Error: non-interactive shell without --yes; refusing to spend API credits.", file=sys.stderr)
            return 1
        ans = input("Proceed? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            print("Cancelled.", file=sys.stderr)
            return 1

    payload = _build_body(dry=False)
    out = Path(args.output)
    audit_dir = out.parent / "api_logs"
    audit_dir.mkdir(parents=True, exist_ok=True)
    (audit_dir / f"request_{out.stem}.json").write_text(
        json.dumps({"endpoint": gen_url, "estimated_cost_rmb": est_cost, "payload": payload}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    code, _, resp_body = _http_request(
        "POST",
        gen_url,
        headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"},
        data=json.dumps(payload).encode("utf-8"),
        timeout=120.0,
    )
    if code >= 400:
        print(
            f"Error submitting MAGI-2 generation (HTTP {code}, url={gen_url}): "
            f"{resp_body.decode('utf-8', errors='replace')[:1000]}",
            file=sys.stderr,
        )
        return 1

    submit_data = json.loads(resp_body.decode("utf-8"))
    (audit_dir / f"submit_{out.stem}.json").write_text(json.dumps(submit_data, ensure_ascii=False, indent=2), encoding="utf-8")

    direct_url = _extract_video_url(submit_data)
    if direct_url:
        _download_file(direct_url, out)
        print(f"Success! Generated video written to: {out} (estimated ¥{est_cost:.2f})")
        return 0

    task_id = _extract_first(submit_data, [("id",), ("task_id",), ("taskId",), ("data", "id"), ("data", "task_id")])
    if not task_id:
        print(f"Error: submission response missing task id and video URL: {submit_data}", file=sys.stderr)
        return 1

    poll_url = poll_tpl.format(id=task_id)
    deadline = time.monotonic() + float(args.max_wait)
    while time.monotonic() < deadline:
        time.sleep(float(args.poll_interval))
        p_code, _, p_body = _http_request("GET", poll_url, headers={"Authorization": f"Bearer {cfg.api_key}"})
        if p_code >= 400:
            print(
                f"Error polling MAGI-2 task {task_id} (HTTP {p_code}, url={poll_url}): "
                f"{p_body.decode('utf-8', errors='replace')[:800]}",
                file=sys.stderr,
            )
            return 1
        p_data = json.loads(p_body.decode("utf-8"))
        status = str(_extract_first(p_data, [("status",), ("state",), ("data", "status")]) or "").lower()
        if status in ("succeeded", "completed", "success", "done"):
            (audit_dir / f"result_{out.stem}.json").write_text(json.dumps(p_data, ensure_ascii=False, indent=2), encoding="utf-8")
            dl_url = _extract_video_url(p_data)
            if not dl_url:
                print(f"Error: task {task_id} succeeded without video URL: {p_data}", file=sys.stderr)
                return 1
            _download_file(dl_url, out)
            print(f"Success! Generated video written to: {out} (task_id={task_id}, estimated ¥{est_cost:.2f})")
            return 0
        if status in ("failed", "canceled", "cancelled", "error"):
            (audit_dir / f"result_{out.stem}.json").write_text(json.dumps(p_data, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Error: MAGI-2 task {task_id} ended with status={status}: {p_data}", file=sys.stderr)
            return 1

    print(f"Error: timed out polling MAGI-2 task {task_id}", file=sys.stderr)
    return 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="magi2_tool.py",
        description="Universal zero-dependency multi-provider CLI for video motion replication (Python 3 stdlib + ffmpeg).",
    )
    p.add_argument("--env-file", default=None, help="Optional .env path (default: env > ./.env > ~/.config/video-motion-replicate/.env)")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_doc = sub.add_parser("doctor", help="Check OS/tools/configured providers & recommend depth route")
    p_doc.add_argument("-o", "--output", default=None, help="Write JSON report to file")
    p_doc.set_defaults(func=cmd_doctor)

    p_set = sub.add_parser("setup", help="Save provider API keys & defaults into user config (.env)")
    p_set.add_argument("--default-provider", choices=["magi2", "seedance", "kling-fal"], default=None)
    p_set.add_argument("--magi2-key", default=None)
    p_set.add_argument("--magi2-mode", choices=["sandai-native", "custom-ref", "aggregator"], default=None)
    p_set.add_argument("--magi2-base-url", default=None)
    p_set.add_argument("--magi2-model", default=None)
    p_set.add_argument("--ark-key", default=None, help="Volcengine Ark API Key for Seedance")
    p_set.add_argument("--seedance-model", default=None)
    p_set.add_argument("--fal-key", default=None, help="fal.ai Key for Cloud Depth and/or Kling Motion Control")
    p_set.add_argument("--hf-endpoint", default=None, help="Optional Hugging Face mirror (e.g. https://hf-mirror.com)")
    p_set.set_defaults(func=cmd_setup)

    p_pr = sub.add_parser("probe", help="Inspect video & character orientation/segments/cost")
    p_pr.add_argument("--video", required=True)
    p_pr.add_argument("--character", default=None)
    p_pr.add_argument("--max-segment", type=int, default=30)
    p_pr.add_argument("-o", "--output", default=None)
    p_pr.set_defaults(func=cmd_probe)

    p_tr = sub.add_parser("trim", help="Trim video segment cleanly")
    p_tr.add_argument("-i", "--input", required=True)
    p_tr.add_argument("-o", "--output", required=True)
    p_tr.add_argument("--start", type=float, default=0.0)
    p_tr.add_argument("--duration", type=float, default=None)
    p_tr.add_argument("--strip-audio", action="store_true")
    p_tr.set_defaults(func=cmd_trim)

    p_seg = sub.add_parser("segments", help="Compute balanced 4-30s segments")
    p_seg.add_argument("--video", required=True)
    p_seg.add_argument("--max-segment", type=int, default=30)
    p_seg.add_argument("-o", "--output", default=None)
    p_seg.set_defaults(func=cmd_segments)

    p_cat = sub.add_parser("concat", help="Concatenate multiple generated MP4 segments")
    p_cat.add_argument("-i", "--inputs", nargs="+", required=True)
    p_cat.add_argument("-o", "--output", required=True)
    p_cat.set_defaults(func=cmd_concat)

    p_mux = sub.add_parser("mux-audio", help="Mux original BGM audio onto generated video")
    p_mux.add_argument("--video", required=True)
    p_mux.add_argument("--audio-source", required=True)
    p_mux.add_argument("--start", type=float, default=0.0)
    p_mux.add_argument("-o", "--output", required=True)
    p_mux.set_defaults(func=cmd_mux_audio)

    p_fr = sub.add_parser("frames", help="Generate synchronized contact sheet PNG via pure ffmpeg")
    p_fr.add_argument("--source", default=None)
    p_fr.add_argument("--depth", default=None)
    p_fr.add_argument("--generated", default=None)
    p_fr.add_argument("--frames", type=int, default=8)
    p_fr.add_argument("--tile-width", type=int, default=260)
    p_fr.add_argument("-o", "--output", required=True)
    p_fr.set_defaults(func=cmd_frames)

    p_dc = sub.add_parser("depth-cloud", help="Cloud depth video via fal-ai/depth-anything-video (zero local GPU)")
    p_dc.add_argument("-i", "--input", required=True, help="Local video path or public URL")
    p_dc.add_argument("-o", "--output", required=True, help="Output depth MP4 path")
    p_dc.add_argument("--model", choices=["VDA-Small", "VDA-Base", "VDA-Large"], default="VDA-Large")
    p_dc.add_argument("--colormap", choices=["grayscale", "turbo", "inferno", "magma", "viridis"], default="grayscale")
    p_dc.add_argument("--resolution", choices=["auto", "360p", "480p", "720p", "1080p"], default="auto")
    p_dc.add_argument("--poll-interval", type=float, default=5.0)
    p_dc.add_argument("--max-wait", type=float, default=900.0)
    p_dc.add_argument("--dry-run", action="store_true")
    p_dc.set_defaults(func=cmd_depth_cloud)

    p_gen = sub.add_parser("generate", help="Call video generation API (magi2 / seedance / kling-fal)")
    p_gen.add_argument("--provider", choices=["magi2", "seedance", "kling-fal"], default=None, help="Video model provider")
    p_gen.add_argument("--depth-video", default=None, help="Depth video path or URL")
    p_gen.add_argument("--direct-video", default=None, help="Raw RGB reference video (native for kling-fal/seedance; fallback for magi2)")
    p_gen.add_argument("--character", required=True, help="Character image path or URL")
    p_gen.add_argument("--scene", default=None, help="Optional scene image path or URL")
    p_gen.add_argument("--prompt", required=True)
    p_gen.add_argument("-o", "--output", required=True)
    p_gen.add_argument("--duration", type=int, default=None, help="4..30 integer seconds")
    p_gen.add_argument("--resolution", default="1080p")
    p_gen.add_argument("--aspect-ratio", default=None)
    p_gen.add_argument("--no-audio", action="store_true")
    p_gen.add_argument("--seed", type=int, default=None)
    p_gen.add_argument("--api-mode", choices=["sandai-native", "custom-ref", "aggregator"], default=None)
    p_gen.add_argument("--api-base-url", default=None)
    p_gen.add_argument("--model", default=None)
    p_gen.add_argument("--kling-variant", choices=["v3-pro", "v2.6-std"], default=None)
    p_gen.add_argument("--character-orientation", choices=["video", "image"], default="video", help="Kling Motion Control orientation (video=up to 30s, image=up to 10s)")
    p_gen.add_argument("--poll-interval", type=float, default=10.0)
    p_gen.add_argument("--max-wait", type=float, default=1800.0)
    p_gen.add_argument("--dry-run", action="store_true")
    p_gen.add_argument("-y", "--yes", action="store_true")
    p_gen.set_defaults(func=cmd_generate)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
