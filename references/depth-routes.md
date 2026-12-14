# 第一步「深度视频」五级自适应路由指南（无本地模型也能用）

不同设备（Mac / Windows / Linux 轻量服务器 / 云容器）和不同 Agent 环境算力差异很大。Agent 运行 `python3 <SKILL_DIR>/scripts/magi2_tool.py doctor` 后，按以下 5 级决策树选择最优方案：

---

## 决策总览

| 优先级 | 路由 | 触发条件 | 优缺点与说明 |
| :--- | :--- | :--- | :--- |
| **Route A** | 复用已有深度视频 | 用户已提供 `--depth-video`（如即梦 / ComfyUI 导出） | 零额外等待，直接校验预览后进第二步 |
| **Route B** | **云端深度 API（无本地模型首选）** | 未提供深度视频、机器无本地 GPU/不想下权重，且已配 `FAL_KEY` | 调用 `fal-ai/depth-anything-video`（CVPR 2025 `VDA-Large` + `grayscale`），零本地安装、时序一致性极强 |
| **Route C** | **本地开源深度提取（免费）** | 机器具备 Apple Silicon MPS 或 NVIDIA CUDA（或短片段 CPU）且有 `uv` | `uv run scripts/depth_local.py` 自动拉起隔离依赖并跑 `Depth-Anything-V2`；免费、纯本地 |
| **Route D** | **网页工具协同（无 GPU 且无 `FAL_KEY`）** | 既无本地 GPU/uv，又没有配置 `FAL_KEY` | 用**即梦（Dreamina）深度动作捕捉**或 **RunningHub 云端 ComfyUI** 生成黑白深度视频，导出后回到 Route A |
| **Route E** | **MAGI-2 原视频直出降级（应急）** | 无法走 A–D 且用户急需出片，**必须先告知风险并获确认** | 用 `--direct-video <source_clip.mp4>` 直接传入原视频给 MAGI-2，靠强 Prompt 剥离原角色与背景 |

---

## 各路由操作细节

### Route B：云端深度视频（`fal-ai/depth-anything-video`）
适合任何无 GPU 的轻量笔记本、云端 Sandbox、Docker 容器或不想下载数百 MB 模型的机器：
1. 在 `~/.config/video-motion-replicate/.env` 或环境变量中配置 `FAL_KEY=你的fal密钥`。
2. 执行（支持本地视频自动上传至 fal 存储或直接传公网 URL）：
   ```bash
   python3 <SKILL_DIR>/scripts/magi2_tool.py depth-cloud \
     -i source_clip.mp4 \
     -o depth.mp4 \
     --model VDA-Large \
     --colormap grayscale
   ```
3. 国内访问若超时，或不想开通海外账户，切到 **Route C（有算力）** 或 **Route D（即梦 / RunningHub）**。

### Route C：本地自动提取（`scripts/depth_local.py`）
适合 Apple Silicon Mac（MPS）、NVIDIA 显卡电脑（CUDA），或仅需处理 5 秒短片段的 CPU 机器：
```bash
# 国内网络建议设置镜像（脚本会自动关闭不兼容的 hf-xet）
export HF_ENDPOINT=https://hf-mirror.com

uv run <SKILL_DIR>/scripts/depth_local.py \
  -i source_clip.mp4 \
  -o depth.mp4 \
  --model-size small
```
- 档位建议：`small`（99MB，最快，宠物/大轮廓足够）；`base`（390MB，平衡）；`large`（1.3GB，真人手部与多人遮挡最锐利）。
- 若已下载缓存权重，可加 `HF_HUB_OFFLINE=1` 全离线运行。

### Route D：国内网页端工具协同（零本地模型、免海外 Key）
1. **即梦（Dreamina）深度动作捕捉**：上传原参考视频（或裁好的测试段），导出黑白深度视频后交给 Agent，直接走 Route A。
2. **RunningHub 云端 ComfyUI**：选用带 `Depth Anything V2 / Video Depth Anything` 节点的云端工作流，输出黑白深度 MP4 后交给 Agent。
3. 如果当前 Agent 带有内置浏览器能力且用户同意，可在用户完成登录后协助上传与下载。

### Route E：零深度图直出降级（`--direct-video`）
当设备既无本地算力也无深度工具时，MAGI-2 的 `reference_video` 原生也能直接接收彩色原视频：
- **必须先向用户说明风险**：原视频中旧人物的发色/纹路/服装或背景元素有可能轻微“串色”到新成品里。
- **使用准则**：
  1. 先用 **5 秒测试片段**验证是否发生串色（仅 ¥2.50）；
  2. Prompt 首句明确写“**仅严格复刻参考视频的动作轨迹、运镜、景别与切镜节奏，彻底忽略并完全替换参考视频中的原有主体外貌、服饰/毛色与文字水印**，全部替换为参考图中的【目标角色】”；
  3. 仅在原视频与新角色**体型类别接近**（如猫换猫、人换人）且背景简单时效果最稳；跨物种或复杂背景仍强烈建议走 Route A–D。
