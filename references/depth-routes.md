# 动作捕捉 / 深度视频六级自适应路由指南（普通 Windows 核显本也有解）

普通 Windows 笔记本通常没有 NVIDIA 独显、也不想折腾 2.5 GB 的 PyTorch 环境。Agent 运行 `doctor` 后，结合用户选择的视频生成模型，按以下 **6 级无缝路由**自动选最省心方案：

---

## 路由总览

| 优先级 | 路由 | 适用设备 / 条件 | 核心优势 |
| :--- | :--- | :--- | :--- |
| **Route 0** | **原生免深度图模型（一步到位）** | 用户选了 **可灵 `kling-fal`**、**豆包 `seedance`** 或 **即梦网页动作模仿** | **根本不需要生成深度视频**！直接传原参考视频 + 角色图即可迁移运动 |
| **Route A** | 复用已有深度视频 | 用户已有深度视频（如即梦 / ComfyUI 导出） | 零等待，校验预览后直接进生成 |
| **Route B** | **云端深度 API（无显卡全自动）** | 配置了 `FAL_KEY` | `depth-cloud` 直调 `fal-ai/depth-anything-video`（`VDA-Large` + `grayscale`），零本地安装 |
| **Route C** | **本地 GPU/MPS 深度提取（免费）** | Apple Silicon Mac（MPS）或 NVIDIA 独显电脑（CUDA）+ `uv` | `uv run scripts/depth_local.py`，支持 `small`/`base`/`large`，免费且快 |
| **Route C-Lite** | **普通 Windows 纯 CPU 轻量 ONNX（免费免独显）** | **无独显普通 Windows/Mac/Linux 笔记本** + `uv` | `uv run scripts/depth_onnx.py`，仅需 ~15MB `onnxruntime` + ~25MB `int8` 模型，**免装 PyTorch/CUDA**，5 秒短片纯 CPU 约 15–40 秒本地出片！ |
| **Route D** | **网页工具导出深度图（免装任何依赖）** | 既没独显、也没装 `uv`、也没 `FAL_KEY` | 用国内**即梦（Dreamina）深度动作捕捉**或 **RunningHub 云端 ComfyUI** 免费导出黑白深度视频发给 Agent |
| **Route E** | **MAGI-2 原视频直出降级（应急）** | 用 MAGI-2 但彻底无法获取深度图（**须先告知串色风险并获确认**） | `--direct-video` 直接传原视频，先花 ¥2.50 试跑 5 秒检验是否串色 |

---

## 普通 Windows 电脑实操速查

### 1. 零显卡免费本地跑深度视频（Route C-Lite：`depth_onnx.py`）
只需装一次 `uv`（PowerShell 运行 `winget install astral-sh.uv` 后重开终端），无需显卡驱动、无需 PyTorch：

```powershell
# 国内推荐先设镜像（脚本会自动禁用不兼容的 hf-xet）
$env:HF_ENDPOINT="https://hf-mirror.com"

# 普通 CPU 笔记本直接跑 5 秒测试片（int8 仅 ~25MB，速度最快；老旧 CPU 可加 --target-fps 15）
uv run scripts/depth_onnx.py -i clip5s.mp4 -o depth.mp4 --precision int8
```
- 如果 CPU 性能较弱，加 `--target-fps 15 --long-edge 392` 可再提速 2–3 倍，5 秒片段十几秒就能出完。
- 如追求更细腻的边缘轮廓，可切 `--precision fp32`（约 99 MB）。

### 2. 连 `uv` 也不想装？直接选这两条零安装路线
- **路线 1（最推荐）**：视频生成模型直接选 **可灵 Motion Control（`--provider kling-fal`）**、**豆包 Seedance（`--provider seedance`）** 或 **即梦网页版动作模仿**——原生免深度图，跳过深度提取步骤。
- **路线 2（配 MAGI-2）**：用网页版**即梦「深度动作捕捉」**上传裁好的 5 秒片段，下载黑白深度视频交回给 Agent，直接走 MAGI-2 生成。
