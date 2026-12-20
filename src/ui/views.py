"""画面の描画: メイン画面(局の一覧・最新局の詳細・自局の状態・地図)と全画面の地図。

配置は画面の大きさから決める。
    320x240: 上段に一覧と詳細、下段に自局の状態(その下に衛星の強度の棒グラフ)と小さな地図(常に表示)
    240x135: 左に一覧、右上に詳細、右下に自局の状態。地図はボタンで全画面に切り替える
文字は framebuf 標準の 8x8 フォント(ASCII のみ)。描画関数は ui.screen.Screen.region に渡す
draw(fb, dy) の形で、領域の左上を (0, 0) とした座標に dy を足して描く。
"""

import math

from core import geo, level
from hw.rgb565 import rgb
from ui import ble_icons

try:
    from typing import Any, Sequence  # noqa: F401  (型注釈用。MicroPython には無い)
except ImportError:
    pass

BLACK = rgb(0, 0, 0)
WHITE = rgb(255, 255, 255)
GRAY = rgb(110, 110, 110)
DARK = rgb(40, 40, 40)
YELLOW = rgb(255, 220, 0)
GREEN = rgb(0, 220, 80)
CYAN = rgb(0, 200, 255)
RED = rgb(255, 40, 40)
ORANGE = rgb(255, 140, 0)
MAGENTA = rgb(255, 80, 255)  # 自局のエコー
BORDER = rgb(70, 110, 190)  # 欄の区切り線(2px)。地図の円や目盛り(DARK、1px)と区別する

CH = 8  # 文字の幅・高さ
ROW = 9  # 行の高さ(1 ピクセルの行間)
STATUS_LINES_WIDE = 5  # 320x240 の自局の状態の行数(その下が衛星の棒グラフ)

# 衛星の系(UBX の gnssId)-> (RINEX の記号, 色)
SYSTEMS = {
    0: ("G", GREEN),  # GPS
    1: ("S", YELLOW),  # SBAS
    2: ("E", CYAN),  # Galileo
    3: ("C", RED),  # BeiDou
    5: ("J", MAGENTA),  # QZSS
    6: ("R", ORANGE),  # GLONASS
}
CNO_MAX = 50  # 棒グラフの上端の C/N0(dBHz)
# 受信音量(core.level.grade)-> 色
METER_COLOR = {"clip": RED, "high": YELLOW, "ok": GREEN, "low": ORANGE, "none": GRAY}
# 右上のバッジ: BLE の状態アイコン(ICON x ICON)を角丸の四角(幅 FRAME、色 = 測位状態)で囲む
FRAME = 2
METER_W = 7  # 受信音量の縦棒の幅(左 2px が適正範囲の目印、右 5px が棒)
BIG = 3  # 320x240 の詳細欄のコールサインの拡大率(24x24 ドット)
BIG_ROW = CH * BIG + 5  # 大きなコールサインの行の高さ(右上のバッジ 28px の下に 1px 空ける)
AGE_COLS = 4  # 詳細欄の経過時間の枠の文字数('59s' '23h' '100d')

KIND_LABEL = {
    "position": "Position",
    "mice": "Mic-E",
    "object": "Object",
    "item": "Item",
    "message": "Message",
    "status": "Status",
    "other": "Other",
}


