"""ui.pipboy(Pip-Boy 風の画面)と ui.pipctl(その再描画)のテスト。PC と実機の両方で動く。

描画の見た目は PC のモックアップ(tools/mockup/render.py)と実機で目視する。ここでは文字列の作り方、
再描画する領域の選び方、実機の framebuf での文字の描画(test_hw_*)を確かめる。
コールサインはすべて架空の例。
"""

import _fake_hw

_fake_hw.install()  # PC では framebuf を偽物にする(実機では何もしない)

from aprs.packet import parse_frame  # noqa: E402
from core.stations import STALE_S, Stations  # noqa: E402
from tnc.ax25 import Frame  # noqa: E402
from ui import font_6x12, font_8x16, pipboy, pipctl  # noqa: E402
from ui.views import Status  # noqa: E402

TOKYO = (35.681236, 139.767125)


def pos(call, lat, lon):
    def dm(v, w, h):
        d = int(abs(v))
        return ("%02d" if w == 2 else "%03d") % d + "%05.2f%s" % ((abs(v) - d) * 60, h)

    s = "%s>APRS:!%s/%s-test" % (call, dm(lat, 2, "N"), dm(lon, 3, "E"))
    return parse_frame(Frame.parse(s))


def test_fonts_are_complete():
    for f in (font_6x12, font_8x16):
        n = f.LAST - f.FIRST + 1 + len(f.EXTRA)
        assert len(f.DATA) == n * f.HEIGHT
        assert f.WIDTH <= 8
        assert "°" in f.EXTRA  # 度の記号
    # 無い文字は '?' で描く
    assert pipboy._index(font_6x12, "あ") == ord("?") - font_6x12.FIRST
    assert pipboy._index(font_6x12, "A") == ord("A") - font_6x12.FIRST


def test_fmt_pos_uses_degree_sign():
    assert pipboy.fmt_pos(35.5, 139.25) == "N35°30.00' E139°15.00'"
    assert pipboy.fmt_dm(-1.5, "N", "S", 2) == "S01°30.00'"


def test_fix_tag():
    st = Status()
    assert pipboy.fix_tag(st) == ("---", "none")
    st.fix = 2
    assert pipboy.fix_tag(st) == ("2D", "weak")
    st.fix = 3
    assert pipboy.fix_tag(st) == ("3D", "good")
    st.aug = ("QZSS",)
    assert pipboy.fix_tag(st) == ("3D", "good")  # QZSS だけでは補正の印を付けない
    st.aug = ("QZSS", "SLAS")
    assert pipboy.fix_tag(st) == ("3D+", "good")


def test_level_value_grades():
    t = pipboy.T
    assert pipboy._level_value(-7.4, False) == ("-7dB OK", t.FG)
    assert pipboy._level_value(-30, False) == ("-30dB LOW", t.MID)
    assert pipboy._level_value(-1, False) == ("-1dB HIGH", t.MID)
    assert pipboy._level_value(0, True) == ("0dB CLIP", t.ALERT)


def test_theme_alert_mono_uses_fg():
    red = pipboy.Theme("green", "red")
    mono = pipboy.Theme("green", "mono")
    assert red.ALERT != red.FG
    assert mono.ALERT == mono.FG
    assert pipboy.Theme("amber").FG != red.FG


def test_detail_key_changes_with_stale_and_own_position():
    sts = Stations()
    sts.update(pos("Q1ABC", 35.70, 139.77), 0)
    st = sts.latest()
    status = Status()
    assert pipboy.detail_key(None, status, 0) is None
    k0 = pipboy.detail_key(st, status, 1000)
    assert k0 is not None and k0[2] == ("--", "--")  # 自局の位置が無い
    status.lat, status.lon = TOKYO
    k1 = pipboy.detail_key(st, status, 1000)
    assert k1 != k0
    assert pipboy.detail_key(st, status, 5000) == k1  # 経過時間だけでは変わらない
    status.lat = TOKYO[0] + 0.05  # 自局が動いた
    assert pipboy.detail_key(st, status, 5000) != k1
    k2 = pipboy.detail_key(st, status, STALE_S * 1000 + 1)
    assert k2 is not None and k2[1] is True  # 古くなった


