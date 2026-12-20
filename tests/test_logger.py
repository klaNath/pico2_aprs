"""core.logger(受信ログと NMEA ログ)のテスト。PC と実機の両方で動く。

ファイル操作は偽物(メモリ上)に差し替えるので、フラッシュにも SD にも書かない。
コールサインはすべて架空の例。
"""

import time

from core.logger import Logger, iso_utc, next_seq

UTC = 1792885713  # 2026-10-24T23:48:33Z
RMC = b"$GNRMC,234833.00,A,3530.60000,N,13930.60000,E,0.119,,241026,,,A,V*00\r\n"
GSV = b"$GPGSV,1,1,01,05,41,131,08,1*00\r\n"


class FakeFile:
    def __init__(self, fs, path):
        self.fs = fs
        self.path = path
        self.data = b""
        self.flushed = b""
        self.closed = False

    def write(self, b):
        if self.fs.fail:
            raise OSError(5)
        self.data += b

    def flush(self):
        self.flushed = self.data

    def close(self):
        self.closed = True


class FakeFs:
    def __init__(self, names=None):
        self.names = names  # None = ディレクトリが無い
        self.files = {}
        self.fail = False
        self.opened = []

    def open(self, path, mode):
        assert mode in ("wb", "ab")
        old = self.files.get(path)
        f = self.files[path] = FakeFile(self, path)
        if mode == "ab" and old is not None:
            f.data = f.flushed = old.flushed  # 書けていた分に足す
        self.opened.append((path, mode))
        return f

    def listdir(self, path):
        if self.names is None:
            raise OSError(2)
        return self.names

    def mkdir(self, path):
        self.names = []


def make(fs, **kw):
    return Logger("Q1TEST-7", opener=fs.open, listdir=fs.listdir, mkdir=fs.mkdir, **kw)


def test_iso_and_seq():
    assert iso_utc(UTC) == "2026-10-24T23:48:33Z"
    assert next_seq([]) == 1
    assert next_seq(["0001_aprs.txt", "0001_nmea.txt", "0007_aprs.txt", "notes.txt"]) == 8
    assert next_seq(["9999_aprs.txt"]) == 1


def test_files_and_lines():
    fs = FakeFs(["0002_aprs.txt", "0002_nmea.txt"])
    lg = make(fs)
    # カードが無い間もためる
    lg.packet("JA1AAA>APRS:>before start", now_ms=time.ticks_add(lg._t0, 1234))
    assert lg.start("/sd/log", UTC) == 3
    aprs, nmea = fs.files["/sd/log/0003_aprs.txt"], fs.files["/sd/log/0003_nmea.txt"]
    assert aprs.data.startswith(b"# Q1TEST-7 aprs log 0003 started 2026-10-24T23:48:33Z\n")
    assert b"T+1.234 JA1AAA>APRS:>before start\n" in aprs.flushed  # 開いたときに書く
    lg.packet(b"JA1BBB>APRS:!3539.53N/13944.70E>\r\n", utc_s=UTC + 1)
    lg.packet("Q1TEST-7>APZPI2:`test", tx=True, utc_s=UTC + 2)
    lg.packet("Q1TEST-7>APZPI2:`dry", tx=True, utc_s=UTC + 3, dry=True)
    lg.nmea(RMC)
    lg.nmea(GSV)  # RMC と GGA 以外は残さない
    assert not lg.poll(now_ms=time.ticks_add(lg._last_flush, 9_999))  # 10 秒たつまでは書かない
    assert lg.poll(now_ms=time.ticks_add(lg._last_flush, 10_000))
    assert aprs.flushed.endswith(b"2026-10-24T23:48:34Z JA1BBB>APRS:!3539.53N/13944.70E>\n"
                                 b"2026-10-24T23:48:35Z TX Q1TEST-7>APZPI2:`test\n"
                                 b"2026-10-24T23:48:36Z TX(dry) Q1TEST-7>APZPI2:`dry\n")
    assert nmea.flushed.endswith(RMC) and GSV not in nmea.flushed
    assert lg.lines == 5
    lg.close()
    assert aprs.closed and nmea.closed and lg.seq is None


