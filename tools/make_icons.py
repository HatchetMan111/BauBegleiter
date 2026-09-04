#!/usr/bin/env python3
"""Erzeugt die PWA-Icons fuer den Baubegleiter — nur Python-stdlib, keine
Abhaengigkeiten. Motiv: Haus mit Haken auf Amber, dunkler Kopfbalken."""
import math
import os
import struct
import zlib

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "static", "icons")
AMBER = (180, 83, 9)
AMBER_D = (146, 64, 14)
DARK = (28, 25, 23)
WHITE = (255, 255, 255)
GREEN = (22, 163, 74)


class Canvas:
    def __init__(self, w, h, bg):
        self.w, self.h = w, h
        self.p = bytearray(w * h * 3)
        self.rect(0, 0, w, h, bg)

    def set(self, x, y, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.p[i], self.p[i + 1], self.p[i + 2] = c

    def rect(self, x0, y0, x1, y1, c):
        for y in range(max(0, y0), min(self.h, y1)):
            for x in range(max(0, x0), min(self.w, x1)):
                i = (y * self.w + x) * 3
                self.p[i], self.p[i + 1], self.p[i + 2] = c

    def circle(self, cx, cy, rad, c):
        for y in range(max(0, cy - rad), min(self.h, cy + rad)):
            for x in range(max(0, cx - rad), min(self.w, cx + rad)):
                if (x - cx) ** 2 + (y - cy) ** 2 <= rad * rad:
                    i = (y * self.w + x) * 3
                    self.p[i], self.p[i + 1], self.p[i + 2] = c

    def tri(self, ax, ay, bx, by, cx, cy, c):
        x0, x1 = max(0, min(ax, bx, cx)), min(self.w - 1, max(ax, bx, cx))
        y0, y1 = max(0, min(ay, by, cy)), min(self.h - 1, max(ay, by, cy))

        def sign(x1, y1, x2, y2, x3, y3):
            return (x1 - x3) * (y2 - y3) - (x2 - x3) * (y1 - y3)

        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                d1 = sign(x, y, ax, ay, bx, by)
                d2 = sign(x, y, bx, by, cx, cy)
                d3 = sign(x, y, cx, cy, ax, ay)
                neg = (d1 < 0) or (d2 < 0) or (d3 < 0)
                pos = (d1 > 0) or (d2 > 0) or (d3 > 0)
                if not (neg and pos):
                    i = (y * self.w + x) * 3
                    self.p[i], self.p[i + 1], self.p[i + 2] = c

    def stamp_line(self, x0, y0, x1, y1, rad, c):
        d = math.hypot(x1 - x0, y1 - y0)
        n = max(1, int(d / 3))
        for i in range(n + 1):
            self.circle(int(x0 + (x1 - x0) * i / n), int(y0 + (y1 - y0) * i / n), rad, c)


def draw_emblem(cv, sc=1.0, ox=0, oy=0):
    """Haus + Haken. Alle Koordinaten in 512er-Basis, skaliert/umgesetzt."""
    def X(v):
        return int(ox + v * sc)

    def Y(v):
        return int(oy + v * sc)

    def S(v):
        return max(1, int(v * sc))

    cv.rect(X(0), Y(0), X(512), Y(118), DARK)          # Kopfbalken
    cv.rect(X(36), Y(38), X(118), Y(80), AMBER)        # Marken-Klotz
    cv.tri(X(256), Y(138), X(108), Y(272), X(404), Y(272), WHITE)  # Dach
    cv.rect(X(156), Y(264), X(356), Y(402), WHITE)     # Hauskoerper
    cv.rect(X(172), Y(292), X(208), Y(328), AMBER_D)   # Fenster li
    cv.rect(X(304), Y(292), X(340), Y(328), AMBER_D)   # Fenster re
    cv.rect(X(236), Y(326), X(276), Y(402), DARK)      # Tuer
    cv.circle(X(386), Y(384), S(74), GREEN)            # Haken-Badge
    cv.stamp_line(X(352), Y(384), X(378), Y(410), S(13), WHITE)
    cv.stamp_line(X(378), Y(410), X(422), Y(358), S(13), WHITE)


def downscale(src, nw, nh):
    out = Canvas(nw, nh, (0, 0, 0))
    fx, fy = src.w / nw, src.h / nh
    for y in range(nh):
        for x in range(nw):
            rs = gs = bs = n = 0
            for sy in range(int(y * fy), min(src.h, int((y + 1) * fy) or 1)):
                for sx in range(int(x * fx), min(src.w, int((x + 1) * fx) or 1)):
                    i = (sy * src.w + sx) * 3
                    rs += src.p[i]
                    gs += src.p[i + 1]
                    bs += src.p[i + 2]
                    n += 1
            n = n or 1
            out.set(x, y, (rs // n, gs // n, bs // n))
    return out


def to_png(cv):
    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", cv.w, cv.h, 8, 2, 0, 0, 0)
    raw = bytearray()
    for y in range(cv.h):
        raw.append(0)
        raw += cv.p[y * cv.w * 3:(y + 1) * cv.w * 3]
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))


def main():
    os.makedirs(OUT, exist_ok=True)
    base = Canvas(512, 512, AMBER)
    draw_emblem(base)
    files = {
        "icon-512.png": base,
        "icon-192.png": downscale(base, 192, 192),
        "apple-touch-icon.png": downscale(base, 180, 180),
        "icon-32.png": downscale(base, 32, 32),
    }
    # Maskable: Emblem mit Safe-Zone (Mitte, ~68 %) auf vollem Amber
    mask = Canvas(512, 512, AMBER)
    draw_emblem(mask, sc=0.68, ox=512 * 0.16, oy=512 * 0.16)
    files["maskable-512.png"] = mask
    for name, cv in files.items():
        path = os.path.join(OUT, name)
        with open(path, "wb") as f:
            f.write(to_png(cv))
        print(f"{name}: {cv.w}x{cv.h} ({os.path.getsize(path)} Bytes)")


if __name__ == "__main__":
    main()
