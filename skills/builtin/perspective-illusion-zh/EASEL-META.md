# Easel SKILL 元数据

| 字段 | 值 |
|------|-----|
| **SKILL 名称** | perspective-illusion-zh |
| **所属层** | produce |
| **来源类型** | 开源移植（原样移植 + Windows/Easel 适配） |
| **原始来源** | `huzhengjing/perspective-illusion-zh`（https://github.com/huzhengjing/perspective-illusion-zh）——SKILL.md、reference.md、使用说明.md、scripts/、templates/、hutong_*.jpg 原样移植 |
| **参考项目** | 上游 `dotslashsimran/simcraft`（https://github.com/dotslashsimran/simcraft）的 perspective-illusion 技能；风格参照作者参考片（@garments__ 一路的日式透视错觉循环） |
| **许可** | 待核实——上游两个仓库均未附 LICENSE 文件；本目录按原样保留，商用前请先向上游确认 |
| **实测状态** | **已在本机实测（2026-12-06）**：`street.html` 渲出三张 1920×1080 静帧（t=0.3 / 1.5 / 3），Windows 默认 ANGLE 后端下 WebGL 正常、页面无 `pageerror`；人眼核对：平面机位确实读成压扁的立面图（无透视汇聚、锥桶排成一排）、打开机位有纵深、红天未出现 HDR 烧色。环境：Node 22.22.2 + playwright 1.60.0 + chromium 1223 + ffmpeg 9.1 + numpy/PIL（`.venv` 内）。正式画质未跑（10 秒约 30 分钟，单轮不渲） |

## 装到哪一档

**整包移植**，包括原版的三道闸门与五步流程。没有裁剪内容，只把「怎么在 Easel 里落地」写进 SKILL.md 的「在 Easel 跑」一节。

## Easel 侧改了什么

| 文件 | 改动 | 为什么 |
|---|---|---|
| `SKILL.md` | 新增「在 Easel 跑（本仓副本）」：路径表、依赖安装、**agent 看不见画面**的硬规矩、三道闸门在单轮里的落地、构建路线的默认判据 | 上游假设「执行者能中途停下来问用户」且「执行者看得见自己渲的画面」；Easel 是一次同步调用，且本机模型无视觉输入 |
| `SKILL.md` | 「快速开始」路径全部换成本仓路径（`skills/builtin/perspective-illusion-zh/`、`outputs/edits/`、`.venv/Scripts/python.exe`） | 上游写的是 `~/simcraft/...` 与 `~/Movies/edits/...`，在本机不存在 |
| `SKILL.md` | frontmatter `name` 改成 `perspective-illusion-zh`，补 `layer: produce`，description 末尾补中文触发词 | Easel 的 SKILL 名取目录名；`layer` 决定前端分组（缺字段会落进空分组） |
| `SKILL.md` | 「先停下来给两个选择，等用户选定再开工」→ 改为按条件判定 + 开工第一句声明路线 | 单轮问不了；原版这句会让 agent 停在原地等一个不会来的回答 |
| `SKILL.md` | 静帧闸门「用户点头之前不许渲任何视频」→ 改为「这一轮到此为止」 | 同上，避免 agent 拿一句不存在的话当授权 |
| `SKILL.md` | `motion_check.py`（来自上游另一个仓库 vox-explainer，本仓没带）→ 换成 `ffmpeg freezedetect` | 原命令在本机指向不存在的路径，照跑必失败 |
| `templates/render.mjs`、`render_fast.mjs`、`render_smooth.mjs` | `chromium.launch({ args: ["--use-angle=metal"] })` → 只在 darwin 上加该 arg | `--use-angle=metal` 是 macOS 的 ANGLE 后端，Windows 上不认，会拖垮 GPU 进程 |
| `templates/render_fast.mjs` | **默认走真 GPU**：`channel: "chromium"` + `--use-angle=d3d11 --ignore-gpu-blocklist --enable-gpu`，启动打印 `[backend]`，失败自动回落软渲，`--cpu` 可强制软渲 | Playwright 默认的 `chromium-headless-shell` 把 WebGL 落到 SwiftShader 软渲，实测 **1212 ms/帧 vs GPU 132 ms/帧（9 倍）**；软渲下 900 秒超时必然不够 |
| `templates/render_fast.mjs` | 输出改为先写 `.part.mp4`、成功后改名；ffmpeg 非零退出即删残片并非零退出；渲完校验帧数 | 被 kill 时直接写成品会留下**没有 moov atom 的残片**——文件大小看着正常、却播不了，极易被误判为已完成 |
| `templates/render_clip.mjs` | **新增**：分片渲染编排器——切 N 片、逐片校验帧数、带看门狗超时与重试、断点续跑、`-c copy` 拼接、总帧数校验、原子改名 | 单次长渲染必被调用方超时 kill。第一轮任务因此连废 3 个预览（test5/6/7 全是 `moov atom not found`） |
| `使用说明.md` | 顶部加「Easel 版须知」；第四节的 simcraft/技能目录两步标注为 Easel 不适用 | 这份是给人看的 ChatGPT 桌面版/Muse 安装指南，原样留着会误导 |
| 未收录 `README.md` | 仓库级说明，内容与 SKILL.md 重复，且安装流程（Muse/ChatGPT）在 Easel 无意义 | 减少同步体积，溯源信息已记在本文件 |
| 未收录 `hutong_loop.gif` | 5.4MB 成品循环预览 | 只作人眼预览，agent 用不上；同类处理见 knowledge-film（删 gif） |

