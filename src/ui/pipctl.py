"""Pip-Boy 風の画面(ui.pipboy)の切り替えと、必要な部分だけの再描画。320x240 専用。

ui.controller.Ui と同じ使い方(poll / draw_status_now)。ボタンは使わない(詳細欄は常に最新局)。
poll() を Core0 のループから 50 ms 程度ごとに呼ぶ。描画は変化のあった領域だけ:
    局の表が変わった / 全画面の表示から戻った   画面全体(約 250 ms)
    1 秒ごと   タブの帯(時刻)、詳細欄(内容が変わったときだけ。ほかは経過時間の枠だけ)、
               GNSS、下の帯(合わせて約 85 ms)。小さな地図は MAP / SKY の切り替えと MAP_TICK_S ごと
    0.5 秒ごと タブの帯(測位なし・SD の異常などの点滅)
    METER_MS ごと 受信レベルのゲージ(meter=True のとき)
全画面の表示: BLE のパスキー(ペアリング中)、自局宛のメッセージ(status.message_until まで)。
"""

import time

from ui import pipboy, views

MAP_TICK_S = 5
METER_MS = 200  # 受信レベルのゲージを描き直す間隔


class Ui:
    def __init__(self, screen, stations, status, pins=(), meter=False, theme="green"):
        """pins: 使わない(ui.controller.Ui と同じ引数の並び)。theme: ui.pipboy.THEMES の名前"""
        self.scr = screen
        self.st = stations
        self.status = status
        self.meter = meter
        self.selected = None  # 手での選択は無い(常に最新局)
        pipboy.set_theme(pipboy.Theme(theme))
        self._seen_version = -1
        self._last_sec = -1
        self._blink = True
        self._map_kind = None  # 小さな地図に最後に描いたもの
        self._dirty_all = True
        self._pk_drawn = None  # 全画面で出しているパスキー(None = 通常の画面)
        self._msg_drawn = None  # 全画面で出している自局宛のメッセージ(None = 通常の画面)
        self._detail_drawn = None  # 詳細欄に最後に描いたもの(pipboy.detail_key)
        self._meter_ms = 0

    def poll(self, now_ms=None):
        if now_ms is None:
            now_ms = time.ticks_ms()
        pk = self.status.passkey
        if pk != self._pk_drawn:  # BLE のペアリング中は、パスキーを全画面で出す
            self._pk_drawn = pk
            self._msg_drawn = None  # パスキーのあとにメッセージを出し直す
            if pk is None:
                self._dirty_all = True
            else:
                self.scr.region(0, 0, pipboy.W, pipboy.H,
                                lambda fb, dy: pipboy.draw_passkey(fb, dy, pk))
        if pk is not None:
            return
        msg = self.status.message
        if msg is not None and time.ticks_diff(now_ms, self.status.message_until) >= 0:
            self.status.message = msg = None
        if msg is not self._msg_drawn:
            self._msg_drawn = msg
            if msg is None:
                self._dirty_all = True
            else:
                self.scr.region(0, 0, pipboy.W, pipboy.H,
                                lambda fb, dy: pipboy.draw_message(fb, dy, msg[0], msg[1]))
        if msg is not None:
            return
        changed = self.st.version != self._seen_version
        sec = time.ticks_diff(now_ms, 0) // 1000
        blink = (time.ticks_diff(now_ms, 0) // 500) % 2 == 0
        blink_changed = blink != self._blink
        self._blink = blink
        if self._dirty_all or changed:
            self.draw_all(now_ms, sec)
        elif sec != self._last_sec:
            self.draw_tick(now_ms, sec)
        elif blink_changed:
            pipboy.draw_top_region(self.scr, self.status, self._map_kind, blink)
        if self.meter and time.ticks_diff(now_ms, self._meter_ms) >= METER_MS:
            self._meter_ms = now_ms
            pipboy.draw_gauge_region(self.scr, self.status)
        self._seen_version = self.st.version
        self._last_sec = sec
        self._dirty_all = False

    def draw_all(self, now_ms, sec=0):
        self._map_kind = views.small_map_kind(self.st, now_ms, sec)
        shown = self.st.latest()
        self._detail_drawn = pipboy.detail_key(shown, self.status, now_ms)
        pipboy.draw_screen(self.scr, self.st, self.status, now_ms, self._map_kind, self._blink)
        self._meter_ms = now_ms  # 下の帯と一緒にゲージも描いた

    def draw_tick(self, now_ms, sec):
        scr, st, status = self.scr, self.st, self.status
        pipboy.draw_top_region(scr, status, self._map_kind, self._blink)
        shown = st.latest()
        key = pipboy.detail_key(shown, status, now_ms)
        if key != self._detail_drawn:
            self._detail_drawn = key
            pipboy.draw_detail_region(scr, shown, status, now_ms)
        else:
            pipboy.draw_age_region(scr, shown, now_ms)
        pipboy.draw_gnss_region(scr, status)
        pipboy.draw_bar_region(scr, status)
        self._meter_ms = now_ms
        kind = views.small_map_kind(st, now_ms, sec)
        if kind != self._map_kind or sec % MAP_TICK_S == 0:
            self._map_kind = kind
            pipboy.draw_small_map_region(scr, st, status, now_ms, kind)

    def draw_status_now(self):
        """送信を始める前に [TX] を出す(タブの帯だけ)。全画面の表示の間は描かない"""
        if self._pk_drawn is None and self._msg_drawn is None:
            pipboy.draw_top_region(self.scr, self.status, self._map_kind, self._blink)