def test_wrap():
    assert pipboy.wrap("abcdefg", 3, 2) == ["abc", "def"]
    assert pipboy.wrap("", 3, 2) == []


class Scr:
    width, height = 320, 240

    def __init__(self):
        self.regions = []

    def region(self, x, y, w, h, draw, bg=0):
        self.regions.append((x, y, w, h))


def make_ui(meter=True):
    scr = Scr()
    sts = Stations()
    sts.update(pos("Q1ABC", 35.70, 139.77), 0)
    status = Status()
    status.lat, status.lon = TOKYO
    ui = pipctl.Ui(scr, sts, status, meter=meter)
    return scr, sts, status, ui


TOP = (0, 0, pipboy.W, pipboy.TOP_H)
GAUGE = (pipboy.GAUGE_X, pipboy.BAR_Y, pipboy.GAUGE_W, pipboy.BAR_H)
AGE = (pipboy.W - pipboy.AGE_W, pipboy.MID_Y + pipboy.AGE_Y, pipboy.AGE_W, font_6x12.HEIGHT)
DETAIL = (pipboy.DET_X, pipboy.MID_Y, pipboy.DET_W, pipboy.MID_H)
SMALL_MAP = (pipboy.MAP_X, pipboy.BOT_Y, pipboy.BOT_H, pipboy.BOT_H)


def test_ui_first_poll_draws_whole_screen_once():
    scr, _sts, _status, ui = make_ui()
    ui.poll(100)
    n = len(scr.regions)
    assert n == len(pipboy.GAPS) + 6  # 隙間 + タブ・一覧・詳細・GNSS・地図・下の帯
    assert TOP in scr.regions and DETAIL in scr.regions and SMALL_MAP in scr.regions
    # 全体で画面をちょうど覆う(隙間なく、重ならない)
    assert sum(w * h for _x, _y, w, h in scr.regions) == pipboy.W * pipboy.H
    ui.poll(150)  # 同じ秒・同じ点滅・ゲージの間隔の前: 何も描かない
    assert len(scr.regions) == n


def test_ui_tick_redraws_only_changing_parts():
    scr, sts, status, ui = make_ui()
    ui.poll(100)
    n = len(scr.regions)
    ui.poll(1100)  # 1 秒後: 局の表は変わらず
    tick = scr.regions[n:]
    assert TOP in tick and AGE in tick and DETAIL not in tick
    assert (pipboy.GNSS_X, pipboy.BOT_Y, pipboy.GNSS_W, pipboy.BOT_H) in tick
    assert (0, pipboy.BAR_Y, pipboy.W, pipboy.BAR_H) in tick
    assert GAUGE not in tick  # 下の帯と一緒に描いた
    # 自局が動いて距離が変わったら詳細欄を描き直す
    n = len(scr.regions)
    status.lat = TOKYO[0] + 0.05
    ui.poll(2100)
    assert DETAIL in scr.regions[n:] and AGE not in scr.regions[n:]
    # 新しい局を受けたら全体
    n = len(scr.regions)
    sts.update(pos("Q1XYZ", 35.60, 139.70), 2200)
    ui.poll(2200)
    assert len(scr.regions) - n == len(pipboy.GAPS) + 6


def test_ui_gauge_every_meter_ms_and_blink():
    scr, _sts, _status, ui = make_ui()
    ui.poll(100)
    n = len(scr.regions)
    ui.poll(100 + pipctl.METER_MS)
    assert scr.regions[n:] == [GAUGE]
    n = len(scr.regions)
    ui.poll(550)  # 0.5 秒: 点滅の切り替えでタブの帯だけ(ゲージも間隔が来ていれば)
    assert TOP in scr.regions[n:]
    _scr2, _s2, _st2, ui2 = make_ui(meter=False)
    ui2.poll(100)
    k = len(ui2.scr.regions)
    ui2.poll(100 + pipctl.METER_MS)
    assert len(ui2.scr.regions) == k  # メーターなし


def test_ui_small_map_switches_to_sky():
    scr, _sts, _status, ui = make_ui()
    ui.poll(100)
    assert ui._map_kind == "map"
    for s in range(1, 11):
        ui.poll(s * 1000 + 100)
    assert ui._map_kind == "sky"  # 局があるときは MAP 10 秒・SKY 5 秒(views.small_map_kind)
    assert scr.regions.count(SMALL_MAP) >= 3  # 最初、5 秒、切り替え


