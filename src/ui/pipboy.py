"""Pip-Boy 風の画面(320x240。config.UI_STYLE = "pipboy" のとき ui.pipctl が使う)。

PC のモックアップ(tools/mockup/render.py)と src/pipboy_demo.py でも同じコードで描く。

単色の燐光 CRT 端末の雰囲気: 1 色の濃淡(FG / MID / DIM / FAINT)、
上部のタブの帯(飾り。MAP のタブを括弧で囲む。ほかはまだ動かないので文字に X 印)、
反転表示の行、網掛けの欄に「名前 ... 値」、区切り付きのゲージ、走査線(1 行おきに背景を少し明るく)。
作品固有の素材(キャラクターの絵、ロゴ、専用フォント)は使わない。

描画関数は ui.views と同じく draw(fb, dy) の形で、ui.screen.Screen.region に渡す
(帯に分けて描かれる)。
文字は Spleen の 6x12(本文)と 8x16(タブ・コールサイン)。

320x240 の配置:
    y   0- 17  タブの帯(STAT DATA MAP RADIO)。右に測位 / RX・TX / SD / BLE / 時刻
    y  19-129  左: 受信局の一覧(x 0-79)  右: 局の詳細(x 84-319)
    y 131-225  左: GNSS と自局の位置、衛星の C/N0(x 2-219)  右: 地図 / SKY(x 225-319)
    y 227-239  下の帯: 自局 / 受信レベルのゲージ / ビーコン / 受信・送信数
"""

import math

import framebuf

from core import geo, level
from hw.rgb565 import rgb
from ui import font_6x12 as FS
from ui import font_8x16 as FL

# ---------------------------------------------------------------- テーマ

# (FG, MID, DIM, FAINT, BG, SCAN)
THEMES = {
    "green": ((40, 255, 120), (24, 170, 80), (14, 96, 46), (8, 46, 22), (2, 12, 5), (6, 26, 12)),
    "amber": ((255, 182, 66), (190, 128, 40), (110, 72, 22), (54, 34, 10), (12, 7, 2), (26, 16, 5)),
}
ALERT_RED = (255, 64, 48)


class Theme:
    def __init__(self, name="green", alert="red", scan=True):
        """alert: "red" = 警告(送信中・クリップ・測位なし・SD の異常)だけ赤 / "mono" = 単色のまま。
        scan: 走査線を描く"""
        fg, mid, dim, faint, bg, sc = THEMES[name]
        self.name = name
        self.FG = rgb(*fg)
        self.MID = rgb(*mid)
        self.DIM = rgb(*dim)
        self.FAINT = rgb(*faint)
        self.BG = rgb(*bg)
        self.SCAN = rgb(*sc)
        self.ALERT = rgb(*ALERT_RED) if alert == "red" else self.FG
        self.scan = scan


T = Theme()


def set_theme(theme):
    global T
    T = theme
    _big.clear()


# ---------------------------------------------------------------- 配置

W, H = 320, 240
TOP_H = 18
MID_Y, MID_H = 19, 111
LIST_W = 80
DET_X = 84
DET_W = W - DET_X
AGE_W, AGE_Y = 30, 9  # 詳細欄の経過時間の枠(詳細欄の右上。毎秒ここだけ描き直す)
BOT_Y, BOT_H = 131, 95
GNSS_X, GNSS_W = 2, 218
MAP_X = W - BOT_H
BAR_Y, BAR_H = 227, 13
# 欄の間の隙間(どの欄も描かない所。背景と走査線だけ描く)
GAPS = (
    (0, TOP_H, W, MID_Y - TOP_H),
    (LIST_W, MID_Y, DET_X - LIST_W, MID_H),
    (0, MID_Y + MID_H, W, BOT_Y - MID_Y - MID_H),
    (0, BOT_Y, GNSS_X, BOT_H),
    (GNSS_X + GNSS_W, BOT_Y, MAP_X - GNSS_X - GNSS_W, BOT_H),
    (0, BOT_Y + BOT_H, W, BAR_Y - BOT_Y - BOT_H),
)
TABS = ("STAT", "DATA", "MAP", "RADIO")  # 飾り(MAP 以外はまだ動かないので X 印)
CNO_MAX = 50
SYS_LETTER = {0: "G", 1: "S", 2: "E", 3: "C", 5: "J", 6: "R"}
SEGS = 16  # 受信レベルのゲージの区切りの数(DB_MIN〜0 dBFS)
GAUGE_X, GAUGE_W = 70, 106  # 下の帯の中の受信レベルのゲージ(200 ms ごとにここだけ描き直す)

