// node render_fast.mjs <page.html> out.mp4 [--preview] [--fps=60] [--from=0 --to=10] [--step=2] [--mink=4] [--cpu]
// Same look as render_smooth.mjs (gapless 360-degree motion blur, speed-adaptive, sub-pixel jitter anti-aliasing),
// but every frame's renders are averaged on the GPU inside the page (window.renderMany), so ONE image per output frame
// leaves the browser instead of up to 32. --preview: half resolution, 30 fps, light AA, JPEG frames.
//
// Easel 侧改动（Windows）：
//  1) 默认走真 GPU。Playwright 的 headless shell 会把 WebGL 落到 SwiftShader 软渲（实测 1212ms/帧）；
//     改用全量 chromium + ANGLE D3D11 后 132ms/帧（RTX 5070 Ti，约 9 倍）。拿不到就自动回落软渲。
//  2) 先写 .part 再改名：被 kill 时成品路径不会留下没有 moov 的残片。
//  3) 渲完校验帧数，不符就非零退出——失败要显式失败，不要静默产出坏片。
//  4) --from/--to 决定帧数（分片渲染靠它）。不要再引入 --sec 之类第二套时间语义。
import { chromium } from "playwright"; import http from "node:http"; import fs from "node:fs"; import path from "node:path"; import { spawn } from "node:child_process";
const [page, out, ...rest] = process.argv.slice(2), dir = path.dirname(path.resolve(page)), PREVIEW = rest.includes("--preview"), FORCE_CPU = rest.includes("--cpu");
const opt = (k, d) => { const a = rest.find((x) => x.startsWith(`--${k}=`)); return a ? +a.split("=")[1] : d; };
const LOOPDEF = (() => { try { const m = fs.readFileSync(path.resolve(page), "utf8").match(/const LOOP = (\d+)/); return m ? +m[1] / 1000 : 0; } catch { return 0; } })();   // our fork: default --to reads the scene LOOP
const FPS = opt("fps", PREVIEW ? 30 : 60), FROM = opt("from", 0), TO = opt("to", LOOPDEF || 10), STEP = opt("step", PREVIEW ? 6 : 2), MINK = opt("mink", PREVIEW ? 1 : 4), MAXK = PREVIEW ? 8 : 32, SHUT = 1;
const JIT = [[-.375, -.125], [.125, -.375], [.375, .125], [-.125, .375]], FF = process.env.FFMPEG || "ffmpeg";
// 场景内部按 PW=2880*scale 建渲染目标（含 FloatType 累加缓冲）。显存吃紧时 2880 会分配失败，
// 表现为「渲染跑完但全是纯白帧、renderer 读成 null」。--scale 可独立于 --preview 压低内部尺寸。
const SCALEOpt = opt("scale", 0);
// 截图编码：本机实测 PNG 路径（CDP captureScreenshot format=png）在 2880x1620 WebGL canvas 上
// 会 hang 或截出纯白帧，JPEG 路径正常。--jpeg 用于成片；jpg 有损但 q=100 肉眼无损。
const USEJPEG = PREVIEW || rest.includes("--jpeg");
const ctype = (f) => f.endsWith(".html") ? "text/html" : /\.m?js$/.test(f) ? "text/javascript" : f.endsWith(".png") ? "image/png" : f.endsWith(".jpg") ? "image/jpeg" : "application/octet-stream";
const srv = http.createServer((q, r) => { const f = path.join(dir, decodeURIComponent(q.url.split("?")[0])); fs.readFile(f, (e, b) => { if (e) { r.writeHead(404); r.end(); } else { r.writeHead(200, { "content-type": ctype(f) }); r.end(b); } }); }).listen(0);

// —— GPU 优先，失败回落软渲（见 launch.mjs）——
import { launchBrowser, backendOf } from "./launch.mjs";
const { browser: b, gpu } = await launchBrowser(chromium, { forceCpu: FORCE_CPU });
const p = await b.newPage({ viewport: { width: 1920, height: 1080 } });
p.on("pageerror", (e) => { console.error("[page]", e.message); process.exitCode = 1; });
const QS = PREVIEW ? "?scale=.5" : SCALEOpt ? `?scale=${SCALEOpt}` : "";
await p.goto(`http://localhost:${srv.address().port}/${path.basename(page)}${QS}`, { waitUntil: "domcontentloaded", timeout: 180000 });
await p.waitForFunction(() => window.renderMany && window.READY && window.probe, null, { timeout: 180000 });

const renderer = await backendOf(p);
console.log(`[backend] ${gpu ? "GPU" : "CPU"} | ${renderer}`);

const n = Math.round((TO - FROM) * FPS), dt = 1000 / FPS, t0 = FROM * 1000;
if (!(n > 0)) { console.error(`[error] 帧数非正：FROM=${FROM} TO=${TO} FPS=${FPS}`); await b.close(); srv.close(); process.exit(2); }
const move = async (a, c) => { const [P, Q] = await p.evaluate(([a, c]) => [window.probe(a), window.probe(c)], [a, c]);
  let m = 0; P.forEach((u, i) => { const v = Q[i]; if (Math.abs(u[2]) < 1 && Math.abs(v[2]) < 1 && Math.abs(u[0]) < 1400 && Math.abs(v[0]) < 1400) m = Math.max(m, Math.hypot(u[0] - v[0], u[1] - v[1])); }); return m; };
