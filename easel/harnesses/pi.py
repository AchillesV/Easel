"""pi coding agent: private stdio RPC, one persistent process per conversation.

pi (`@earendil-works/pi-coding-agent`) speaks a line-delimited JSON protocol in
`--mode rpc`: commands go in as `{"type": "prompt", ...}`, events come back with
`text_delta` / `tool_execution_start` / `agent_end`. It has no ACP mode, so this
adapter owns the process instead of reusing the JSON-RPC client in rpc.py.
"""
from __future__ import annotations

import asyncio
import base64
import dataclasses
import hashlib
import json
import os
import shlex
import uuid
from pathlib import Path

from .base import Descriptor, HarnessError, RunRequest
from .commands import pi_command
from .workspace import harness_instructions

DESCRIPTOR = Descriptor(
    "pi",
    "pi Agent",
    "pi CLI · stdio JSON 事件流",
    "npm install -g @earendil-works/pi-coding-agent",
)

IDLE_SECONDS = 300
_SESSIONS: dict[str, dict] = {}


def _read_only_tools() -> list[str]:
    return ["--tools", "read,grep,find,ls"]


def _command(request: RunRequest) -> list[str]:
    node, script = pi_command()
    command = [node, script, "--mode", "rpc",
               # Extensions and skill discovery both scan large trees here and block
               # startup for minutes; Easel injects its own instructions instead.
               "--no-extensions", "--no-skills"]
    if request.sandbox == "read-only":
        command += _read_only_tools()
    else:
        command += ["--approve"]
    if request.native_id:
        command += ["--session-id", request.native_id]
    model = (request.model or "").strip()
    if model:
        provider, separator, name = model.partition("/")
        if separator and provider and name:
            command += ["--provider", provider, "--model", name]
        else:
            command += ["--model", model]
    extra = (request.env.get("EASEL_PI_ARGS") or "").strip()
    if extra:
        command += shlex.split(extra, posix=False)
    return command


def _model_failure(detail: str) -> str:
    """A model-side error, phrased so the user knows where to look."""
    lowered = detail.lower()
    if "exceed_context_size" in lowered or "exceeds the available context size" in lowered:
        return ("模型上下文窗口不够：本轮请求超过了服务端可用的上下文上限，"
                "pi 的自动压缩也压不下去（压缩请求同样超窗）。"
                "请新开一个对话，或把 llama-server 的 -c 调大。原始报错：" + detail)
    return (f"pi 调用模型失败：{detail}（请确认 models.json 里的 baseUrl 可达；"
            f"本地推理服务是否已启动、端口是否对得上）")


def _instructions_file(request: RunRequest) -> Path:
    """Write the shared workspace prompt to a file; pi accepts a path here."""
    target = request.cwd / "outputs" / "_harness" / "pi-instructions.md"
    try:
        text = harness_instructions(request)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or target.read_text(encoding="utf-8") != text:
            target.write_text(text, encoding="utf-8")
    except (OSError, HarnessError):
        return target
    return target


def _images(request: RunRequest) -> list[dict]:
    payload = []
    for name in request.images:
        path = Path(name)
        if not path.is_file():
            continue
        mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        try:
            data = base64.b64encode(path.read_bytes()).decode("ascii")
        except OSError:
            continue
        payload.append({"type": "image", "data": data, "mimeType": mime})
    return payload


