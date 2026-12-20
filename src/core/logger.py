"""受信ログと NMEA ログ。起動ごと(カードを挿し直したときも)に通し番号の 1 組のファイルを作る。

    <root>/0001_aprs.txt   受信したパケット(TNC2 の文字列)。自局の送信は 'TX '(止めているときは
                           'TX(dry) ')を付ける
    <root>/0001_nmea.txt   NMEA の RMC と GGA(受信したまま)
    <root>/0001_aprs_detail.txt
                           受信の詳細(detail=True のときだけ作る。下記)

書き込みの失敗のあとのやり直し(hw.sdlog)では、同じ番号のファイルに追記する(start の resume)。
失敗のたびに新しい組を作ると、壊れたままのカードではファイルが増え続ける。

受信ログの 1 行: '2026-10-25T01:37:37Z JA1ABC>APRS,WIDE1-1:!3539.53N/13944.70E>'
GNSS の時刻が取れる前は時刻の代わりに起動からの経過秒 'T+123.456' を書く。先頭の '#' の行は見出し。
行はメモリにためて flush_ms ごとにまとめて書く(カードの書き込み回数を減らす。電源断で失うのは
最大 flush_ms 分)。ファイルが開いていない間(カードが無い)もためるが、max_bytes を超えたら
古い行から捨てる。
ファイル操作は opener / listdir / mkdir で差し替えられる(テストでは偽物を渡す)。

詳細ログ(aprs_detail)は受信の不調を調べるためのもの。ためずに、ファイルが開いているときだけ
その場で書く(カードが無い間などの行は捨てて、後からも書かない。メモリを使わないため)。
flush は他のログと同じく flush_ms ごと。自局の送信は書かない。1 行(値が無いものは '-'):

    <時刻> ms=<ticks_ms> demod=<0|1> fcs=<16 進 4 桁> pk=<dBFS> clip=<0|1> rms=<dBFS> busy=<0|1>
        fix=<0|2|3> sats=<使用>/<可視> hdop=<値> pos=<緯度>,<経度> dev=<機種名> <TNC2>
    <時刻> ms=<ticks_ms> dup demod=<0|1> fcs=<16 進 4 桁> first_ms=<先に返した行の ms>

demod は復調器(hw.afsk_rx.Receiver.chains の添字。0 = PROFILE_NOISE、1 = PROFILE_HUM)。
pk / clip は直近 1 秒の音量のピーク、rms はその時の実効値、busy はチャネルが使用中の判定
(core.level.Channel)。fix から pos までは自局の GNSS の状態(ui.views.Status)。
dev は送信した機種(Mic-E の機種コードから。aprs.deviceid)。名前の空白は '_' にする。
fcs はフレームの末尾の FCS(AX.25 は下位バイトが先)。dup の行は、もう片方の復調器も同じフレームを
出したこと。元の行は first_ms と fcs が同じ行(同じループで別のフレームが続いても区別できる)。
先のフレームが FCS エラーで捨てられていたら、元の行は無い。pos は小数 5 桁(実機の float32 では
6 桁目に意味が無い。5 桁で約 1 m)。
"""

import os
import time

FLUSH_MS = 10_000
MAX_BYTES = 16 * 1024  # ファイルが開いていない間にためる上限(2 つのログの合計)
NMEA_KEEP = (b"RMC", b"GGA")
SEQ_MAX = 9999
_REBASE_MS = 86_400_000  # 1 日(sweep)


def escape(b):
    """bytes -> 1 行に書ける bytes(制御文字と '\\' を '\\xHH' に)。core.stationfile も使う"""
    if not any(c < 0x20 or c == 0x7F or c == 0x5C for c in b):
        return bytes(b)
    out = bytearray()
    for c in b:
        if c < 0x20 or c == 0x7F or c == 0x5C:
            out.extend(b"\\x%02x" % c)
        else:
            out.append(c)
    return bytes(out)


def iso_utc(utc_s):
    """UTC の秒 -> '2026-10-25T01:37:37Z'"""
    t = time.gmtime(utc_s)
    return "%04d-%02d-%02dT%02d:%02d:%02dZ" % (t[0], t[1], t[2], t[3], t[4], t[5])


def listdir_names(root):
    """root のファイル名を 1 つずつ返す(os.ilistdir。リストを作らないので、ファイルが多くても
    メモリは一定)。root が無ければ呼んだ時点で OSError"""
    il = getattr(os, "ilistdir", None)
    if il is None:  # PC(CPython)
        return os.listdir(root)
    it = il(root)
    return (e[0] for e in it)


def _opt(fmt, v):
    return "-" if v is None else fmt % v


