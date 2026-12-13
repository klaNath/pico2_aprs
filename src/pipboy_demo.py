"""Pip-Boy 風の画面(ui.pipboy)の確認と描画時間の計測(無線機・GNSS 不要、PTT は使わない)。
局のコールサインはすべて架空の例(N0CALL-7 は架空の自局)。

    python tools/dev.py run src/pipboy_demo.py -t 60
    python tools/dev.py exec "import pipboy_demo; pipboy_demo.main('amber')" -t 60   # テーマを指定

1. 走査線なし / ありで、画面全体と毎秒の更新(タブの帯・経過時間・GNSS・下の帯)の
   描画時間を測って表示する
2. そのあと局と同じく ui.pipctl.Ui.poll で 30 秒表示する(途中の 4 秒は自局宛のメッセージ)
PC のモックアップ(tools/mockup/render.py)も、ここの make_state で同じ架空のデータを使う。
"""

import math
import time

from aprs import mice
from aprs.packet import parse, parse_frame
from core import geo
from core.level import Level, db_peak
from core.stations import Stations
from tnc.ax25 import Frame

OWN = (35.681236, 139.767125)  # 東京駅付近(架空の自局の位置)
OWN_CALL = "N0CALL-7"  # 架空の自局
UTC_S = 1797139305  # 2026-12-13 05:21:45 UTC(JST 14:21:45)


def offset(km, deg):
    dlat = km / 111.0 * math.cos(math.radians(deg))
    dlon = km / (111.0 * math.cos(math.radians(OWN[0]))) * math.sin(math.radians(deg))
    return OWN[0] + dlat, OWN[1] + dlon


def mice_packet(call, km, deg, spd, crs, sym, comment):
    lat, lon = offset(km, deg)
    dst, info = mice.encode(lat, lon, spd, crs, "/", sym, 1, 40, comment)
    return parse(call, dst, ["JA1DG-1*", "WIDE2-1"], info)


def pos_packet(call, km, deg, sym, comment):
    lat, lon = offset(km, deg)
    s = geo.fmt_dm(lat, "N", "S", 2).replace(" ", "")[1:] + ("N" if lat >= 0 else "S")
    s2 = geo.fmt_dm(lon, "E", "W", 3).replace(" ", "")[1:] + ("E" if lon >= 0 else "W")
    return parse_frame(Frame.parse("%s>APRS,WIDE2-1:!%s/%s%s%s" % (call, s, s2, sym, comment)))


# 受信した順(古い → 新しい)。(パケットを作る関数, 何秒前, ADC のピーク)。コールサインはすべて架空
SAMPLES = [
    (lambda: pos_packet("JA1OLD", 20.0, 120, "-", "old station"), 90 * 60, 900),
    (lambda: pos_packet("JA1OLD-2", 6.0, 200, "-", "old 2"), 61 * 60, 900),
    (lambda: pos_packet("JA0FAR", 150.0, 315, "-", "beyond 100km"), 900, 700),
    (lambda: mice_packet("JA2STU-9", 90.0, 22, 80.0, 30, ">", b"highway"), 600, 1700),
    (lambda: parse_frame(Frame.parse("JF1STA>APRS:>Status text only")), 420, 900),
    (lambda: pos_packet("7K1GHI-10", 45.0, 270, "#", "digi WIDE2"), 300, 900),
    (lambda: parse_frame(Frame.parse("JE1MNO>APRS::JA1XYZ-9 :Hello from Pico{12")), 200, 120),
    (lambda: mice_packet("JH1DEF-7", 12.0, 180, 30.0, 200, "[", b"walking"), 140, 900),
    (lambda: pos_packet("JR1ABC", 3.0, 45, "-", "home QTH"), 80, 1700),
    # 自局のビーコンがデジピーターで中継されて戻ってきたもの
    (lambda: mice_packet(OWN_CALL, 0.0, 0, 0.0, 0, "[", b"own echo"), 40, 900),
    (lambda: mice_packet("JA1XYZ-9", 0.8, 30, 4.0, 45, ">", b"near car"), 12, 900),
]


