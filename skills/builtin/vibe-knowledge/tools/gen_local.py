#!/usr/bin/env python3
"""gen_local.py —— 生成层薄壳：转调技能库的 ai-image-gen / ai-video-gen。

历史：原版直连本机 ComfyUI 桥接（tools/comfy_bridge.py）的 HTTP 接口。
现在不再自己发请求，改为转调 Easel 共享脚本，provider / 配置 / 校验统一由技能层负责：

    生图  →  skills/shared/scripts/ai_image.py  text2img
    生视频 →  skills/shared/scripts/ai_video.py  text2video | image2video

这样换 provider（本地 / dashscope / ark / kling / openai-compatible…）只改 .env，
不用改这份代码；也自动继承官方的 check / capabilities / 输出路径校验。

CLI 保持原样，vibe-knowledge 的文档和 assets.json 不用改：

    python3 gen_local.py list
    python3 gen_local.py image --prompt "[画风前缀], 长安城雪夜, wide shot" --out assets/img/p01.png --ratio 16:9 --seed 1234
    python3 gen_local.py video --prompt "snow drifts slowly, slow push-in" --out assets/clips/v01.mp4 \
        --ratio 16:9 --seconds 5 --first-frame assets/img/p01.png
    python3 gen_local.py image --prompt "..." --out x.png --dry-run

输出行格式固定，方便 agent 解析：
    OUT <path> <WxH> <bytes> [<seconds>s]

失败一律非零退出：直接透传官方脚本的退出码，不静默产出空文件。

注意：Easel 的产物路径规范要求输出落在 <root>/outputs/<主题>/ 下（见 skills/shared/scripts/output_paths.py）。
若 --ws 仍指向项目外（如桌面），官方脚本会拒绝写入——用 new_film.py 的 --ws 指到 outputs 下即可。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]                    # <root>/skills/builtin/vibe-knowledge


def _find_shared_scripts() -> Path:
    """定位共享脚本目录，兼容两种布局：
       项目仓：<root>/skills/shared/scripts/
       运行工作区（扁平化）：<ws>/shared/scripts/
    不写死层级，否则在 workspace 里 parents[4] 会算到 .openclaw-easel。
    """
    for p in Path(__file__).resolve().parents:
        for cand in (p / "skills/shared/scripts", p / "shared/scripts"):
            if (cand / "ai_image.py").is_file():
                return cand
    raise SystemExit("[error] 找不到 shared/scripts/ai_image.py —— 技能未正确同步，先跑 scripts/sync_if_stale.py")


def _find_root() -> Path:
    """项目根 = 含 outputs/ 的那一层，并把 outputs 符号链接解析回真实位置。

    运行工作区里 outputs 是指向项目 outputs 的符号链接，.env 只在项目根有一份，
    所以必须 resolve()，否则会拿到 workspace 而读不到 .env / 写错位置。
    """
    for p in Path(__file__).resolve().parents:
        out = p / "outputs"
        if out.is_dir():
            return out.resolve().parent
    return Path(__file__).resolve().parents[-1]


SHARED = _find_shared_scripts()
ROOT = _find_root()                                           # Easel 项目根 / 运行工作区
AI_IMAGE = SHARED / "ai_image.py"
AI_VIDEO = SHARED / "ai_video.py"
ENV_FILE = ROOT / ".env"
PY = sys.executable


# ── 配置（只读，用于判断是不是本地服务、决定要不要透传扩展字段）─────────
def load_env() -> dict:
    env: dict[str, str] = {}
    if ENV_FILE.exists():
        for raw in ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip().strip('"').strip("'")
    env.update({k: v for k, v in os.environ.items() if k.startswith(("IMG_", "VIDEO_"))})
    return env


ENV = load_env()
IMG_BASE = (ENV.get("IMG_BASE_URL") or "").rstrip("/")
VIDEO_PROVIDER = ENV.get("VIDEO_PROVIDER") or ""

LOCAL_HOSTS = ("127.0.0.1", "localhost", "0.0.0.0", "::1")


def is_local(url: str) -> bool:
    """自建/本地服务才吃得下 seed/steps/cfg 这类扩展字段，云端会 400。"""
    if not url:
        return False
    return any(h in url for h in LOCAL_HOSTS) or url.startswith(("http://192.168.", "http://10."))


# ── 尺寸 / 时长 ───────────────────────────────────────────────────
def parse_size(text: str | None, default: tuple[int, int]) -> tuple[int, int]:
    """16:9 / 9:16 / 1:1 / 1024x1536 → (w, h)，对齐到 32 的倍数（latent 要求）。"""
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


def to_ratio(text: str | None, default: str = "16:9") -> str:
    """把 16:9 / 1344x768 都归一成 '16:9' 形式的比例字符串（ai_video 要比例，不要像素）。"""
    if not text:
        return default
    t = text.strip().lower().replace("*", "x")
    if ":" in t:
        return t
    if "x" in t:
        w, _, h = t.partition("x")
        if w.isdigit() and h.isdigit():
            from math import gcd
            g = gcd(int(w), int(h)) or 1
            return f"{int(w)//g}:{int(h)//g}"
    return default


# ── 执行 ─────────────────────────────────────────────────────────
def run(cmd: list[str]) -> int:
    print(f"[cmd] {' '.join(str(c) for c in cmd)}", flush=True)
    return subprocess.run(cmd).returncode


def common_tail(args_extra: list[str]) -> list[str]:
    return args_extra + (["--env-file", str(ENV_FILE)] if ENV_FILE.exists() else [])


# ── 命令 ─────────────────────────────────────────────────────────
def cmd_list(_: argparse.Namespace) -> int:
    print("=" * 12, "AI 生图（ai-image-gen）", "=" * 12)
    rc_img = run([PY, str(AI_IMAGE), "check"] + common_tail([]))
    print("=" * 12, "AI 视频（ai-video-gen）", "=" * 12)
    cmd = [PY, str(AI_VIDEO), "check"]
    if VIDEO_PROVIDER:
        cmd += ["--provider", VIDEO_PROVIDER]
    rc_vid = run(cmd + common_tail([]))
    if rc_img or rc_vid:
        print("\n[提示] 有 provider 未就绪。按上面提示补 .env；本地服务要先起 python tools/comfy_bridge.py",
              file=sys.stderr)
    return 0 if (rc_img == 0 and rc_vid == 0) else 1


def cmd_image(ns: argparse.Namespace) -> int:
    width, height = parse_size(ns.ratio, (1024, 1024))
    out = Path(ns.out).expanduser().resolve()
    extra: dict = {"steps": ns.steps, "cfg": ns.cfg}
    if ns.seed is not None:
        extra["seed"] = ns.seed
    passthrough = extra if is_local(IMG_BASE) else {}

    plan = dict(engine="ai-image-gen/ai_image.py", provider=IMG_BASE or "(.env)",
                size=f"{width}x{height}", n=ns.n, extra=passthrough, out=str(out))
    print(f"[plan] image {json.dumps(plan, ensure_ascii=False)}")
    print(f"[prompt] {ns.prompt}")

    cmd = [PY, str(AI_IMAGE), "text2img",
           "--prompt", ns.prompt, "--size", f"{width}x{height}",
           "--n", str(ns.n), "-o", str(out)]
    if passthrough:
        cmd += ["--extra", json.dumps(passthrough, ensure_ascii=False)]
    cmd = common_tail(cmd)

    if ns.dry_run:
        print(f"[dry-run] 未提交：{' '.join(str(c) for c in cmd)}")
        return 0

    rc = run(cmd)
    if rc != 0:
        print(f"[error] ai_image.py 退出码 {rc}", file=sys.stderr)
        return rc
    files = [out] if out.is_file() else sorted(out.glob("*"))
    if not files:
        print("[error] 官方脚本返回成功但没找到产物", file=sys.stderr)
        return 1
    for f in files:
        if f.is_file():
            print(f"OUT {f} {width}x{height} {f.stat().st_size}")
    return 0


def cmd_video(ns: argparse.Namespace) -> int:
    seconds = max(1, min(15, int(round(float(ns.seconds)))))
    ratio = to_ratio(ns.ratio, "16:9")
    out = Path(ns.out).expanduser().resolve()
    ref = Path(ns.first_frame).expanduser().resolve() if ns.first_frame else None
    if ref and not ref.exists():
        print(f"[error] 首帧图不存在：{ref}", file=sys.stderr)
        return 1

    mode = "image2video" if ref else "text2video"
    plan = dict(engine=f"ai-video-gen/ai_video.py {mode}", provider=VIDEO_PROVIDER or "(.env)",
                ratio=ratio, seconds=seconds, first_frame=str(ref) if ref else None, out=str(out))
    print(f"[plan] video {json.dumps(plan, ensure_ascii=False)}")
    print(f"[prompt] {ns.prompt}")

    cmd = [PY, str(AI_VIDEO), mode]
    if ref:
        cmd += ["--image", str(ref)]
    cmd += ["--prompt", ns.prompt, "--ratio", ratio, "--duration", str(seconds), "-o", str(out)]
    if VIDEO_PROVIDER:
        cmd += ["--provider", VIDEO_PROVIDER]
    cmd = common_tail(cmd)

    if ns.dry_run:
        print(f"[dry-run] 未提交：{' '.join(str(c) for c in cmd)}")
        return 0

    rc = run(cmd)
    if rc != 0:
        print(f"[error] ai_video.py 退出码 {rc}", file=sys.stderr)
        return rc
    if not out.is_file():
        print("[error] 官方脚本返回成功但没找到产物", file=sys.stderr)
        return 1
    print(f"OUT {out} {ratio} {out.stat().st_size} {seconds}s")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="生成层薄壳：转调 ai-image-gen（生图）/ ai-video-gen（生视频）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="查两个生成技能的就绪状态（转调 ai_image.py / ai_video.py check）"
                   ).set_defaults(func=cmd_list)

    pi = sub.add_parser("image", help="文生图")
    pi.add_argument("--prompt", required=True)
    pi.add_argument("--out", required=True)
    pi.add_argument("--ratio", default="1024x1024", help="16:9 / 9:16 / 1:1 / WxH")
    pi.add_argument("--n", type=int, default=1)
    pi.add_argument("--steps", type=int, default=25, help="仅本地服务透传")
    pi.add_argument("--cfg", type=float, default=4.0, help="仅本地服务透传")
    pi.add_argument("--seed", type=int, default=None, help="仅本地服务透传；复现同一张图用")
    pi.add_argument("--dry-run", action="store_true")
    pi.set_defaults(func=cmd_image)

    pv = sub.add_parser("video", help="文生视频 / 首帧生视频")
    pv.add_argument("--prompt", required=True)
    pv.add_argument("--out", required=True)
    pv.add_argument("--ratio", default="16:9")
    pv.add_argument("--seconds", type=float, default=5.0, help="1–15 秒（按整秒提交）")
    pv.add_argument("--first-frame", default=None, help="首帧图路径；给了就走 image2video")
    pv.add_argument("--dry-run", action="store_true")
    pv.set_defaults(func=cmd_video)

    ns = ap.parse_args()
    return ns.func(ns)


if __name__ == "__main__":
    sys.exit(main())