def _flag(v):
    return "-" if v is None else ("1" if v else "0")


def format_detail(stamp, now_ms, text, demod=None, fcs=None, pk_db=None, clip=None, rms_db=None,
                  busy=None, fix=None, sats=None, sats_view=None, hdop=None, lat=None, lon=None,
                  device=None):
    """詳細ログの 1 行(改行付き bytes)。stamp は時刻の文字列、text は TNC2 の str / bytes"""
    if isinstance(text, str):
        text = text.encode()
    pos = "-" if lat is None or lon is None else "%.5f,%.5f" % (lat, lon)
    sv = "-" if sats is None else "%d/%s" % (sats, _opt("%d", sats_view))
    dev = "-" if not device else device.replace(" ", "_")
    head = ("%s ms=%d demod=%s fcs=%s pk=%s clip=%s rms=%s busy=%s fix=%s sats=%s hdop=%s pos=%s "
            "dev=%s "
            % (stamp, now_ms, _opt("%d", demod), _opt("%04x", fcs), _opt("%.1f", pk_db),
               _flag(clip), _opt("%.1f", rms_db), _flag(busy), _opt("%d", fix), sv,
               _opt("%.1f", hdop), pos, dev))
    return head.encode() + escape(text.rstrip(b"\r\n")) + b"\n"


def format_dup(stamp, now_ms, demod, first_ms, fcs):
    """詳細ログの dup の行(改行付き bytes)"""
    return ("%s ms=%d dup demod=%d fcs=%04x first_ms=%d\n"
            % (stamp, now_ms, demod, fcs, first_ms)).encode()


def next_seq(names):
    """既存のファイル名('0001_aprs.txt' など)-> 次の通し番号(9999 の次は 1)"""
    last = 0
    for n in names:
        if len(n) > 5 and n[4] == "_" and n[:4].isdigit():
            last = max(last, int(n[:4]))
    return last + 1 if last < SEQ_MAX else 1


