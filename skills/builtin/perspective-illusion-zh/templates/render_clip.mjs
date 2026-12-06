// node render_clip.mjs <page.html> out.mp4 [--preview] [--chunk=4] [--fps=] [--from=] [--to=] [--cpu] [--keep] [--retry=2]
//
// 为什么需要它：单次长渲染一旦超过调用方的超时（agent 的 bash 默认 900 秒）就会被 kill，
// ffmpeg 来不及写 moov atom，产出的是播不了的残片——而且这种残片「文件大小看着正常」，
// 极易被误判成已完成。分片把大任务切成每片几十秒的小任务，每片独立成片并校验，
// 被杀只损失当前这一片；重跑会跳过已通过的片（断点续跑）。
//
// 场景的时间轴是绝对时间（window.renderMany 由 ms 直接决定画面，无累积状态），
// 所以分片拼接是帧级无缝的。
//
// 输出：先写 out.part.mp4，全部片通过后一次性改名，中途失败不会污染成品路径。
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const RENDER = path.join(HERE, "render_fast.mjs");
const FF = process.env.FFMPEG || "ffmpeg";
const FFPROBE = process.env.FFPROBE || "ffprobe";

const argv = process.argv.slice(2);
if (argv.length < 2) { console.error("用法: node render_clip.mjs <page.html> out.mp4 [--preview] [--chunk=4] …"); process.exit(2); }
const [page, out] = argv;
const rest = argv.slice(2);
const flag = (k) => rest.includes(`--${k}`);
const opt = (k, d) => { const a = rest.find((x) => x.startsWith(`--${k}=`)); return a ? +a.split("=")[1] : d; };

const PREVIEW = flag("preview");
const CHUNK = opt("chunk", 4);            // 每片秒数
const RETRY = opt("retry", 2);
const KEEP = flag("keep");
const FPS = opt("fps", PREVIEW ? 30 : 60);
const LOOPDEF = (() => { try { const m = fs.readFileSync(path.resolve(page), "utf8").match(/const LOOP = (\d+)/); return m ? +m[1] / 1000 : 0; } catch { return 0; } })();
const FROM = opt("from", 0), TO = opt("to", LOOPDEF || 10);
const TOTAL = TO - FROM;
if (!(TOTAL > 0)) { console.error(`[error] 时间范围非正：from=${FROM} to=${TO}`); process.exit(2); }

const outAbs = path.resolve(out);
const workDir = path.join(path.dirname(outAbs), `.chunks-${path.basename(outAbs, ".mp4")}`);
fs.mkdirSync(workDir, { recursive: true });

const passFlags = [];
if (PREVIEW) passFlags.push("--preview");
if (flag("cpu")) passFlags.push("--cpu");
if (rest.some((x) => x.startsWith("--fps="))) passFlags.push(`--fps=${FPS}`);

// —— 切片 ——
const pieces = [];
const count = Math.ceil(TOTAL / CHUNK - 1e-9);
for (let i = 0; i < count; i++) {
  const a = FROM + i * CHUNK, b = Math.min(FROM + (i + 1) * CHUNK, TO);
  pieces.push({ i, a, b, frames: Math.round((b - a) * FPS), file: path.join(workDir, `c${String(i).padStart(3, "0")}.mp4`) });
}
const totalFrames = pieces.reduce((s, x) => s + x.frames, 0);
console.log(`[plan] ${TOTAL}s @ ${FPS}fps = ${totalFrames} 帧，切 ${pieces.length} 片（每片 ${CHUNK}s），工作目录 ${workDir}`);

