# Video Motion Replicate (`video-motion-replicate`)

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](#环境要求)
[![Agent Skill](https://img.shields.io/badge/Agent-Universal%20Skill-orange.svg)](#快速安装)

> **跨设备、跨平台、跨 Agent 通用的视频动作复刻 Skill**——给 Agent 一段参考视频 + 一张角色参考图（可选场景图），全自动完成 **抽帧看视频出提示词 → 五级自适应深度视频提取（有无本地 GPU 均可跑）→ 调用 MAGI-2 生成 1080p 成品（5 秒省费试跑 / 超 30 秒自动分段拼接）→ 无损回填原视频 BGM → 三轨同步抽帧质检**。

---

## 核心特性

- **100% 自包含 & 核心零第三方依赖**：[scripts/magi2_tool.py](scripts/magi2_tool.py) 仅依赖 Python 3 标准库 + `ffmpeg`/`ffprobe`，在 macOS / Linux / Windows / Docker 容器上无需 `pip install` 即可直接运行（连三轨同步抽帧对比图都是纯 `ffmpeg` 实现）。
- **无本地模型 / 无 GPU 也能用（5 级深度路由）**：启动时自动执行 `doctor` 探测设备能力，按环境智能路由：
  1. **Route A（已有深度图）**：直接复用外部导出（如即梦 / ComfyUI）的深度视频。
  2. **Route B（云端深度 API，无 GPU 首选）**：配置 `FAL_KEY` 即可零本地安装直调 `fal-ai/depth-anything-video`（CVPR 2025 `VDA-Large` + `grayscale`）。
  3. **Route C（本地免费提取）**：有 Apple Silicon MPS / NVIDIA CUDA（或短片段 CPU）+ `uv` 时，通过 PEP 723 自举脚本 [scripts/depth_local.py](scripts/depth_local.py) 自动跑 `Depth-Anything-V2`（含镜头硬切检测与防闪烁归一化）。
  4. **Route D（国内网页工具协同）**：引导/配合通过**即梦（Dreamina）深度动作捕捉**或 **RunningHub 云端 ComfyUI** 导出深度视频。
  5. **Route E（MAGI-2 原视频直出降级）**：应急场景下经用户确认后用 `--direct-video` 直接传原参考视频。
- **省费与稳定优先**：
  - 默认**先跑 5 秒测试片段**（约 ¥2.50）并输出三轨同步质检图，满意后再跑全长；
  - 超过 30 秒自动**均匀分段**（避免切出 <4 秒尾段被 MAGI-2 拒单）并自动拼接；
  - 支持 **MAGI-2 中国版官方原生接口**（`https://api.sandai.cn`）、自定义 `ref` 网关与第三方聚合平台；
  - 内置跨进程文件锁限流（`fcntl.flock` + `time.monotonic()`）与 HTTP 429/5xx 抖动指数退避重试。
- **卡点视频友好**：默认关闭模型伴音并自动用 `ffmpeg` 无损回填原视频 BGM 音轨；提供 [scripts/clean_watermark.py](scripts/clean_watermark.py) 自动无痕清理角色图边角平台水印。

---

## 快速安装

本仓库遵循通用 Agent Skill 目录规范，兼容 **Antigravity、Claude Code、Codex、Gemini CLI、OpenCode** 等主流 AI Agent。

### 方式一：使用 `npx skills` 一键安装（推荐）

```bash
npx skills add AndyNo996/video-motion-replicate
```

### 方式二：`git clone` 到对应 Agent 的全局 Skills 目录

```bash
# Antigravity / Codex 通用目录（推荐）
git clone https://github.com/AndyNo996/video-motion-replicate.git ~/.agents/skills/video-motion-replicate

# Claude Code
git clone https://github.com/AndyNo996/video-motion-replicate.git ~/.claude/skills/video-motion-replicate

# Gemini CLI
git clone https://github.com/AndyNo996/video-motion-replicate.git ~/.gemini/skills/video-motion-replicate
```

---

## 配置密钥

将 [.env.example](.env.example) 复制到全局配置目录（或当前工作目录的 `.env`），填入你的 API Key：

```bash
mkdir -p ~/.config/video-motion-replicate
cp ~/.agents/skills/video-motion-replicate/.env.example ~/.config/video-motion-replicate/.env
chmod 600 ~/.config/video-motion-replicate/.env
```

编辑 `~/.config/video-motion-replicate/.env`：

```dotenv
MAGI2_API_MODE=sandai-native
MAGI2_API_BASE_URL=https://api.sandai.cn
MAGI2_API_KEY=你的MAGI2_API_KEY
MAGI2_MODEL=magi-2

# 可选：无本地 GPU 时配置，启用 fal.ai 云端深度视频提取（Route B）
# FAL_KEY=你的FAL_KEY

# 可选：国内本地跑 Depth-Anything-V2 时启用镜像加速（Route C）
# HF_ENDPOINT=https://hf-mirror.com
```

配置加载优先级（高 → 低）：**环境变量** > `--env-file` > **当前目录 `./.env`** > **`~/.config/video-motion-replicate/.env`**。

---

## 使用方式

### 在 AI Agent 对话中直接调用
直接把**原参考视频**和**角色参考图**（及可选场景图）发给 Agent，说：
- 「用 `video-motion-replicate` 把这条视频的动作复刻到这张角色图上，先跑 5 秒看看效果」
- 「复刻这个视频动作，换成图里的新角色，场景保留原视频，保留原视频 BGM」

Agent 会自动执行：环境自检 → 抽帧看视频出提示词 → 选择最佳深度路由并抽帧验深度图 → 确认费用后调用 MAGI-2 → 回填 BGM → 输出三轨同步质检图并给出逐帧核查结论。

### 直接通过 CLI 调用（零依赖）

```bash
# 1. 环境与深度路由自检
python3 scripts/magi2_tool.py doctor

# 2. 探测原视频、角色图构图兼容性与全片分段/费用估算
python3 scripts/magi2_tool.py probe --video source.mp4 --character character.jpg

# 3. 裁切 5 秒短片段试跑
python3 scripts/magi2_tool.py trim -i source.mp4 -o clip5s.mp4 --start 0 --duration 5

# 4a. 提取深度视频（Route B：无本地 GPU，走 fal.ai 云端）
python3 scripts/magi2_tool.py depth-cloud -i clip5s.mp4 -o depth.mp4 --model VDA-Large --colormap grayscale

# 4b. 提取深度视频（Route C：有本地 MPS/CUDA/CPU + uv，完全免费）
uv run scripts/depth_local.py -i clip5s.mp4 -o depth.mp4 --model-size small

# 5. 提交 MAGI-2 生成（先 --dry-run 预览零扣费，确认后去掉 --dry-run）
python3 scripts/magi2_tool.py generate \
  --depth-video depth.mp4 \
  --character character.jpg \
  --prompt "严格逐帧对齐深度参考视频的动作与切镜节奏..." \
  --duration 5 --aspect-ratio 9:16 --resolution 1080p \
  --no-audio --dry-run -o generated_no_bgm.mp4

# 6. 无损回填原视频 BGM 并生成三轨同步质检图
python3 scripts/magi2_tool.py mux-audio --video generated_no_bgm.mp4 --audio-source clip5s.mp4 -o final.mp4
python3 scripts/magi2_tool.py frames --source clip5s.mp4 --depth depth.mp4 --generated final.mp4 --frames 8 -o inspection.png
```

---

## 环境要求

- **必需**：Python 3.10+、`ffmpeg`、`ffprobe`
- **可选**：`uv`（仅在走 Route C 本地深度提取或使用角标去水印脚本时需要，脚本内置 PEP 723 依赖自动按需拉起）

## 目录结构

```text
video-motion-replicate/
├── SKILL.md                         # Agent Skill 主指令（触发条件、工作流、质检门禁）
├── scripts/
│   ├── magi2_tool.py                # 纯 Python 标准库核心 CLI（含云端深度、MAGI-2、限流与纯 ffmpeg 拼图）
│   ├── depth_local.py               # PEP 723 自举本地 Depth-Anything-V2 提取脚本（MPS/CUDA/CPU）
│   └── clean_watermark.py           # PEP 723 自举参考图角标水印修复脚本
├── references/
│   ├── depth-routes.md              # 5 级自适应深度视频路由指南
│   ├── magi2-api-and-limits.md      # MAGI-2 & Fal API 规范、限流与报错速查
│   └── prompt-playbook.md           # 看视频写提示词模板与实测避坑清单
├── tests/
│   └── test_magi2_tool.py           # 零第三方依赖单元测试（python3 -m unittest）
├── .env.example                     # 环境变量配置模板
└── LICENSE                          # MIT License
```

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

---

## English Summary

**`video-motion-replicate`** is a portable, self-contained AI Agent Skill for transferring motion, choreography, and camera movement from a reference video onto a new character/scene via **MAGI-2 (1080p)**.

- **Zero pip dependencies for core CLI** (`scripts/magi2_tool.py` runs on pure Python 3 stdlib + `ffmpeg`).
- **Works with or without a local GPU** via a 5-tier adaptive Step-1 depth routing strategy: existing depth video → cloud `fal-ai/depth-anything-video` (`FAL_KEY`) → local `Depth-Anything-V2` via PEP 723 `uv run` → web tools (Jimeng / RunningHub) → direct-video fallback (`--direct-video`).
- **Cost & quality guards**: defaults to a 5-second test clip first, auto-splits >30s videos into balanced 4–30s chunks, losslessly muxes original BGM audio back, and generates pure-ffmpeg multi-track QA contact sheets.

## License

[MIT](LICENSE)
