# Easel SKILL 元数据

| 字段 | 值 |
|------|-----|
| **SKILL 名称** | knowledge-film |
| **所属层** | produce |
| **来源类型** | 开源移植（Easel 侧裁剪为「30 秒样片档」） |
| **原始来源** | `HeyChengC/vibe-knowledge-film`（https://github.com/HeyChengC/vibe-knowledge-film）——SKILL.md、references/、engine/、scripts/、examples/ 原样移植 |
| **参考项目** | 抖音「Vibe 知识大赏」系列参考片（《信息论·惊奇之学》《运气的形状》《超常刺激》《自指》）——方法论来自对这四条片的逐句拆解 |
| **许可** | 见同目录 `LICENSE`（随原仓库）；字体为 SIL OFL 1.1（`engine/fonts/OFL-*.txt`） |

## 装到哪一档

**只装到「30 秒样片」**：立题 → 找形象 → 分镜表 → 建工程 → 前 30 秒。
上游技能的第 7 步（铺全片）、第 8 步（配乐/声音）、第 9 步（全片终检）**没有装**，SKILL.md 里也不写——
这一档的目标是一次调用交出能看的 30 秒，不是半条全片。

要往上加档时：把上游 `SKILL.md` 第 7–9 节接回来，并补 `engine/audio.py` 的使用说明（脚本已在，未写进流程）。

## Easel 侧改了什么

| 文件 | 改动 | 为什么 |
|---|---|---|
| `SKILL.md` | 重写为 30 秒档；命令改成本仓路径（`.venv/Scripts/python.exe`）；产物固定到 `outputs/films/<slug>/`；补「时间与算力」「常见故障」「你看不见画面」三节 | 上游是按"人和 AI 多轮看图改片"写的，Easel 是**同步一次性调用**，中途没法确认方案 |
| `engine/render.py` | ① 开场 `check_fonts()` 预检，缺字体直接退出并给下载命令（原来是静默渲染出豆腐块）② `window.READY` 等待 180s→60s，超时打印页面侧诊断（`film.js` 报错 vs 字体没加载）③ 产物先写 `.part.mp4` 再改名，中断不留半截成片 ④ stdout 强制 UTF-8（Windows 控制台 GBK 会炸） | 上游在 macOS/Linux 上开发，这几条在 Windows + 无人值守下都会变成"静默失败" |
| `engine/get_fonts.py` | 加 GitHub 加速前缀（gh-proxy / ghfast / ghproxy）逐个回退；下载后校验大小，挡住 404 页 | 直连 `raw.githubusercontent.com` 在本机不通；上游的中文两款各 ~20MB 也没入仓 |
| `scripts/new_film.py` | 骨架里加了 `fr.sfx(...)` 的用法提示与 `meta.root/drone` | 上游第 8 步才讲声音，30 秒档要一开始就把事件音写进去 |
| `engine/audio.py` | 画面默认依次找 `renders/raw.mp4` → `renders/head.mp4`，新增 `--video` / `--out` | 上游只认全片 `raw.mp4`；30 秒档渲的是 `head.mp4` |
| `scripts/narrate.py` | **新增**（上游没有）：读 SUBS → 本机 Qwen3-TTS 逐句合成 → 按字幕槽位摆位 → 三段式混音。含 `--audition`（九音色试听带） | 上游坚持"没有人声"；Easel 侧要能出人声版做对比，但不改默认 |
| 本机 TTS 服务（技能外） | `D:\software\llm_qwen\qwen3-tts\app\server.py` 加 `seed` / `temperature` / `top_p` / `top_k` / `do_sample` 透传（原文件备份为 `server.py.bak`）；新增 `serve.bat` + `start_detached.py`，由计划任务 `Qwen3-TTS-8001` 托管 | 原服务无种子，同一句合两次时长差 20%、音色会飘——这是"旁白音色不一致"的真因 |
| `SKILL.md` 第 7 节 | 新增「声音」：事件音效（必做）+ 人声旁白（可选，且写明为什么会破坏节奏） | — |
| `examples/` | 删掉 `fold_C.gif`（17MB）、`pigeon_B.gif`（29MB），只留 `film.js` + `storyboard.md` + `look_*.jpg` | gif 是给人快速预览的，agent 用不上；仓库从 47MB 降到 1.3MB |
| `SKILL.md.orig` | 保留上游原文 | 溯源用 |

## 已知边界

- **agent 看不见画面**。本机模型（qwen4-35b-a3b）没有视觉输入，截帧只能给人看；SKILL.md 里已把"不许假装看过"写成硬规矩。
- **声音分两层**：事件音效 + 合成配乐（`audio.py`，3–5 秒出 `head-sound.mp4`）是这类片子的标准声底；
  人声旁白（`narrate.py`）是**可选层**，默认不做——它把"观众读字幕"改成"听旁白"，节奏会变紧。
  字幕按"一眼读完"写，念出来常塞不进原槽位，实测《折叠》9 句里有 7 句需要加速（最多 1.35×）或顺延。
- **旁白音色一致靠三件事**：固定 seed（默认 42）、全片统一变速（各句需要的中位数）、混音不做 loudnorm。
  实测未改前同一句三次合成 3.41 / 2.89 / 2.74 秒；改后同 seed 两次逐字节相同。
- **旁白 TTS 在本机 CPU 上跑**（Qwen3-TTS-1.7B，rtf ≈ 2.2）：9 句约 1.2 分钟；服务由计划任务托管，
  不能在 agent 的 shell 里直接拉起（shell 一退进程就被 job 杀掉，日志停在 `[load] done` 且无报错）。
- **渲染 3.2 fps**：30 秒 ≈ 5 分钟，这是单机上限，`--jobs` 收益有限。

> 整理时间: 2026-12-04
> 用途: 来源溯源与致谢

## 2026-12-05 长片实测（formation-boundary，127.5 秒 / 23 镜）

第一次跑超出 30 秒档的片子，踩到三件事，都已回写 SKILL.md：

- **`film.js` 不能一次写完。** 上一轮 agent 想把 900 行一次吐出来，撞上 16384 token 输出上限，
  `stopReason=length`，文件一个字没落盘，而 Easel 把这次记成 succeeded。现在 `easel/harnesses/pi.py`
  把 `length` 判为失败并明确报"输出被截断"，SKILL.md 写死了分 4 段写 + 每段 `node --check`。
- **`E` 是引擎的缓动函数集**，局部变量取名 `E`（拿来当"空点"）会把 `E.out3` 遮掉，
  某一路渲染进程直接死在那个时刻，留下的分段只有 5.2 秒。
- **字幕 ≠ 口播稿。** 23 句字幕直接念，21 句装不进槽位（最长差 4.7 秒）。新增 `audio/vo.json`
  （顺序对齐的字符串数组），屏幕显示字幕、TTS 念短句，改完后只剩 1 句差 0.06 秒。

实测：3825 帧 / 1080p30 / `--jobs 2` 约 11 分钟；23 句 TTS 约 3 分 20 秒；音效 + 混音各几秒。
混音参数从 `-11/-6` 改成 `--sfx-db -12 --vo-db 6`（长片里垫底 drone 更吵，旁白要再抬一档），
实测旁白段比音效版高 4–8 dB，句间空隙只高 2 dB。
