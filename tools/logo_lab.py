# -*- coding: utf-8 -*-
"""Logo 造型试验：试几种设计处理，并排存图对比"""
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFont

TEXT = "终端电台"
PX = 200
OUT = r"D:\终端电台\out"


def dilate(m, times=1):
    for _ in range(times):
        m = np.maximum.reduce([m, np.roll(m, 1, 0), np.roll(m, -1, 0),
                               np.roll(m, 1, 1), np.roll(m, -1, 1)])
    return m


def glyphs(px=PX, font_path=r"C:\Windows\Fonts\simhei.ttf"):
    font = ImageFont.truetype(font_path, int(px * 0.92))
    pad = px // 4
    cell = px + pad * 2
    out = []
    for ch in TEXT:
        im = Image.new("L", (cell, cell), 0)
        d = ImageDraw.Draw(im)
        d.fontmode = "1"
        d.text((cell // 2, cell // 2), ch, font=font, fill=255, anchor="mm")
        g = dilate(np.array(im, np.uint8), 1)
        ys, xs = np.where(g > 0)
        out.append(g[ys.min():ys.max() + 1, xs.min():xs.max() + 1])
    return out


def compose(parts, gap=14, stagger=(0, -8, 6, -4)):
    """错落基线拼接"""
    h = max(p.shape[0] for p in parts) + max(abs(s) for s in stagger)
    total = sum(p.shape[1] for p in parts) + gap * (len(parts) - 1)
    canvas = np.zeros((h, total), np.uint8)
    x = 0
    base = h - 10
    for p, st in zip(parts, stagger):
        ph, pw = p.shape
        y = base - ph + st
        canvas[max(0, y):max(0, y) + ph, x:x + pw] = p[:max(0, h - max(0, y))]
        x += pw + gap
    return canvas


def shear_persp(m, shear=0.20, persp=0.10):
    """右斜 + 上宽下窄的透视"""
    h, w = m.shape
    max_shift = int(h * shear)
    out_w = w + max_shift + int(w * persp)
    out = np.zeros((h, out_w), np.uint8)
    for y in range(h):
        t = y / max(1, h - 1)                 # 0 顶 1 底
        sx = 1.0 - persp * t                  # 底部横向压缩
        nw = max(1, int(w * sx))
        row = np.array(Image.fromarray(m[y:y + 1, :]).resize((nw, 1), Image.BILINEAR))[0]
        off = int((h - 1 - y) * shear)
        out[y, off:off + nw] = row
    return out


def stripes(m, start=0.62, period=14, thick=5, factor=0.45, slant=0.2, vertical=False):
    """速度线：斜向或横向"""
    out = m.astype(np.float32).copy()
    h, w = out.shape
    y0 = int(h * start)
    for y in range(y0, h):
        for x in range(w):
            xx = x + int((h - 1 - y) * slant) if vertical else x
            if (xx - y * 0 - (y - y0) * 0 + (y - y0)) % period < thick:
                out[y, x] *= factor
    return out


def slant_stripes(m, start=0.62, period=14, thick=5, factor=0.45, slope=0.35):
    """沿斜向切的速度线"""
    out = m.astype(np.float32).copy()
    h, w = out.shape
    yy, xx = np.mgrid[0:h, 0:w]
    d = (yy + xx * slope).astype(np.int32)
    y0 = int(h * start)
    band = (d % period) < thick
    region = yy >= y0
    out[band & region] *= factor
    return out


def echo(m, dx=10, dy=10, level=0.35):
    """投影/重影层"""
    h, w = m.shape
    out = np.zeros((h + dy, w + dx), np.uint8)
    shadow = np.zeros_like(out, np.float32)
    shadow[max(0, dy):, max(0, dx):] = m[:h - 0, :w] * level
    body = np.zeros_like(out, np.float32)
    body[:h, :w] = m
    return np.maximum(body, shadow).astype(np.uint8)


def save(name, arr):
    Image.fromarray(arr, "L").save(os.path.join(OUT, f"logo_{name}.png"))
    print(f"logo_{name}.png  {arr.shape}")


def main():
    parts = glyphs()
    base = compose(parts)

    # A：原方案（只斜切 + 横向速度线）
    a = slant_stripes(shear_persp(base, 0.20, 0.0), start=0.78, period=12, thick=4, slope=0.0)
    save("A_原方案", a.astype(np.uint8))

    # B：透视 + 斜向速度线
    b = slant_stripes(shear_persp(base, 0.22, 0.12), start=0.62, period=14, thick=5, slope=0.55)
    save("B_透视斜线", b.astype(np.uint8))

    # C：透视 + 斜线 + 投影
    c0 = shear_persp(base, 0.22, 0.12)
    c0 = slant_stripes(c0, start=0.66, period=14, thick=4, slope=0.55).astype(np.uint8)
    c = echo(c0, 9, 9, 0.30)
    save("C_加投影", c)

    # D：更宽的字距 + 强透视 + 斜线 + 投影
    d0 = compose(parts, gap=26, stagger=(0, -12, 8, -6))
    d0 = shear_persp(d0, 0.24, 0.16)
    d0 = slant_stripes(d0, start=0.70, period=13, thick=4, slope=0.6).astype(np.uint8)
    d = echo(d0, 11, 11, 0.28)
    save("D_宽字距", d)


if __name__ == "__main__":
    main()