class Status:
    """自局の状態(表示用)。GNSS・ビーコン・送受信の各処理が書き込む。"""

    def __init__(self):
        # 型注釈は pyright 用(関数内の注釈は実行時に評価されない)
        self.fix = 0  # 0 = 測位なし、2 = 2D、3 = 3D
        self.sats = 0  # 使用衛星数(全系の合計)
        self.sats_view = 0  # 可視衛星数(全系の合計)
        self.hdop: "float | None" = None
        self.aug: "tuple[str, ...]" = ()  # 使えている補強('QZSS', 'SBAS', 'SLAS')
        # 衛星 (gnssId, C/N0, 使用中か, 仰角 / None, 方位角)。C/N0 が 0 なら捕捉していない
        self.signals: "Sequence[tuple[int, int, bool, int | None, int]]" = []
        self.callsign: "str | None" = None  # 自局のコールサイン-SSID(常に表示)/ None = 表示しない
        self.grid: "str | None" = None  # Grid Locator 8 文字
        self.sd: "str | None" = None  # hw.sdlog.SdLog.state / None = SD を使わない(表示しない)
        self.lat: "float | None" = None
        self.lon: "float | None" = None
        self.utc_s: "int | None" = None  # UTC の秒(time.time() と同じ起点)/ None = 時刻不明
        self.beacon_on = False
        self.beacon_mode = "auto"  # config.BEACON_MODE("manual" なら BCN MAN と出す)
        self.next_beacon_s: "int | None" = None
        self.rx_count = 0
        self.tx_count = 0
        self.tx_active = False
        self.rx_recent = False
        self.passkey: "int | None" = None  # BLE のペアリング中のパスキー(全画面で表示)
        # 自局宛に受けた APRS メッセージ (送信局, 本文)。message_until(ticks_ms)まで全画面で出す
        self.message: "tuple[str, str] | None" = None
        self.message_until: "Any" = 0  # ticks_ms
        self.msg_unread = 0  # 自局宛を受けて、まだスマホで読んでいない数
        self.msg_pending = 0  # 送信中(ack 待ち)のメッセージの数
        # BLE: "adv" = 広告中、"conn" = 接続済みで認証前、"auth" = 認証済み、
        # "hold" = ペアリングの失敗が続いて広告を止めている、
        # "stop" = 広告の期限(起動から 10 分)が過ぎた / None = BLE を使わない
        self.ble: "str | None" = None
        # 受信音声の音量(core.level.Level)/ None = 表示しない(IF 入力など)
        self.level: "level.Level | None" = None


class Layout:
    def __init__(self, width, height, meter=False):
        """meter: 320x240 で、地図の左に受信音量の縦棒を出す(その分、状態の欄が 8px 狭くなる)"""
        self.w = width
        self.h = height
        self.list_w = 9 * CH  # コールサイン 9 文字。その右に 2px の区切り線と 1px の隙間
        self.right_x = self.list_w + 3
        self.right_w = width - self.right_x
        self.cols = self.right_w // CH
        # 下段に自局の状態・衛星の棒グラフ・小さな地図を出すか(320x240 など)
        self.wide = width >= 320 and height >= 200
        self.icon = 24 if self.wide else 20  # BLE のアイコンの一辺(ui.ble_icons にある大きさ)
        self.badge = self.icon + 2 * FRAME  # 右上のバッジの一辺
        if self.wide:
            self.detail_h = 122  # 13 行 + 区切り線。一覧も同じ高さ
            self.list_h = self.detail_h
            self.status_y = self.detail_h + 1
            self.status_h = height - self.status_y
            self.map_w = self.map_h = self.status_h  # 正方形
            self.map_x = width - self.map_w
            self.map_y = self.status_y
            self.status_x = 0
            self.status_w = self.map_x - 3  # 地図の左に 2px の区切り線と 1px の隙間
            self.meter_w = METER_W if meter else 0
            if meter:
                self.status_w -= METER_W + 1  # 縦棒と 1px の隙間
            self.meter_x = self.status_w + 1
            self.sats_y = 1 + STATUS_LINES_WIDE * ROW + 1  # 状態の欄の中の棒グラフの上端
        else:
            self.detail_h = (height * 64) // 100  # 上 64% を詳細、残りを自局の状態
            self.list_h = height
            self.status_y = self.detail_h + 1
            self.status_h = height - self.status_y
            self.map_x = self.map_y = self.map_w = self.map_h = 0
            self.status_x = self.right_x
            self.status_w = self.right_w
            self.meter_w = self.meter_x = 0
            self.sats_y = self.status_h  # 棒グラフなし
        # 詳細欄: 1〜3 行目は右上のバッジを避ける。320x240 は 1 行目が大きなコールサインだけ
        self.head_cols = self.cols - (self.badge + CH - 1) // CH
        self.big_cols = (self.right_w - self.badge - 1) // (CH * BIG) if self.wide else 0
        # 経過時間の枠(詳細欄の中の座標)。毎秒変わるので、詳細欄とは別に描き直す。
        # 320x240 は 2 行目(距離の行)の右端、240x135 は 1 行目のバッジの左
        self.age_w = AGE_COLS * CH
        self.age_x = (self.cols if self.wide else self.head_cols) * CH - self.age_w
        self.age_y = BIG_ROW if self.wide else 0
        self.list_rows = (self.list_h - ROW) // ROW  # 見出し 1 行を除く
        self.status_cols = self.status_w // CH
        self.status_rows = self.status_h // ROW


def _clip(s, n):
    return s if len(s) <= n else s[:n]


def _right(fb, s, x_right, y, color):
    fb.text(s, x_right - len(s) * CH, y, color)


