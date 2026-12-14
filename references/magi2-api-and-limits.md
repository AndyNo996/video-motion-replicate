# 多视频模型 API 规范、开户入口与限流速查

## 1. 跨平台配置发现顺序与一键保存

`scripts/magi2_tool.py` 自动按以下优先级读取配置（前者覆盖后者）：
1. 进程环境变量（`MAGI2_API_KEY`、`ARK_API_KEY`、`FAL_KEY` 等）
2. 命令行 `--env-file <path>` 或环境变量 `MOTION_REPLICATE_ENV_FILE`
3. 当前工作目录 `./.env`
4. 用户全局配置文件：
   - macOS / Linux：`~/.config/video-motion-replicate/.env`
   - Windows：`%USERPROFILE%\.config\video-motion-replicate\.env`

**新手免手改文件**：用户把 Key 发在聊天框里后，Agent 直接调用 `setup` 自动落盘（文件权限自动设为 `600`）：
```bash
# Windows 用 python（或 py -3），macOS/Linux 用 python3
python scripts/magi2_tool.py setup --default-provider magi2 --magi2-key "你的KEY"
```

---

## 2. 支持的 4 类视频生成后端对比

| `--provider` | 平台与模型 | 获取 Key 入口 | 是否需要深度视频 | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **`magi2`** | **MAGI-2 中国版官方**（`https://api.sandai.cn`，模型 `magi-2`） | `https://www.sandai.cn` | **强烈推荐**（也支持 `--direct-video` 降级） | 1080p、4–30s、约 ¥0.5/秒，角色/配饰/多主体分身一致性极强；支持 `sandai-native` / `custom-ref` / `aggregator` 三种协议 |
| **`seedance`** | **火山引擎方舟 · 豆包 Seedance 2.5 / 2.0**（`ark.cn-beijing.volces.com/api/v3`） | `https://console.volcengine.com/ark` | **可选**（支持直接传原视频或深度视频） | 国内企业级稳定性好，原生多模态视频/图像参考（环境变量 `ARK_API_KEY`、`SEEDANCE_MODEL`） |
| **`kling-fal`** | **可灵 Kling v3 Pro / v2.6 Motion Control**（via `fal.ai`） | `https://fal.ai/dashboard/keys` | **不需要**（原生动作迁移） | 无本地显卡 Windows 电脑首选之一：一个 `FAL_KEY` 既能跑云端深度也能直跑可灵动作迁移；`character_orientation=video` 最长支持 30s |
| **`web-manual`** | **零 API 网页端协作**（即梦 / 可灵 / MAGI 官网） | 浏览器直接登录 | 视网页平台而定（即梦动作模仿免深度图） | 零 API 门槛：Agent 看视频写词 + 裁片段 + 去角标水印，用户网页出片后交回 Agent 回填 BGM 并抽帧质检 |

---

## 3. 各平台核心请求结构

### A. MAGI-2 中国版官方（`sandai-native`）
1. `POST https://api.sandai.cn/v1/assets`（`multipart/form-data`，字段 `file`）→ 返回 `{"id": "..."}`
2. `POST https://api.sandai.cn/v2/generations`：`model: "magi-2"`, `parts: [text, reference_video, reference_image...]`, `duration: 4..30`, `aspectRatio`, `resolution: "1080p"`, `generateAudio`
3. `GET https://api.sandai.cn/v2/generations/{id}` 轮询直到 `succeeded`，下载 `output.videoUrl`

### B. 火山引擎方舟 · Seedance（`--provider seedance`）
1. `POST https://ark.cn-beijing.volces.com/api/v3/contents/generations/tasks`：`model: "doubao-seedance-2-5-260628"`, `content: [text, video_url, image_url(role=reference_image)]`, `duration`, `ratio`, `resolution`, `generate_audio`
2. `GET .../contents/generations/tasks/{id}` 轮询直到 `succeeded`，下载 `content.video_url`

### C. 可灵 Kling Motion Control via Fal（`--provider kling-fal`）
1. `POST https://queue.fal.run/fal-ai/kling-video/v3/pro/motion-control`（或 `v2.6/standard/motion-control`）：`video_url`, `image_url`, `prompt`, `character_orientation: "video"|"image"`（本地文件自动通过 `rest.alpha.fal.ai/storage/upload/initiate` 上传）
2. 轮询 `status_url` 至 `COMPLETED` 后读取 `response_url` 下载 `video.url`

### D. 云端深度视频 via Fal（`depth-cloud`）
- `POST https://queue.fal.run/fal-ai/depth-anything-video`：`video_url`, `model: "VDA-Large"`, `colormap: "grayscale"`, `resolution: "auto"`

---

## 4. 限流、重试与常见报错

- **跨进程速率锁**：`fcntl.flock`（Unix/macOS，Windows 安全降级）+ `time.monotonic()` 保证全局 ≥1.0s 最小请求间隔。
- **轮询间隔**：MAGI-2 / Seedance 默认 **10 秒**（多并发改 `--poll-interval 20`）；Fal 队列默认 **5 秒**。
- **自动重试**：HTTP `429 / 502 / 503 / 504` 自动遵循 `Retry-After` 或抖动指数退避（最多 5 次）并在 stderr 打印日志；耗尽后抛出 `RateLimitError`。
- **常见报错**：
  - `401 / 403`：Key 无效、未开通对应模型权限或余额不足；
  - `400`：时长超出平台限制（MAGI-2 必须 4–30 整数秒）或视频编码非标准 H.264 `yuv420p`；
  - 成品时长微差 0.1–0.3s：`mux-audio` 内置 `-shortest` 自动对齐原 BGM 音轨时长。
