# Easel SKILL 元数据

| 字段 | 值 |
|------|-----|
| **SKILL 名称** | directing-stickman-videos |
| **所属层** | produce |
| **来源类型** | 开源移植（裁剪移植 + Easel 适配） |
| **原始来源** | `kaomei/stickman-video-director`（https://github.com/kaomei/stickman-video-director），技能目录 `skills/directing-stickman-videos` |
| **许可** | 见原仓 `LICENSE`（导入时未改动） |
| **实测状态** | **环境已实测（2026-12-06）**：`node scripts/autopilot.mjs doctor` 全绿——node / ffmpeg / ffprobe / canvas / sharp / fonts / b4_hook_font 均为 true（`gemini_key_present: false`，仅 A 引擎的外部生图可选，不影响 B 引擎本地渲染）。依赖已装：`@napi-rs/canvas` + `sharp`（10 包，66MB，走 npmmirror 镜像）。**尚未跑过完整成片渲染** |

## 装到哪一档

**裁剪移植**。原技能目录 566MB，其中 `assets/` 占 557MB——绝大部分是「已批准的样片视频」「基线截图」「248MB 音乐库」，属于**给人看的参考**，不是运行所需。本仓只装文本 + 字体 + 结构化清单（20MB），大媒体走 `fetch-assets.sh` 按需补。

## 关键词与触发

- 火柴人视频、stickman、火柴人动画、stick figure
- 两种引擎：**A · Model Engine**（出分镜 + 提示词，或调已授权工具出片）、**B · Code Engine**（本地渲染器出旁白+字幕的插画微动效片）
- B1–B9 九套风格，A1–A9 若干参考族，见 `references/`

## Easel 侧改了什么

| 文件 / 目录 | 改动 | 为什么 |
|---|---|---|
| `SKILL.md` | frontmatter 补 `layer: produce`；`name` 保持 `directing-stickman-videos` | Easel 靠 `layer` 分组，缺字段会落进空分组 |
| `assets/**/*.mp4` | **未收录**（约 30MB approved 样片） | 只是「首次预览前该看的参考片」，agent 打不开视频，人要看时补拉 |
| `assets/b-audio-library/audio/**` | **未收录**（248MB 音乐库） | 音频库是资源池，用时补拉；`catalog.json` + `INDEX.md` + `CREDITS.md` 已保留，索引仍然可用 |
| `assets/**/*.{png,jpg,jpeg,webp}` | **未收录**（约 25MB 参考图/基线截图） | 同上，属人眼参考 |
| `assets/**/*.{wav,mp3,m4a}` | **未收录**（b8 回放音轨 14.6MB） | 回放素材，非运行时依赖 |
| `assets/fonts/` | **完整保留**（2.7MB：NotoSans / ArchivoBlack / Anton / Caveat / Nunito + OFL 许可） | 渲染要用；缺字体直接出方框，属硬依赖 |
| `fetch-assets.sh` | **新增** | 补拉被裁剪的目录。`list` 看清单，`b5/local-baselines` 这类参数只拉指定子目录，默认走代理 7897 |
| `examples/`（6.1MB） | **完整保留** | 示例项目是 B 引擎的参考实现，删了 agent 会失去可对照的工程结构 |
| `tests/`（1.1MB） | **完整保留** | `npm test` 的自检用例，装依赖后能验证运行时装没装对 |

## 已知边界

- **必须先装 Node 依赖**：`package.json` 声明 `node>=20`、`@napi-rs/canvas@0.1.100`、`sharp@0.35.5`。已装在本技能目录的 `node_modules`（66MB，被 `.gitignore` 的 `node_modules/` 覆盖，不入库；`easel/skills_sync.py` 的 `_IGNORED_DIRS` 也排除它，同步时不会复制）。换机器重装：`npm install --registry=https://registry.npmmirror.com`。没装时 `scripts/*.mjs` 会直接报 `Cannot find module`。
- **被裁掉的样片会让少数指令落空**：SKILL.md 里「首次预览前观看 `assets/b5/local-baselines/mei-event-relay/approved-sample.mp4`」这类句子，在本仓需要先 `bash fetch-assets.sh b5/local-baselines` 才能满足。判断规则：**文件不存在就补拉，不要假装看过**。
- **`assets/b-audio-library/catalog.json` 有 1.7MB**，是全库索引；音频本体不在，按 catalog 里的路径补拉时用 `fetch-assets.sh b-audio-library/audio`（约 248MB，慎用）。
- **B 引擎的「本地渲染器」= 本仓 `scripts/`**，不需要额外下载运行时；但 A 引擎若走浏览器辅助生成（Google Flow），需要登录态，Easel 单轮里不具备该条件。
