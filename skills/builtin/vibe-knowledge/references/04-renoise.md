# 04 · 增强层：图、视频、音效

**Easel 移植版（第三次迭代）**：原 skill 的增强层走 Renoise 云端 MCP（Midjourney / GPT Image / Wan 3.0 / ElevenLabs，按积分计费）。
现在**不再自己发 HTTP 请求**，而是转调技能库里已有的两个官方技能：

| 用哪个技能 | 共享脚本 | 负责 |
|---|---|---|
| `ai-image-gen` | `<root>/skills/shared/scripts/ai_image.py` | 文生图 `text2img` / 图生图 `img2img` / 变体 |
| `ai-video-gen` | `<root>/skills/shared/scripts/ai_video.py` | 文生视频 `text2video` / 首帧驱动 `image2video` |

**好处**：换 provider 只改 `.env`，不动这份代码；`check` / `capabilities` / 输出路径校验全部继承官方实现。
本机当前 `.env` 指向自建服务（`IMG_BASE_URL=http://127.0.0.1:8190/v1`，模型 `qwen-image-2.1`；
`VIDEO_PROVIDER=openai-compatible`，模型 `minimax-h3`），也就是原来的 comfy_bridge 那条路——
但**调用链已经归到技能层**，以后换 dashscope / ark / kling 只是改配置。

`<root>/skills/builtin/vibe-knowledge/tools/gen_local.py` 保留成一个**薄壳**：CLI 不变（`list` / `image` / `video`），
内部把参数翻译成上面两个脚本的命令行。原 Renoise 的四步（`estimate_cost` → `create_tasks` → `wait_tasks` → `download_results`）
已经由技能层吸收成「一条命令跑完」。

> **本机实测（2026-12-06，RTX 5070 Ti 16GB）**
> - `qwen-image-2.1` 生图 **正常**：1376×768 一张约 110 秒，水墨/版画类画风质量好，`negative space` 能精确执行。
> - `minimax-h3` 生视频 **当前跑不通**：UNET 20GB + 文本编码器（qwen3vl-32b）15GB，16GB 卡必然要 offload，
>   而 ComfyUI 的 minimax 实现在 `model.py:742` 的 `torch.lerp(table[i0], …)` 处直接 `CUDA error: unknown error`
>   （时间步表被 offload 到 CPU、`pos` 还在 GPU 的实现问题）。腾到只剩 llama-server 后仍报同一错，**不是显存调参能解决的**。
> - 所以：**动态镜头默认走代码**（cine 的 vclip / 粒子 / 视差 / 3D 穿梭）。真要真实运动镜头，
>   要么换 24GB+ 显存的卡，要么在 `.env` 里换一个云端 provider（`ai-video-gen` 已原生支持 dashscope / ark / kling）。
>   `gen_local.py video` 接口保留，环境一变就能直接用。

## 服务在不在（开工第一步）

```bash
python3 <root>/skills/builtin/vibe-knowledge/tools/gen_local.py list
```

它实际做的是转调两个技能的 `check`：生图段打印 `IMG_BASE_URL / IMG_MODEL / key 脱敏`，
视频段打印 provider 与所需环境变量。任一段报缺配置，按提示补 `.env` 里的三项：

| 用途 | 变量 |
|---|---|
| 生图 | `IMG_BASE_URL` + `IMG_MODEL` + `IMG_API_KEY` |
| 生视频 | `VIDEO_PROVIDER` + 该 provider 的 key（如 `VIDEO_API_KEY` + `VIDEO_BASE_URL`，或 `DASHSCOPE_API_KEY`） |

本地服务没起时先跑 `<root>/tools/comfy_bridge.py`（依赖 ComfyUI 在 8188 跑着）。
`served:` 里缺模型 → 桥接里 UNET/CLIP 文件名与实际下载的模型对不上，别硬跑。

## 生成前必须确认（替代原「报价确认」）

原规矩是「花积分前先报价、用户明确同意才提交」。本地不花钱，但**要占十几分钟显存，而且会把 llama-server 挤到 OOM**，
所以确认这一步照旧保留，只是理由变了：

