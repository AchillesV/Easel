# -*- coding: utf-8 -*-
"""给知识短片配一条人声旁白（可选层）。默认走本机 Qwen3-TTS（OpenAI 兼容 /v1/audio/speech）。

  python narrate.py <工程目录>                          # 只出 audio/narration.wav
  python narrate.py <工程目录> --mix                    # 再把旁白 + 音效混进画面 → renders/final.mp4
  python narrate.py <工程目录> --mix --out renders/head-vo.mp4
  python narrate.py <工程目录> --voice serena --speed 1.05
  python narrate.py <工程目录> --instruct "用很轻的气声说，像怕吵醒人"
  python narrate.py <工程目录> --audition              # 同一句用全部音色各念一遍 → audio/audition.mp3，挑一个
  python narrate.py <工程目录> --voice serena          # 指定音色（默认 vivian）
  python narrate.py <工程目录> --remix --mix            # 只重混（复用 audio/narration.wav，不重跑 TTS）
  python narrate.py <工程目录> --remix --mix --sfx-db -14 --vo-db 1
  python narrate.py <工程目录> --dry                    # 只打印分句和槽位，不合成

音色为什么以前会"不一致"：Qwen3-TTS 默认随机采样，同一句话合两次时长能差 20%，音色也跟着飘；
再加上逐句各压不同的变速，共振峰坏得不一样。现在固定 seed（默认 42）+ 全片统一变速，两处都堵上了。
想换音色先跑 --audition，记住想要的音色名再 --voice 指定。

为什么是"字幕当台词"：这类片子本来靠观众读字幕。加人声等于把"读"改成"听"，
节奏会变紧——所以旁白**严格按字幕的出入点摆**，念不完就轻微加速（最多 1.35×），
念得完就留白，绝不挤占下一句。要不要留这一层，看完片子再定。

字幕从 film.js 的 SUBS 里读（`{ a, b, zh, en? }` 一行一句）。zh 里的 {词} / {!词} 标记会去掉。
"""
import json, re, subprocess, sys, tempfile, wave
from pathlib import Path

SR = 48000
DEFAULT_API = "http://127.0.0.1:8001"
MAX_TEMPO = 1.35          # 一句话最多加速到 1.35 倍，再快就不像人话了


# ---------- 读字幕 ----------
SUB_RE = re.compile(r"\{\s*a:\s*([\d.]+)\s*,\s*b:\s*([\d.]+)\s*,\s*zh:\s*'((?:[^'\\]|\\.)*)'")
MARK_RE = re.compile(r"\{!?([^{}]*)\}")


def read_subs(film_js: Path):
    subs = []
    for line in film_js.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("//") or s.startswith("*"):     # 注释掉的骨架示例不算
            continue
        m = SUB_RE.search(s)
        if not m: continue
        a, b, zh = float(m.group(1)), float(m.group(2)), m.group(3)
        zh = MARK_RE.sub(r"\1", zh.replace("\\'", "'"))
        if zh.strip(): subs.append({"a": a, "b": b, "zh": zh.strip()})
    subs.sort(key=lambda x: x["a"])
    return subs