def test_ui_passkey_and_message_are_full_screen():
    scr, _sts, status, ui = make_ui()
    ui.poll(100)
    n = len(scr.regions)
    status.passkey = 123456
    ui.poll(1100)
    ui.poll(2100)
    assert scr.regions[n:] == [(0, 0, pipboy.W, pipboy.H)]  # 1 回だけ
    ui.draw_status_now()  # 全画面の間は [TX] を描かない
    assert len(scr.regions) == n + 1
    status.passkey = None
    ui.poll(3100)
    assert len(scr.regions) - (n + 1) == len(pipboy.GAPS) + 6  # 通常の画面に戻る
    n = len(scr.regions)
    status.message = ("Q1XYZ", "hello")
    status.message_until = 5000
    ui.poll(3200)
    assert scr.regions[n:] == [(0, 0, pipboy.W, pipboy.H)]
    ui.poll(5100)  # 期限が過ぎたら戻る
    assert status.message is None
    assert len(scr.regions) - (n + 1) == len(pipboy.GAPS) + 6


def test_ui_draw_status_now_draws_top_bar():
    scr, _sts, _status, ui = make_ui()
    ui.poll(100)
    n = len(scr.regions)
    ui.draw_status_now()
    assert scr.regions[n:] == [TOP]


def test_hw_text_draws_glyph_with_transparent_background():
    import framebuf

    w, h = 12, font_6x12.HEIGHT
    buf = bytearray(2 * w * h)
    fb = framebuf.FrameBuffer(buf, w, h, framebuf.RGB565)
    fb.fill(0x1234)
    pipboy.text(fb, "|", 0, 0, 0xFFFF)
    col = [fb.pixel(x, 5) for x in range(6)]
    assert 0xFFFF in col and 0x1234 in col  # 縦棒の画素と、透過した背景
    assert all(fb.pixel(x, 5) == 0x1234 for x in range(6, 12))  # 2 文字目の場所は描かない
    fb.fill(0x1234)
    pipboy.text(fb, "|", 0, 0, 0)  # 黒い文字(透過にする色を変える)
    col = [fb.pixel(x, 5) for x in range(6)]
    assert 0 in col and 0x1234 in col


def test_hw_big_text_is_cached_and_scaled():
    import framebuf

    w, h = 2 * font_8x16.WIDTH, 2 * font_8x16.HEIGHT
    buf = bytearray(2 * w * h)
    fb = framebuf.FrameBuffer(buf, w, h, framebuf.RGB565)
    pipboy.big_text(fb, "I", 0, 0, 0xFFFF)
    ent = pipboy._big[("I", 2, 0xFFFF)]
    pipboy.big_text(fb, "I", 0, 0, 0xFFFF)
    assert pipboy._big[("I", 2, 0xFFFF)] is ent  # 作り直さない
    lit = [(x, y) for y in range(h) for x in range(w) if fb.pixel(x, y)]
    assert lit
    for x, y in lit:  # 1 ドットが 2x2 の塊になる
        x0, y0 = x - x % 2, y - y % 2
        assert all(fb.pixel(x0 + i, y0 + j) for i in (0, 1) for j in (0, 1))


def test_kind_shows_mice_device():
    # Q1TEST は架空のコールサイン。FTM-400DR の機種コード '_%' 付き
    p = parse_frame(Frame.parse('Q1TEST>S32U6T:`(_fn"Oj/`Hi_%'))
    assert pipboy._kind(p) == "Mic-E FTM-400DR Returning /j"


def test_detail_type_uses_device_the_station_remembers():
    # Q1TEST は架空のコールサイン。Mic-E(FT3D)のあとにステータスを受けても TYPE に機種が残る
    t = Stations()
    st = t.update(parse_frame(Frame.parse('Q1TEST>S32U6T:`(_fn"Oj/`x_0')), 0)
    st = t.update(parse_frame(Frame.parse("Q1TEST>APRS:>on the air")), 0)
    p = st.packet
    assert p is not None and p.device is None and st.device == "FT3D"
    assert pipboy._kind(p, st.device) == "Status FT3D"
    assert pipboy._kind(p) == "Status"
