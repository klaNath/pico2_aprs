#!/usr/bin/env python3
"""BDF のビットマップフォントを、画面の描画(src/ui/)で使う Python モジュールに変換する。

    python tools/fonts/bdf2py.py            # 既定の対応表(FONTS)をすべて生成する
    python tools/fonts/bdf2py.py --check    # 生成物が古くないかだけ確かめる(差があれば終了コード 1)

出力するモジュールの中身:
    WIDTH, HEIGHT   1 文字の大きさ(等幅。WIDTH は 8 以下)
    FIRST, LAST     ASCII の範囲(32〜126)
    DATA            1 文字 HEIGHT バイト(1 バイトが 1 行、bit7 が左端 = framebuf の MONO_HLSB)。
                    ASCII の後ろに EXTRA の文字が続く
    EXTRA           ASCII 以外の文字 -> DATA の中の番号
ROMFS の .mpy では bytes の定数はフラッシュに置かれ、RAM を使わない。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent

FIRST, LAST = 32, 126
# 追加で入れる ASCII 以外の文字(度の記号、塗りつぶしの四角など)
EXTRA_CHARS = "°█░▒▲▼◀▶"

# (BDF, 出力先, 名前)
FONTS = [
    (HERE / "spleen" / "spleen-6x12.bdf", ROOT / "src" / "ui" / "font_6x12.py", "Spleen 6x12"),
    (HERE / "spleen" / "spleen-8x16.bdf", ROOT / "src" / "ui" / "font_8x16.py", "Spleen 8x16"),
]


def parse_bdf(path: Path):
    """-> (幅, 高さ, {コードポイント: [行のビット(bit7 が左端)]})"""
    fw = fh = fx = fy = 0
    glyphs: dict[int, list[int]] = {}
    code = None
    bbx = (0, 0, 0, 0)
    rows: list[int] | None = None
    for line in path.read_text(encoding="latin-1").splitlines():
        parts = line.split()
        if not parts:
            continue
        key = parts[0]
        if key == "FONTBOUNDINGBOX":
            fw, fh, fx, fy = map(int, parts[1:5])
        elif key == "ENCODING":
            code = int(parts[1])
        elif key == "BBX":
            bbx = tuple(map(int, parts[1:5]))  # type: ignore[assignment]
        elif key == "BITMAP":
            rows = []
        elif key == "ENDCHAR":
            if code is not None and rows is not None:
                glyphs[code] = place(rows, bbx, fw, fh, fx, fy)
            code, rows = None, None
        elif rows is not None:
            nbytes = (len(key) + 1) // 2
            rows.append(int(key, 16) << (8 * (4 - nbytes)))  # 32 bit に左詰め
    if fw > 8:
        raise SystemExit("%s: width %d > 8 is not supported" % (path, fw))
    return fw, fh, glyphs


def place(rows, bbx, fw, fh, fx, fy):
    """BBX の位置に合わせて、FONTBOUNDINGBOX の大きさの枠に置く"""
    w, h, xo, yo = bbx
    ascent = fh + fy  # 枠の上端からベースラインまで
    top = ascent - (yo + h)
    out = [0] * fh
    for i, r in enumerate(rows):
        y = top + i
        if 0 <= y < fh:
            out[y] = ((r >> 24) >> (xo - fx)) & 0xFF
    return out


def generate(bdf: Path, name: str) -> str:
    fw, fh, glyphs = parse_bdf(bdf)
    blank = [0] * fh
    data = bytearray()
    for c in range(FIRST, LAST + 1):
        data += bytes(glyphs.get(c, blank))
    extra = {}
    for i, ch in enumerate(EXTRA_CHARS):
        g = glyphs.get(ord(ch))
        if g is None:
            continue
        extra[ch] = LAST - FIRST + 1 + len(extra)
        data += bytes(g)
        del i
    rel = bdf.relative_to(ROOT).as_posix()
    out = [
        '"""%s のビットマップフォント(%dx%d、ASCII と一部の記号)。' % (name, fw, fh),
        "",
        "生成物: tools/fonts/bdf2py.py が %s から作る。手で編集しない。" % rel,
        "Spleen: Copyright (c) 2018-2024, Frederic Cambus. BSD 2-Clause License",
        "(tools/fonts/spleen/LICENSE)。https://github.com/fcambus/spleen",
        '"""',
        "",
        "WIDTH = %d" % fw,
        "HEIGHT = %d" % fh,
        "FIRST = %d" % FIRST,
        "LAST = %d" % LAST,
        "EXTRA = {%s}" % ", ".join("%r: %d" % (k, v) for k, v in extra.items()),
        "DATA = (",
    ]
    per = fh * 4  # 1 行に 4 文字
    for i in range(0, len(data), per):
        out.append('    b"%s"' % "".join("\\x%02x" % b for b in data[i:i + per]))
    out.append(")")
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    stale = 0
    for bdf, dst, name in FONTS:
        text = generate(bdf, name)
        old = dst.read_text(encoding="utf-8") if dst.exists() else None
        if a.check:
            if old != text:
                print("stale:", dst.relative_to(ROOT))
                stale += 1
            continue
        if old != text:
            dst.write_text(text, encoding="utf-8", newline="\n")
            print("wrote", dst.relative_to(ROOT))
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