class Logger:
    def __init__(self, header="", flush_ms=FLUSH_MS, max_bytes=MAX_BYTES,
                 opener=open, listdir=listdir_names, mkdir=os.mkdir, detail=False):
        self.header = header  # 見出しに書く文字列(局名など)
        self.detail_on = detail  # 詳細ログ(aprs_detail)も作る
        self.detail_dropped = 0  # ファイルが開いていなくて捨てた詳細ログの行の数
        self.flush_ms = flush_ms
        self.max_bytes = max_bytes
        self.opener = opener
        self.listdir = listdir
        self.mkdir = mkdir
        self.seq = None  # 開いているファイルの通し番号 / None = 開いていない
        self.lines = 0  # 書いた行の数(見出しを除く)
        self.dropped = 0  # 上限を超えて捨てた行の数
        self._files = None  # (aprs, nmea)
        self._detail = None  # 詳細ログのファイル(開いている間。_files と一緒に開け閉めする)
        self._buf = ([], [])
        self._bytes = 0
        self._t0 = time.ticks_ms()
        self._t0_s = 0  # 起動からの秒のうち _t0 に入れずに持つ分(sweep。ticks は約 6.2 日まで)
        self._last_flush = self._t0

    # ---- 記録(バッファにためるだけ。メモリ確保は 1 行分)
    def packet(self, text, tx=False, utc_s=None, now_ms=None, dry=False):
        """受信(tx=True なら自局の送信)したパケット。text は TNC2 の str / bytes。
        dry=True は送信を止めている(config.TX_ENABLED = False)ときの送るはずだったパケット"""
        stamp = self._stamp(utc_s, now_ms)
        if isinstance(text, str):
            text = text.encode()
        tag = (b"TX(dry) " if dry else b"TX ") if tx else b""
        # 受信の文字列の改行や制御文字で、ログに偽の行を差し込ませない(stationfile と同じ規則)
        self._add(0, b"%s %s%s\n" % (stamp.encode(), tag, escape(text.rstrip(b"\r\n"))))

    def _stamp(self, utc_s, now_ms):
        """行の時刻: UTC が分かれば ISO 8601、分からなければ起動からの経過秒 'T+123.456'"""
        if utc_s is not None:
            return iso_utc(utc_s)
        ms = time.ticks_diff(time.ticks_ms() if now_ms is None else now_ms, self._t0)
        return "T+%d.%03d" % (ms // 1000 + self._t0_s, ms % 1000)

    def detail(self, text, now_ms, utc_s=None, **values):
        """詳細ログに受信の 1 行を書く(ためない。ファイルが開いていなければ捨てる)。
        values は format_detail の引数。書き込みの失敗は OSError(ファイルは閉じない)"""
        f = self._detail
        if f is None:
            if self.detail_on:
                self.detail_dropped += 1
            return
        f.write(format_detail(self._stamp(utc_s, now_ms), now_ms, text, **values))

    def detail_dup(self, now_ms, demod, first_ms, fcs, utc_s=None):
        """詳細ログに dup の行を書く(detail と同じく、開いていなければ捨てる)"""
        f = self._detail
        if f is None:
            if self.detail_on:
                self.detail_dropped += 1
            return
        f.write(format_dup(self._stamp(utc_s, now_ms), now_ms, demod, first_ms, fcs))

    def note(self, text):
        """受信ログに '#' で始まる注記の行を足す(例外の記録など)"""
        self._add(0, b"# %s\n" % (text.encode() if isinstance(text, str) else text))

    def nmea(self, line):
        """NMEA の 1 文(bytes、CR LF 付き)。RMC と GGA だけ残す"""
        if line[3:6] in NMEA_KEEP:
            self._add(1, line if line.endswith(b"\n") else line + b"\r\n")

    def _add(self, k, data):
        self._buf[k].append(data)
        self._bytes += len(data)
        while self._bytes > self.max_bytes:
            b = self._buf[0] if len(self._buf[0]) >= len(self._buf[1]) else self._buf[1]
            self._bytes -= len(b.pop(0))
            self.dropped += 1

    def sweep(self, now_ms):
        """起動からの経過(T+ の時刻)を ticks_diff の正しい範囲(約 6.2 日)の内側に保つ
        (局のループから定期的に)"""
        d = time.ticks_diff(now_ms, self._t0)
        if d > _REBASE_MS:
            s = d // 1000
            self._t0_s += s
            self._t0 = time.ticks_add(self._t0, s * 1000)

    # ---- ファイル
    def start(self, root, utc_s=None, resume=None, now_ms=None):
        """root にこの起動のファイルを作って開く。通し番号を返す。失敗は OSError。
        resume: 通し番号。そのファイルに追記する(失敗のあとのやり直し。番号は探さない)"""
        if resume is None:
            try:
                names = self.listdir(root)
            except OSError:
                self.mkdir(root)
                names = ()
            seq = next_seq(names)
            mode, verb = "wb", b"started"
        else:
            seq = resume
            mode, verb = "ab", b"resumed"
        when = iso_utc(utc_s) if utc_s is not None else "time unknown"
        files = []
        kinds = ("aprs", "nmea", "aprs_detail") if self.detail_on else ("aprs", "nmea")
        try:
            for kind in kinds:
                f = self.opener("%s/%04d_%s.txt" % (root, seq, kind), mode)
                files.append(f)
                f.write(b"# %s %s log %04d %s %s\n" % (self.header.encode(), kind.encode(),
                                                       seq, verb, when.encode()))
        except OSError:
            for f in files:
                _close(f)
            raise
        self._files = (files[0], files[1])
        self._detail = files[2] if self.detail_on else None
        self.seq = seq
        self.flush()
        # ファイルが無かった間の古い時刻のままだと、ticks の一周で次の書き込みが何日も遅れる
        self._last_flush = time.ticks_ms() if now_ms is None else now_ms
        return seq

    def poll(self, now_ms=None):
        """flush_ms ごとに書く。書いたら True。書き込みの失敗は OSError(ファイルは閉じる)"""
        now = time.ticks_ms() if now_ms is None else now_ms
        if self._files is None or time.ticks_diff(now, self._last_flush) < self.flush_ms:
            return False
        self._last_flush = now
        self.flush()
        return True

    def flush(self):
        if self._files is None:
            return
        try:
            for f, buf in zip(self._files, self._buf):
                if buf:
                    for data in buf:
                        f.write(data)
                    self.lines += len(buf)
                    buf.clear()
                f.flush()
            if self._detail is not None:
                self._detail.flush()
        except OSError:
            # 書けた分はバッファから消えている。残りの量に合わせないと、上限に張り付いたまま
            # 新しい行を捨て続ける
            self._bytes = sum(len(d) for buf in self._buf for d in buf)
            self.abandon()
            raise
        self._bytes = 0

    def close(self):
        """書き残しを書いて閉じる(カードを外す前)"""
        if self._files is not None:
            self.flush()
            self.abandon()

    def abandon(self):
        """書かずに閉じる(カードが抜かれた・書き込みに失敗した)。バッファは残す"""
        if self._files is not None:
            for f in self._files:
                _close(f)
        if self._detail is not None:
            _close(self._detail)
        self._files = None
        self._detail = None
        self.seq = None


def _close(f):
    try:
        f.close()
    except OSError:
        pass
