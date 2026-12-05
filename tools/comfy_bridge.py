#!/usr/bin/env python3
"""comfy_bridge.py — OpenAI 兼容桥接，把 ComfyUI 的本地模型接进 Easel 媒体技能。

Easel 的生图 / 生视频技能只认 OpenAI 形状的接口：

    生图  POST {base}/images/generations  →  {data:[{b64_json|url}]}
    生视频 POST {base}/videos             →  {id}，再 GET {base}/videos/{id} 轮询
          轮询结果 status 为 COMPLETED 时带视频 URL

ComfyUI 不提供这些端点，但提供 /prompt（提交 API 格式工作流）、/history/{id}
（取结果）和 /view（取文件）。本服务把两边对上：

    qwen-image-2.1  ← Qwen Image 2.1（文生图，本地 UNET int8）
    minimax-h3      ← MiniMax H3 Ref2VA（文生/图生视频，原生带音频）

只用标准库，单文件，无第三方依赖。

用法：
    python tools/comfy_bridge.py                 # 默认 127.0.0.1:8190
    python tools/comfy_bridge.py --port 8190
环境变量：
    COMFYUI_BASE_URL   默认 http://127.0.0.1:8188
    COMFY_BRIDGE_PORT  默认 8190
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COMFY = (os.environ.get("COMFYUI_BASE_URL") or "http://127.0.0.1:8188").rstrip("/")
PORT = int(os.environ.get("COMFY_BRIDGE_PORT") or 8190)
PUBLIC_BASE = os.environ.get("COMFY_BRIDGE_PUBLIC_URL") or f"http://127.0.0.1:{PORT}"

IMAGE_MODEL = "qwen-image-2.1"
VIDEO_MODEL = "minimax-h3"

IMAGE_UNET = "qwen_image_2.1_int8_convrot.safetensors"
IMAGE_CLIP = "qwen3vl_8b_int8_convrot.safetensors"
IMAGE_VAE = "qwen_image_2.1_vae_bf16.safetensors"

H3_UNET = "minimax_h3_ref2va_pruned_int8_convrot.safetensors"
H3_CLIP = "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
H3_VIDEO_VAE = "minimax_h3_video_vae_fp16.safetensors"
H3_AUDIO_VAE = "minimax_h3_audio_vae_fp32.safetensors"

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()


# ── ComfyUI 基础调用 ────────────────────────────────────────────────
def comfy_json(path: str, payload: dict | None = None, timeout: float = 30):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        f"{COMFY}{path}", data=data,
        headers={"Content-Type": "application/json"} if data else {},
        method="POST" if data else "GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def comfy_bytes(path: str, timeout: float = 120) -> bytes:
    with urllib.request.urlopen(f"{COMFY}{path}", timeout=timeout) as response:
        return response.read()


def submit(graph: dict) -> str:
    result = comfy_json("/prompt", {"prompt": graph, "client_id": uuid.uuid4().hex})
    if "prompt_id" not in result:
        raise RuntimeError(f"ComfyUI 拒绝了工作流：{json.dumps(result, ensure_ascii=False)[:600]}")
    if result.get("node_errors"):
        raise RuntimeError(f"工作流节点参数无效：{json.dumps(result['node_errors'], ensure_ascii=False)[:600]}")
    return result["prompt_id"]


def wait_result(prompt_id: str, timeout: float, interval: float = 2.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            history = comfy_json(f"/history/{prompt_id}", timeout=20)
        except (urllib.error.URLError, TimeoutError):
            history = {}
        entry = history.get(prompt_id)
        if entry:
            status = entry.get("status") or {}
            if status.get("status_str") == "error":
                messages = [m for m in status.get("messages") or [] if m and m[0] == "execution_error"]
                detail = messages[0][1] if messages else {}
                raise RuntimeError(str(detail.get("exception_message") or "ComfyUI 执行失败")[:400])
            if status.get("completed"):
                return entry
        time.sleep(interval)
    raise TimeoutError(f"ComfyUI 在 {int(timeout)}s 内没有完成，任务可能仍在队列中（prompt_id={prompt_id}）")


def first_output(entry: dict, keys: tuple[str, ...]) -> dict | None:
    outputs = entry.get("outputs") or {}
    for node in outputs.values():
        for key in keys:
            items = node.get(key)
            if isinstance(items, list) and items:
                item = items[0]
                if isinstance(item, dict) and item.get("filename"):
                    return item
    return None


def view_url(item: dict) -> str:
    query = urllib.parse.urlencode({
        "filename": item["filename"],
        "subfolder": item.get("subfolder") or "",
        "type": item.get("type") or "output",
    })
    return f"/view?{query}"


# ── 工作流 ──────────────────────────────────────────────────────────
def snap(value: int, step: int = 32, low: int = 256) -> int:
    return max(low, int(round(value / step)) * step)


def parse_size(text: str | None, default: tuple[int, int]) -> tuple[int, int]:
    """支持 1024x1536 / 1024*1536 / 16:9，统一对齐到 32 的倍数。"""
    if not text:
        return default
    text = str(text).strip().lower().replace("*", "x")
    match = re.fullmatch(r"(\d{3,5})x(\d{3,5})", text)
    if match:
        return snap(int(match.group(1))), snap(int(match.group(2)))
    match = re.fullmatch(r"(\d{1,2}):(\d{1,2})", text)
    if match:
        width_ratio, height_ratio = int(match.group(1)), int(match.group(2))
        area = default[0] * default[1]
        width = (area * width_ratio / height_ratio) ** 0.5
        return snap(width), snap(width * height_ratio / width_ratio)
    return default


def image_graph(prompt: str, width: int, height: int, seed: int,
                steps: int = 25, cfg: float = 4.0) -> dict:
    return {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": IMAGE_UNET, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": IMAGE_CLIP, "type": "qwen_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": IMAGE_VAE}},
        "4": {"class_type": "TextEncodeQwenImage21",
              "inputs": {"clip": ["2", 0], "prompt": prompt, "negative_prompt": "",
                         "resolution": 1024, "images": []}},
        "5": {"class_type": "EmptyLatentImage",
              "inputs": {"width": width, "height": height, "batch_size": 1}},
        "6": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "seed": seed, "steps": steps, "cfg": cfg,
                         "sampler_name": "euler", "scheduler": "simple",
                         "positive": ["4", 0], "negative": ["4", 1],
                         "latent_image": ["5", 0], "denoise": 1.0}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["3", 0]}},
        "8": {"class_type": "SaveImage",
              "inputs": {"images": ["7", 0], "filename_prefix": "easel_image"}},
    }


def h3_frames(seconds: float) -> int:
    """24fps，并对齐到模型要求的 17k+5 帧网格。"""
    frames = max(5, int(round(seconds * 24)))
    return frames + (5 - frames % 17) % 17


def video_graph(prompt: str, width: int, height: int, frames: int, seed: int,
                image_node: str | None = None, steps: int = 20) -> dict:
    graph = {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": H3_UNET, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": H3_CLIP, "type": "minimax", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": H3_VIDEO_VAE}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": H3_AUDIO_VAE}},
        "5": {"class_type": "MiniMaxH3ReferenceToVideo",
              "inputs": {"clip": ["2", 0], "vae": ["3", 0], "audio_vae": ["4", 0],
                         "prompt": prompt, "width": width, "height": height,
                         "length": frames, "ref_image_size": "match"}},
        "6": {"class_type": "BasicGuider",
              "inputs": {"model": ["1", 0], "conditioning": ["5", 0]}},
        "7": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
        "8": {"class_type": "BasicScheduler",
              "inputs": {"model": ["1", 0], "scheduler": "simple",
                         "steps": steps, "denoise": 1.0}},
        "9": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "10": {"class_type": "SamplerCustomAdvanced",
               "inputs": {"noise": ["9", 0], "guider": ["6", 0], "sampler": ["7", 0],
                          "sigmas": ["8", 0], "latent_image": ["5", 1]}},
        "11": {"class_type": "VAEDecode", "inputs": {"samples": ["10", 0], "vae": ["3", 0]}},
        "12": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["10", 0], "vae": ["4", 0]}},
        "13": {"class_type": "CreateVideo",
               "inputs": {"images": ["11", 0], "audio": ["12", 0], "fps": 24, "bit_depth": 8}},
        "14": {"class_type": "SaveVideo",
               "inputs": {"video": ["13", 0], "filename_prefix": "easel_video",
                          "format": "auto", "codec": "auto"}},
    }
    if image_node:
        graph["5"]["inputs"]["ref_images"] = {"ref_image_0": [image_node, 0]}
    return graph


def upload_image(data: bytes, filename: str) -> str:
    """把首帧/参考图放进 ComfyUI 的 input 目录，返回可给 LoadImage 用的名字。"""
    boundary = "----easel" + uuid.uuid4().hex
    body = b"".join([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="image"; filename="{filename}"\r\n'.encode(),
        b"Content-Type: image/png\r\n\r\n", data, b"\r\n",
        f"--{boundary}\r\n".encode(),
        b'Content-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n',
        f"--{boundary}--\r\n".encode(),
    ])
    request = urllib.request.Request(
        f"{COMFY}/upload/image", data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read().decode("utf-8"))
    name = result.get("name") or filename
    subfolder = result.get("subfolder") or ""
    return f"{subfolder}/{name}" if subfolder else name


def decode_image(value: str) -> tuple[bytes, str] | None:
    """data:image/png;base64,... → (bytes, 扩展名)。"""
    match = re.match(r"data:image/(\w+);base64,(.+)", value or "", re.S)
    if not match:
        return None
    try:
        return base64.b64decode(match.group(2)), match.group(1)
    except (ValueError, base64.binascii.Error):
        return None


# ── 端点实现 ────────────────────────────────────────────────────────
def generate_images(payload: dict) -> dict:
    prompt = (payload.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("prompt 不能为空")
    width, height = parse_size(payload.get("size"), (1024, 1024))
    count = max(1, min(4, int(payload.get("n") or 1)))
    steps = int(payload.get("steps") or 25)
    cfg = float(payload.get("cfg") or 4.0)
    seed = int(payload.get("seed") or int(time.time() * 1000) % 2_000_000_000)
    data = []
    for index in range(count):
        graph = image_graph(prompt, width, height, seed + index, steps=steps, cfg=cfg)
        prompt_id = submit(graph)
        entry = wait_result(prompt_id, timeout=float(os.environ.get("COMFY_IMAGE_TIMEOUT") or 600))
        item = first_output(entry, ("images",))
        if not item:
            raise RuntimeError("ComfyUI 完成但没有返回图片")
        content = comfy_bytes(view_url(item), timeout=180)
        data.append({
            "b64_json": base64.b64encode(content).decode("ascii"),
            "url": f"{PUBLIC_BASE}/files/{urllib.parse.quote(item['filename'])}"
                   f"?subfolder={urllib.parse.quote(item.get('subfolder') or '')}",
            "revised_prompt": prompt,
        })
    return {"created": int(time.time()), "data": data}


def run_video_job(job_id: str, payload: dict):
    def update(**fields):
        with JOBS_LOCK:
            JOBS[job_id].update(fields)

    try:
        prompt = (payload.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("prompt 不能为空")
        width, height = parse_size(payload.get("size"), (1344, 768))
        seconds = float(payload.get("seconds") or 5)
        seconds = max(1.0, min(15.0, seconds))
        frames = h3_frames(seconds)
        image_node = None
        image_value = payload.get("image")
        if isinstance(image_value, str) and image_value.startswith("data:image/"):
            decoded = decode_image(image_value)
            if decoded:
                raw, extension = decoded
                name = upload_image(raw, f"easel_ref_{job_id[:8]}.{extension}")
                with JOBS_LOCK:
                    JOBS[job_id]["graph_extra"] = {"LoadImage": name}
                image_node = "20"
        update(status="IN_PROGRESS", stage="submitted")
        graph = video_graph(prompt, width, height, frames, int(time.time() * 1000) % 2_000_000_000)
        if image_node:
            graph[image_node] = {"class_type": "LoadImage",
                                 "inputs": {"image": JOBS[job_id]["graph_extra"]["LoadImage"]}}
            graph["5"]["inputs"]["ref_images"] = {"ref_image_0": [image_node, 0]}
        prompt_id = submit(graph)
        update(prompt_id=prompt_id)
        entry = wait_result(prompt_id, timeout=float(os.environ.get("COMFY_VIDEO_TIMEOUT") or 3600))
        item = first_output(entry, ("images", "videos", "gifs"))
        if not item:
            raise RuntimeError("ComfyUI 完成但没有返回视频")
        update(status="COMPLETED", filename=item["filename"],
               subfolder=item.get("subfolder") or "", type=item.get("type") or "output")
    except Exception as error:  # noqa: BLE001
        update(status="FAILED", error=f"{type(error).__name__}: {error}"[:500])


def job_view(job_id: str) -> dict:
    with JOBS_LOCK:
        job = dict(JOBS.get(job_id) or {})
    if not job:
        return {"error": {"message": "未知任务"}}
    result = {"id": job_id, "status": job.get("status", "IN_PROGRESS"),
              "model": VIDEO_MODEL, "seconds": job.get("seconds")}
    if job.get("status") == "COMPLETED":
        query = urllib.parse.urlencode({"subfolder": job.get("subfolder") or "",
                                        "type": job.get("type") or "output"})
        result["url"] = f"{PUBLIC_BASE}/files/{urllib.parse.quote(job['filename'])}?{query}"
        result["video_url"] = result["url"]
    if job.get("error"):
        result["error"] = job["error"]
    return result


# ── HTTP ────────────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    server_version = "EaselComfyBridge/1.0"

    def log_message(self, fmt, *args):  # noqa: A003
        print(f"[{time.strftime('%H:%M:%S')}] {fmt % args}", flush=True)

    def _json(self, payload: dict, status: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError as error:
            raise ValueError("请求体不是合法 JSON") from error

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path in ("/health", "/healthz"):
            return self._json({"ok": True, "comfy": COMFY})
        if path == "/v1/models":
            return self._json({"object": "list", "data": [
                {"id": IMAGE_MODEL, "object": "model", "owned_by": "comfyui"},
                {"id": VIDEO_MODEL, "object": "model", "owned_by": "comfyui"},
            ]})
        match = re.fullmatch(r"/v1/videos/([\w-]+)", path)
        if match:
            return self._json(job_view(match.group(1)))
        if path.startswith("/files/"):
            name = urllib.parse.unquote(path[len("/files/"):])
            query = urllib.parse.parse_qs(parsed.query)
            target = "/view?" + urllib.parse.urlencode({
                "filename": name,
                "subfolder": (query.get("subfolder") or [""])[0],
                "type": (query.get("type") or ["output"])[0],
            })
            try:
                content = comfy_bytes(target, timeout=600)
            except urllib.error.HTTPError as error:
                return self._json({"error": f"ComfyUI 取文件失败 HTTP {error.code}"}, 404)
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        return self._json({"error": {"message": f"未知路径 {path}"}}, 404)

    def do_POST(self):  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path.rstrip("/")
        try:
            payload = self._body()
        except ValueError as error:
            return self._json({"error": {"message": str(error)}}, 400)
        try:
            if path == "/v1/images/generations":
                return self._json(generate_images(payload))
            if path == "/v1/videos":
                job_id = uuid.uuid4().hex
                with JOBS_LOCK:
                    JOBS[job_id] = {"status": "QUEUED", "seconds": payload.get("seconds"),
                                    "created": time.time()}
                threading.Thread(target=run_video_job, args=(job_id, payload), daemon=True).start()
                return self._json({"id": job_id, "status": "QUEUED", "model": VIDEO_MODEL})
            return self._json({"error": {"message": f"未知路径 {path}"}}, 404)
        except (RuntimeError, ValueError, TimeoutError, urllib.error.URLError) as error:
            return self._json({"error": {"message": f"{type(error).__name__}: {error}"}}, 500)


def main():
    parser = argparse.ArgumentParser(description="ComfyUI → OpenAI 兼容桥接")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--check", action="store_true", help="只检查 ComfyUI 连通性后退出")
    arguments = parser.parse_args()
    try:
        stats = comfy_json("/system_stats", timeout=10)
        system = (stats.get("system") or {})
        print(f"ComfyUI {COMFY} 在线：{system.get('comfyui_version')} / "
              f"{system.get('python_version', '').split()[0]} / device={system.get('os')}", flush=True)
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        print(f"ComfyUI 不可达（{COMFY}）：{error}", flush=True)
        if arguments.check:
            raise SystemExit(2)
        return
    if arguments.check:
        return
    server = ThreadingHTTPServer((arguments.host, arguments.port), Handler)
    print(f"桥接已启动：http://{arguments.host}:{arguments.port}/v1 "
          f"（{IMAGE_MODEL} / {VIDEO_MODEL}）", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