# ---------------------------------------------------------------- 文字

_glyph = {}  # (幅, 高さ) -> (bytearray, 1 bit の FrameBuffer)。1 文字ずつ写して blit する
_pal = framebuf.FrameBuffer(bytearray(4), 2, 1, framebuf.RGB565)
_big = {}  # 最後に作った拡大文字 1 つ: (文字列, 倍率, 色) -> (FrameBuffer, パレット)


def _index(font, ch):
    o = ord(ch)
    if font.FIRST <= o <= font.LAST:
        return o - font.FIRST
    return font.EXTRA.get(ch, ord("?") - font.FIRST)


def _set_pal(c):
    bg = 0 if c != 0 else 0xFFFF  # 透過にする色(文字の色と違う値)
    _pal.pixel(0, 0, bg)
    _pal.pixel(1, 0, c)
    return bg


def text(fb, s, x, y, c, font=FS):
    """s を (x, y) から描く(背景は透過)"""
    h = font.HEIGHT
    ent = _glyph.get((font.WIDTH, h))
    if ent is None:
        buf = bytearray(h)
        ent = _glyph[(font.WIDTH, h)] = (buf, framebuf.FrameBuffer(buf, font.WIDTH, h,
                                                                   framebuf.MONO_HLSB))
    buf, g = ent
    bg = _set_pal(c)
    data = font.DATA
    for ch in s:
        i = _index(font, ch) * h
        for r in range(h):
            buf[r] = data[i + r]
        fb.blit(g, x, y, bg, _pal)
        x += font.WIDTH