def make_state(variant="normal"):
    """(Stations, Status, now_ms)。variant: normal / tx / nofix / clip / sderr / msg"""
    from ui.views import Status

    now = time.ticks_ms()
    stations = Stations(own_call=OWN_CALL)
    for make, ago, pk in SAMPLES:
        stations.update(make(), time.ticks_add(now, -ago * 1000), db_peak(pk), pk >= 2040)
    st = Status()
    st.fix, st.sats, st.sats_view, st.hdop = 3, 21, 38, 0.7
    st.lat, st.lon = OWN
    st.grid = geo.gridlocator(*OWN)
    st.aug = ("QZSS", "SBAS")
    st.signals = ([(0, 12 + 3 * k, k % 4 != 3, 10 + 8 * k, 36 * k) for k in range(10)]
                  + [(1, 35, False, 48, 200)]
                  + [(2, 15 + 3 * k, k % 3 != 2, 15 + 8 * k, 20 + 40 * k) for k in range(9)]
                  + [(5, 30 + 4 * k, True, 40 + 15 * k, 170 + 15 * k) for k in range(3)]
                  + [(6, 10 + 5 * k, k > 1, 20 + 12 * k, 300 - 25 * k) for k in range(5)]
                  + [(0, 0, False, 5 + 7 * k, 100 + 50 * k) for k in range(3)])
    st.utc_s = UTC_S
    st.callsign = OWN_CALL
    st.beacon_on = True
    st.next_beacon_s = 201
    st.rx_count = len(SAMPLES)
    st.tx_count = 3
    st.ble = "auth"
    st.sd = "logging"
    st.level = Level()
    pk = 2047 if variant == "clip" else 900
    st.level.update(pk * pk // 2 // 16, pk, pk >= 2040, now)
    if variant == "tx":
        st.tx_active = True
    elif variant == "nofix":
        st.fix, st.sats, st.hdop, st.aug = 0, 0, None, ()
        st.signals = [(g, c // 3, False, e, a) for g, c, _u, e, a in st.signals]
    elif variant == "sderr":
        st.sd = "error"
    elif variant == "msg":
        st.msg_unread = 1
    return stations, st, now


def _ms(t0):
    return time.ticks_diff(time.ticks_us(), t0) / 1000


def main(theme="green", secs=30):
    """theme: ui.pipboy.THEMES の名前('green' / 'amber')"""
    import gc

    from machine import SPI, Pin

    import config
    from hw.st7789 import ST7789
    from ui import pipboy, pipctl
    from ui.screen import Screen

    spi = SPI(config.LCD_SPI, baudrate=config.LCD_BAUD, sck=Pin(config.PIN_LCD_SCK),
              mosi=Pin(config.PIN_LCD_MOSI))
    lcd = ST7789(spi, config.PIN_LCD_DC, config.PIN_LCD_CS, config.PIN_LCD_BL, config.LCD_PANEL)
    stations, status, now = make_state()
    ui = pipctl.Ui(Screen(lcd), stations, status, meter=True, theme=theme)
    lcd.backlight(0.8)
    for scan in (False, True):
        pipboy.T.scan = scan
        for sec in (0, 12):  # 0 秒 = MAP、12 秒 = SKY(views.small_map_kind)
            gc.collect()
            t0 = time.ticks_us()
            ui.draw_all(now, sec)
            full = _ms(t0)
            t0 = time.ticks_us()
            ui.draw_tick(now, sec)
            tick = _ms(t0)
            t0 = time.ticks_us()
            pipboy.draw_gauge_region(ui.scr, status)
            gauge = _ms(t0)
            print("scan=%d %s: full %.0f ms, tick %.0f ms, gauge %.1f ms, free %d" % (
                scan, ui._map_kind, full, tick, gauge, gc.mem_free()))
    # secs 秒、局と同じく 50 ms ごとに poll する。受信レベルは架空の値で揺らし、
    # 途中の 4 秒は自局宛のメッセージを全画面で出す
    t0_ms = time.ticks_ms()
    t_end = time.ticks_add(t0_ms, secs * 1000)
    worst = 0.0
    shown_msg = False
    lv = status.level
    assert lv is not None
    while time.ticks_diff(t_end, time.ticks_ms()) > 0:
        now = time.ticks_ms()
        el = time.ticks_diff(now, t0_ms)
        status.utc_s = UTC_S + el // 1000
        status.next_beacon_s = max(0, 201 - el // 1000)
        pk = 300 + (el // 50 * 37) % 1500
        lv.update(pk * pk // 2 // 16, pk, False, now)
        if not shown_msg and el > secs * 1000 // 2:
            shown_msg = True
            status.message = ("JE1MNO", "Hello from Pico. This is a fictional test message.")
            status.message_until = time.ticks_add(now, 4000)
        t0 = time.ticks_us()
        ui.poll(now)
        worst = max(worst, _ms(t0))
        time.sleep_ms(50)
    print("done; worst poll %.0f ms" % worst)


if __name__ == "__main__":
    main()