class _PiSession:
    def __init__(self, request: RunRequest):
        self.request = request
        self.command = _command(request)
        self.process = None
        self.reader = None
        self.stderr = None
        self.events: asyncio.Queue = asyncio.Queue()
        self.native_id = request.native_id
        self.busy = False
        self.closed = False
        self.sequence = 0
        self.stderr_tail = ""

    async def __aenter__(self):
        env = {**self.request.env, "EASEL_ROOT": str(self.request.cwd.resolve())}
        try:
            self.process = await asyncio.create_subprocess_exec(
                *self.command, cwd=str(self.request.cwd), env=env,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, limit=64 * 1024 * 1024,
                start_new_session=os.name != "nt")
        except OSError as error:
            raise HarnessError(
                "无法启动 pi CLI，请确认已安装 @earendil-works/pi-coding-agent") from error
        self.reader = asyncio.create_task(self._read())
        self.stderr = asyncio.create_task(self._drain_stderr())
        return self

    async def _read(self):
        try:
            while True:
                line = await self.process.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    event = json.loads(text)
                except ValueError:
                    continue  # pi prints plain-text warnings on stdout
                if isinstance(event, dict):
                    await self.events.put(event)
        except (asyncio.CancelledError, ValueError):
            pass
        finally:
            await self.events.put({"type": "__closed"})

    async def _drain_stderr(self):
        while chunk := await self.process.stderr.read(8192):
            self.stderr_tail = (self.stderr_tail + chunk.decode("utf-8", errors="replace"))[-2000:]

    async def send(self, message: dict):
        try:
            self.process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
            await self.process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as error:
            raise HarnessError("pi 进程已退出，请检查 CLI 安装与模型配置") from error

    async def prompt(self, text: str, images: list[dict], emit, bind) -> None:
        # Drain trailing events of the previous turn (`agent_settled` etc.) so a
        # stale terminal event can never be read as this turn's completion — that
        # made the next turn look "instantly finished with no output".
        while not self.events.empty():
            self.events.get_nowait()
        self.sequence += 1
        payload = {"id": f"t{self.sequence}", "type": "prompt", "message": text}
        if images:
            payload["images"] = images
        last_error = ""
        last_trunc = ""
        await self.send(payload)
        while True:
            event = await self.events.get()
            kind = event.get("type")
            if kind == "session":
                identifier = event.get("id")
                if isinstance(identifier, str) and identifier and identifier != self.native_id:
                    self.native_id = identifier
                    bind(identifier)
            elif kind == "message_update":
                delta = (event.get("assistantMessageEvent") or {})
                if delta.get("type") == "text_delta" and delta.get("delta"):
                    emit("token", delta["delta"])
                elif delta.get("type") == "thinking_delta" and delta.get("delta"):
                    # A 27B local model can spend minutes in reasoning before the
                    # first visible token; forwarding it keeps the UI alive.
                    emit("thinking", delta["delta"])
            elif kind == "message_end":
                message = event.get("message") or {}
                if message.get("role") == "assistant":
                    stop = message.get("stopReason")
                    if stop == "error":
                        last_error = str(message.get("errorMessage") or "").strip() or last_error
                    elif stop == "length":
                        # 输出撞 maxTokens 被截断。pi 不把它当错误，agent 就此停手，
                        # 运行记录却是 succeeded —— 界面显示"已完成"，其实文件一个字没落盘。
                        out_n = (message.get("usage") or {}).get("output")
                        last_trunc = (f"输出被截断：单条回复写满了 maxTokens"
                                      f"（{out_n or '?'} tokens），内容在中间被切断")
                    else:
                        last_trunc = ""
            elif kind == "tool_execution_start":
                name = event.get("toolName") or "工具"
                emit("activity", f"pi · 调用 {name}")
            elif kind in ("auto_compaction_end", "compaction_end"):
                emit("activity", "pi · 已自动压缩上下文")
            elif kind == "auto_retry_start":
                emit("activity",
                     f"pi · 模型调用失败，正在重试 {event.get('attempt', '?')}/"
                     f"{event.get('maxAttempts', '?')}…")
            elif kind == "auto_retry_end" and event.get("success") is False:
                detail = str(event.get("finalError") or last_error or "未知错误")[:300]
                raise HarnessError(_model_failure(detail))
            elif kind == "agent_end":
                # `turn_end` fires between tool rounds; only `agent_end` finishes a
                # run — but pi marks `willRetry` while its own auto-retry is still
                # running, and returning there abandoned the turn mid-retry.
                if event.get("willRetry"):
                    continue
                if last_error:
                    raise HarnessError(_model_failure(last_error))
                if last_trunc:
                    raise HarnessError(
                        last_trunc + "。这一轮没有提交完整文件，先去确认该写的文件是否真的存在；"
                        "长文件必须分段写：先写骨架，再用 edit 逐段追加，每段写完做一次语法检查。")
                return
            elif kind == "response" and event.get("success") is False:
                detail = str(event.get("error") or "pi 拒绝了该提示词")[:300]
                raise HarnessError(f"pi 提示词提交失败：{detail}")
            elif kind == "__closed":
                raise HarnessError(self.stderr_tail.strip()[-300:]
                                   or "pi 在本轮完成前退出，请检查 CLI 登录与模型配置")

    async def __aexit__(self, *arguments):
        self.closed = True
        if self.reader:
            self.reader.cancel()
        if self.process is not None:
            if os.name == "nt":
                if self.process.returncode is None:
                    killer = await asyncio.create_subprocess_exec(
                        "taskkill", "/PID", str(self.process.pid), "/T", "/F",
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                    try:
                        await asyncio.wait_for(killer.wait(), 5)
                    except asyncio.TimeoutError:
                        killer.kill()
            else:
                import signal
                try:
                    os.killpg(self.process.pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
            try:
                await asyncio.wait_for(self.process.wait(), 5)
            except asyncio.TimeoutError:
                self.process.kill()


def _signature(request: RunRequest) -> str:
    return hashlib.sha256(json.dumps([
        str(request.cwd.resolve()), sorted(request.env.items()), _command(request),
    ], ensure_ascii=True).encode("utf-8")).hexdigest()


async def _idle_close(key: str, session: _PiSession, delay: int):
    await asyncio.sleep(delay)
    entry = _SESSIONS.pop(key, None)
    if entry and not entry["session"].busy:
        await entry["session"].__aexit__()


async def close_sessions(session_key: str | None = None, *, runtime: str | None = None):
    if runtime not in (None, "pi"):
        return
    selected = [(key, entry) for key, entry in list(_SESSIONS.items())
                if session_key is None or key == session_key]
    for key, _ in selected:
        _SESSIONS.pop(key, None)
    for key, entry in selected:
        if entry.get("timer"):
            entry["timer"].cancel()
    for key, entry in selected:
        await entry["session"].__aexit__()


class PiAdapter:
    descriptor = DESCRIPTOR

    async def run(self, request: RunRequest, emit, ask, bind) -> None:
        # RPC mode never prints a session header, so Easel owns the session id:
        # generate it once, pass it back on every later turn, and let pi persist it.
        if not request.native_id:
            request = dataclasses.replace(request, native_id=uuid.uuid4().hex)
            bind(request.native_id)
        images = _images(request)
        instructions = _instructions_file(request)
        key = request.session_key or ""

        if not key:
            session = _PiSession(request)
            session.command += ["--append-system-prompt", str(instructions)]
            try:
                async with session:
                    await session.prompt(request.prompt, images, emit, bind)
            finally:
                pass
            return

        entry = _SESSIONS.get(key)
        if entry and entry["session"].busy:
            raise HarnessError("此 Agent 会话正在执行，请等待本轮完成")
        if entry and (entry["signature"] != _signature(request)
                      or entry["session"].native_id != request.native_id
                      or entry["session"].process is None
                      or entry["session"].process.returncode is not None):
            await _SESSIONS.pop(key)["session"].__aexit__()
            entry = None
        if entry and entry.get("timer"):
            entry["timer"].cancel()
            entry["timer"] = None
        if entry is None:
            session = _PiSession(request)
            session.command += ["--append-system-prompt", str(instructions)]
            await session.__aenter__()
            entry = {"session": session, "signature": _signature(request), "timer": None}
            _SESSIONS[key] = entry

        session = entry["session"]
        session.busy = True
        try:
            await session.prompt(request.prompt, images, emit, bind)
        except BaseException:
            # A half-finished turn can leave the process in an unknown state.
            if _SESSIONS.pop(key, None) is not None:
                await session.__aexit__()
            raise
        finally:
            if not session.closed:
                session.busy = False
        if not session.closed:
            entry["timer"] = asyncio.create_task(_idle_close(key, session, IDLE_SECONDS))


__all__ = ["PiAdapter", "DESCRIPTOR", "close_sessions"]