# ---------- TTS ----------
def tts(text: str, out: Path, api: str, voice: str, speed: float, instruct: str | None, lang: str | None,
        seed: int | None = None, temperature: float | None = None):
    import urllib.request
    body = {"model": "qwen3-tts", "input": text, "voice": voice, "response_format": "wav", "speed": speed}
    if instruct: body["instruct"] = instruct
    if lang: body["language"] = lang
    if seed is not None: body["seed"] = int(seed)          # 固定种子 → 同句同音色，逐字节可复现
    if temperature is not None: body["temperature"] = float(temperature)
    req = urllib.request.Request(api.rstrip("/") + "/v1/audio/speech",
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            data = r.read()
    except Exception as e:
        detail = ""
        if hasattr(e, "read"):
            try: detail = e.read().decode("utf-8", "replace")[:300]
            except Exception: pass
        sys.exit(f"TTS 合成失败（{getattr(e, 'code', type(e).__name__)}）：{detail}\n"
                 f"  服务在跑吗？curl {api}/health\n  音色对不对？curl {api}/v1/audio/voices\n"
                 f"  不认 seed 参数？说明服务是本文件改造前的版本，用 D:\\software\\llm_qwen\\qwen3-tts\\serve.bat 重启")
    out.write_bytes(data)


def read_wav(p: Path):
    import numpy as np
    with wave.open(str(p), "rb") as w:
        ch, sw, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if sw != 2: sys.exit(f"{p} 不是 16bit wav（sampwidth={sw}）")
    x = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
    if ch > 1: x = x.reshape(-1, ch).mean(1)
    return x, sr


def stretch(x, sr, tempo):
    """变速不变调：交给 ffmpeg atempo（<1 也能用）。tempo≈1 直接返回。"""
    import numpy as np
    if abs(tempo - 1) < 0.02: return x
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d) / "a.wav", Path(d) / "b.wav"
        write_wav(src, x, sr)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-filter:a", f"atempo={tempo:.4f}", str(dst)], check=True)
        y, _ = read_wav(dst)
    return y