1. 把本期 `assets.json` 列成表发给用户：每一项写清 `use`（哪一拍、做什么）、`kind`、尺寸、提示词、预计耗时。
2. 用 `--dry-run` 打印计划（不提交、不耗时），把输出贴给用户。
3. **用户在对话里明确说可以**再真跑。宿主的工具授权弹窗不算确认；之前说过「直接生成」也不算。
   改了提示词、尺寸、数量就重新确认。
4. 视频尤其要单独确认：一条 5 秒 H3 在 RTX 5070 Ti 上约 3–8 分钟，10 条就是一小时。

**显存红线**：跑之前先看 `nvidia-smi`。本机 llama-server 常驻约 12GB，
剩不到 3GB 时 H3 会直接 OOM 或 hang。不够就先跟用户说，别反复重试（同参数重跑只会再挂一次）。

## 流程

1. **写 assets.json**：每项写 `use`、`kind`（`plate` 配图 / `vclip` 动态镜头 / `sfx` 音效）、`ratio`、提示词。
   提示词 = `style_prefix` + 本张内容 + `no text, no letters, no watermark`。
2. **先图后视频**：动态镜头一律用已生成的配图做首帧（`--first-frame`），保证动静一致。
   分两轮：先跑图，让用户挑；挑中的图再当首帧跑视频。
3. **生图**：
   ```bash
   python3 <root>/skills/builtin/vibe-knowledge/tools/gen_local.py image \
     --prompt "[style_prefix], 长安城雪夜, wide shot, negative space on the right, no text, no letters, no watermark" \
     --out $L/assets/img/p01.png --ratio 16:9 --seed 1234
   ```
   输出 `OUT <path> <WxH> <bytes>`。**一张一个 seed**，同一张不满意就换 seed 重跑那一张，别整批重来。
4. **生视频**：
   ```bash
   python3 <root>/skills/builtin/vibe-knowledge/tools/gen_local.py video \
     --prompt "snow drifts slowly, slow push-in, no text, no subtitles" \
     --out $L/assets/clips/v01.mp4 --ratio 16:9 --seconds 5 --first-frame $L/assets/img/p01.png
   ```
   输出 `OUT <path> <WxH> <bytes> <seconds>s`。
5. **视频进画面**：`python3 <root>/skills/builtin/vibe-knowledge/tools/clip2frames.py assets/clips/v01.mp4 assets/clips/v01 --fps 30`
   → 打印帧数 n → film.js 里 `vclip(s, { dir: A("clips/v01"), n })`。
   H3 原生带音频，环境声在同目录的 `audio.wav`，要用就加一条 music：
   `{ src: P("clips/v01/audio.wav"), at, dur, gain: -20 }`。
6. **配乐**：默认 BGM 由 finish.py 的 bgm_force 钩子强制处理（自动补、按人声校准）。
   本地没有 Lyria，需要整段定制配乐时用 cine 的 `bed.py` 按 sections 合成，或让用户指定曲子。
7. **音效**：本地没有 ElevenLabs SFX。用 **earshot 代码音效**（references/10-earshot.md，两档通用），
   实在需要真实录音就由用户提供 wav 放 `assets/sfx/`。

## 能力对照（别承诺本地做不到的事）

| 原 Renoise | 本机替代 | 差距 |
|---|---|---|
| MJ v8.2 场景配图 | `qwen-image-2.1` | 风格化够用，极端写实和构图精度弱 |
| GPT Image 精确结构图 | `qwen-image-2.1` | 地图/剖面这类要精确布局的**别指望**，改用代码画 |
| nano-banana 同一角色多张 | **无**（本机不支持参考图输入） | 一致性靠「同一提示词 + 固定 seed + 同一 style_prefix」凑，多张之间仍会漂 |
| Wan 3.0 720p 8s | `minimax-h3` | 等效甚至更好（原生音频），但**最长 15 秒**，24fps |
| Seedance 2.5 高难运动 | `minimax-h3` | 复杂长镜头会变形，一镜一动作 |
| flux-3 4K | **无** | 只有 1080p 量级 |
| Lyria 整段配乐 | **无**（本来也强制用 vibe-bgm） | 用 cine bed.py 或用户指定曲 |
| ElevenLabs 音效 | earshot 代码音效 | 真实录音质感不如，但免费且可控 |

