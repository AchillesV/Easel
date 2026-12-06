# Easel SKILL 元数据

| 字段 | 值 |
|------|-----|
| **SKILL 名称** | motion-showreel |
| **所属层** | produce |
| **来源类型** | 开源移植（整包移植 + Easel 适配） |
| **原始来源** | `ConardLi/garden-skills`（https://github.com/ConardLi/garden-skills），技能目录 `skills/motion-showreel`，版本 0.2.1（见 `manifest.json`） |
| **许可** | 见原仓 `LICENSE` / 技能内 `manifest.json` 与 `README.md` |
| **实测状态** | **环境已实测（2026-12-06）**：`node check-env.mjs` → `ready`。node 22.23.4 / ffmpeg+ffprobe 在 PATH / tone.js tier-2 音频就绪 / Playwright headless 浏览器 **158.0.4370.61，WebGL renderer = ANGLE (NVIDIA RTX 5070 Ti Direct3D11)**（走真 GPU，非 SwiftShader 软渲）。依赖已装在 `scripts/node_modules`（playwright 1.63.0 + tone 15.1.22，36MB）。**尚未跑过完整成片渲染** |

## 装到哪一档

**整包移植，零裁剪**。技能目录本身只有 115 个文件 / 1.4MB，没有需要剥离的重资源（`node_modules` 由 `setup.sh` 在本地装，`package.json` 已声明，且被 `.gitignore` 覆盖）。

## 它解决什么

用代码做**图形 / 文字 / UI 动画**视频：页面暴露确定性的 `render(t)`，脚本逐帧截图，ffmpeg 合成 MP4。和本仓其他视频技能的区别：

- **motion-showreel**：动效为主（动态排版、Logo 片头、UI 动效、生成艺术、讲解片），交付 MP4 + 可重建源码，最长 20 分钟，自带 40 套风格库与剪辑工作区
- **perspective-illusion-zh**：透视错觉 / 空间场景的镜头运动
- **ai-video-gen**：用模型生成实拍感画面（不写代码）

## Easel 侧改了什么

| 文件 | 改动 | 为什么 |
|---|---|---|
| `SKILL.md` | frontmatter 补 `layer: produce` | Easel 靠 `layer` 分组，缺字段会落进空分组 |
| 其余文件 | **未改动**，原样保留 | 技能自带 `setup.sh` / `check-env.mjs` 做环境自检，不需要额外适配 |
| `README.md` / `README.zh-CN.md` | 保留 | 有安装与风格库说明，体积可忽略 |

## 依赖（本机已装；换机器时按此重装）

| 项 | 要求 | 装法 |
|---|---|---|
| Node.js | 18+ | 本机 22 满足 |
| ffmpeg | 在 PATH 里 | 本机已有 |
| npm 包 | `playwright@^1.55.0` + `tone@15.1.22` | `cd skills/builtin/motion-showreel/scripts && sh setup.sh` |
| 浏览器 | Playwright Chromium（或回落本机 Chrome/Edge） | `setup.sh` 会自动 `npx playwright install chromium`；本机 ms-playwright 缓存已有 chromium，可省这一步 |

`setup.sh` 会把依赖装到 `scripts/node_modules`（技能目录可写时）或指定项目目录（只读时），并在最后跑 `check-env.mjs` 打印环境结论。

## 已知边界

- **渲染走 Playwright 逐帧截图**，和 `perspective-illusion-zh` 一样的坑：默认 `chromium-headless-shell` 会把 WebGL 落到 SwiftShader 软渲。纯 2D DOM/SVG 动画不受影响；若风格用到 WebGL shader（如 `liquid-shader`），要按 perspective-illusion-zh 的方式强制 GPU 通道，否则帧耗时可能差 9 倍。
- **必须逐帧截图 + ffmpeg**，长片（10 分钟以上）的帧数极大，需要分片渲染，别指望单次同步调用跑完——直接参照 `perspective-illusion-zh` 的 `render_clip.mjs` 分片编排。
- **内置 TTS 需外部 key**（Gemini / MiniMax，见 `scripts/lib/narration-providers.mjs`）。本机可改用 `tts-voiceover` 技能配音，把音频交给它的 timeline。
- **首次预览要开剪辑工作区**（`scripts/editor.mjs`），这是给人看的交互页；Easel 单轮里给用户预览链接/截图，不要让 agent 声称「已看过」。