def write_wav(path: Path, x, sr):
    import numpy as np
    x = np.clip(x, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((x * 32767).astype("<i2").tobytes())


def build_vo(subs, end, tmp: Path, api, voice, speed, instruct, lang, seed=42, temperature=0.7):
    """逐句合成、按字幕槽位摆到时间轴上。返回 (单声道浮点数组, SR)。

    音色一致靠两件事，缺一样听起来就像换了人：
      1. 固定 seed —— 模型默认随机采样，同一句话合两次能差 20% 时长、音色也会飘。
      2. **全片统一变速** —— 每句各自压不同的比例，母音共振峰被压坏的程度不同。
         所以先全部按原速合成，再算一个全局 tempo 统一应用；装不下的句子顺延，不叠着念。
    """
    import numpy as np
    clips = []
    for i, s in enumerate(subs, 1):
        f = tmp / f"s{i:02d}.wav"
        tts(s.get("vo") or s["zh"], f, api, voice, speed, instruct, lang, seed=seed, temperature=temperature)
        x, sr = read_wav(f)
        if sr != SR:                                    # 一次线性重采样到 48k
            idx = np.linspace(0, len(x) - 1, int(len(x) * SR / sr))
            x = np.interp(idx, np.arange(len(x)), x).astype("float32")
        clips.append((s, x))

    # 全局 tempo：取各句"需要多快"的**中位数**。全片同一个比例 → 音色一致；
    # 不用最大值是因为一句特别长的稿子会把全片拖到 1.35×，听起来像赶集。
    # 装不下的少数句子顺延（不叠着念），并逐条报出来。
    need = [(len(x) / SR) / max(.01, s["b"] - s["a"]) for s, x in clips]
    mx, md = max(need), float(np.median(need))
    tempo = min(MAX_TEMPO, max(1.0, md))
    print(f"  全片统一变速 {tempo:.2f}×（各句需要 {min(need):.2f}–{mx:.2f}×，中位 {md:.2f}；"
          f"个别长句会顺延）")

    track = np.zeros(int(end * SR) + SR, dtype="float32")
    cursor, over = 0.0, []
    for i, (s, x0) in enumerate(clips, 1):
        slot = s["b"] - s["a"]
        x = stretch(x0, SR, tempo)
        dur = len(x) / SR
        start = max(s["a"], cursor)                     # 上一句还没念完就顺延，绝不叠着念
        if i == len(clips) and start + dur > end - .03:  # 末句：宁可往前挤一点，也别让句尾被片尾切掉
            start = max(.0, end - dur - .03)
        late = start - s["a"]
        note = []
        if late > .01: note.append(f"顺延 {late:.2f}s")
        if start + dur > end: note.append("超出片尾")
        if dur > slot + .01: note.append(f"比槽长 {dur - slot:.2f}s")
        if note: over.append((i, s["zh"][:16], " / ".join(note)))
        print(f"  {i:02d} {s['a']:5.2f}–{s['b']:5.2f} 槽 {slot:4.2f}s  念 {dur:4.2f}s  {s['zh'][:22]}" +
              (f"  ⚠ {' / '.join(note)}" if note else ""))
        i0 = int(start * SR)
        n = min(len(x), len(track) - i0)
        seg = x[:n].copy(); k = min(n, int(.08 * SR))
        if k: seg[-k:] *= np.linspace(1, 0, k)          # 句尾 80ms 淡出，避免硬切
        track[i0:i0 + n] += seg
        cursor = start + len(x) / SR + .12              # 句子之间留一口气
    if over:
        print(f"\n  {len(over)} 句没装进槽位：")
        for i, t, why in over: print(f"    {i:02d} {t}… {why}")
        print("  → 顺延只是不打架，真要贴画面还是得改那几句的字（减字/拆句）。")
    return track[:int(end * SR)]


def audition(text, api, seed, temperature, lang, out_wav: Path):
    """把同一句台词用每个音色各念一遍，拼成一条试听带。听完挑一个，用 --voice 指定。"""
    import urllib.request
    import numpy as np
    with urllib.request.urlopen(api.rstrip("/") + "/v1/audio/voices", timeout=30) as r:
        voices = json.load(r)["voices"]
    print(f"试听句：{text}\n音色 {len(voices)} 个，中间隔 0.5s\n")
    parts, t = [], 0.0
    with tempfile.TemporaryDirectory() as d:
        for v in voices:
            f = Path(d) / f"{v}.wav"
            try:
                tts(text, f, api, v, 1.0, None, lang, seed=seed, temperature=temperature)
            except SystemExit as e:
                print(f"  {v}: 失败 {e}"); continue
            x, sr = read_wav(f)
            if sr != SR:
                idx = np.linspace(0, len(x) - 1, int(len(x) * SR / sr))
                x = np.interp(idx, np.arange(len(x)), x).astype("float32")
            parts += [np.zeros(int(.5 * SR), dtype="float32"), x]
            print(f"  {t + .5:6.2f}s  {v}")
            t += .5 + len(x) / SR
    if not parts: sys.exit("一个音色都没合成成功")
    write_wav(out_wav, np.concatenate(parts), SR)
    mp3 = out_wav.with_suffix(".mp3")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(out_wav), "-b:a", "128k", str(mp3)], check=True)
    out_wav.unlink(missing_ok=True)
    print(f"\n试听带：{mp3}\n听完把选中的音色名传给 --voice")


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a: sys.exit(__doc__)
    proj = Path(a[0]).resolve()
    film = proj / "film.js"
    if not film.exists(): sys.exit(f"{proj} 里没有 film.js")
    api = a[a.index("--api") + 1] if "--api" in a else DEFAULT_API
    voice = a[a.index("--voice") + 1] if "--voice" in a else "vivian"
    speed = float(a[a.index("--speed") + 1]) if "--speed" in a else 1.0
    instruct = a[a.index("--instruct") + 1] if "--instruct" in a else None
    lang = a[a.index("--language") + 1] if "--language" in a else "chinese"
    seed = int(a[a.index("--seed") + 1]) if "--seed" in a else 42
    temperature = float(a[a.index("--temperature") + 1]) if "--temperature" in a else 0.7

    subs = read_subs(film)
    if not subs: sys.exit("film.js 里没解析到 SUBS（格式应为 { a: 1.2, b: 4.5, zh: '……' }）")
    # 口播稿：字幕给眼睛看，旁白给耳朵听，两者可以不是同一句。
    # audio/vo.json 存在就用它（和 SUBS 顺序对齐的字符串数组，空串表示这一句不念）。
    vof = proj / "audio/vo.json"
    if vof.exists():
        vo = json.loads(vof.read_text(encoding="utf-8"))
        if len(vo) != len(subs):
            sys.exit(f"audio/vo.json 有 {len(vo)} 行，字幕有 {len(subs)} 句：数量和顺序要对齐")
        for s, v in zip(subs, vo):
            if isinstance(v, str) and v.strip(): s["vo"] = v.strip()
        print(f"  用 audio/vo.json 的口播稿（{sum('vo' in s for s in subs)}/{len(subs)} 句有改写）")

    if "--audition" in a:                              # 全音色试听，挑一个再配
        text = a[a.index("--audition-text") + 1] if "--audition-text" in a else subs[0]["zh"]
        (proj / "audio").mkdir(exist_ok=True)
        audition(text, api, seed, temperature, lang, proj / "audio/audition.wav")
        sys.exit(0)

    # 片长：优先取 events.json，其次 film.js 里的 dur
    ev = proj / "audio/events.json"
    if ev.exists():
        end = json.load(open(ev, encoding="utf-8"))["end"]
    else:
        m = re.search(r"end:\s*([\d.]+)", film.read_text(encoding="utf-8")); end = float(m.group(1)) if m else max(s["b"] for s in subs) + .5
    print(f"旁白：{len(subs)} 句 / {end:.1f}s / 音色 {voice} @ {api}")

    if "--dry" in a:
        for i, s in enumerate(subs, 1): print(f"  {i:02d} {s['a']:5.2f}–{s['b']:5.2f}  {s['zh']}")
        sys.exit(0)

    (proj / "audio").mkdir(exist_ok=True)
    vo_path = proj / "audio/narration.wav"
    if "--remix" in a:                                 # 只重混：复用上次的 narration.wav，不重跑 TTS
        if not vo_path.exists(): sys.exit(f"{vo_path} 不存在，先不带 --remix 跑一次")
        print("复用已有旁白:", vo_path)
    else:
        with tempfile.TemporaryDirectory() as d:
            vo = build_vo(subs, end, Path(d), api, voice, speed, instruct, lang, seed=seed, temperature=temperature)
        write_wav(vo_path, vo, SR)
        print("旁白:", vo_path)

    if "--mix" not in a: sys.exit(0)

    # ---- 混进画面：旁白在前，音效退到 -10 dB（瞬时点状声，退得远一点也不糊）；画面自动找 head.mp4 / raw.mp4 ----
    renders = proj / "renders"
    vid = next((renders / n for n in ("head.mp4", "raw.mp4") if (renders / n).exists()), None)
    if vid is None: sys.exit("没有画面可混：先跑 render.py --clip 0 30 head 或渲染全片")
    score = proj / "audio/score.wav"
    out = Path(a[a.index("--out") + 1]) if "--out" in a else Path("renders/final.mp4")
    out = out if out.is_absolute() else proj / out
    vo_db = a[a.index("--vo-db") + 1] if "--vo-db" in a else "1"
    sfx_db = a[a.index("--sfx-db") + 1] if "--sfx-db" in a else "-11"
    master = a[a.index("--gain") + 1] if "--gain" in a else "9"
    if score.exists():
        # 三段式：① 音效退到旁白后面（音效本身是归一到峰值 -3dB 的响轨，旁白的 mean 比它低 7dB，
        # 不退就听不见人声）② 侧链压缩：旁白一出声音效再让一步 ③ 整体抬 master dB 到可听响度。
        # 不能用 loudnorm：它把整条重新归一，两轨比例被抹平，调 --sfx-db 等于没调。
        fc = (f"[1:a]volume={sfx_db}dB,aformat=channel_layouts=stereo[sfx];"
              f"[2:a]volume={vo_db}dB,aformat=channel_layouts=stereo,asplit=2[vo][sc];"
              f"[sfx][sc]sidechaincompress=threshold=0.02:ratio=8:attack=10:release=300[duck];"
              f"[vo][duck]amix=inputs=2:normalize=0:weights=1|1.1,"
              f"volume={master}dB,alimiter=limit=0.89:level=disabled[a]")
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(vid), "-i", str(score), "-i", str(vo_path), "-filter_complex", fc]
    else:                                              # 没音效轨就只用旁白
        fc = f"[1:a]volume={vo_db}dB,aformat=channel_layouts=stereo,volume={master}dB,alimiter=limit=0.89:level=disabled[a]"
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(vid), "-i", str(vo_path), "-filter_complex", fc]
    subprocess.run(cmd + ["-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                          "-ar", "48000", "-shortest", str(out)], check=True)
    print("done", out, "（旁白 + 音效）" if score.exists() else "（仅旁白）")