def draw_list(fb, dy, lay, stations, selected, now_ms):
    """左: コールサインの一覧(新しい順)。selected は選択中の Station(None = 最新を自動表示)"""
    fb.text("HEARD %d" % len(stations), 0, 0 + dy, CYAN)
    fb.fill_rect(lay.list_w, dy, 2, lay.list_h, BORDER)
    if lay.wide:
        fb.fill_rect(0, lay.list_h - 2 + dy, lay.list_w + 2, 2, BORDER)
    shown = selected if selected is not None else stations.latest()
    for i, st in enumerate(stations.order[: lay.list_rows]):
        y = ROW * (i + 1) + dy
        name = _clip(st.call, 9)
        if st is shown:
            fb.fill_rect(0, y - 1, lay.list_w - 1, ROW, YELLOW if selected is not None else DARK)
            fb.text(name, 0, y, BLACK if selected is not None else WHITE)
        else:
            fb.text(name, 0, y, MAGENTA if st.own else GRAY if st.stale(now_ms) else WHITE)


def _wrap(text, cols, nlines):
    out = []
    while text and len(out) < nlines:
        out.append(text[:cols])
        text = text[cols:]
    return out


def _call_color(st, now_ms):
    return MAGENTA if st.own else GRAY if st.stale(now_ms) else YELLOW


def detail_lines(st, own_lat, own_lon, now_ms, cols, head_cols=None, big_cols=0):
    """最新局(または選択局)の詳細 -> [(文字列, 色), ...]。テストしやすいよう描画と分けてある。
    経過時間は含まない(毎秒変わるので detail_age で別に描く)。その場所の AGE_COLS 文字と
    1 文字の隙間は空けておく。

    head_cols: 1〜3 行目の幅(右上のバッジを避ける)。None なら cols。1 行目の右端は経過時間。
    big_cols > 0: 1 行目はコールサインだけ(大きな文字で big_cols 文字まで)。経過時間は 2 行目
    (距離と方位の行)の右端に置き、2 行目は大きな文字の下なので cols いっぱいに使う。
    """
    if st is None:
        return [("no station heard", GRAY)]
    hc = cols if head_cols is None else head_cols
    p = st.packet
    lines = []
    call_color = _call_color(st, now_ms)
    if big_cols:
        lines.append((_clip(st.call, big_cols), call_color))
        hc = cols - AGE_COLS - 1  # 2 行目の右端は経過時間
    else:
        lines.append((_clip(st.call, hc - AGE_COLS - 1), call_color))
    kind = KIND_LABEL.get(p.kind, p.kind)
    device = st.device or p.device  # 局が覚えている機種名(機種の分からないパケットのあとも)
    if device:
        kind += " " + device
    if p.kind == "mice" and p.mice_msg:
        kind += " " + p.mice_msg
    if p.table and p.code:
        kind += " " + p.table + p.code
    if st.lat is not None and own_lat is not None:
        d = geo.fmt_distance(geo.distance_km(own_lat, own_lon, st.lat, st.lon))
        b = geo.compass16(geo.bearing_deg(own_lat, own_lon, st.lat, st.lon))
        s = "DIST %s  DIR %s" % (d, b)
        pos = (s if len(s) <= hc else _clip("DIST %s DIR %s" % (d, b), hc), GREEN)
    elif st.lat is not None:
        pos = ("own position unknown", GRAY)
    else:
        pos = ("no position", GRAY)
    if big_cols:
        pos = (_clip(pos[0], hc), pos[1])
    lines.append(pos)
    lines.append((_clip(kind, cols if big_cols else hc), CYAN))
    if st.lat is not None:
        lines.append((geo.fmt_latlon(st.lat, st.lon), WHITE))
    mv = []
    if p.speed is not None:
        mv.append("%dkm/h" % int(p.speed + 0.5))
    if p.course is not None:
        mv.append(geo.compass16(p.course))
    if p.alt is not None:
        mv.append("%dm" % int(p.alt))
    if mv:
        lines.append((" ".join(mv), WHITE))
    if p.path:
        digi = [d for d in p.path if d.endswith("*")]
        lines.append((_clip("via " + (digi[-1] if digi else "direct"), cols), GRAY))
    if st.level_db is not None:  # 受信音量(ADC 入力のとき)。このパケットのピーク
        lines.append(level_line(st.level_db, st.clip))
    text = p.comment
    if p.kind == "message":
        text = "to %s: %s" % (p.addressee, p.text or "")
    elif p.kind == "status":
        text = p.text or ""
    for t in _wrap(text or "", cols, 2):
        lines.append((t, WHITE))
    return lines