def big_text(fb, s, x, y, c, font=FL, scale=2):
    """font を scale 倍に拡大した文字。文字列か色が変わったときだけ作り直す(帯ごとに作らない)"""
    key = (s, scale, c)
    ent = _big.get(key)
    if ent is None:
        _big.clear()
        w, h = font.WIDTH, font.HEIGHT
        bw, bh = len(s) * w * scale, h * scale
        big = framebuf.FrameBuffer(bytearray((bw + 7) // 8 * bh), bw, bh, framebuf.MONO_HLSB)
        data = font.DATA
        for k, ch in enumerate(s):
            i = _index(font, ch) * h
            x0 = k * w * scale
            for r in range(h):
                bits = data[i + r]
                col = 0
                while bits:
                    if bits & 0x80:
                        big.fill_rect(x0 + col * scale, r * scale, scale, scale, 1)
                    bits = (bits << 1) & 0xFF
                    col += 1
        pal = framebuf.FrameBuffer(bytearray(4), 2, 1, framebuf.RGB565)
        bg = 0 if c != 0 else 0xFFFF
        pal.pixel(0, 0, bg)
        pal.pixel(1, 0, c)
        ent = _big[key] = (big, pal, bg)
    big, pal, bg = ent
    fb.blit(big, x, y, bg, pal)


def tw(s, font=FS):
    return len(s) * font.WIDTH


def rtext(fb, s, x_right, y, c, font=FS):
    text(fb, s, x_right - tw(s, font), y, c, font)


def background(fb, dy, w, h, y_abs):
    """背景(走査線のテーマなら、画面の奇数行を少し明るく)。y_abs: 領域の画面上の y"""
    fb.fill(T.BG)
    if T.scan:
        for y in range((y_abs + 1) % 2, h, 2):
            fb.hline(0, y + dy, w, T.SCAN)


def field(fb, x, y, w, label, value, vcol=None):
    """網掛けの欄: 左に名前(MID)、右寄せで値"""
    fb.fill_rect(x, y, w, 12, T.FAINT)
    text(fb, label, x + 2, y, T.MID)
    rtext(fb, value, x + w - 2, y, T.FG if vcol is None else vcol)


def corners(fb, x, y, w, h, c, n=6):
    """四隅だけの枠(かぎ括弧)"""
    fb.hline(x, y, n, c)
    fb.vline(x, y, n, c)
    fb.hline(x + w - n, y, n, c)
    fb.vline(x + w - 1, y, n, c)
    fb.hline(x, y + h - 1, n, c)
    fb.vline(x, y + h - n, n, c)
    fb.hline(x + w - n, y + h - 1, n, c)
    fb.vline(x + w - 1, y + h - n, n, c)


# ---------------------------------------------------------------- 書式


def fmt_dm(v, pos, neg, deg_digits):
    """N35°41.25' の形(度の記号は Spleen の追加文字)"""
    s = geo.fmt_dm(v, pos, neg, deg_digits)  # 'N35 41.25'
    return s.replace(" ", "°", 1) + "'"


def fmt_pos(lat, lon):
    return fmt_dm(lat, "N", "S", 2) + " " + fmt_dm(lon, "E", "W", 3)


def fix_tag(status):
    """(文字, 種類) 種類: 'good' / 'weak' / 'none'"""
    if status.fix >= 3:
        aug = "SBAS" in status.aug or "SLAS" in status.aug
        return ("3D+" if aug else "3D"), "good"
    if status.fix == 2:
        return "2D", "weak"
    return "---", "none"


# ---------------------------------------------------------------- 上部のタブの帯


def draw_top(fb, dy, status, active, blink=True):
    """active: 括弧で囲むタブ(None = なし)"""
    background(fb, dy, W, TOP_H, 0)
    base = 15
    x = 4
    gap = None
    for name in TABS:
        n = tw(name, FL)
        on = name == active
        c = T.FG if on else T.DIM
        text(fb, name, x, dy - 1, c, FL)
        if name != "MAP":  # まだ動かない印(MAP は小さな地図の欄として使っている)
            fb.line(x - 1, 3 + dy, x + n - 1, 12 + dy, c)
            fb.line(x - 1, 12 + dy, x + n - 1, 3 + dy, c)
        if on:
            lft, rgt = x - 4, x + n + 3
            fb.vline(lft, 4 + dy, base - 3, T.FG)
            fb.hline(lft, 4 + dy, 3, T.FG)
            fb.vline(rgt, 4 + dy, base - 3, T.FG)
            fb.hline(rgt - 2, 4 + dy, 3, T.FG)
            gap = (lft, rgt)
        x += n + 12
    if gap is None:
        fb.hline(0, base + dy, W, T.FG)
    else:
        fb.hline(0, base + dy, gap[0] + 1, T.FG)
        fb.hline(gap[1], base + dy, W - gap[1], T.FG)
    # 右から: 時刻 / BLE / SD / RX・TX / 測位
    t = geo.fmt_jst(status.utc_s) if status.utc_s is not None else "--:--:--"
    x = W - 2 - tw(t)
    text(fb, t, x, 1 + dy, T.FG if status.utc_s is not None else T.DIM)
    x -= 12
    if status.ble is not None:
        _ble(fb, x, 1 + dy, status.ble, blink)
        x -= 12
    if status.sd is not None:
        _sd(fb, x, 1 + dy, status.sd, blink)
        x -= 12
    x -= 16 - 8
    if status.tx_active:
        _tag(fb, x, dy + 1, 16, "TX", T.ALERT, True)
    elif status.rx_recent:
        _tag(fb, x, dy + 1, 16, "RX", T.FG, True)
    else:
        _tag(fb, x, dy + 1, 16, "RX", T.DIM, False)
    s, kind = fix_tag(status)
    x -= 3 + 22
    if kind == "good":
        _tag(fb, x, dy + 1, 22, s, T.FG, True)
    elif kind == "weak":
        _tag(fb, x, dy + 1, 22, s, T.MID, False)
    else:
        _tag(fb, x, dy + 1, 22, s, T.ALERT, blink)


def _tag(fb, x, y, w, s, c, filled):
    """小さな札(12px の高さ)。filled: 塗りつぶしに背景色の文字(反転表示)"""
    if filled:
        fb.fill_rect(x, y, w, 12, c)
        text(fb, s, x + (w - tw(s)) // 2, y, T.BG)
    else:
        fb.rect(x, y, w, 12, c)
        text(fb, s, x + (w - tw(s)) // 2, y, c)


def _ble(fb, x, y, ble, blink):
    """BLE のルーン(7x12)。auth = 明、conn = 点滅、adv = 中、stop = 暗、hold = 暗 + 警告の x"""
    c = {"auth": T.FG, "conn": T.FG if blink else T.DIM, "adv": T.MID}.get(ble, T.DIM)
    fb.vline(x + 3, y, 12, c)
    fb.line(x + 3, y, x + 6, y + 3, c)
    fb.line(x + 6, y + 3, x, y + 8, c)
    fb.line(x + 3, y + 11, x + 6, y + 8, c)
    fb.line(x + 6, y + 8, x, y + 3, c)
    if ble == "hold":
        fb.line(x - 1, y + 2, x + 7, y + 10, T.ALERT)
        fb.line(x + 7, y + 2, x - 1, y + 10, T.ALERT)


def _sd(fb, x, y, state, blink):
    """SD カードの形(8x11)。記録中 = 明の塗り、待ち = 中の枠、異常 = 警告の塗り(点滅)、
    カードなし = 暗の枠に斜線"""
    if state.startswith("log"):
        c, fill = T.FG, True
    elif state == "error":
        c, fill = T.ALERT, blink
    elif state == "no card":
        c, fill = T.DIM, False
    else:
        c, fill = T.MID, False
    if fill:
        fb.fill_rect(x + 2, y, 6, 2, c)
        fb.fill_rect(x, y + 2, 8, 9, c)
        fb.line(x, y + 2, x + 2, y, c)
        fb.pixel(x + 1, y + 1, c)
        for k in (3, 5):  # 端子
            fb.vline(x + k, y + 1, 3, T.BG)
    else:
        fb.hline(x + 2, y, 6, c)
        fb.line(x, y + 2, x + 2, y, c)
        fb.vline(x, y + 2, 9, c)
        fb.vline(x + 7, y, 11, c)
        fb.hline(x, y + 10, 8, c)
    if state == "no card":
        fb.line(x, y + 10, x + 7, y, c)


# ---------------------------------------------------------------- 受信局の一覧


def draw_list(fb, dy, stations, shown, now_ms):
    w, h = LIST_W, MID_H
    background(fb, dy, w, h, MID_Y)
    text(fb, "HEARD", 2, 1 + dy, T.MID)
    rtext(fb, "%d" % len(stations), w - 4, 1 + dy, T.FG)
    fb.hline(0, 14 + dy, w - 3, T.DIM)
    rows = (h - 16) // 12
    for i, st in enumerate(stations.order[:rows]):
        y = 16 + i * 12 + dy
        c = T.DIM if st.stale(now_ms) else T.FG
        if st is shown:
            fb.fill_rect(0, y, w - 3, 12, T.FG)
            c = T.BG
        if st.own:  # 自局のエコー: 左に小さな四角
            fb.fill_rect(2, y + 4, 3, 4, c)
        text(fb, st.call[:9], 8, y, c)


# ---------------------------------------------------------------- 局の詳細


def _level_value(db, clip):
    g = level.grade(db, clip)
    s = "%ddB" % int(db - 0.5 if db < 0 else db + 0.5)
    if g == "clip":
        return s + " CLIP", T.ALERT
    if g == "ok":
        return s + " OK", T.FG
    return s + (" LOW" if g == "low" else " HIGH"), T.MID


def _kind(p, device=None):
    """TYPE 欄の文字列。device: 局が覚えている機種名(core.stations.Station.device)。
    None ならパケットの機種名"""
    kind = {"position": "Position", "mice": "Mic-E", "object": "Object", "item": "Item",
            "message": "Message", "status": "Status"}.get(p.kind, "Other")
    device = device or p.device
    if device:
        kind += " " + device
    if p.kind == "mice" and p.mice_msg:
        kind += " " + p.mice_msg
    if p.table and p.code:
        kind += " " + p.table + p.code
    return kind


def dist_dir(st, status):
    """自局から局までの (距離, 16 方位) の文字列。どちらかの位置が無ければ ('--', '--')"""
    if st.lat is None or status.lat is None:
        return "--", "--"
    km = geo.distance_km(status.lat, status.lon, st.lat, st.lon)
    return geo.fmt_distance(km), geo.compass16(geo.bearing_deg(status.lat, status.lon,
                                                                 st.lat, st.lon))


def detail_key(st, status, now_ms):
    """詳細欄の内容が変わったかの判定用。局の受信(Stations.version)のほかに、古くなったときと、
    自局が動いて距離・方位が変わったときに変わる。経過時間は含まない(毎秒その枠だけ描く)"""
    if st is None:
        return None
    return st, st.stale(now_ms), dist_dir(st, status)


def draw_detail(fb, dy, st, status, now_ms):
    w, h = DET_W, MID_H
    background(fb, dy, w, h, MID_Y)
    if st is None:
        text(fb, "NO STATION HEARD", 0, 2 + dy, T.DIM, FL)
        return
    p = st.packet
    c = T.MID if st.own else T.DIM if st.stale(now_ms) else T.FG
    big_text(fb, st.call[:9], 0, dy - 3, c)
    draw_age(fb, dy + AGE_Y, st, now_ms)
    fb.hline(0, 24 + dy, w, T.FG)
    y = 27 + dy
    half = (w - 2) // 2
    dist, bdir = dist_dir(st, status)
    field(fb, 0, y, half, "DIST", dist)
    field(fb, half + 2, y, w - half - 2, "DIR", bdir)
    y += 13
    field(fb, 0, y, w, "TYPE", _kind(p, st.device)[: (w - tw("TYPE") - 10) // FS.WIDTH])
    y += 13
    field(fb, 0, y, w, "POS", fmt_pos(st.lat, st.lon) if st.lat is not None else "--")
    y += 13
    third = (w - 4) // 3
    spd = "%dkm/h" % int(p.speed + 0.5) if p.speed is not None else "--"
    crs = "%d°" % int(p.course) if p.course is not None else "--"
    alt = "%dm" % int(p.alt) if p.alt is not None else "--"
    field(fb, 0, y, third, "SPD", spd)
    field(fb, third + 2, y, third, "CRS", crs)
    field(fb, 2 * third + 4, y, w - 2 * third - 4, "ALT", alt)
    y += 13
    digi = [d for d in (p.path or ()) if d.endswith("*")]
    via = digi[-1] if digi else ("direct" if p.path else "--")
    field(fb, 0, y, half, "VIA", via[:10])
    if st.level_db is not None:
        v, vc = _level_value(st.level_db, st.clip)
    else:
        v, vc = "--", T.FG
    field(fb, half + 2, y, w - half - 2, "LVL", v, vc)
    y += 14
    t = p.comment
    if p.kind == "message":
        t = "to %s: %s" % (p.addressee, p.text or "")
    elif p.kind == "status":
        t = p.text or ""
    if t:
        text(fb, ('"%s"' % t)[: w // FS.WIDTH], 0, y, T.FG)


def draw_age(fb, y, st, now_ms):
    """経過時間(詳細欄の右上、AGE_W 幅の右寄せ)。y は枠の上端(dy を足した値)。
    詳細欄の中で描くときと、毎秒この枠だけ描くときの両方に使う"""
    if st is not None:
        rtext(fb, geo.fmt_age(st.age_s(now_ms)), DET_W - 1, y, T.MID)


# ---------------------------------------------------------------- GNSS と衛星


def draw_gnss(fb, dy, status):
    w, h = GNSS_W, BOT_H
    background(fb, dy, w, h, BOT_Y)
    text(fb, "GNSS", 0, 1 + dy, T.MID)
    s, kind = fix_tag(status)
    head = "%s %d/%d" % ("NO FIX" if kind == "none" else s, status.sats, status.sats_view)
    text(fb, head, 30, 1 + dy, T.ALERT if kind == "none" else T.FG)
    tail = ""
    if status.fix >= 2 and status.hdop is not None:
        tail = "HDOP %.1f" % status.hdop
    if status.aug:
        tail += (" " if tail else "") + " ".join(a[:4] for a in status.aug)
    rtext(fb, tail[: (w - 30 - tw(head) - 6) // FS.WIDTH], w, 1 + dy, T.MID)
    if status.lat is not None:
        text(fb, fmt_pos(status.lat, status.lon), 0, 14 + dy, T.FG)
    else:
        text(fb, "POSITION UNKNOWN", 0, 14 + dy, T.DIM)
    rtext(fb, status.grid or "--------", w, 14 + dy, T.MID)
    fb.hline(0, 28 + dy, w, T.DIM)
    _bars(fb, dy, 31, w, h - 31, status.signals)


def _bars(fb, dy, y0, w, h, signals):
    sig = [s for s in signals if s[1]]
    if not sig:
        text(fb, "NO SATELLITES TRACKED", 0, y0 + 4 + dy, T.DIM)
        return
    lab = FS.WIDTH + 1
    bar_h = h - FS.HEIGHT - 1
    base = y0 + bar_h + dy
    for cno in (20, 40):  # 点線の目盛り
        y = base - cno * bar_h // CNO_MAX
        for x in range(0, w, 3):
            fb.pixel(x, y, T.DIM)
    counts = []
    prev = None
    for s in sig:
        if s[0] != prev:
            counts.append(0)
            prev = s[0]
        counts[-1] += 1
    pitch = 7
    while pitch > 2 and sum(max(n * pitch, lab) for n in counts) + 3 * len(counts) > w:
        pitch -= 1
    bw = pitch - 1
    x = 0
    prev = None
    label_end = 0
    for gnss, cno, used, _, _ in sig:
        if gnss != prev:
            if prev is not None:
                x += 3  # 系の間を空ける
            x = max(x, label_end)
            text(fb, SYS_LETTER.get(gnss, "?"), x, base + 1, T.MID)
            label_end = x + lab
            prev = gnss
        bh = max(1, min(cno, CNO_MAX) * bar_h // CNO_MAX)
        if used:
            fb.fill_rect(x, base - bh, bw, bh, T.FG)
        else:
            fb.rect(x, base - bh, bw, bh, T.MID)
        x += pitch


# ---------------------------------------------------------------- 地図と SKY


def _map_frame(fb, dy, w, h, title):
    corners(fb, 0, dy, w, h, T.MID)
    text(fb, title, 4, 1 + dy, T.FG)
    ax = w - 8  # 北の矢印
    text(fb, "N", ax - 2, 1 + dy, T.MID)
    fb.vline(ax, 13 + dy, 10, T.MID)
    fb.line(ax, 13 + dy, ax - 3, 17 + dy, T.MID)
    fb.line(ax, 13 + dy, ax + 3, 17 + dy, T.MID)


def draw_map(fb, dy, stations, status, now_ms):
    w = h = BOT_H
    background(fb, dy, w, h, BOT_Y)
    cx, cy = w // 2, h // 2
    r_max = h // 2 - 4
    for km in (1, 10, 100):
        r = int(geo.log_radius(km, r_max) + 0.5)
        fb.ellipse(cx, cy + dy, r, r, T.FAINT if km < 100 else T.DIM)
    _map_frame(fb, dy, w, h, "MAP")
    fb.hline(cx - 4, cy + dy, 9, T.FG)
    fb.vline(cx, cy - 4 + dy, 9, T.FG)
    if status.lat is None:
        text(fb, "NO OWN POS", 9, h - 13 + dy, T.ALERT)
        return
    for i, st in enumerate(stations.for_map()):
        km = geo.distance_km(status.lat, status.lon, st.lat, st.lon)
        b = geo.bearing_deg(status.lat, status.lon, st.lat, st.lon)
        x, y = geo.map_xy(km, b, cx, cy, r_max)
        c = T.DIM if st.stale(now_ms) else (T.FG if i == 0 else T.MID)
        fb.ellipse(x, y + dy, 2, 2, c, km <= 100)  # 範囲外は外周に白抜き
        if i == 0:  # 最新局だけ名前
            name = st.call[:6]
            tx = x + 4 if x + 4 + tw(name) <= w else x - 4 - tw(name)
            text(fb, name, tx, y - 6 + dy, c)
    text(fb, "100k", 9, h - 13 + dy, T.DIM)


def draw_sky(fb, dy, signals):
    w = h = BOT_H
    background(fb, dy, w, h, BOT_Y)
    cx, cy = w // 2, h // 2
    r_max = h // 2 - 4
    for el in (0, 30, 60):
        r = r_max * (90 - el) // 90
        fb.ellipse(cx, cy + dy, r, r, T.DIM if el == 0 else T.FAINT)
    _map_frame(fb, dy, w, h, "SKY")
    n_used = 0
    for _g, cno, used, elev, azim in signals:
        if elev is None or elev < 0:
            continue
        r = r_max * (90 - elev) / 90
        a = math.radians(azim)
        x = cx + int(r * math.sin(a) + 0.5)
        y = cy - int(r * math.cos(a) + 0.5) + dy
        if not cno:
            fb.fill_rect(x - 1, y - 1, 2, 2, T.DIM)
        elif used:
            fb.ellipse(x, y, 2, 2, T.FG, True)
            n_used += 1
        else:
            fb.ellipse(x, y, 2, 2, T.MID)
    text(fb, "%d" % n_used, 9, h - 13 + dy, T.FG)


# ---------------------------------------------------------------- 下の帯


def _seg_db(i):
    return level.DB_MIN + (i + 1) * (-level.DB_MIN) / SEGS


def draw_gauge(fb, dy, x, lv):
    """受信レベルのゲージ(GAUGE_W x BAR_H、左端が x)。区切りが明るい所まで = 今の実効値、
    離れて明るい区切り = 保持したピーク。下の線 = 適正範囲。クリップは警告色"""
    fb.fill_rect(x, dy, GAUGE_W, BAR_H, T.FAINT)
    clip = lv is not None and lv.clip
    text(fb, "LVL", x + 2, 1 + dy, T.ALERT if clip else T.MID)
    gx = x + 22
    step = -level.DB_MIN / SEGS
    for i in range(SEGS):
        sx = gx + i * 5
        lo = _seg_db(i)
        if level.OK_LO <= lo <= level.OK_HI + 0.01:
            fb.hline(sx, 11 + dy, 5, T.MID)  # 適正範囲の印
        on = lv is not None and (lv.rms_db >= lo or lv.peak_db >= lo > lv.peak_db - step)
        fb.fill_rect(sx, 2 + dy, 4, 8, (T.ALERT if clip else T.FG) if on else T.DIM)


def draw_bar(fb, dy, status):
    background(fb, dy, W, BAR_H, BAR_Y)
    # 自局
    x, bw = 0, 68
    fb.fill_rect(x, dy, bw, BAR_H, T.FAINT)
    text(fb, (status.callsign or "NOCALL")[:10], x + 3, 1 + dy, T.FG)
    draw_gauge(fb, dy, GAUGE_X, status.level)
    # ビーコン
    x, bw = 178, 70
    fb.fill_rect(x, dy, bw, BAR_H, T.FAINT)
    text(fb, "BCN", x + 2, 1 + dy, T.MID)
    if status.beacon_on and status.beacon_mode == "manual":
        v, vc = "MAN", T.FG
    elif status.beacon_on:
        nb = status.next_beacon_s
        v, vc = ("ON" if nb is None else "%d:%02d" % (nb // 60, nb % 60)), T.FG
    else:
        v, vc = "OFF", T.DIM
    rtext(fb, v, x + bw - 2, 1 + dy, vc)
    # 受信・送信数(未読・送信中のメッセージがあれば、その印に置き換える)
    x, bw = 250, 70
    if status.msg_unread or status.msg_pending:
        fb.fill_rect(x, dy, bw, BAR_H, T.FG)
        s = ("MSG %d" % status.msg_unread) if status.msg_unread else "MSG >"
        text(fb, s, x + (bw - tw(s)) // 2, 1 + dy, T.BG)
        return
    fb.fill_rect(x, dy, bw, BAR_H, T.FAINT)
    rx, tx = "%d" % status.rx_count, "%d" % status.tx_count
    text(fb, "RX", x + 2, 1 + dy, T.MID)
    text(fb, rx, x + 16, 1 + dy, T.FG)
    rtext(fb, tx, x + bw - 2, 1 + dy, T.FG)
    rtext(fb, "TX", x + bw - 4 - tw(tx), 1 + dy, T.MID)


# ---------------------------------------------------------------- 画面全体と欄ごとの描画


def draw_screen(scr, stations, status, now_ms, kind="map", blink=True):
    """画面全体。kind: 小さな地図に出すもの('map' / 'sky')"""
    shown = stations.latest()
    for x, y, w, h in GAPS:
        scr.region(x, y, w, h, lambda fb, dy, _w=w, _h=h, _y=y: background(fb, dy, _w, _h, _y))
    draw_top_region(scr, status, kind, blink)
    scr.region(0, MID_Y, LIST_W, MID_H, lambda fb, dy: draw_list(fb, dy, stations, shown, now_ms))
    draw_detail_region(scr, shown, status, now_ms)
    draw_gnss_region(scr, status)
    draw_small_map_region(scr, stations, status, now_ms, kind)
    draw_bar_region(scr, status)


# 欄ごとの描画(ui.pipctl が変わった欄だけ呼ぶ)。kind は使わない(小さな地図が SKY のときも MAP の
# タブを囲む: 地図の欄のタブとして)
def draw_top_region(scr, status, kind=None, blink=True):
    scr.region(0, 0, W, TOP_H, lambda fb, dy: draw_top(fb, dy, status, "MAP", blink))


def draw_detail_region(scr, shown, status, now_ms):
    scr.region(DET_X, MID_Y, DET_W, MID_H,
               lambda fb, dy: draw_detail(fb, dy, shown, status, now_ms))


def draw_age_region(scr, shown, now_ms):
    """詳細欄の経過時間の枠だけ(右上の AGE_W x FS.HEIGHT)"""
    def draw(fb, dy):
        background(fb, dy, AGE_W, FS.HEIGHT, MID_Y + AGE_Y)
        if shown is not None:
            rtext(fb, geo.fmt_age(shown.age_s(now_ms)), AGE_W - 1, dy, T.MID)

    scr.region(W - AGE_W, MID_Y + AGE_Y, AGE_W, FS.HEIGHT, draw)


def draw_gnss_region(scr, status):
    scr.region(GNSS_X, BOT_Y, GNSS_W, BOT_H, lambda fb, dy: draw_gnss(fb, dy, status))


def draw_bar_region(scr, status):
    scr.region(0, BAR_Y, W, BAR_H, lambda fb, dy: draw_bar(fb, dy, status))


def draw_small_map_region(scr, stations, status, now_ms, kind):
    if kind == "sky":
        scr.region(MAP_X, BOT_Y, BOT_H, BOT_H, lambda fb, dy: draw_sky(fb, dy, status.signals))
    else:
        scr.region(MAP_X, BOT_Y, BOT_H, BOT_H,
                   lambda fb, dy: draw_map(fb, dy, stations, status, now_ms))


def draw_gauge_region(scr, status):
    scr.region(GAUGE_X, BAR_Y, GAUGE_W, BAR_H, lambda fb, dy: (
        background(fb, dy, GAUGE_W, BAR_H, BAR_Y), draw_gauge(fb, dy, 0, status.level)))


# ---------------------------------------------------------------- 全画面の表示


def _full_frame(fb, dy, title):
    """全画面の表示の枠: 上に反転の見出し、四隅のかぎ括弧"""
    background(fb, dy, W, H, 0)
    fb.fill_rect(0, dy, W, TOP_H, T.FG)
    text(fb, title, 6, dy, T.BG, FL)
    corners(fb, 0, TOP_H + 2 + dy, W, H - TOP_H - 2, T.MID, 10)


def draw_passkey(fb, dy, passkey):
    """BLE のペアリング中: スマホに入力する 6 桁のパスキー"""
    _full_frame(fb, dy, "BLE PAIRING")
    s = "%06d" % passkey
    big_text(fb, s, (W - len(s) * FL.WIDTH * 3) // 2, 70 + dy, T.FG, FL, 3)
    for i, t in enumerate(("ENTER THIS PASSKEY", "ON THE PHONE")):
        text(fb, t, (W - tw(t)) // 2, 150 + i * 14 + dy, T.MID)


def wrap(t, cols, rows):
    """t を cols 文字ずつに切る(rows 行まで)"""
    out = []
    while t and len(out) < rows:
        out.append(t[:cols])
        t = t[cols:]
    return out


MSG_COLS = (W - 12) // FS.WIDTH
MSG_ROWS = (H - 52) // 14


def draw_message(fb, dy, src, body):
    """自局宛の APRS メッセージ(一定時間で通常の画面に戻る)"""
    _full_frame(fb, dy, "INCOMING MESSAGE")
    text(fb, "FROM", 6, 24 + dy, T.MID)
    text(fb, src, 6 + tw("FROM "), 21 + dy, T.FG, FL)
    fb.hline(6, 40 + dy, W - 12, T.DIM)
    for i, t in enumerate(wrap(body, MSG_COLS, MSG_ROWS)):
        text(fb, t, 6, 46 + i * 14 + dy, T.FG)