**结论**：增强档在本机**实际可用的是「配图」这一列**（qwen-image-2.1 质量够，能读画风前缀和留白指令）。
动态镜头（minimax-h3）受 16GB 显存限制跑不通，退回代码方案。
「多张同一角色」「精确结构图」「4K」也接不住——遇到就退回代码，或跟用户明说做不到。

## 提示词写法

### 配图（qwen-image-2.1）

短句视觉描述，不写需求文档：

```
[style_prefix], [主体], [环境], [光线], [构图：wide shot / low angle / negative space on the right for text], no text, no letters, no watermark
```

- 给关键词留位置：写明 `negative space on the left/right/top`。
- 16:9 传 `--ratio 16:9`（内部落在 1376×768 附近，进成片前缩放到 1080p）。
- 人物不写具体面部，写剪影 / 背影 / 远景，减少「像某个真人」的风险。
- qwen-image 偶尔会在画面里糊出伪文字，所以 `no text` 前缀必须带上，**所有文字仍由代码叠加**。

### 动态镜头（minimax-h3）

首帧模式，只写**变化**，不重复描述静态画面：

```
[主体的动作 / 环境的变化], [一个镜头运动：slow push-in / slow dolly left], [光线变化], no text, no subtitles
```

- 3–5 秒一个镜头一个动作最稳；`--seconds` 上限 15，但越长越容易变形。
- 原生音频默认开着，可当环境声；**不要放对白**（旁白走 MiMo）。
- 音轨是「环境声 + 模型自己编的氛围」，不一定符合预期，混音时压到 −20 dB 做底。

## 实测坑

- 视频帧数是 24fps 且要落在 17k+5 网格上：`--seconds 5` 实际出 124 帧 / 5.17 秒，参数只是近似值。
  拼接和卡点按 `OUT` 行打印的真实秒数算，别按参数算。
- 首帧视频不一定照提示词演：先看片再决定用不用，**别默认能用**。抽一帧看：
  `ffmpeg -ss 1 -i v01.mp4 -frames:v 1 v01_check.png`。
- 一次只跑一件（图或视频）。并发跑会直接把显存打爆，表现为白帧或任务 hang。
- 任务没进度时先查 `nvidia-smi`：进程在但 GPU 利用率 0% 就是已经 hang 了，杀掉重来（**换参数**，别原样重试）。
- 生成结果一律落在 `assets/` 下，不要放 `/tmp`——渲染进程和工作区不在同一个 cwd。

## 安全

- 不生成在世真人的脸、不模仿品牌 logo；历史人物写「人物造型为示意」。
- 生成画面一律角标「AI 示意图 / AI 生成画面」（plate、vclip 默认带）。
- 本地生成不联网，私人素材不会外传——这条天然满足。

## 换 provider / 回云端（配置层面，不改代码）

生图：改 `.env` 的 `IMG_BASE_URL` + `IMG_MODEL` + `IMG_API_KEY`。
异步服务（apimart 一类，base_url 含 `apimart`）会自动走提交→轮询→下载，`--size` 改用比例写法（`16:9`）。

生视频：改 `VIDEO_PROVIDER` 及对应 key。`ai-video-gen` 已内置：

| provider | 服务 |
|---|---|
| `openai-compatible` | 本机桥接 / 任意 `/videos` 端点（当前用的） |
| `dashscope` | 阿里通义万相 Wan |
| `ark` | 火山 Seedance |
| `kling` | 快手可灵（JWT） |
| `agnes` | Agnes（默认带原生音频，外网走代理） |

查某个 provider 的能力：`python3 <root>/skills/shared/scripts/ai_video.py capabilities --provider dashscope`。

要走回原 Renoise 云端（MJ / GPT Image / Wan 3.0 / ElevenLabs 那一套），工具名与模型清单在上游仓库
`andyhuo520/vibe-knowledge` 的 `references/04-renoise.md`，装 `https://renoise.ai/api/public/mcp` 即可。
两套可并存：本文命令负责本地，Renoise 负责本地做不到的（4K、角色一致性）。