def level_line(db, clip):
    """詳細欄の音量の行 -> (文字列, 色)。'LVL -12dB'、クリップは赤で ' CLIP' を付ける"""
    g = level.grade(db, clip)
    s = "LVL %ddB" % int(db - 0.5 if db < 0 else db + 0.5)
    if g == "clip":
        return s + " CLIP", RED
    return s, METER_COLOR[g]


def meter_y(db, h):
    """dBFS -> メータの中の y(0 = 上端 = 0 dBFS、h - 1 = 下端 = level.DB_MIN)"""
    if db > 0:
        db = 0
    if db < level.DB_MIN:
        db = level.DB_MIN
    return int((h - 1) * db / level.DB_MIN + 0.5)


def draw_meter(fb, dy, w, h, lv):
    """受信音量の縦棒(w x h)。下端 DB_MIN、上端 0 dBFS。棒 = 今の実効値、白い線 = 保持したピーク。
    色は保持したピークで決める(適正 = 緑、低い = 橙、大きい = 黄、クリップ = 赤)。
    左 2px は適正範囲(ピークが OK_LO..OK_HI)の目印"""
    fb.rect(2, dy, w - 2, h, DARK)
    y_lo = meter_y(level.OK_LO, h)
    y_hi = meter_y(level.OK_HI, h)
    fb.fill_rect(0, y_hi + dy, 2, y_lo - y_hi + 1, GREEN)
    if lv is None:
        return
    col = METER_COLOR[lv.grade()]
    y = meter_y(lv.rms_db, h)
    if lv.rms_db > level.DB_MIN:
        fb.fill_rect(3, y + dy, w - 4, h - 1 - y, col)
    if lv.peak_db > level.DB_MIN:
        fb.fill_rect(2, meter_y(lv.peak_db, h) + dy, w - 2, 2, RED if lv.clip else WHITE)


def detail_body(lay, st, status, now_ms):
    """詳細欄の経過時間を除いた行(detail_lines)。前に描いたものと同じなら描き直さなくてよい"""
    return detail_lines(st, status.lat, status.lon, now_ms, lay.cols, lay.head_cols, lay.big_cols)


def detail_age(st, own_lat, now_ms, big):
    """詳細欄の経過時間 -> (文字列, 色) / None(局なし)。色は置く行に合わせる:
    big(320x240)は距離の行の色、それ以外はコールサインの色"""
    if st is None:
        return None
    if big:
        color = GREEN if st.lat is not None and own_lat is not None else GRAY
    else:
        color = _call_color(st, now_ms)
    return geo.fmt_age(st.age_s(now_ms)), color


def draw_age(fb, x, y, lay, age):
    """経過時間(detail_age の結果)を lay.age_w 幅の枠の右寄せで"""
    if age is not None:
        _right(fb, age[0], x + lay.age_w, y, age[1])


def draw_detail(fb, dy, lay, lines, st, status, now_ms, blink_on=True, frame=0):
    """詳細欄の全体。lines は detail_body の結果"""
    y0 = 0
    if lay.big_cols and st is not None:
        s, c = lines[0]
        draw_big(fb, s, 0, dy, c)
        lines = lines[1:]
        y0 = BIG_ROW
    max_lines = (lay.detail_h - 1 - y0) // ROW
    for i, (s, c) in enumerate(lines[:max_lines]):
        fb.text(s, 0, y0 + i * ROW + dy, c)
    fb.fill_rect(0, lay.detail_h - 2 + dy, lay.right_w, 2, BORDER)
    draw_age(fb, lay.age_x, lay.age_y + dy, lay, detail_age(st, status.lat, now_ms, lay.wide))
    draw_badge(fb, lay.right_w - lay.badge, dy, lay, status, blink_on, frame)


_big_cache = {}  # 最後に作った大きな文字 1 つ: {(文字列, 色): (1 bit の framebuf, パレット)}


