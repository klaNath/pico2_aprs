"""AFSK 受信: ADC を DMA でリングバッファへ取り込み、Core1 で復調する。

    ADC(GP26 = ADC0)を 48MHz / 2500 = 19200 Hz ちょうどで連続変換し、
    DMA(リングモード、転送回数は無限)で 8 KB(4096 サンプル = 213 ms)のリングに書く。
    Core1 のスレッドがリングの書き込み位置を追いかけ、2 つの復調器(雑音向け/ハム向け)と
    デフレーマにかける。完成したフレームはデフレーマのスロットに入り、Core0 が get() で取る。

DMA のリングモードは「書き込みアドレスの下位ビットだけを回す」方式なので、
リングはその大きさの境界に揃っていなければならない(揃っていないと配列の外を壊す)。
そのため 2 倍の大きさを確保し、その中の境界に揃った部分を使う。

RP2350 の ADC レジスタ: ベース 0x400A0000、CS +0x00、FCS +0x08、FIFO +0x0C、DIV +0x10。
ADC の DREQ は 48。いずれも dev.py exec で確認済み(実測 19199.9 Hz)。
"""

import _thread
import time
from array import array

import micropython
import rp2
import uctypes
from machine import ADC, Pin, mem32
from micropython import const

from modem.demod import PROFILE_HUM, PROFILE_NOISE, Demodulator
from tnc.hdlc import Deframer

_ADC = const(0x400A0000)
_CS = const(0x00)
_FCS = const(0x08)
_FIFO = const(0x0C)
_DIV = const(0x10)
_DREQ_ADC = const(48)
_ADC_CLK = const(48_000_000)

