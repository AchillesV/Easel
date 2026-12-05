#!/usr/bin/env python
"""查看 Easel 里一次执行的完整过程（思考 / 工具调用 / 工具返回 / 最终答复）。

技能库的「运行」是同步接口，界面上只有转圈和最终结果；过程本身落在 pi 的
原生会话 jsonl 里。这个脚本把它读成人能看的时间线，不用再手动翻文件。

    python tools/show_run.py list            最近 15 次执行
    python tools/show_run.py list 40         最近 40 次
    python tools/show_run.py show <会话id>    那次执行的完整过程
    python tools/show_run.py show <会话id> --full   不截断
    python tools/show_run.py watch <会话id>   跟一个正在跑的轮次

会话 id 可以省略前缀：`show web-1796226786363` 与 `show 1796226786363` 等价。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SESSIONS = ROOT / "outputs" / "_sessions"
FALLBACK_ROOTS = [os.environ.get("USERPROFILE"), os.environ.get("HOME"),
                  os.environ.get("TEMP")]


def pi_root() -> Path | None:
    """pi 的会话目录。Easel 子进程环境没有 USERPROFILE 时 Path.home() 会抛异常，
    所以逐级回退，而不是直接 home()。"""
    for base in FALLBACK_ROOTS:
        if base:
            candidate = Path(base) / ".pi" / "agent" / "sessions"
            if candidate.is_dir():
                return candidate
    return None


def binding(session_id: str) -> dict:
    digest = hashlib.sha256(session_id.encode()).hexdigest()
    path = SESSIONS / "harness" / f"{digest}.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def snapshot(session_id: str) -> dict:
    path = SESSIONS / f"web_{session_id}.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def pi_file(session_id: str) -> Path | None:
    native = binding(session_id).get("native_id")
    if not native:
        return None
    root = pi_root()
    if root is None:
        return None
    hits = sorted(root.glob(f"*/{native}.jsonl")) or sorted(root.glob(f"*/*{native}*"))
    return hits[-1] if hits else None


def job_file(turn_id: str) -> Path | None:
    if not turn_id:
        return None
    path = SESSIONS / "jobs" / f"{turn_id}.jsonl"
    return path if path.is_file() else None


def classify(session_id: str) -> str:
    if session_id.startswith("web-"):
        return "技能"
    if session_id.startswith("mx"):
        return "对话"
    return "其他"


def summary(text: str, limit: int = 70) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def cmd_list(args: list[str]) -> int:
    try:
        wanted = int(args[0]) if args else 15
    except ValueError:
        wanted = 15
    rows = sorted(SESSIONS.glob("web_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not rows:
        print("还没有任何执行记录（outputs/_sessions 下没有快照）")
        return 0
    print(f"{'时间':<17} {'类型':<5} {'会话':<22} 结果摘要")
    print("-" * 100)
    shown = 0
    import time
    for path in rows:
        session_id = path.name[len("web_"):-len(".json")]
        data = snapshot(session_id)
        # 只列真正跑过的：有 turn_id 或已有终态
        if not data.get("turn_id") and not data.get("text"):
            continue
        stamp = time.strftime("%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
        status = data.get("status") or "?"
        text = summary((data.get("text") or "").replace("\n", " "), 56)
        print(f"{stamp:<17} {classify(session_id):<5} {session_id:<22} [{status}] {text}")
        shown += 1
        if shown >= wanted:
            break
    print("-" * 100)
    print("看过程：python tools/show_run.py show <会话id>")
    return 0


def _clip(text: str, limit: int, full: bool) -> str:
    flat = (text or "").strip()
    if full or len(flat) <= limit:
        return flat
    return flat[:limit].rstrip() + f"… (+{len(flat) - limit} 字)"


def render_pi(path: Path, full: bool) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    step = 0
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind in ("session", "model_change", "thinking_level_change"):
            continue
        message = event.get("message") or {}
        role = message.get("role")
        content = message.get("content")
        if not isinstance(content, list):
            continue
        step += 1
        if role == "user":
            body = " ".join(c.get("text", "") for c in content if c.get("type") == "text")
            print(f"\n[{step}] 输入  {_clip(body, 400, full)}")
        elif role == "toolResult":
            body = " ".join(c.get("text", "") for c in content if c.get("type") == "text")
            print(f"     ← 返回  {_clip(body, 300, full)}")
        else:
            for block in content:
                btype = block.get("type")
                if btype == "thinking":
                    thought = block.get("thinking") or ""
                    if thought.strip():
                        print(f"\n[{step}] 思考  {_clip(thought, 320, full)}")
                elif btype == "toolCall":
                    name = block.get("name") or "?"
                    raw = block.get("arguments")
                    if isinstance(raw, str):
                        try:
                            raw = json.loads(raw)
                        except ValueError:
                            pass
                    detail = json.dumps(raw, ensure_ascii=False) if not isinstance(raw, str) else raw
                    print(f"     → 调用 {name}  {_clip(detail, 260, full)}")
                elif btype == "text":
                    text = block.get("text") or ""
                    if text.strip():
                        print(f"\n[{step}] 答复\n{_clip(text, 2000, full)}")


def render_job(path: Path, full: bool) -> None:
    """没有 pi 会话时的退路：读服务端事件流（activity/thinking/token）。"""
    print("（未找到 pi 原生会话，改读服务端事件流）")
    buffered: list[str] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("event")
        data = event.get("data")
        if kind == "token":
            buffered.append(data or "")
        elif kind in ("activity", "thinking", "error"):
            if buffered:
                print("\n答复 " + _clip("".join(buffered), 1200, full))
                buffered.clear()
            label = {"activity": "动作", "thinking": "思考", "error": "错误"}[kind]
            print(f"{label}  {_clip(str(data or ''), 320, full)}")
    if buffered:
        print("\n答复 " + _clip("".join(buffered), 1200, full))


def cmd_show(args: list[str]) -> int:
    if not args:
        print("用法：python tools/show_run.py show <会话id> [--full]")
        return 2
    full = "--full" in args
    session_id = next(a for a in args if not a.startswith("--"))
    if session_id.startswith("web_") or session_id.endswith(".json"):
        session_id = session_id.replace("web_", "", 1).replace(".json", "")
    known = {p.name[len("web_"):-len(".json")] for p in SESSIONS.glob("web_*.json")}
    known |= {p.name[:-len(".json")] for p in (SESSIONS / "harness").glob("*.json")
              } if (SESSIONS / "harness").is_dir() else set()
    candidate = None
    if session_id in known:
        candidate = session_id
    else:
        for name in sorted(known):
            if name.endswith(session_id) or session_id in name:
                candidate = name
                break
    if candidate is None:
        print(f"找不到会话 {session_id}。先跑 `python tools/show_run.py list` 看有哪些。")
        return 1
    session_id = candidate

    data = snapshot(session_id)
    record = binding(session_id)
    path = pi_file(session_id)
    print(f"会话   {session_id}（{classify(session_id)}）")
    if record.get("runtime"):
        print(f"引擎   {record['runtime']}")
    if data.get("turn_id"):
        print(f"任务   {data['turn_id']}")
    if data.get("status"):
        print(f"状态   {data['status']}")
    print(f"过程   {path if path else '（无 pi 会话文件）'}")
    print("=" * 100)
    if path is not None:
        render_pi(path, full)
    else:
        fallback = job_file(data.get("turn_id", ""))
        if fallback is None:
            print("这次执行没有留下可读的过程记录。")
            return 1
        render_job(fallback, full)
    final = (data.get("text") or "").strip()
    if final:
        print("\n" + "=" * 100)
        print("最终结果快照\n" + _clip(final, 1200 if not full else len(final), full))
    return 0


def latest_turn(session_id: str) -> str:
    """该会话最近一轮的 turn_id：优先查任务账本，其次看结果快照。"""
    import sqlite3
    db = SESSIONS / "runs.sqlite3"
    if db.is_file():
        try:
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
                row = conn.execute(
                    "SELECT turn_id FROM runs WHERE session_id=? ORDER BY rowid DESC LIMIT 1",
                    (session_id,)).fetchone()
            if row:
                return row[0]
        except sqlite3.Error:
            pass
    return snapshot(session_id).get("turn_id", "")


def cmd_watch(args: list[str]) -> int:
    """跟着一个正在跑的轮次看过程：动作行 + 每 5 秒一次进度。"""
    import time
    if not args:
        print("用法：python tools/show_run.py watch <会话id>")
        return 2
    session_id = args[0]
    turn = latest_turn(session_id)
    if not turn:
        print(f"会话 {session_id} 没有任务记录")
        return 1
    path = job_file(turn)
    if path is None:
        print(f"任务 {turn} 还没有事件流（可能刚提交）")
        return 1
    print(f"跟随  {session_id} / {turn}\n{path}\n按 Ctrl+C 结束\n" + "=" * 90)
    offset = 0
    think = reply = 0
    last_tick = time.time()
    try:
        while True:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(offset)
                chunk = fh.read()
                offset = fh.tell()
            for line in chunk.splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                kind, data = event.get("event"), event.get("data")
                if kind == "activity":
                    print(f"  · 动作  {data}")
                elif kind == "error":
                    print(f"  ! 错误  {data}")
                elif kind == "thinking":
                    think += len(str(data or ""))
                elif kind == "token":
                    reply += len(str(data or ""))
                elif kind == "done":
                    print(f"\n完成：思考 {think} 字 / 正文 {reply} 字")
                    return 0
            now = time.time()
            if now - last_tick >= 5:
                print(f"  … 思考 {think} 字 / 正文 {reply} 字")
                last_tick = now
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n已停止跟随")
        return 0


def main() -> int:
    argv = sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    action, rest = argv[0], argv[1:]
    if action == "list":
        return cmd_list(rest)
    if action == "show":
        return cmd_show(rest)
    if action == "watch":
        return cmd_watch(rest)
    print(f"未知命令 {action}\n")
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