const size = rest.find((x) => x.startsWith("--size=")) ? rest.find((x) => x.startsWith("--size=")).split("=")[1] : (PREVIEW ? "960:540" : "1920:1080");
const PRESET = (rest.find((x) => x.startsWith("--preset=")) || "").split("=")[1] || (PREVIEW ? "veryfast" : "slow");
const CRF = opt("crf", PREVIEW ? 21 : 15);
const part = out.replace(/\.mp4$/i, "") + ".part.mp4";   // 原子写入：先落 .part，成功才改名
const ff = spawn(FF, ["-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", String(FPS), "-i", "-", "-vf", `scale=${size}:flags=lanczos`, "-r", String(FPS),
  "-c:v", "libx264", "-preset", PRESET, "-crf", String(CRF), "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-frames:v", String(n), part], { stdio: ["pipe", "inherit", "inherit"] });

// 被 kill 时先让 ffmpeg 收尾，至少不留半截 .part
let dying = false;
const cleanup = async (sig) => { if (dying) return; dying = true; console.error(`\n[abort] 收到 ${sig}，清理中…`); try { ff.stdin.end(); } catch {} ; try { ff.kill("SIGTERM"); } catch {}; try { await b.close(); } catch {}; srv.close(); try { fs.unlinkSync(part); } catch {} ; process.exit(143); };
process.on("SIGINT", () => cleanup("SIGINT")); process.on("SIGTERM", () => cleanup("SIGTERM"));

// —— 死锁防护 ——
// 实测故障模式：显存吃紧时 GPU 进程会「hang 而不是 crash」，renderer 阻塞在 WebGL 调用上
// （CPU 时间恒为 0），Playwright 的 evaluate 永远 pending，ffmpeg 空等 stdin，
// 表现是「进程全在、24 分钟零帧、看起来像没在跑」。这里把静默死等变成显式失败退出。
const withTimeout = (pr, ms, label) => { let id; const guard = new Promise((_, rej) => { id = setTimeout(() => rej(new Error(`[hang] ${label} 超过 ${(ms / 1000).toFixed(0)}s 无响应（疑似 GPU/显存 hang）`)), ms); });
  return Promise.race([pr, guard]).finally(() => clearTimeout(id)); };
const CELL = opt("cell", PREVIEW ? 90000 : 120000);   // 单帧超时
let crashed = null;
p.on("crash", () => { crashed = "page crashed（渲染进程崩溃，通常是显存不足）"; console.error("[crash] 页面崩溃"); });
const fail = async (msg, code) => { console.error(`[error] ${msg}`); try { ff.stdin.end(); } catch {}; try { ff.kill("SIGTERM"); } catch {}; try { await b.close(); } catch {}; srv.close(); try { fs.unlinkSync(part); } catch {}; process.exit(code); };

const done = new Promise((r) => ff.on("close", r)), fr = await p.$("#frame"); let renders = 0; const T = Date.now();
for (let i = 0; i < n; i++) {
  if (crashed) await fail(crashed, 5);
  const mid = t0 + i * dt, a = mid - dt * SHUT / 2, c = mid + dt * SHUT / 2, px = await withTimeout(move(a, c), CELL, `probe frame ${i}`).catch(async (e) => { await fail(e.message, 6); }); let k = MINK; while (k < MAXK && px / k > STEP) k *= 2;
  const list = []; for (let j = 0; j < k; j++) { const jj = JIT[j % 4]; list.push([k === 1 ? mid : a + (j + .5) / k * (c - a), MINK > 1 || k > 1 ? jj[0] : 0, MINK > 1 || k > 1 ? jj[1] : 0]); }
  await withTimeout(p.evaluate((l) => window.renderMany(l), list), CELL, `renderMany frame ${i} (k=${k})`).catch(async (e) => { await fail(e.message, 6); }); renders += k;
  const buf = await withTimeout(fr.screenshot(USEJPEG ? { type: "jpeg", quality: PREVIEW ? 92 : 100 } : { type: "png" }), CELL, `screenshot frame ${i}`).catch(async (e) => { await fail(e.message, 6); }); if (!ff.stdin.write(buf)) await new Promise((r) => ff.stdin.once("drain", r));
  if (i % 60 === 0) console.log(`frame ${i}/${n}  ${((Date.now() - T) / 1000).toFixed(0)}s`); }
ff.stdin.end();
const code = await done;
if (dying) process.exit(143);
if (code !== 0) { console.error(`[error] ffmpeg 退出码 ${code}，未产出成品`); try { fs.unlinkSync(part); } catch {} ; await b.close(); srv.close(); process.exit(1); }
try { fs.renameSync(part, out); } catch (e) { console.error(`[error] 改名失败：${e.message}`); await b.close(); srv.close(); process.exit(1); }
console.log("done", out, "frames", n, "renders", renders, "in", ((Date.now() - T) / 60000).toFixed(2), "min", "|", gpu ? "GPU" : "CPU", "|", String(renderer).slice(0, 60));
await b.close(); srv.close();
