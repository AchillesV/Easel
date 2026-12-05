# ComfyUI 桥接（OpenAI 兼容媒体接口）

Easel 的生图 / 生视频技能只会调用 OpenAI 形状的接口，而 ComfyUI 只提供
`/prompt`（提交工作流）+ `/history/{id}`（取结果）+ `/view`（取文件）。
`comfy_bridge.py` 在这两者之间做映射，让本地 ComfyUI 模型直接可用，不需要改技能代码。

```
Easel 技能 ──OpenAI 兼容 HTTP──▶ comfy_bridge.py (8190) ──▶ ComfyUI (8188)
```

## 映射的两个模型

| OpenAI 模型名 | 实际工作流 | 能力 |
|---|---|---|
| `qwen-image-2.1` | Qwen Image 2.1（UNET `qwen_image_2.1_int8_convrot`） | 文生图，25 步 / cfg 4.0，1024² 约 50–70s |
| `minimax-h3` | MiniMax H3 Ref2VA（`minimax_h3_ref2va_pruned_int8_convrot`） | 文生 / 图生视频，24fps、原生带音频 |

## 端点

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 桥接与 ComfyUI 状态 |
| GET | `/v1/models` | 两个模型名（供技能 `check` 用） |
| POST | `/v1/images/generations` | `{prompt,size,n,steps,cfg,seed}` → `{data:[{b64_json,url}]}` |
| POST | `/v1/videos` | `{prompt,image?,seconds?,size?}` → `{id,status}` |
| GET | `/v1/videos/{id}` | `status`: `QUEUED` / `IN_PROGRESS` / `COMPLETED` / `FAILED`，完成时带 `url` |
| GET | `/files/{name}?subfolder=&type=` | 从 ComfyUI `/view` 转发文件 |

`size` 支持 `1024x1536`、`16:9` 两种写法，内部对齐到 32 的倍数；
`seconds` 按 24fps 换算并自动对齐到 H3 要求的 `17k+5` 帧网格。

## 启动

```bash
python tools/comfy_bridge.py            # 默认 127.0.0.1:8190
python tools/comfy_bridge.py --check    # 只检查 ComfyUI 连通性
```

Windows 可直接双击 `tools/start_comfy_bridge.bat`（无窗口，日志写 `outputs/_harness/bridge.log`）。

环境变量：`COMFYUI_BASE_URL`（默认 `http://127.0.0.1:8188`）、
`COMFY_BRIDGE_PORT`（默认 8190）、`COMFY_IMAGE_TIMEOUT`（默认 600s）、
`COMFY_VIDEO_TIMEOUT`（默认 3600s）。

## 对应的 `.env`

```
IMG_BASE_URL=http://127.0.0.1:8190/v1
IMG_MODEL=qwen-image-2.1
IMG_API_KEY=local

VIDEO_PROVIDER=openai-compatible
VIDEO_BASE_URL=http://127.0.0.1:8190/v1
VIDEO_MODEL=minimax-h3
VIDEO_API_KEY=local
```

## 已知边界

- **图生视频**：把 `image` 以 data URI 传入时会先 `POST /upload/image`，再作为
  `ref_images.ref_image_0` 接进 H3。参考图模式会改变构图自由度，纯运镜请用文生视频。
- **图生图（`/images/edits`）暂未接**：Qwen Image 2.1 的参考图口在 API 格式里是
  autogrow 输入，尚未验证；技能调用 `img2img` 会收到 404，明确失败而不是返回错图。
- **并发**：ComfyUI 单卡串行执行，`n>1` 会排队；此时更容易触发技能侧 180s 超时。
- 生成物落在 ComfyUI 的 `output/` 目录，桥接按需转发，不复制、不清理。

---

# 查看执行的「过程」（show_run.py）

技能库的「运行」是同步接口：界面只有一个转圈，跑完直接给最终文本，中间做了什么
完全看不见。但过程是有留痕的——pi 会把每一轮写进原生会话 jsonl（思考、每次工具
调用、每次工具返回）。`show_run.py` 把它读成人能看的时间线。

```bash
python tools/show_run.py list          # 最近 15 次执行（技能 / 对话分别标注）
python tools/show_run.py list 40       # 最近 40 次
python tools/show_run.py show web-1796226786363     # 某次执行的完整过程
python tools/show_run.py show <会话id> --full        # 不截断思考与工具返回
python tools/show_run.py watch <会话id>              # 跟随正在跑的那一轮
```

会话 id 允许省略前缀，`show 1796226786363` 也能命中。

## 痕迹分别落在哪

| 文件 | 内容 | 说明 |
|---|---|---|
| `~/.pi/agent/sessions/--D--workspace-projects-Easel--/*<native_id>.jsonl` | **完整过程** | 思考 + toolCall + toolResult，`show` 读的就是它 |
| `outputs/_sessions/harness/<sha256(会话id)>.json` | 会话→`native_id` 映射 | 技能执行是一次性会话，只能靠它反查 |
| `outputs/_sessions/jobs/<turn_id>.jsonl` | 服务端事件流 | `activity`/`thinking`/`token`/`done`，`watch` 读它 |
| `outputs/_sessions/web_<会话id>.json` | 最终结果快照 | 含 `turn_id`，断线后前端据此取回 |
| `logs/web.log` | 服务端异常 | 无窗口启动时由进程自己写，行缓冲 |

## 为什么技能执行"找不到历史"

`POST /api/skill` 每次都新建一次性会话 `web-<毫秒时间戳>`（见 `run_agent_sync`），
既不进对话列表，也不写 `runs.sqlite3`，所以事后只能靠 `list` 按时间倒查。

要让技能执行也有实时过程视图，需要把 `/api/skill` 改成流式（复用
`/api/chat/jobs/{turn_id}/stream`）并把 turn_id 回传给前端——目前未实现。

---

# 一键开新对话（?new=1）

旧会话上下文太长时，最省事的做法是开一个新的。直接访问：

```
http://localhost:7860/?new=1              # 新建一个空白对话
http://localhost:7860/?new=1&q=<预填文字>  # 新建并把文字填进输入框（URL 需 encode）
```

也可以双击 `tools\new_chat.bat`（等价于上面第一条）。

实现要点（`web/frontend/src/App.tsx`）：

- 启动参数在**模块顶层**解析，早于任何组件挂载，这样 `ChatPage` 首次挂载时能取到草稿；
- 带 `new=1` 时直接 `openNew()`，跳过「续接上次会话」和跨标签占用探测；
- 同时把默认页切到 `chat`（否则新会话建好了人还停在工作台）；
- 参数用 `history.replaceState` 立刻从地址栏抹掉，刷新不会反复新建；
- `q` 的草稿经 `store.stashComposerDraft()` 传递，`ChatPage` 挂载时 `takeComposerDraft()` 取一次即清，不会覆盖你正在敲的内容。

注意：会话存在浏览器 `localStorage`（`easel_sessions`），所以**换浏览器 / 换设备不会带过去**，后端也不保存会话列表。空会话只保留 1 个，`?new=1` 会顶掉上一个空会话——这是前端 `prune()` 的既有策略，不是 bug。
