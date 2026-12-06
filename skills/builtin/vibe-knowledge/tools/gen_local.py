#!/usr/bin/env python3
"""gen_local.py —— 本机生成层（替代 Renoise MCP 的 estimate_cost / create_tasks / wait_tasks / download_results）。

Easel 移植版。原 skill 的增强档走 Renoise 云端 MCP（Midjourney / GPT Image / Wan 3.0 / ElevenLabs，按积分计费）。
这里换成本机 ComfyUI 桥接（tools/comfy_bridge.py，OpenAI 兼容）：

    qwen-image-2.1   文生图    POST /v1/images/generations
    minimax-h3       文/图生视频，原生带音频   POST /v1/videos + GET /v1/videos/<id>

用法：
    # 1. 看服务在不在、模型有没有（替代 get_account）
    python3 gen_local.py list

    # 2. 生图
    python3 gen_local.py image --prompt "[style prefix], 长安城雪夜, wide shot, negative space on the right" \
        --out assets/img/p01.png --ratio 16:9 --seed 1234

    # 3. 生视频（--first-frame 用上一步的图做首帧，对应 Renoise 的 first_frame）
    python3 gen_local.py video --prompt "snow drifts slowly, slow push-in" \
        --out assets/clips/v01.mp4 --ratio 16:9 --seconds 5 --first-frame assets/img/p01.png

    # 4. 只打印计划不提交（人工过一眼再说）
    python3 gen_local.py image --prompt "..." --out x.png --dry-run

输出行格式固定，方便 agent 解析：
    OUT <path> <WxH> <bytes> [<seconds>s]

失败一律非零退出并说明原因（连不上 / 超时 / 任务 FAILED），不静默产出空文件。
纯标准库，无第三方依赖。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]          # <root>/skills/builtin/vibe-knowledge
ROOT = Path(__file__).resolve().parents[4]           # Easel 项目根

DEFAULT_RATIO_IMAGE = "1024x1024"
DEFAULT_RATIO_VIDEO = "1344x768"
POLL_INTERVAL = 5.0


# ── 配置 ──────────────────────────────────────────────────────────
def load_env() -> dict:
    """读 <root>/.env，os.environ 优先。只关心生成相关的几个键。"""
    env: dict[str, str] = {}
    path = ROOT / ".env"
    if path.exists():
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip().strip('"').strip("'")
    env.update({k: v for k, v in os.environ.items() if k.startswith(("IMG_", "VIDEO_", "COMFY_"))})
    return env


ENV = load_env()
IMG_BASE = (ENV.get("IMG_BASE_URL") or "http://127.0.0.1:8190/v1").rstrip("/")
VIDEO_BASE = (ENV.get("VIDEO_BASE_URL") or IMG_BASE).rstrip("/")
IMG_KEY = ENV.get("IMG_API_KEY") or "local"
VIDEO_KEY = ENV.get("VIDEO_API_KEY") or IMG_KEY
IMG_MODEL = ENV.get("IMG_MODEL") or "qwen-image-2.1"
VIDEO_MODEL = ENV.get("VIDEO_MODEL") or "minimax-h3"


# ── HTTP ─────────────────────────────────────────────────────────
def _headers(base: str) -> dict:
    key = VIDEO_KEY if base == VIDEO_BASE else IMG_KEY
    return {"content-type": "application/json", "authorization": f"Bearer {key}"}


def request(url: str, payload: dict | None = None, timeout: float = 600) -> bytes:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=_headers(url), method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as err:
        detail = err.read()[:400].decode("utf-8", "replace")
        raise SystemExit(f"[error] {url} → HTTP {err.code}: {detail}")
    except urllib.error.URLError as err:
        raise SystemExit(
            f"[error] 连不上 {url}（{err.reason}）。"
            f"本地生成服务要先起：python tools/comfy_bridge.py"
        )


def get_json(url: str, timeout: float = 60) -> dict:
    return json.loads(request(url, None, timeout))


def post_json(url: str, payload: dict, timeout: float = 600) -> dict:
    return json.loads(request(url, payload, timeout))


# ── 尺寸 / 时长 ───────────────────────────────────────────────────
def parse_ratio(text: str | None, default: tuple[int, int]) -> tuple[int, int]:
    """16:9 / 9:16 / 1:1 / 1024x1536 → (w, h)，对齐到 32 的倍数（ComfyUI latent 要求）。"""
    def snap(v: float) -> int:
        return max(256, int(round(v / 32)) * 32)

    if not text:
        return default
    t = text.strip().lower().replace("*", "x")
    if "x" in t:
        w, _, h = t.partition("x")
        if w.isdigit() and h.isdigit():
            return snap(int(w)), snap(int(h))
    if ":" in t:
        a, _, b = t.partition(":")
        if a.isdigit() and b.isdigit():
            area = default[0] * default[1]
            w = (area * int(a) / int(b)) ** 0.5
            return snap(w), snap(w * int(b) / int(a))
    return default


def h3_frames(seconds: float) -> int:
    """H3 是 24fps，帧数要对齐到 17k+5 网格（与 comfy_bridge.h3_frames 一致）。"""
    frames = max(5, int(round(seconds * 24)))
    return frames + (5 - frames % 17) % 17


# ── 命令 ─────────────────────────────────────────────────────────
def cmd_list(_: argparse.Namespace) -> int:
    print(f"image: {IMG_BASE}  model={IMG_MODEL}")
    print(f"video: {VIDEO_BASE}  model={VIDEO_MODEL}")
    data = get_json(f"{IMG_BASE}/models", timeout=10)
    ids = [m.get("id") for m in data.get("data", [])]
    print(f"served: {', '.join(ids) or '(空)'}")
    missing = [m for m in (IMG_MODEL, VIDEO_MODEL) if m not in ids]
    if missing:
        print(f"[warn] 服务端没有模型：{', '.join(missing)} —— 检查 tools/comfy_bridge.py 里 UNET/CLIP 文件名是否与实际模型一致")
        return 1
    return 0


def cmd_image(ns: argparse.Namespace) -> int:
    width, height = parse_ratio(ns.ratio, (1024, 1024))
    out = Path(ns.out)
    plan = dict(model=IMG_MODEL, size=f"{width}x{height}", n=ns.n, steps=ns.steps, cfg=ns.cfg,
                seed=ns.seed, out=str(out))
    print(f"[plan] image {json.dumps(plan, ensure_ascii=False)}")
    print(f"[prompt] {ns.prompt}")
    if ns.dry_run:
        print("[dry-run] 未提交")
        return 0

    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"prompt": ns.prompt, "size": f"{width}x{height}", "n": ns.n,
               "steps": ns.steps, "cfg": ns.cfg}
    if ns.seed is not None:
        payload["seed"] = ns.seed
    t0 = time.time()
    data = post_json(f"{IMG_BASE}/images/generations", payload,
                     timeout=float(ENV.get("COMFY_IMAGE_TIMEOUT") or 900))
    items = data.get("data") or []
    if not items:
        print("[error] 服务返回了空 data", file=sys.stderr)
        return 1

    written = []
    for index, item in enumerate(items):
        if item.get("b64_json"):
            blob = base64.b64decode(item["b64_json"])
        elif item.get("url"):
            blob = request(item["url"], None, 180)
        else:
            continue
        path = out if len(items) == 1 else out.with_name(f"{out.stem}_{index + 1}{out.suffix}")
        path.write_bytes(blob)
        written.append(path)
        print(f"OUT {path} {width}x{height} {len(blob)}")
    if not written:
        print("[error] 没拿到任何图片", file=sys.stderr)
        return 1
    print(f"[time] {time.time() - t0:.1f}s")
    return 0


def cmd_video(ns: argparse.Namespace) -> int:
    width, height = parse_ratio(ns.ratio, (1344, 768))
    seconds = max(1.0, min(15.0, float(ns.seconds)))
    frames = h3_frames(seconds)
    out = Path(ns.out)
    ref = Path(ns.first_frame) if ns.first_frame else None
    if ref and not ref.exists():
        print(f"[error] 首帧图不存在：{ref}", file=sys.stderr)
        return 1

    plan = dict(model=VIDEO_MODEL, size=f"{width}x{height}", seconds=round(frames / 24, 2),
                frames=frames, first_frame=str(ref) if ref else None, out=str(out))
    print(f"[plan] video {json.dumps(plan, ensure_ascii=False)}")
    print(f"[prompt] {ns.prompt}")
    if ns.dry_run:
        print("[dry-run] 未提交")
        return 0

    payload = {"prompt": ns.prompt, "size": f"{width}x{height}", "seconds": seconds}
    if ref:
        ext = ref.suffix.lstrip(".").lower() or "png"
        payload["image"] = f"data:image/{'jpeg' if ext in ('jpg', 'jpeg') else ext};base64," + \
                           base64.b64encode(ref.read_bytes()).decode("ascii")

    t0 = time.time()
    job = post_json(f"{VIDEO_BASE}/videos", payload, timeout=120)
    job_id = job.get("id")
    if not job_id:
        print(f"[error] 提交失败：{job}", file=sys.stderr)
        return 1
    print(f"[submit] job={job_id} status={job.get('status')}")

    deadline = t0 + float(ENV.get("COMFY_VIDEO_TIMEOUT") or 3600)
    status = None
    while time.time() < deadline:
        time.sleep(POLL_INTERVAL)
        view = get_json(f"{VIDEO_BASE}/videos/{job_id}", timeout=60)
        status = view.get("status")
        print(f"[poll] {status} {time.time() - t0:.0f}s", flush=True)
        if status == "COMPLETED":
            url = view.get("video_url") or view.get("url")
            if not url:
                print("[error] COMPLETED 但没有 url", file=sys.stderr)
                return 1
            blob = request(url, None, 300)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(blob)
            print(f"OUT {out} {width}x{height} {len(blob)} {frames / 24:.2f}s")
            print(f"[time] {time.time() - t0:.1f}s")
            return 0
        if status in ("FAILED", "ERROR"):
            print(f"[error] 任务失败：{view.get('error')}", file=sys.stderr)
            return 1
    print(f"[error] 等待超时（{deadline - t0:.0f}s），任务 {job_id} 最后状态 {status}", file=sys.stderr)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="本机生成层：qwen-image-2.1 生图 / minimax-h3 生视频")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="查服务与模型（替代 Renoise 的 get_account）").set_defaults(func=cmd_list)

    pi = sub.add_parser("image", help="文生图")
    pi.add_argument("--prompt", required=True)
    pi.add_argument("--out", required=True)
    pi.add_argument("--ratio", default=DEFAULT_RATIO_IMAGE, help="16:9 / 9:16 / 1:1 / WxH")
    pi.add_argument("--n", type=int, default=1)
    pi.add_argument("--steps", type=int, default=25)
    pi.add_argument("--cfg", type=float, default=4.0)
    pi.add_argument("--seed", type=int, default=None)
    pi.add_argument("--dry-run", action="store_true")
    pi.set_defaults(func=cmd_image)

    pv = sub.add_parser("video", help="文生视频 / 首帧生视频")
    pv.add_argument("--prompt", required=True)
    pv.add_argument("--out", required=True)
    pv.add_argument("--ratio", default=DEFAULT_RATIO_VIDEO)
    pv.add_argument("--seconds", type=float, default=5.0, help="1–15 秒")
    pv.add_argument("--first-frame", default=None, help="首帧图路径（对应 Renoise 的 first_frame）")
    pv.add_argument("--dry-run", action="store_true")
    pv.set_defaults(func=cmd_video)

    ns = ap.parse_args()
    return ns.func(ns)


if __name__ == "__main__":
    sys.exit(main())
