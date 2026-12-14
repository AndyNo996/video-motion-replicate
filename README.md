# Video Motion Replicate — 视频动作复刻通用 Agent Skill

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](#cli-常用命令速查)
[![OS](https://img.shields.io/badge/OS-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)](#普通-windows-电脑--零-api-新手-3-分钟上手)
[![Agent Skill](https://img.shields.io/badge/Agent-Universal%20Skill-orange.svg)](#快速安装)

> **一句话介绍**：把任意一段参考视频里的**人物/宠物动作、运镜和卡点节奏**，一键复刻到你的**新角色 / 新场景**上，输出 1080p 成品视频并保留原视频 BGM。
>
> **为什么适合所有人**：跨 **Windows / macOS / Linux**，兼容主流 AI Agent（Antigravity / Claude Code / Codex / Gemini CLI / OpenCode）；**哪怕你是普通无独显 Windows 笔记本、且还没买任何 API Key**，安装后直接跟 Agent 说话就能一步步带你选模型、跑通动作复刻。

### 5 秒看懂 4 个核心问题
- **支持哪些视频生成模型？** **不限模型！** 你手头有哪家视频模型的 API Key，直接告诉 Agent 并把 Key（及接口说明，如有）发给它，Agent 会自动帮你对接并套用整套流水线；同时已内置开箱直连模板（**MAGI-2 中国版** / **火山引擎豆包 Seedance** / **可灵 Kling** / **自定义网关**），完全没 API 也能走**网页端协作**。
- **普通 Windows 电脑没有显卡、不能生成深度视频怎么办？** 内置 6 级自适应路由：可用仅 27MB 的纯 CPU 轻量 ONNX 模型免费本地出深度图，也可直选免深度图模型（可灵 / Seedance / 即梦网页），或走 `fal.ai` 云端深度 API。
- **会不会一上来就花很多钱？** 默认执行**严格省费模式**：先裁 **5 秒短片段试跑**（MAGI-2 约 ¥2.50）并输出三轨同步抽帧质检图，确认满意后再跑全片；超过 30 秒自动均匀分段拼接。
- **提示词不会写怎么办？** Agent 会自动抽帧看完原视频与角色图，按精确切镜节奏与角色配饰特征自动帮你写提示词。

---

## 核心特性

- **不限视频生成模型（有 Key 就能接）**：不必被固定平台绑死——只要你告诉 Agent 想用哪家视频模型并把 API Key 发给它，Agent 会自动保存配置、按该平台接口接入并走完后续 BGM 回填与质检闭环；同时内置了开箱即用的直连适配器：
  - **`magi2`**：MAGI-2 中国版官方（`https://api.sandai.cn`，1080p、4–30s、约 ¥0.5/秒，角色/配饰/多主体一致性极强）及自定义 `ref` / 聚合网关；
  - **`seedance`**：火山引擎方舟 · 豆包 Seedance 2.5 / 2.0（国内企业级稳定，支持原视频或深度视频）；
  - **`kling-fal`**：可灵 Kling v3 Pro / v2.6 Motion Control（via `fal.ai`，**原生免深度图**，直接传原视频 + 角色图迁移运动）；
  - **任意其他平台 / 模型**（如 Vidu、海螺、Runway、Veo、Wan、公司内部中转站）：直接告知 Agent 平台与 Key 即可现场接入；
  - **`web-manual`（零 API 网页端协作）**：暂时不想买任何 API 也能用——Agent 帮你看视频出词、裁 5 秒片段、清角标水印，你拖进即梦/可灵网页版生成后交回 Agent 合成原 BGM 并抽帧质检。
- **普通 Windows 电脑没有显卡 / 没有深度视频功能？4 种无缝解法**：
  1. **轻量纯 CPU 本地 ONNX 提取（[scripts/depth_onnx.py](scripts/depth_onnx.py)）**：**无需 NVIDIA 独显、无需装 2.5GB PyTorch！** 只需 ~15MB `onnxruntime` + ~25MB `int8` 模型，普通 Windows 笔记本 CPU 免费本地生成黑白深度视频；
  2. **原生免深度图模型**：选可灵 `kling-fal`、豆包 `seedance` 或即梦网页动作模仿，直接跳过深度图步骤；
  3. **云端深度 API（`depth-cloud`）**：配 `FAL_KEY` 直调 `fal-ai/depth-anything-video`（CVPR 2025 `VDA-Large`），本机零算力占用；
  4. **即梦网页导深度图 / MAGI-2 原视频直出降级**。
- **核心 CLI 零第三方依赖**：[scripts/magi2_tool.py](scripts/magi2_tool.py) 仅依赖 Python 3 标准库 + `ffmpeg`/`ffprobe`（连三轨同步抽帧质检图都是纯 `ffmpeg` 实现），跨 Windows / macOS / Linux 开箱运行。
- **省费与稳定优先**：默认先跑 **5 秒测试片** 抽帧质检再跑全长；超过 30 秒自动均匀分段（避开 <4 秒无效尾段）并无缝拼接；内置跨进程文件锁限流与 429/5xx 退避重试；内置 `setup` 命令跨平台安全存 Key。

---

## 快速安装

兼容 **Antigravity、Claude Code、Codex、Gemini CLI、OpenCode** 等主流 AI Agent。

```bash
# 方式一：一键安装（推荐）
npx skills add AndyNo996/video-motion-replicate

# 方式二：git clone 到对应 Agent 的全局 Skills 目录
# Antigravity / Codex（macOS/Linux）
git clone https://github.com/AndyNo996/video-motion-replicate.git ~/.agents/skills/video-motion-replicate

# Windows PowerShell（Antigravity / Codex）
git clone https://github.com/AndyNo996/video-motion-replicate.git "$env:USERPROFILE\.agents\skills\video-motion-replicate"

# Claude Code
git clone https://github.com/AndyNo996/video-motion-replicate.git ~/.claude/skills/video-motion-replicate
```

---

## 普通 Windows 电脑 / 零 API 新手 3 分钟上手

如果你只有一台普通 Windows 笔记本，且还没装工具、没买 API：

1. **安装基础工具（只需一次，PowerShell 执行后重开终端）**：
   ```powershell
   winget install Python.Python.3.12
   winget install Gyan.FFmpeg
   # 可选：想在普通 Windows CPU 上免费本地提取深度视频时再装这一行
   winget install astral-sh.uv
   ```
2. **直接找 Agent 开口**：安装完本 Skill 后，在任意新对话直接说：
   > 「我想用 `video-motion-replicate` 复刻一段视频动作」
3. **按 Agent 提示二选一**：
   - **想全自动 API 出片**：选你喜欢的平台（如 MAGI-2 `sandai.cn`、火山方舟 `console.volcengine.com/ark` 或 `fal.ai`），拿到 Key 后直接发在对话框里，Agent 会调用 `setup` 自动安全保存到 `%USERPROFILE%\.config\video-motion-replicate\.env`（你不用手写配置文件）；
   - **暂时不想买 API**：直接选「**零 API 网页端协作**」，Agent 依然会帮你抽帧写好精准提示词、去角标水印、裁好短片，等你从即梦/可灵网页版导出视频后，再帮你把原视频 BGM 合回去并出质检图。
4. **发素材开跑**：把**原参考视频 + 新角色图**（可选场景图）拖进聊天框，其余交给 Agent！

---

## CLI 常用命令速查

> Windows 请使用 `python`（或 `py -3`），macOS / Linux 使用 `python3`。

```bash
# 1. 环境自检（自动识别系统、缺失软件安装指令、已配置平台与推荐深度路由）
python scripts/magi2_tool.py doctor

# 2. 跨平台一键保存 API Key（自动写入用户级 .env，权限 600）
python scripts/magi2_tool.py setup --default-provider magi2 --magi2-key "你的MAGI2_KEY"
# 也可同时配火山方舟或 fal.ai：
python scripts/magi2_tool.py setup --ark-key "你的ARK_KEY" --fal-key "你的FAL_KEY" --hf-endpoint "https://hf-mirror.com"

# 3. 探测原视频、角色图构图兼容性与全片分段/费用估算
python scripts/magi2_tool.py probe --video source.mp4 --character character.jpg

# 4. 裁切 5 秒短片段试跑
python scripts/magi2_tool.py trim -i source.mp4 -o clip5s.mp4 --start 0 --duration 5

# 5a. 深度视频提取 —— 普通无独显 Windows 纯 CPU 免费本地版（ONNX int8 ~25MB，免 PyTorch）
uv run scripts/depth_onnx.py -i clip5s.mp4 -o depth.mp4 --precision int8

# 5b. 深度视频提取 —— Apple MPS / NVIDIA 独显本地版
uv run scripts/depth_local.py -i clip5s.mp4 -o depth.mp4 --model-size small

# 5c. 深度视频提取 —— 零本地模型云端 API 版（fal-ai/depth-anything-video）
python scripts/magi2_tool.py depth-cloud -i clip5s.mp4 -o depth.mp4 --model VDA-Large --colormap grayscale

# 6a. 调用 MAGI-2 生成（先 --dry-run 零扣费预览，确认后去掉 --dry-run）
python scripts/magi2_tool.py generate --provider magi2 \
  --depth-video depth.mp4 --character character.jpg \
  --prompt "严格逐帧对齐深度参考视频的动作与切镜节奏..." \
  --duration 5 --aspect-ratio 9:16 --resolution 1080p --no-audio --dry-run -o gen.mp4

# 6b. 调用可灵 Kling Motion Control（原生免深度图，直接传原视频）
python scripts/magi2_tool.py generate --provider kling-fal \
  --direct-video clip5s.mp4 --character character.jpg \
  --prompt "描述画面与角色..." --dry-run -o gen.mp4

# 6c. 调用火山引擎豆包 Seedance 2.5（支持传原视频或深度视频）
python scripts/magi2_tool.py generate --provider seedance \
  --direct-video clip5s.mp4 --character character.jpg \
  --prompt "描述画面与角色..." --duration 5 --aspect-ratio 9:16 --no-audio --dry-run -o gen.mp4

# 7. 无损回填原视频 BGM + 生成三轨同步质检拼图
python scripts/magi2_tool.py mux-audio --video gen.mp4 --audio-source clip5s.mp4 -o final.mp4
python scripts/magi2_tool.py frames --source clip5s.mp4 --depth depth.mp4 --generated final.mp4 --frames 8 -o inspection.png
```

---

## 目录结构

```text
video-motion-replicate/
├── SKILL.md                         # Agent Skill 主指令（开箱体检、多模型选择、6级深度路由、质检门禁）
├── scripts/
│   ├── magi2_tool.py                # 纯 Python 标准库核心 CLI（doctor/setup/probe/depth-cloud/多模型 generate/纯 ffmpeg 拼图）
│   ├── depth_onnx.py                # PEP 723 轻量纯 CPU ONNX 深度提取（普通 Windows 核显本免 PyTorch/GPU）
│   ├── depth_local.py               # PEP 723 GPU/MPS PyTorch 深度提取（small/base/large）
│   └── clean_watermark.py           # PEP 723 参考图角标水印无痕修复
├── references/
│   ├── depth-routes.md              # 6 级动作/深度捕捉自适应路由指南
│   ├── magi2-api-and-limits.md      # 多平台 API 规范、开户入口与限流速查
│   └── prompt-playbook.md           # 看视频写提示词模板与实测避坑清单
├── tests/
│   └── test_magi2_tool.py           # 零第三方依赖单元测试（python -m unittest）
├── .env.example                     # 多平台环境变量模板
└── LICENSE                          # MIT License
```

## 运行测试

```bash
python -m unittest discover -s tests -v
```

---

## English Summary

**`video-motion-replicate`** is a portable, cross-OS (Windows / macOS / Linux) AI Agent Skill for video motion replication with **multi-provider routing** (`magi2`, Volcengine `seedance`, `kling-fal` Motion Control, custom gateways, or zero-API `web-manual` handoff) and **6-tier adaptive depth/motion extraction**—including a lightweight CPU-only ONNX extractor (`scripts/depth_onnx.py`, no GPU or PyTorch needed) for ordinary Windows laptops.

## License

[MIT](LICENSE)