_RING_BITS = const(13)  # 8 KB
_RING_BYTES = const(1 << _RING_BITS)
_RING_N = const(_RING_BYTES // 2)  # サンプル数
RING_ALLOC_BYTES = 2 * _RING_BYTES  # リングをその大きさの境界に揃えるため 2 倍確保する
_BLOCK = const(512)
# Max wait for the Core1 loop to stop (one block takes about 11 ms at the test limit)
_STOP_TIMEOUT_MS = const(500)
_LEVEL_N = const(1920)  # 音量を集計する長さ(サンプル数。19.2 kHz で 100 ms)
_LEVEL_HIST = const(16)  # 音量の履歴の数(1.6 秒分)
_CLIP_LO = const(4)  # ADC の値がこれ以下 / これ以上ならクリップ
_CLIP_HI = const(4091)
DUPS_MAX = 8  # Receiver.dups の上限


def fcs_of(b):
    """FCS 込みのフレーム -> 末尾の FCS(16 bit。AX.25 は下位バイトが先)。詳細ログで行を対応付ける"""
    return b[-2] | (b[-1] << 8) if len(b) >= 2 else 0


@micropython.viper
def _level(buf: ptr16, start: int, n: int, acc: ptr32):
    """buf[start:start+n] の最小・最大・和・二乗和を acc(array('i'))に足し込む。
    acc = [最小, 最大, (x - 2048) の和, ((x - 2048)^2 >> 4) の和, 個数]
    100 ms(1920 個)なら和は 400 万、二乗和は 5 億までで 32 bit に収まる"""
    mn = int(acc[0])
    mx = int(acc[1])
    s = int(acc[2])
    q = int(acc[3])
    i = start
    end = start + n
    while i < end:
        x = int(buf[i])
        if x < mn:
            mn = x
        if x > mx:
            mx = x
        d = x - 2048
        s += d
        q += (d * d) >> 4
        i += 1
    acc[0] = mn
    acc[1] = mx
    acc[2] = s
    acc[3] = q
    acc[4] = int(acc[4]) + n


class AdcRing:
    """ADC0..2 を DMA でリングバッファへ連続取り込みする。"""

    def __init__(self, pin=26, fs=19200, buf=None):
        """buf: リング用の array('H')(RING_ALLOC_BYTES バイト)。None ならここで確保する"""
        if _ADC_CLK % fs:
            raise ValueError("fs must divide 48 MHz")
        ch = pin - 26
        if not 0 <= ch <= 2:  # ADC3(GP29)は Pico 2 W で無線に使われるので使わない
            raise ValueError("ADC pin must be GP26..GP28")
        ADC(Pin(pin)).read_u16()  # パッドの初期化(デジタル入力無効・プル無し)を任せる
        if buf is None:
            buf = array("H", bytes(RING_ALLOC_BYTES))
        if len(buf) * 2 != RING_ALLOC_BYTES:
            raise ValueError("ring buffer must be %d bytes" % RING_ALLOC_BYTES)
        self.buf = buf
        base = uctypes.addressof(self.buf)
        self.addr = (base + _RING_BYTES - 1) & ~(_RING_BYTES - 1)
        self.off = (self.addr - base) // 2  # buf の中でリングが始まる添字
        self.n = _RING_N
        self._fs = fs
        self._ch = ch
        self.dma = rp2.DMA()

    def start(self):
        mem32[_ADC + _CS] &= ~(1 << 3)  # START_MANY を止めてから設定
        mem32[_ADC + _DIV] = (_ADC_CLK // self._fs - 1) << 8
        # FIFO: 有効、DREQ 有効、1 サンプルで DREQ、UNDER/OVER をクリア
        mem32[_ADC + _FCS] = (1 << 24) | (1 << 3) | (1 << 0) | (3 << 10)
        ctrl = self.dma.pack_ctrl(size=1, inc_read=False, inc_write=True, ring_sel=True,
                                  ring_size=_RING_BITS, treq_sel=_DREQ_ADC)
        # count の上位 4 bit = 0xF は RP2350 の「無限転送」モード
        self.dma.config(read=_ADC + _FIFO, write=self.addr, count=0xF0000001, ctrl=ctrl)
        self.dma.active(1)
        cs = mem32[_ADC + _CS] & ~(0xF << 12)
        mem32[_ADC + _CS] = cs | (self._ch << 12) | (1 << 3) | 1

    def stop(self):
        mem32[_ADC + _CS] &= ~(1 << 3)
        time.sleep_ms(1)
        self.dma.active(0)

    def position(self):
        """リング内の次の書き込み位置(0..n-1)"""
        w = self.dma.write  # type: ignore[attr-defined]  (スタブに無いが実機にある)
        return ((w - self.addr) & (_RING_BYTES - 1)) >> 1

    def overflowed(self):
        """ADC の FIFO が溢れたか(DMA が追いつかなかった)。読むとクリアする。"""
        f = mem32[_ADC + _FCS]
        mem32[_ADC + _FCS] = f | (3 << 10)
        return bool(f & (1 << 11))

    def close(self):
        self.stop()
        self.dma.close()


class Receiver:
    """Core1 で ADC のリングを復調し、完成したフレームを Core0 に渡す。

    音量: 約 100 ms ごとに、直流を引いた二乗平均 / 16(lv_ms)、ピーク(lv_pk、中点から)、
    クリップ(lv_clip)を更新し、ピークとクリップは 1.6 秒分の履歴にも残す(level() / recent_peak())。
    Core1 では整数の計算と配列への代入だけを行う(メモリを確保しない)。
    """

    has_level = True  # 音量を出せるか(IF 入力の IfReceiver は False)

    def __init__(self, pin=26, fs=19200, nslots=8, ring_buf=None):
        self.ring = AdcRing(pin, fs, ring_buf)
        self.chains = [
            (Demodulator(fs, max_block=_BLOCK, **PROFILE_NOISE), Deframer(nslots)),
            (Demodulator(fs, max_block=_BLOCK, **PROFILE_HUM), Deframer(nslots)),
        ]
        self.fs = fs
        self.running = False
        self.stopped = True
        # 送信中のミュート(mute()/unmute())。Core0 が書き、Core1 が読む
        self.muted = False
        self._tail = 0  # ミュート解除のあとに捨てるサンプル数
        self.muted_samples = 0  # ミュートで捨てたサンプル数(確認用)
        self.lag_max = 0  # 処理の遅れの最大(サンプル数)。リング長に近づいたら危険
        self.overruns = 0  # 処理が間に合わずにリング 1 周分以上を捨てた回数
        self.samples = 0
        # 2 つの復調器から同じフレームが出たときの重複除去 [(ticks_ms, bytes, 復調器)]
        self._recent = []
        self.last_demod = None  # get() が最後に返したフレームの復調器(chains の添字)
        # 重複として捨てたフレーム [(復調器, 先に返したときの ticks_ms, FCS)]。読む側が取り出す
        # (局の詳細ログ)。読まれなくても DUPS_MAX を超えたら古いものから捨てる
        self.dups = []
        self._lacc = array("i", (4095, 0, 0, 0, 0))  # _level の集計中の値
        self.lv_ms = 0
        self.lv_pk = 0
        self.lv_clip = 0
        self._lv_hpk = array("H", bytes(2 * _LEVEL_HIST))
        self._lv_hclip = bytearray(_LEVEL_HIST)
        self._lv_i = 0

    def start(self):
        self.running = True
        self.stopped = False
        self.ring.start()
        _thread.start_new_thread(self._loop, ())

    def stop(self, timeout_ms=_STOP_TIMEOUT_MS):
        """Core1 のループを止める。止まれば True。Core1 が応答しなくても待ち続けない
        (呼び出し側の後始末を止めないため)"""
        self.running = False
        t0 = time.ticks_ms()
        while not self.stopped:
            if time.ticks_diff(time.ticks_ms(), t0) >= timeout_ms:
                print("[rx] core 1 did not stop")
                break
            time.sleep_ms(5)
        self.ring.stop()
        return self.stopped

    def close(self):
        if not self.stopped:
            self.stop()
        self.ring.close()

    def mute(self):
        """送信の直前に呼ぶ。解除まで入力を捨てる(自局の送信を受信回路が拾って復号しないように)"""
        self.muted = True

    def unmute(self, tail_ms=0):
        """送信のあとに呼ぶ。さらに tail_ms の間の入力を捨ててから復調に戻る
        (無線機の送受切り替えの余韻)。途中まで組み立てたフレームは捨てる"""
        self._tail = self.fs * tail_ms // 1000
        self.muted = False

    def _loop(self):
        ring = self.ring
        buf = ring.buf
        off = ring.off
        n = ring.n
        chains = self.chains
        lacc = self._lacc
        rd = ring.position()
        was_muted = False
        skip = 0
        # 書き込み位置を読む間隔の上限(µs)。これより長く止まると、リングを 1 周以上書かれて
        # avail(差の剰余)が小さく見え、上書きされた中身を読んでしまう(GC やフラッシュの書き込みで
        # Core1 が止まったとき)。リング 1 周からブロック 1 つ分を引いた時間
        stall_us = (n - _BLOCK) * 1_000_000 // self.fs
        t_pos = time.ticks_us()
        try:
            while self.running:
                if self.muted:  # 送信中: 読み捨てて追従だけする
                    wr = ring.position()
                    t_pos = time.ticks_us()
                    self.muted_samples = (self.muted_samples + (wr - rd) % n) & 0x3FFFFFFF
                    rd = wr
                    was_muted = True
                    time.sleep_ms(5)
                    continue
                if was_muted:  # 解除: 組み立て途中のフレームを捨て、余韻の分も捨てる
                    was_muted = False
                    skip = self._tail
                    for _dem, dfr in chains:
                        dfr.reset()
                wr = ring.position()
                t = time.ticks_us()
                stalled = time.ticks_diff(t, t_pos) > stall_us
                t_pos = t
                if stalled:  # 止まっていた: 中身は上書きされている。現在位置から再開
                    self.overruns += 1
                    rd = wr
                    for _dem, dfr in chains:
                        dfr.reset()
                    continue
                avail = (wr - rd) % n
                if skip > 0:
                    k = avail if avail < skip else skip
                    skip -= k
                    self.muted_samples = (self.muted_samples + k) & 0x3FFFFFFF
                    rd = (rd + k) % n
                    if skip > 0:
                        time.sleep_ms(5)
                    continue
                if avail > self.lag_max:
                    self.lag_max = avail
                if avail > n - _BLOCK:  # 追いつけない: 1 周分捨てて現在位置から再開
                    self.overruns += 1
                    rd = wr
                    continue
                if avail < _BLOCK // 2:
                    time.sleep_ms(5)
                    continue
                k = min(avail, _BLOCK, n - rd)  # リングの終端で折り返す
                for dem, dfr in chains:
                    nb = dem.process(buf, k, off + rd)
                    dfr.feed(dem.bits, nb)
                _level(buf, off + rd, k, lacc)  # type: ignore[arg-type]  (viper のポインタ型)
                if lacc[4] >= _LEVEL_N:
                    self._publish_level()
                rd = (rd + k) % n
                self.samples = (self.samples + k) & 0x3FFFFFFF  # small int のまま回す(確保なし)
        finally:
            self.stopped = True

    def _publish_level(self):
        """集計した 100 ms 分を公開して、集計をやり直す(Core1。整数だけ、確保なし)"""
        a = self._lacc
        cnt = a[4]
        mean = a[2] // cnt
        ms = a[3] // cnt - ((mean * mean) >> 4)
        hi = a[1] - 2048 - mean
        lo = 2048 + mean - a[0]
        pk = hi if hi > lo else lo
        clip = 1 if a[0] <= _CLIP_LO or a[1] >= _CLIP_HI else 0
        self.lv_ms = ms if ms > 0 else 0
        self.lv_pk = pk if pk > 0 else 0
        self.lv_clip = clip
        i = self._lv_i
        self._lv_hpk[i] = self.lv_pk
        self._lv_hclip[i] = clip
        self._lv_i = (i + 1) % _LEVEL_HIST
        a[0] = 4095
        a[1] = 0
        a[2] = 0
        a[3] = 0
        a[4] = 0

    def level(self):
        """最新の 100 ms の (直流を引いた二乗平均 / 16, ピーク, クリップしたか)。
        core.level で dB に直す"""
        return self.lv_ms, self.lv_pk, bool(self.lv_clip)

    def recent_peak(self, windows=10):
        """直近 windows 個(1 個 100 ms)のピークの最大と、その間にクリップしたか"""
        pk = 0
        clip = False
        i = self._lv_i
        for k in range(1, min(windows, _LEVEL_HIST) + 1):
            j = (i - k) % _LEVEL_HIST
            if self._lv_hpk[j] > pk:
                pk = self._lv_hpk[j]
            clip = clip or bool(self._lv_hclip[j])
        return pk, clip

    def get(self, now_ms=None):
        """完成したフレーム(FCS 込みの bytes)を 1 つ返す。無ければ None。
        2 つの復調器が同じフレームを出した場合は 1 回だけ返す(3 秒以内の同一内容)。
        返したフレームの復調器は last_demod に、捨てた重複は dups に入れる。"""
        if now_ms is None:
            now_ms = time.ticks_ms()
        for k, (_dem, dfr) in enumerate(self.chains):
            while True:
                m = dfr.get()
                if m is None:
                    break
                b = bytes(m)
                dfr.done()
                if self._is_dup(b, now_ms, k):
                    continue
                self.last_demod = k
                return b
        return None

    def _is_dup(self, b, now_ms, demod=0):
        # 差が負 = ticks の半周(約 6.2 日)以上前の記録。残すと同じ内容のパケットを捨て続ける
        self._recent = [r for r in self._recent if 0 <= time.ticks_diff(now_ms, r[0]) < 3000]
        for t, x, _d in self._recent:
            if x == b:
                if len(self.dups) >= DUPS_MAX:
                    self.dups.pop(0)
                self.dups.append((demod, t, fcs_of(b)))
                return True
        self._recent.append((now_ms, b, demod))
        return False
