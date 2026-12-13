#!/usr/bin/env python3
"""画面のモックアップ画像(PNG)を PC で作る。実機の描画コードを、PC 用の framebuf(fakefb)で動かす。

    python tools/mockup/render.py                  # 全テーマ、3 倍に拡大して build/mockup/ へ
    python tools/mockup/render.py --theme green --scale 4 --out build/mockup

出力:
    current_map.png / current_sky.png     今の src/ui/views.py の画面(比較用)
    pipboy_<theme>_<variant>.png          Pip-Boy 風の案(src/ui/pipboy.py)
データは src/pipboy_demo.py の make_state(局・コールサインはすべて架空。N0CALL-7 は架空の自局)。
Pillow は使わない(標準ライブラリだけ)。
"""

from __future__ import annotations

import argparse
import struct
import sys
import types
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [str(HERE), str(ROOT / "tools"), str(ROOT / "src")]

import fakefb  # noqa: E402
import host_test  # noqa: E402

host_test.install_shims()
sys.modules["framebuf"] = fakefb


class _Pin:
    IN, OUT, PULL_UP = 0, 1, 2

    def __init__(self, *a, **k):
        pass

    def value(self, v=None):
        return 1


_machine = types.ModuleType("machine")
_machine.Pin = _Pin  # type: ignore[attr-defined]
sys.modules.setdefault("machine", _machine)

from pipboy_demo import make_state  # noqa: E402

W, H = 320, 240


class Canvas:
    """偽の LCD(ST7789 の blit を受けて 1 枚の画像に合成する)"""

    def __init__(self, w=W, h=H):
        self.width, self.height = w, h
        self.buf = bytearray(2 * w * h)

    def blit(self, buf, x, y, w, h):
        for r in range(h):
            ty = y + r
            if not 0 <= ty < self.height:
                continue
            x0, x1 = max(0, x), min(self.width, x + w)
            if x1 <= x0:
                continue
            src = 2 * (r * w + (x0 - x))
            dst = 2 * (ty * self.width + x0)
            self.buf[dst:dst + 2 * (x1 - x0)] = buf[src:src + 2 * (x1 - x0)]

    def backlight(self, level):
        pass

    def save_png(self, path, scale=3):
        w, h = self.width, self.height
        rows = []
        for y in range(h):
            line = bytearray()
            for x in range(w):
                i = 2 * (y * w + x)
                v = (self.buf[i] << 8) | self.buf[i + 1]  # rgb() はバイトを入れ替えてある
                r5, g6, b5 = v >> 11, (v >> 5) & 0x3F, v & 0x1F
                px = bytes(((r5 << 3) | (r5 >> 2), (g6 << 2) | (g6 >> 4), (b5 << 3) | (b5 >> 2)))
                line += px * scale
            rows.extend([bytes(line)] * scale)
        raw = b"".join(b"\x00" + r for r in rows)

        def chunk(tag, data):
            c = struct.pack(">I", len(data)) + tag + data
            return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

        png = (b"\x89PNG\r\n\x1a\n"
               + chunk(b"IHDR", struct.pack(">IIBBBBB", w * scale, h * scale, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw, 9))
               + chunk(b"IEND", b""))
        Path(path).write_bytes(png)


def render_current(out: Path, scale: int):
    from ui import views
    from ui.controller import Ui
    from ui.screen import Screen

    for kind in ("map", "sky"):
        stations, status, now = make_state()
        lcd = Canvas()
        views.small_map_kind = lambda *a, _k=kind: _k  # 地図と SKY を固定する
        ui = Ui(Screen(lcd), stations, status, (), meter=True)
        ui.draw_all(now)
        ui._draw_meter(now)
        path = out / ("current_%s.png" % kind)
        lcd.save_png(path, scale)
        print("wrote", path)


# (ファイル名, テーマ, 警告の色, 走査線, 状態, 小さな地図)
VARIANTS = [
    ("pipboy_green_map", "green", "red", True, "normal", "map"),
    ("pipboy_green_sky", "green", "red", True, "normal", "sky"),
    ("pipboy_green_map_noscan", "green", "red", False, "normal", "map"),
    ("pipboy_green_tx_red", "green", "red", True, "tx", "map"),
    ("pipboy_green_tx_mono", "green", "mono", True, "tx", "map"),
    ("pipboy_green_nofix", "green", "red", True, "nofix", "sky"),
    ("pipboy_green_clip", "green", "red", True, "clip", "map"),
    ("pipboy_green_sderr_msg", "green", "red", True, "sderr", "map"),
    ("pipboy_amber_map", "amber", "red", True, "normal", "map"),
    ("pipboy_amber_sky", "amber", "red", True, "normal", "sky"),
]


def render_pipboy(out: Path, scale: int, theme: str):
    from ui import pipboy
    from ui.screen import Screen

    for name, th, alert, scan, variant, kind in VARIANTS:
        if theme != "all" and th != theme:
            continue
        pipboy.set_theme(pipboy.Theme(th, alert, scan))
        stations, status, now = make_state(variant)
        if name.endswith("_msg"):
            status.msg_unread = 1
        lcd = Canvas()
        pipboy.draw_screen(Screen(lcd), stations, status, now, kind)
        path = out / (name + ".png")
        lcd.save_png(path, scale)
        print("wrote", path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--theme", default="all")
    ap.add_argument("--scale", type=int, default=3)
    ap.add_argument("--out", default=str(ROOT / "build" / "mockup"))
    ap.add_argument("--only", choices=["current", "pipboy", "all"], default="all")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("pipboy_*.png"):  # 前の案の画像を残さない
        old.unlink()
    if a.only in ("current", "all"):
        render_current(out, a.scale)
    if a.only in ("pipboy", "all"):
        render_pipboy(out, a.scale, a.theme)


if __name__ == "__main__":
    main()