def _big_text(text, color):
    """text を BIG 倍に拡大した 1 bit の framebuf と色のパレット。

    文字列か色が変わったときだけ作り直す。
    """
    key = (text, color)
    if key not in _big_cache:
        import framebuf

        _big_cache.clear()  # 1 つだけ持つ
        w = len(text) * CH
        small = framebuf.FrameBuffer(bytearray((w + 7) // 8 * CH), w, CH, framebuf.MONO_HLSB)
        small.text(text, 0, 0, 1)
        bw, bh = w * BIG, CH * BIG
        big = framebuf.FrameBuffer(bytearray((bw + 7) // 8 * bh), bw, bh, framebuf.MONO_HLSB)
        for y in range(CH):
            for x in range(w):
                if small.pixel(x, y):
                    big.fill_rect(x * BIG, y * BIG, BIG, BIG, 1)
        pal = framebuf.FrameBuffer(bytearray(4), 2, 1, framebuf.RGB565)
        pal.pixel(1, 0, color)  # 0 は黒のまま(透過色)
        _big_cache[key] = (big, pal)
    return _big_cache[key]


def draw_big(fb, text, x, y, color):
    """BIG 倍の大きさの文字(8x8 のフォントを拡大)。背景は透過"""
    big, pal = _big_text(text, color)
    fb.blit(big, x, y, 0, pal)


def badge_color(status):
    """測位状態(右上のバッジの枠)の色:
    赤 = 測位なし、橙 = 2D、緑 = 3D、水色 = 3D で SBAS / SLAS の補正を使用中"""
    if status.fix < 2:
        return RED
    if status.fix == 2:
        return ORANGE
    return CYAN if "SBAS" in status.aug or "SLAS" in status.aug else GREEN


_icon_fbs = {}  # アイコンのバイト列の id -> framebuf(作るのは最初の 1 回だけ。全部で 6 KB 程度)


def ble_icon(ble, n, frame=0):
    """Status.ble -> 一辺 n のアイコン(ui.ble_icons の RGB565 のバイト列)/ None = 出さない。

    認証済みは接続中のアイコン。広告を止めている間(ペアリングの失敗が続いた)は灰色に赤い x、
    広告の期限が過ぎたら広告のアイコンを灰色にしたもの(どちらも動かさない)。
    広告中と認証前(ペアリング中など)は広告のアニメーションの frame コマ目
    """
    if ble is None:
        return None
    if ble == "auth":
        return ble_icons.CONN_24 if n == 24 else ble_icons.CONN_20
    if ble == "hold":
        return ble_icons.HOLD_24 if n == 24 else ble_icons.HOLD_20
    if ble == "stop":
        return ble_icons.OFF_24 if n == 24 else ble_icons.OFF_20
    frames = ble_icons.ADV_24 if n == 24 else ble_icons.ADV_20
    return frames[frame % len(frames)]


def _icon_fb(data, n):
    import framebuf

    fb = _icon_fbs.get(id(data))
    if fb is None:
        fb = _icon_fbs[id(data)] = framebuf.FrameBuffer(bytearray(data), n, n, framebuf.RGB565)
    return fb


def _round_frame(fb, x, y, n, color):
    """一辺 n、幅 2px の角丸の四角(角は 1 段欠く)"""
    fb.hline(x + 2, y, n - 4, color)
    fb.hline(x + 1, y + 1, n - 2, color)
    fb.hline(x + 1, y + n - 2, n - 2, color)
    fb.hline(x + 2, y + n - 1, n - 4, color)
    fb.vline(x, y + 2, n - 4, color)
    fb.vline(x + 1, y + 1, n - 2, color)
    fb.vline(x + n - 2, y + 1, n - 2, color)
    fb.vline(x + n - 1, y + 2, n - 4, color)


def draw_badge(fb, x, y, lay, status, on, frame=0):
    """右上のバッジ(lay.badge 四方): 中に BLE の状態アイコン、枠の色が測位状態。

    on=False は枠を消す(1 Hz で点滅させる)。アイコンは点滅させない。BLE を使わないときは枠だけ。
    frame: 広告中のアニメーションのコマ
    """
    if on:
        _round_frame(fb, x, y, lay.badge, badge_color(status))
    data = ble_icon(status.ble, lay.icon, frame)
    if data is not None:
        fb.blit(_icon_fb(data, lay.icon), x + FRAME, y + FRAME)


def gnss_text(status, cols):
    """'3D 21/38 HDOP0.7 QZSS SBAS'(測位の種類 使用/可視 HDOP 使えている補強)。

    cols に収まらなければ HDOP、次に補強の名前を省く。
    """
    head = ("%dD" % status.fix) if status.fix >= 2 else "NO FIX"
    s = "%s %d/%d" % (head, status.sats, status.sats_view)
    h = " HDOP%.1f" % status.hdop if status.fix >= 2 and status.hdop is not None else ""
    a = "".join(" " + name for name in status.aug)
    for tail in (h + a, a, h):
        if len(s) + len(tail) <= cols:
            return s + tail
    return s


def _two(left, right, cols):
    """left を左寄せ、right を右寄せにした 1 行(収まらなければ間を 1 文字)"""
    return left + " " * max(1, cols - len(left) - len(right)) + right


def _counts(status, width):
    """受信数・送信数。width に入らなければ空白を詰める(RX が 4 桁になると TX が消えていた)"""
    rx, tx = status.rx_count, status.tx_count
    for fmt in ("RX %d TX %d", "RX%d TX%d", "R%d T%d", "%d/%d"):
        s = fmt % (rx, tx)
        if len(s) <= width:
            return s
    return s


def status_lines(status, cols, rows=4):
    """自局の状態 -> [(文字列, 色), ...]

    cols が 24 以上(320x240 の下段): 5 行。
        測位・衛星・補強 / 時刻と Grid / 位置 / ビーコンと送受信数 / 自局のコールサイン-SSID
    それより狭い(240x135): 測位と時刻 / 位置 / ビーコン / 送受信数
        (rows が 5 以上なら自局のコールサイン-SSID と Grid。コールサイン未設定なら Grid だけ)
    """
    lines = []
    t = geo.fmt_jst(status.utc_s) if status.utc_s is not None else "--:--:--"
    gps_color = GREEN if status.fix >= 2 else ORANGE
    grid = status.grid or "--------"
    pos = geo.fmt_latlon(status.lat, status.lon) if status.lat is not None else "position unknown"
    pos_color = WHITE if status.lat is not None else GRAY
    if status.beacon_on and status.beacon_mode == "manual":
        bcn = "BCN MAN"  # 自動では送らない(スマホの指示で送る)
    elif status.beacon_on:
        nb = status.next_beacon_s
        bcn = "BCN ON" if nb is None else "BCN ON %d:%02d" % (nb // 60, nb % 60)
    else:
        bcn = "BCN OFF"
    bcn_color = GREEN if status.beacon_on else GRAY
    if cols >= 24:
        lines.append((gnss_text(status, cols), gps_color))
        # SD の状態を出すときは JST を外して時刻と Grid の間を空ける(draw_status が描く)
        tl = t if status.sd is not None else t + " JST"
        lines.append((_two(tl, grid, cols), WHITE if status.utc_s is not None else GRAY))
        lines.append((pos, pos_color))
        lines.append((_two(bcn, _counts(status, cols - len(bcn) - 1), cols), bcn_color))
        # 5 行目: 自局のコールサイン-SSID(右にメッセージの印)
        m = msg_tag(status)
        lines.append((_two(status.callsign or "", m, cols) if m else status.callsign or "", CYAN))
        return lines
    gps = gnss_text(status, cols - len(t) - 1)
    lines.append((_two(gps, t, cols), gps_color))
    lines.append((pos, pos_color))
    lines.append((bcn, bcn_color))
    lines.append(("RX %d  TX %d" % (status.rx_count, status.tx_count), WHITE))
    if rows >= 5:
        m = msg_tag(status)  # メッセージの印は Grid の代わりに(送受信数の行は [RX] と重なる)
        if m:
            lines.append((_two(status.callsign or "", m, cols), YELLOW))
        elif status.callsign:  # 自局のコールサイン-SSID と Grid
            lines.append((_two(status.callsign, grid, cols), CYAN))
        else:
            lines.append(("GRID " + grid, WHITE))
    return lines


def msg_tag(status):
    """メッセージの印: 未読があれば 'MSG n'、送信中があれば 'MSG>'、どちらも無ければ ''"""
    if status.msg_unread:
        return "MSG %d" % status.msg_unread
    if status.msg_pending:
        return "MSG>"
    return ""


def sd_tag(state):
    """SdLog.state -> (表示, 色)。最長 7 文字"""
    if state is None or state == "no card":
        return "SD:---", GRAY
    if state.startswith("log"):
        return "SD:LOG", GREEN
    if state == "error":
        return "SD:ERR", RED
    return "SD:WAIT", YELLOW  # 挿入済みで開く前・閉じた後


def sd_tag_pos(lay):
    """SD の状態を描く (列, 行) / 置けなければ None。320x240 は時刻の後ろ、240x135 はビーコンの行
    (最長 'BCN ON 59:59' の 12 文字)の右"""
    if lay.status_cols >= 24:
        return 9, 1
    if lay.status_cols >= 20:
        return lay.status_cols - 7, 2
    return None


def draw_status(fb, dy, lay, status):
    lines = status_lines(status, lay.status_cols, lay.status_rows)
    for i, (s, c) in enumerate(lines):
        fb.text(s, 0, 1 + i * ROW + dy, c)
    # 送受信中の印: 320x240 は位置の行(20 文字)の右、240x135 は送受信数の行の右
    y = 1 + (2 if lay.wide else 3) * ROW + dy
    if status.tx_active:
        _right(fb, "[TX]", lay.status_w, y, RED)
    elif status.rx_recent:
        _right(fb, "[RX]", lay.status_w, y, GREEN)
    pos = sd_tag_pos(lay)
    if status.sd is not None and pos is not None:
        s, c = sd_tag(status.sd)
        fb.text(s, pos[0] * CH, 1 + pos[1] * ROW + dy, c)
    if lay.wide:
        draw_signals(fb, lay.sats_y + dy, lay.status_w, lay.status_h - lay.sats_y, status.signals)


def draw_passkey(fb, dy, w, h, passkey):
    """BLE のペアリング中の全画面表示: スマホに入力する 6 桁のパスキー"""
    x = (w - 6 * CH * BIG) // 2
    y = h // 2 - CH * BIG // 2
    fb.text("BLE pairing", (w - 11 * CH) // 2, y - 3 * ROW + dy, WHITE)
    draw_big(fb, "%06d" % passkey, x, y + dy, YELLOW)
    for i, s in enumerate(("Enter this passkey", "on the phone")):
        fb.text(s, (w - len(s) * CH) // 2, y + CH * BIG + 2 * ROW + i * ROW + dy, GRAY)


def message_lines(src, text, cols, rows):
    """自局宛のメッセージの全画面表示の行 -> [(文字列, 色), ...]"""
    lines = [("MSG from " + src, CYAN), ("", WHITE)]
    for t in _wrap(text, cols, max(1, rows - 2)):
        lines.append((t, YELLOW))
    return lines


def draw_message(fb, dy, w, h, src, text):
    """自局宛の APRS メッセージの全画面表示(一定時間で通常の画面に戻る)"""
    lines = message_lines(src, text, w // CH, (h - 2) // ROW)
    y = max(1, (h - len(lines) * ROW) // 2)
    for i, (s, c) in enumerate(lines):
        fb.text(s, 0, y + i * ROW + dy, c)


def draw_signals(fb, y0, w, h, signals):
    """捕捉中の衛星の C/N0 の棒グラフ(系ごとに並べ、下に系の記号)。

    使用中は塗りつぶし、未使用は枠だけ。
    """
    signals = [s for s in signals if s[1]]  # 捕捉中だけ
    if not signals:
        fb.text("no satellites tracked", 0, y0 + 2, GRAY)
        return
    bar_h = h - ROW - 1
    base = y0 + bar_h  # 棒の下端
    for cno in (20, 40):  # 目盛り
        fb.hline(0, base - cno * bar_h // CNO_MAX, w, DARK)
    # 系ごとの機数。系の記号(CH + 1 px)が必ず入るよう、機数の少ない系はその幅まで広げる
    counts = []
    prev = None
    for s in signals:
        if s[0] != prev:
            counts.append(0)
            prev = s[0]
        counts[-1] += 1
    pitch = 7
    while pitch > 2 and sum(max(n * pitch, CH + 1) for n in counts) > w:
        pitch -= 1
    bw = pitch - 1
    x = 0
    prev = None
    label_end = 0
    for gnss, cno, used, _, _ in signals:
        sym, col = SYSTEMS.get(gnss, ("?", GRAY))
        if gnss != prev:
            x = max(x, label_end)  # 前の系の記号に重ねない
            fb.text(sym, x, base + 2, col)
            label_end = x + CH + 1
            prev = gnss
        bh = max(1, min(cno, CNO_MAX) * bar_h // CNO_MAX)
        if used:
            fb.fill_rect(x, base - bh, bw, bh, col)
        else:
            fb.rect(x, base - bh, bw, bh, col)
        x += pitch


def _north(fb, dy, w):
    """右上の隅に北の矢印"""
    ax = w - 8
    fb.text("N", ax - 3, 0 + dy, CYAN)
    fb.vline(ax, ROW + dy, 14, CYAN)
    fb.line(ax, ROW + dy, ax - 4, ROW + 5 + dy, CYAN)
    fb.line(ax, ROW + dy, ax + 4, ROW + 5 + dy, CYAN)


def _small_frame(fb, dy, h, title):
    """小さな地図の左端の区切り線(2px)と左上の見出し"""
    fb.fill_rect(0, dy, 2, h, BORDER)
    fb.text(title, 4, 0 + dy, CYAN)


def draw_map(fb, dy, w, h, stations, status, now_ms, small=False):
    """自局を中心に、直近 6 局を 0.5-100 km の対数スケールで描く(北が上)。

    w, h: 描く領域の大きさ。small=True は常時表示の小さな地図(見出しは 'MAP' だけ、名前は新しい
    3 局だけ、左端に区切り線)。
    """
    cx = w // 2 + (1 if small else 0)
    cy = h // 2 + (1 if small else 4)
    r_max = h // 2 - (4 if small else 8)
    for km, label in ((1, "1k"), (10, "10k"), (100, "100k")):
        r = int(geo.log_radius(km, r_max) + 0.5)
        fb.ellipse(cx, cy + dy, r, r, DARK)
        if not small or km > 1:
            fb.text(label, cx + 2, cy - r - 8 + dy if km < 100 else cy - r + 1 + dy, GRAY)
    # 見出し(左上)と北の矢印(右上の隅)。円と重ならないよう隅に置く
    if small:
        _small_frame(fb, dy, h, "MAP")
    else:
        fb.text("MAP log", 0, 0 + dy, CYAN)
        fb.text("0.5-100km", 0, ROW + dy, CYAN)
    _north(fb, dy, w)
    fb.hline(cx - 4, cy + dy, 9, RED)
    fb.vline(cx, cy - 4 + dy, 9, RED)
    if status.lat is None:
        fb.text("no own pos" if small else "own position unknown", 2, h - CH + dy, ORANGE)
        return
    n_names = 3 if small else len(stations.order)
    for i, st in enumerate(stations.for_map()):
        km = geo.distance_km(status.lat, status.lon, st.lat, st.lon)
        b = geo.bearing_deg(status.lat, status.lon, st.lat, st.lon)
        x, y = geo.map_xy(km, b, cx, cy, r_max)
        col = GRAY if st.stale(now_ms) else (YELLOW if i == 0 else GREEN)
        if km > 100:
            fb.ellipse(x, y + dy, 3, 3, col)  # 範囲外は外周に白抜きの印
        else:
            fb.ellipse(x, y + dy, 2, 2, col, True)
        if i >= n_names:
            continue
        name = _clip(st.call, 6)
        tx = x + 4 if x + 4 + len(name) * CH <= w else x - 4 - len(name) * CH
        fb.text(name, tx, y - 3 + dy, col)


def small_map_kind(stations, now_ms, sec):
    """小さな地図に出すもの -> 'map'(局の地図)/ 'sky'(衛星の位置)。sec は経過秒(切り替えの時刻)。

    局が無い: 常に SKY。古い局だけ: MAP 5 秒・SKY 5 秒。古くない局がある: MAP 10 秒・SKY 5 秒。
    局の数え方は一覧の見出し(HEARD)と同じ。
    """
    if not stations.order:
        return "sky"
    if all(st.stale(now_ms) for st in stations.order):
        return "map" if sec % 10 < 5 else "sky"
    return "map" if sec % 15 < 10 else "sky"


def draw_sky(fb, dy, w, h, signals):
    """衛星の位置(スカイプロット)。中心が天頂、外周が地平線、円は仰角 30 度と 60 度(北が上)。

    系ごとの色で、使用中は塗りつぶし、捕捉中で未使用は枠、捕捉していない衛星は灰色の点。
    """
    cx = w // 2 + 1
    cy = h // 2 + 1
    r_max = h // 2 - 4
    for el in (0, 30, 60):
        r = r_max * (90 - el) // 90
        fb.ellipse(cx, cy + dy, r, r, DARK)
    _small_frame(fb, dy, h, "SKY")
    _north(fb, dy, w)
    n_used = 0
    for gnss, cno, used, elev, azim in signals:
        if elev is None or elev < 0:
            continue
        r = r_max * (90 - elev) / 90
        a = math.radians(azim)
        x = cx + int(r * math.sin(a) + 0.5)
        y = cy - int(r * math.cos(a) + 0.5) + dy
        col = SYSTEMS.get(gnss, ("?", GRAY))[1]
        if not cno:
            fb.fill_rect(x - 1, y - 1, 2, 2, GRAY)
        else:
            fb.ellipse(x, y, 2, 2, col, used)
            n_used += used
    fb.text("%d" % n_used, 4, h - CH + dy, GREEN)