## 已知边界

- **agent 看不见画面。** 本机执行模型（qwen4-35b-a3b）没有视觉输入，`stills/*.png` 它打不开。这个技能的质量方法本质上是「人看静帧 → 说最弱的三处 → 改」，在 Easel 里必须落成多轮：本轮交静帧，人看完再下一轮改。SKILL.md 已把「不许声称看过」写成硬规矩。
- **单轮不可能走完全部闸门。** 静帧 → 预览 → 正式，三轮里至少跨两个对话回合。默认本轮交静帧 + 预览，正式片交给用户自己渲（命令随交付给出）。
- **每个场景要重装 Node 依赖。** `three@0.170.0` + `playwright@1.60.0` 约 100MB，装在工作目录，不进仓不同步（`.gitignore` 覆盖 `node_modules`）。首次装需外网（本机代理 7897）。
- **还须 `npx playwright install chromium`。** 本机 `ms-playwright` 缓存里已有 chromium-1255（别处装的），但 playwright 1.60 只认 chromium\_headless\_shell-1223，缺了会报 `Executable doesn't exist ... -1223.exe`——看着像脚本坏了，其实只是浏览器版本不对。这条**全机装一次**即可，用 `PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright` 走国内镜像 112MB 约 1 分钟。SKILL.md 已写进「依赖」与「快速开始」。
- **渲染成本（GPU 实测）。** 半尺寸 30fps 预览：450 帧 / 15 秒约 **3–4 分钟**（约 0.46 秒/帧，含平均 3 路子图）。正式画质 1920×1080 / 60fps 约 20–40 分钟。走软渲会慢 9 倍（1.2 秒/帧），基本等于不可用。`render_fast` 的耗时主要来自「快速移动时最多 32 张子图求平均」的无缝运动模糊。
- **长渲染必须用 `render_clip.mjs`，不要直接调 `render_fast.mjs` 渲整条。** 调用方超时（agent 的 bash 默认 900 秒）会 kill 掉渲染，ffmpeg 来不及写 moov，产出播不了的残片。分片后单片约 45 秒，被杀只损失当前片，重跑跳过已通过的片。
- **别只看文件大小判断成片是否有效。** 残片大小可能比正常片还大（本机见过 4.4MB 的坏片）。一律用 `ffprobe -count_frames` 校验帧数，报 `moov atom not found` 即残片。
- **`market_real.html` 不是插画底座。** 它是上游作者的写实实验版（标准材质、无卡通光影与墨线后期），柔和插画配方在它身上没有对应物。要做插画风格场景，从 `scramble_night` / `street_plus` / `street` / `market` 起。
- **只做 16:9 横屏循环片。** 输出是 1920×1080（预览 960×540），无音轨——配乐要另接 `ai-music`。

> 整理时间: 2026-12-06
> 用途: 来源溯源与致谢