def test_control_chars_in_a_packet_stay_on_one_line():
    # 受信の本文の改行で、ログに偽の行(偽の時刻や TX)を差し込ませない。架空の局
    fs = FakeFs([])
    lg = make(fs)
    lg.start("/sd/log", UTC)
    lg.packet(b"Q1AAA>APRS:>hi\n2026-10-24T23:48:40Z TX Q1TEST-7>APRS:fake\\\x00", utc_s=UTC)
    lg.poll(now_ms=time.ticks_add(lg._last_flush, 10_000))
    aprs = fs.files["/sd/log/0001_aprs.txt"]
    assert aprs.flushed.endswith(
        b"2026-10-24T23:48:33Z Q1AAA>APRS:>hi\\x0a2026-10-24T23:48:40Z TX Q1TEST-7>APRS:fake"
        b"\\x5c\\x00\n")
    assert aprs.flushed.count(b"\n") == 2  # 見出しと、この 1 行


def test_makes_directory():
    fs = FakeFs(None)
    assert make(fs).start("/sd/log") == 1
    assert b"started time unknown" in fs.files["/sd/log/0001_aprs.txt"].data


def test_buffer_limit_while_no_card():
    lg = make(FakeFs([]), max_bytes=200)
    for k in range(20):
        lg.packet("JA1AAA>APRS:>%02d" % k, utc_s=UTC)  # 1 行 40 バイト
    assert lg.dropped == 15 and lg._bytes <= 200
    assert lg._buf[0][-1].endswith(b">19\n")  # 古い行から捨てる


def test_write_error_closes_and_keeps_buffer():
    fs = FakeFs([])
    lg = make(fs)
    lg.start("/sd/log", UTC)
    lg.packet("JA1AAA>APRS:>x", utc_s=UTC)
    fs.fail = True
    try:
        lg.flush()
        raise AssertionError("OSError expected")
    except OSError:
        pass
    assert lg.seq is None and len(lg._buf[0]) == 1  # 閉じて、書けなかった行は残す
    fs.fail = False
    assert lg.start("/sd/log", UTC) == 1  # 偽の listdir は空のまま
    assert fs.files["/sd/log/0001_aprs.txt"].flushed.endswith(b"JA1AAA>APRS:>x\n")


def test_resume_appends_to_the_same_files():
    # SD の失敗のあとのやり直し(hw.sdlog)では、新しい番号を作らず同じファイルに足す
    fs = FakeFs(["0004_aprs.txt"])
    lg = make(fs)
    assert lg.start("/sd/log", UTC) == 5
    lg.packet("JA1AAA>APRS:>one", utc_s=UTC)
    lg.flush()
    lg.abandon()
    fs.names = None  # 番号を探しに行けば OSError(探さないこと)
    lg.packet("JA1AAA>APRS:>two", utc_s=UTC)
    assert lg.start("/sd/log", UTC + 60, resume=5) == 5
    assert fs.opened[-2:] == [("/sd/log/0005_aprs.txt", "ab"), ("/sd/log/0005_nmea.txt", "ab")]
    data = fs.files["/sd/log/0005_aprs.txt"].flushed
    assert data.startswith(b"# Q1TEST-7 aprs log 0005 started ")
    assert b">one\n# Q1TEST-7 aprs log 0005 resumed 2026-10-24T23:49:33Z\n" in data
    assert data.endswith(b">two\n")


def test_start_restarts_the_flush_clock():
    # カードが無かった間の古い時刻のままだと、ticks の一周で次の書き込みが何日も遅れる
    fs = FakeFs([])
    lg = make(fs)
    lg._last_flush = time.ticks_add(time.ticks_ms(), -100_000)
    lg.start("/sd/log", UTC)
    assert time.ticks_diff(time.ticks_ms(), lg._last_flush) < 1000


def test_failed_flush_recounts_the_buffer():
    # 書けなかったあとも、残りの量で上限を数える(上限に張り付いて新しい行を捨て続けない)
    fs = FakeFs([])
    lg = make(fs, max_bytes=200)
    lg.start("/sd/log", UTC)
    lg.packet("JA1AAA>APRS:>x", utc_s=UTC)
    fs.fail = True
    try:
        lg.flush()
        raise AssertionError("OSError expected")
    except OSError:
        pass
    assert lg._bytes == sum(len(d) for b in lg._buf for d in b)
    before = lg.dropped
    lg.packet("JA1AAA>APRS:>y", utc_s=UTC)
    assert lg.dropped == before


# ---- 詳細ログ(aprs_detail)。浮動小数点数は実機(float32)でも同じ文字列になる値を使う