// —— 工具 ——
const probeFrames = (f) => new Promise((resolve) => {
  if (!fs.existsSync(f)) return resolve(-1);
  const p = spawn(FFPROBE, ["-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "default=nw=1:nk=1", f], { stdio: ["ignore", "pipe", "pipe"] });
  let o = ""; p.stdout.on("data", (d) => (o += d));
  p.on("close", () => resolve(parseInt(o.trim(), 10) || -1));
});

const killTree = (child) => new Promise((resolve) => {
  if (!child || child.exitCode !== null) return resolve();
  if (process.platform === "win32") {
    const k = spawn("taskkill", ["/T", "/F", "/PID", String(child.pid)], { stdio: "ignore" });
    k.on("close", () => resolve());
  } else { try { child.kill("SIGKILL"); } catch {} ; resolve(); }
});

const runPiece = (pc) => new Promise((resolve) => {
  const args = [RENDER, path.resolve(page), pc.file, ...passFlags, `--from=${pc.a}`, `--to=${pc.b}`];
  const child = spawn(process.execPath, args, { stdio: ["ignore", "inherit", "inherit"], cwd: path.dirname(path.resolve(page)) });
  // 看门狗：按已观测速度估时，软渲保底 ~3s/帧，GPU ~0.2s/帧；给足余量但绝不无限等
  const budget = Math.max(240, pc.frames * 3.2) * 1000;
  const timer = setTimeout(() => { console.error(`[watchdog] 片 ${pc.i} 超过 ${(budget / 1000).toFixed(0)}s，终止`); killTree(child); }, budget);
  child.on("close", async (code) => {
    clearTimeout(timer);
    if (code !== 0) { console.error(`[fail] 片 ${pc.i} 退出码 ${code}`); return resolve(false); }
    const got = await probeFrames(pc.file);
    if (got !== pc.frames) { console.error(`[fail] 片 ${pc.i} 帧数 ${got}/${pc.frames}`); try { fs.unlinkSync(pc.file); } catch {} ; return resolve(false); }
    resolve(true);
  });
});

// —— 逐片渲染（可续跑）——
const T0 = Date.now();
for (const pc of pieces) {
  const existing = await probeFrames(pc.file);
  if (existing === pc.frames) { console.log(`[skip] 片 ${pc.i} 已存在且完整（${existing} 帧）`); continue; }
  if (existing >= 0) { try { fs.unlinkSync(pc.file); } catch {} ; }
  let ok = false;
  for (let attempt = 1; attempt <= RETRY + 1 && !ok; attempt++) {
    if (attempt > 1) console.log(`[retry] 片 ${pc.i} 第 ${attempt} 次尝试`);
    ok = await runPiece(pc);
  }
  if (!ok) { console.error(`[abort] 片 ${pc.i} 多次失败，已停止。已完成的片保留在 ${workDir}，修好后重跑会跳过它们。`); process.exit(1); }
  const el = (Date.now() - T0) / 1000;
  console.log(`[ok] 片 ${pc.i} ${pc.frames} 帧，累计 ${el.toFixed(0)}s`);
}

// —— 拼接 ——
const listFile = path.join(workDir, "concat.txt");
fs.writeFileSync(listFile, pieces.map((p) => `file '${path.basename(p.file)}'`).join("\n") + "\n");
const part = outAbs.replace(/\.mp4$/i, "") + ".part.mp4";
await new Promise((resolve, reject) => {
  const ff = spawn(FF, ["-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", listFile, "-c", "copy", "-movflags", "+faststart", part], { stdio: ["ignore", "inherit", "inherit"] });
  ff.on("close", (c) => (c === 0 ? resolve() : reject(new Error(`concat 失败，退出码 ${c}`))));
});

const got = await probeFrames(part);
if (got !== totalFrames) {
  console.error(`[error] 拼接后帧数 ${got} ≠ 期望 ${totalFrames}，不产出成品`);
  process.exit(1);
}
fs.renameSync(part, outAbs);
console.log(`[done] ${outAbs}  ${got} 帧 / ${(got / FPS).toFixed(2)}s  用时 ${((Date.now() - T0) / 60000).toFixed(2)} 分钟`);
if (!KEEP) { try { fs.rmSync(workDir, { recursive: true, force: true }); } catch {} ; }
