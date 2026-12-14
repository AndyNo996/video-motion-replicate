# MAGI-2 与云端深度 API 规范速查

## 1. 跨设备配置发现顺序（零硬编码路径）

`scripts/magi2_tool.py` 按以下优先级自动加载配置（前者覆盖后者）：
1. 当前进程环境变量（`MAGI2_API_KEY`、`FAL_KEY`、`MAGI2_API_BASE_URL` 等）
2. 命令行显式传入 `--env-file <path>` 或环境变量 `MOTION_REPLICATE_ENV_FILE`
3. 当前工作目录 `./.env`
4. 用户全局配置文件 `~/.config/video-motion-replicate/.env`

> 安全约束：切勿将真实 API Key 写入 Skill 目录或提交至 Git。

## 2. MAGI-2 中国版官方原生接口（默认 `sandai-native`）

- **Base URL**：`https://api.sandai.cn`
- **认证**：`Authorization: Bearer <MAGI2_API_KEY>`
- **模型**：`magi-2`
- **规格**：1080p（`21:9` / `16:9` / `4:3` / `1:1` / `3:4` / `9:16`），25 fps，单段 **4–30 整数秒**
- **参考计费**：标准实时接口约 **0.5 元/秒**（5 秒试跑约 ¥2.50，30 秒约 ¥15.00）

### 原生三步流程
1. `POST /v1/assets`（`multipart/form-data`，字段 `file`）→ 返回 `{"id": "..."}`
2. `POST /v2/generations`：
   ```json
   {
     "model": "magi-2",
     "parts": [
       {"type": "text", "text": "提示词"},
       {"type": "reference_video", "video": {"assetId": "<视频id>"}},
       {"type": "reference_image", "image": {"assetId": "<角色图id>"}}
     ],
     "duration": 5,
     "aspectRatio": "9:16",
     "resolution": "1080p",
     "generateAudio": false
   }
   ```
3. `GET /v2/generations/{id}` 轮询状态：
   - 进行中：`queued`、`processing`
   - 完成：`succeeded`（下载 `output.videoUrl`，签名链接约 60 分钟有效）
   - 终止：`failed`、`canceled`

### 其他协议模式（`MAGI2_API_MODE` 或 `--api-mode`）
- `custom-ref`：自定义/内部网关，请求体为 `ref: [{"type": "video", ...}, {"type": "image", ...}]`
- `aggregator`：第三方聚合平台，使用 `reference_videos` / `reference_images`

## 3. 云端深度 API（`fal-ai/depth-anything-video`）

- **队列端点**：`POST https://queue.fal.run/fal-ai/depth-anything-video`
- **认证**：`Authorization: Key <FAL_KEY>`
- **本地视频上传**：先调 `POST https://rest.alpha.fal.ai/storage/upload/initiate` 获取预签名 `upload_url` 与 `file_url` 并 `PUT` 上传（小文件自动支持 base64 data URI 回退）
- **核心参数**：`model`（`VDA-Small` / `VDA-Base` / `VDA-Large`）、`colormap: "grayscale"`、`resolution: "auto"`

## 4. 限流与重试规范

- **跨进程最小请求间隔**：`fcntl.flock`（Unix/macOS）+ `time.monotonic()` 保证全局 ≥1.0s 间隔，避免多子 Agent 并发触发频控。
- **轮询频率**：MAGI-2 单任务默认 10 秒/次（多并发设 `--poll-interval 20`）；fal.ai 深度队列默认 5 秒/次。
- **429 / 5xx 退避**：最多 5 次，优先遵循 `Retry-After` 头，否则带随机抖动指数退避并输出进度到 stderr；耗尽后抛出 `RateLimitError`。

## 5. 常见报错速查

| 现象 | 原因 | 处理方式 |
| :--- | :--- | :--- |
| `HTTP 401 / 403` | Key 无效、过期或账户余额不足 | 检查 `MAGI2_API_KEY` / `FAL_KEY` 与余额 |
| `HTTP 400` | `duration` 超出 4–30 整数或视频编码不兼容 | 用 `trim` 转标准 H.264 `yuv420p` MP4 |
| `RateLimitError` / `429` | 并发过高或轮询过快 | 降低并发并把 `--poll-interval` 调至 20s |
| `status=failed` | 审核未通过或服务端瞬时异常 | 检查 `api_logs/result_*.json` 中 `error` 字段并向用户汇报 |
| 成品比原视频长 0.1–0.3s | 25fps 整秒帧边界微差 | 用 `mux-audio`（内部 `-shortest` 自动对齐原音轨时长） |
