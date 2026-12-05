# -*- coding: utf-8 -*-
"""把引擎用到的字体下到 engine/fonts/（已有的跳过）。全部是 SIL OFL 1.1 授权的开源字体，来自 github.com/google/fonts。
  python get_fonts.py          缺哪个下哪个
  python get_fonts.py --check  只检查，不下载（缺则退出码 1）
中文两款各 20MB 左右，所以仓库里不带字体，装好 skill 后跑一次这个脚本。

国内直连 raw.githubusercontent.com 基本不通，所以按 MIRRORS 顺序逐个试：
GitHub 加速前缀 → 直连。下下来小于 MIN_BYTES 的当失败（挡住 404 页/占位文件）。"""
import sys, time, urllib.request
from pathlib import Path

RAW = "https://raw.githubusercontent.com/google/fonts/main/ofl/"
MIRRORS = ["https://gh-proxy.com/", "https://ghfast.top/", "https://ghproxy.net/", ""]
MIN_BYTES = 20000          # 小于这个尺寸一律当没下到
UA = {"User-Agent": "Mozilla/5.0 (Easel knowledge-film font fetcher)"}

FONTS = {   # 本地文件名: 仓库路径
    "NotoSerifSC-VF.ttf": "notoserifsc/NotoSerifSC%5Bwght%5D.ttf",             # 宋体（思源宋体），可变字重 200–900
    "NotoSansSC-VF.ttf": "notosanssc/NotoSansSC%5Bwght%5D.ttf",                # 黑体（思源黑体），可变字重 100–900
    "CormorantGaramond.ttf": "cormorantgaramond/CormorantGaramond%5Bwght%5D.ttf",
    "CormorantGaramond-Italic.ttf": "cormorantgaramond/CormorantGaramond-Italic%5Bwght%5D.ttf",
    "Lora.ttf": "lora/Lora%5Bwght%5D.ttf",
    "Lora-Italic.ttf": "lora/Lora-Italic%5Bwght%5D.ttf",
    "JetBrainsMono.ttf": "jetbrainsmono/JetBrainsMono%5Bwght%5D.ttf",
    "CourierPrime-Regular.ttf": "courierprime/CourierPrime-Regular.ttf",
    "OFL-NotoSerifSC.txt": "notoserifsc/OFL.txt", "OFL-NotoSansSC.txt": "notosanssc/OFL.txt",
    "OFL-CormorantGaramond.txt": "cormorantgaramond/OFL.txt", "OFL-Lora.txt": "lora/OFL.txt",
    "OFL-JetBrainsMono.txt": "jetbrainsmono/OFL.txt", "OFL-CourierPrime.txt": "courierprime/OFL.txt",
}
# 必须存在的字体（许可文本缺失不算缺）
REQUIRED = [k for k in FONTS if k.endswith(".ttf")]


def ok(p: Path, name: str) -> bool:
    if not p.exists(): return False
    return p.stat().st_size >= (MIN_BYTES if name.endswith(".ttf") else 1000)


def fetch(name: str, dst: Path) -> bool:
    rel = FONTS[name]
    for pre in MIRRORS:
        url = pre + RAW + rel
        tmp = dst.with_name(dst.name + ".part")
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=240) as r:
                data = r.read()
            if len(data) < (MIN_BYTES if name.endswith(".ttf") else 1000):
                tmp.unlink(missing_ok=True)
                print(f"  源太小（{len(data)} 字节），换下一个：{url}")
                continue
            tmp.write_bytes(data)
            tmp.replace(dst)
            print(f"  ✓ {name}  {len(data) / 1048576:.1f} MB  ← {pre or '直连'}")
            return True
        except Exception as e:
            tmp.unlink(missing_ok=True)
            print(f"  失败（{type(e).__name__}）：{pre or '直连'} —— 换下一个")
        time.sleep(0.4)
    return False


if __name__ == "__main__":
    d = Path(__file__).resolve().parent / "fonts"; d.mkdir(exist_ok=True)
    missing = [k for k in FONTS if not ok(d / k, k)]
    if "--check" in sys.argv:
        miss_req = [k for k in REQUIRED if not ok(d / k, k)]
        print("字体齐全" if not miss_req else "缺：" + "、".join(miss_req))
        sys.exit(1 if miss_req else 0)

    print(f"字体目录 {d}")
    if not missing:
        print("已经齐全，不用下。")
        sys.exit(0)
    print("要下 " + "、".join(missing))
    failed = [k for k in missing if not fetch(k, d / k)]
    left = [k for k in REQUIRED if not ok(d / k, k)]
    if left:
        print("\n还有没下到的：" + "、".join(left) +
              f"\n可以手动从 {RAW}{FONTS[left[0]]} 下载后放到 {d}" +
              "（GitHub 加速：在地址前加 https://gh-proxy.com/），或先放着——只有中文字体会缺，英文片不受影响。")
        sys.exit(1)
    print("完成。")
