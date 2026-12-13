"""PC 用の framebuf 互換モジュール(モックアップ画像を作るため)。

MicroPython の framebuf のうち、画面の描画(src/ui/)が使う部分を純 Python で実装する:
    FrameBuffer(buf, w, h, format, stride=w)
    fill / fill_rect / rect / hline / vline / pixel / line / ellipse / poly / text / blit
    形式は RGB565 と MONO_HLSB
画素はバッファ(bytearray / memoryview)に実機と同じ並びで書く。RGB565 は 16 bit の値を
リトルエンディアンで置く(src/hw/rgb565.py の rgb() はバイトを入れ替えた値を返すので、
メモリ上は上位バイトが先、つまり ST7789 にそのまま送れる並びになる)。
アルゴリズム(直線、楕円、文字)は MicroPython の extmod/modframebuf.c に合わせてある。
"""

from font8x8 import FONT

MONO_VLSB = 0
RGB565 = 1
GS4_HMSB = 2
MONO_HLSB = 3
MONO_HMSB = 4
GS2_HMSB = 5
GS8 = 6

_Q1, _Q2, _Q3, _Q4, _FILL = 1, 2, 4, 8, 16


class FrameBuffer:
    def __init__(self, buf, width, height, format, stride=None):
        if format not in (RGB565, MONO_HLSB):
            raise ValueError("fakefb: unsupported format %r" % format)
        self.buf = buf
        self.width = width
        self.height = height
        self.format = format
        self.stride = width if stride is None else stride
        if format == RGB565:
            need = 2 * self.stride * height
        else:
            need = (self.stride + 7) // 8 * height
        if len(buf) < need:
            raise ValueError("buffer too small")

    # ---- 画素
    def _set(self, x, y, c):
        b = self.buf
        if self.format == RGB565:
            i = 2 * (x + y * self.stride)
            b[i] = c & 0xFF
            b[i + 1] = (c >> 8) & 0xFF
        else:
            i = (x >> 3) + y * ((self.stride + 7) // 8)
            m = 0x80 >> (x & 7)
            if c & 1:
                b[i] |= m
            else:
                b[i] &= ~m & 0xFF

    def _get(self, x, y):
        b = self.buf
        if self.format == RGB565:
            i = 2 * (x + y * self.stride)
            return b[i] | (b[i + 1] << 8)
        i = (x >> 3) + y * ((self.stride + 7) // 8)
        return (b[i] >> (7 - (x & 7))) & 1

    def pixel(self, x, y, c=None):
        if not (0 <= x < self.width and 0 <= y < self.height):
            return None
        if c is None:
            return self._get(x, y)
        self._set(x, y, c)
        return None

    def _checked(self, x, y, c, mask=True):
        if mask and 0 <= x < self.width and 0 <= y < self.height:
            self._set(x, y, c)

    # ---- 塗りと線
    def fill_rect(self, x, y, w, h, c):
        if h < 1 or w < 1 or x + w <= 0 or y + h <= 0 or y >= self.height or x >= self.width:
            return
        xend = min(self.width, x + w)
        yend = min(self.height, y + h)
        x = max(x, 0)
        y = max(y, 0)
        if self.format == RGB565:
            lo, hi = c & 0xFF, (c >> 8) & 0xFF
            row = bytes((lo, hi)) * (xend - x)
            for yy in range(y, yend):
                i = 2 * (x + yy * self.stride)
                self.buf[i:i + len(row)] = row
        else:
            for yy in range(y, yend):
                for xx in range(x, xend):
                    self._set(xx, yy, c)

    def fill(self, c):
        self.fill_rect(0, 0, self.width, self.height, c)

    def hline(self, x, y, w, c):
        self.fill_rect(x, y, w, 1, c)

    def vline(self, x, y, h, c):
        self.fill_rect(x, y, 1, h, c)

    def rect(self, x, y, w, h, c, f=False):
        if f:
            self.fill_rect(x, y, w, h, c)
            return
        self.fill_rect(x, y, w, 1, c)
        self.fill_rect(x, y + h - 1, w, 1, c)
        self.fill_rect(x, y, 1, h, c)
        self.fill_rect(x + w - 1, y, 1, h, c)

    def line(self, x1, y1, x2, y2, c):
        dx = x2 - x1
        sx = 1 if dx > 0 else -1
        dx = abs(dx)
        dy = y2 - y1
        sy = 1 if dy > 0 else -1
        dy = abs(dy)
        steep = dy > dx
        if steep:
            x1, y1 = y1, x1
            dx, dy = dy, dx
            sx, sy = sy, sx
        e = 2 * dy - dx
        for _ in range(dx):
            if steep:
                self._checked(y1, x1, c)
            else:
                self._checked(x1, y1, c)
            while e >= 0:
                y1 += sy
                e -= 2 * dx
            x1 += sx
            e += 2 * dy
        self._checked(x2, y2, c)

    def _ellipse_points(self, cx, cy, x, y, c, mask):
        if mask & _FILL:
            if mask & _Q1:
                self.fill_rect(cx, cy - y, x + 1, 1, c)
            if mask & _Q2:
                self.fill_rect(cx - x, cy - y, x + 1, 1, c)
            if mask & _Q3:
                self.fill_rect(cx - x, cy + y, x + 1, 1, c)
            if mask & _Q4:
                self.fill_rect(cx, cy + y, x + 1, 1, c)
        else:
            self._checked(cx + x, cy - y, c, mask & _Q1)
            self._checked(cx - x, cy - y, c, mask & _Q2)
            self._checked(cx - x, cy + y, c, mask & _Q3)
            self._checked(cx + x, cy + y, c, mask & _Q4)

    def ellipse(self, cx, cy, xr, yr, c, f=False, m=15):
        mask = (_FILL if f else 0) | (m & 15)
        two_a2 = 2 * xr * xr
        two_b2 = 2 * yr * yr
        x, y = xr, 0
        xchange = yr * yr * (1 - 2 * xr)
        ychange = xr * xr
        err = 0
        stopx, stopy = two_b2 * xr, 0
        while stopx >= stopy:
            self._ellipse_points(cx, cy, x, y, c, mask)
            y += 1
            stopy += two_a2
            err += ychange
            ychange += two_a2
            if 2 * err + xchange > 0:
                x -= 1
                stopx -= two_b2
                err += xchange
                xchange += two_b2
        x, y = 0, yr
        xchange = yr * yr
        ychange = xr * xr * (1 - 2 * yr)
        err = 0
        stopx, stopy = 0, two_a2 * yr
        while stopx <= stopy:
            self._ellipse_points(cx, cy, x, y, c, mask)
            x += 1
            stopx += two_b2
            err += xchange
            xchange += two_b2
            if 2 * err + ychange > 0:
                y -= 1
                stopy -= two_a2
                err += ychange
                ychange += two_a2

    def poly(self, x, y, coords, c, f=False):
        """coords: array('h') など (x0, y0, x1, y1, ...)。塗りは偶奇規則の走査線"""
        pts = [(coords[i], coords[i + 1]) for i in range(0, len(coords) - 1, 2)]
        n = len(pts)
        if n == 0:
            return
        if not f:
            for i in range(n):
                (ax, ay), (bx, by) = pts[i], pts[(i + 1) % n]
                self.line(x + ax, y + ay, x + bx, y + by, c)
            return
        ys = [p[1] for p in pts]
        for py in range(min(ys), max(ys) + 1):
            xs = []
            for i in range(n):
                (ax, ay), (bx, by) = pts[i], pts[(i + 1) % n]
                if (ay <= py < by) or (by <= py < ay):
                    xs.append(ax + (py - ay) * (bx - ax) // (by - ay))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                self.fill_rect(x + xs[i], y + py, xs[i + 1] - xs[i] + 1, 1, c)

    # ---- 文字と転送
    def text(self, s, x, y, c=1):
        for ch in s:
            code = ord(ch)
            if code < 32 or code > 127:
                code = 127
            g = (code - 32) * 8
            for row in range(8):
                bits = FONT[g + row]
                if not bits:
                    continue
                for col in range(8):
                    if bits & (0x80 >> col):
                        self._checked(x + col, y + row, c)
            x += 8

    def blit(self, src, x, y, key=-1, palette=None):
        if isinstance(src, tuple):
            src = FrameBuffer(*src)
        for sy in range(src.height):
            ty = y + sy
            if not 0 <= ty < self.height:
                continue
            for sx in range(src.width):
                tx = x + sx
                if not 0 <= tx < self.width:
                    continue
                col = src._get(sx, sy)
                if palette is not None:
                    col = palette._get(col, 0)
                if col != key:
                    self._set(tx, ty, col)