def test_detail_file_is_made_only_when_enabled():
    fs = FakeFs([])
    make(fs).start("/sd/log", UTC)
    assert "/sd/log/0001_aprs_detail.txt" not in fs.files
    fs = FakeFs(["0001_aprs.txt", "0001_aprs_detail.txt"])
    lg = make(fs, detail=True)
    assert lg.start("/sd/log", UTC) == 2
    d = fs.files["/sd/log/0002_aprs_detail.txt"]
    assert d.data == b"# Q1TEST-7 aprs_detail log 0002 started 2026-10-24T23:48:33Z\n"


def test_detail_lines():
    fs = FakeFs([])
    lg = make(fs, detail=True)
    lg.start("/sd/log", UTC)
    lg.detail("Q1AAA>APRS:!3530.00N/13930.00E>", 123456, UTC + 2, demod=1, fcs=0x1A2B, pk_db=-8.5,
              clip=False, rms_db=-31.5, busy=True, fix=3, sats=9, sats_view=14, hdop=0.5,
              lat=35.5, lon=139.25, device="APRS Connect")
    lg.detail(b"Q1BBB>APRS:>a\nb\r\n", 123500, None)  # 値が無い / 時刻が不明 / 改行入り
    lg.detail_dup(123460, 0, 123456, 0x1A2B, UTC + 2)
    d = fs.files["/sd/log/0001_aprs_detail.txt"]
    lines = d.data.split(b"\n")
    assert lines[1] == (b"2026-10-24T23:48:35Z ms=123456 demod=1 fcs=1a2b pk=-8.5 clip=0 rms=-31.5"
                        b" busy=1 fix=3 sats=9/14 hdop=0.5 pos=35.50000,139.25000"
                        b" dev=APRS_Connect Q1AAA>APRS:!3530.00N/13930.00E>")
    assert lines[2].startswith(b"T+")
    assert lines[2].endswith(b" ms=123500 demod=- fcs=- pk=- clip=- rms=- busy=- fix=- sats=-"
                             b" hdop=- pos=- dev=- Q1BBB>APRS:>a\\x0ab")
    assert lines[3] == b"2026-10-24T23:48:35Z ms=123460 dup demod=0 fcs=1a2b first_ms=123456"
    assert lines[4] == b"" and len(lines) == 5
    assert lg.lines == 0  # 受信ログの行の数には入れない
    assert b"ms=" not in d.flushed  # 見出しだけ(行は flush まで FatFs の中)
    lg.flush()
    assert d.flushed == d.data  # flush で他のログと一緒に書き出す


def test_detail_is_dropped_while_closed():
    # ためない: 開いていない間の行は捨て、開いたあとにも書かない
    fs = FakeFs([])
    lg = make(fs, detail=True)
    lg.detail("Q1AAA>APRS:>before", 1, UTC)
    lg.detail_dup(2, 1, 1, 0x0001, UTC)
    assert lg.detail_dropped == 2
    lg.start("/sd/log", UTC)
    lg.abandon()
    lg.detail("Q1AAA>APRS:>closed", 3, UTC)
    assert lg.detail_dropped == 3
    assert b">before" not in fs.files["/sd/log/0001_aprs_detail.txt"].data
    assert b">closed" not in fs.files["/sd/log/0001_aprs_detail.txt"].data
    lg2 = make(FakeFs([]))  # detail なしでは数えない
    lg2.detail("Q1AAA>APRS:>x", 1, UTC)
    assert lg2.detail_dropped == 0


def test_detail_resume_and_write_error():
    fs = FakeFs([])
    lg = make(fs, detail=True)
    lg.start("/sd/log", UTC)
    lg.detail("Q1AAA>APRS:>one", 1, UTC)
    lg.flush()
    fs.fail = True
    try:
        lg.detail("Q1AAA>APRS:>two", 2, UTC)
        raise AssertionError("OSError expected")
    except OSError:
        pass
    lg.abandon()
    fs.fail = False
    assert lg.start("/sd/log", UTC + 60, resume=1) == 1
    assert ("/sd/log/0001_aprs_detail.txt", "ab") in fs.opened
    d = fs.files["/sd/log/0001_aprs_detail.txt"].flushed
    assert b">one\n# Q1TEST-7 aprs_detail log 0001 resumed 2026-10-24T23:49:33Z\n" in d
