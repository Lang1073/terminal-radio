# -*- coding: utf-8 -*-
"""字符网格：字形缓存 + 绘制原语

所有界面都往一个 uint8 灰度缓冲里画，最后交给 GL 上色。
改这里的绘制原语，全系统生效。
"""
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..config import W, H, CW, CH, IW, IH, INTENS


def _first(*paths):
    """挑第一个存在的字体（换台机器不会因为缺字体直接崩）"""
    for p in paths:
        if p and os.path.exists(p):
            return p
    return ""


# 等宽字体：Consolas →  Courier New → 等线；中文：雅黑 → 黑体 → 宋体
FONT_PATH = _first(r"C:\Windows\Fonts\consola.ttf",
                   r"C:\Windows\Fonts\consolab.ttf",
                   r"C:\Windows\Fonts\cour.ttf",
                   r"C:\Windows\Fonts\lucon.ttf")
CJK_PATH = _first(r"C:\Windows\Fonts\msyh.ttc",
                  r"C:\Windows\Fonts\msyh.ttf",
                  r"C:\Windows\Fonts\simhei.ttf",
                  r"C:\Windows\Fonts\simsun.ttc")
BOLD_PATH = _first(r"C:\Windows\Fonts\simhei.ttf",
                   r"C:\Windows\Fonts\msyhbd.ttc",
                   r"C:\Windows\Fonts\msyh.ttc")


def _load(path, size, index=0):
    """加载字体；.ttc 才需要 index，非 ttc 传 index 会报错，兜底用默认字体"""
    try:
        if path and path.lower().endswith(".ttc"):
            return ImageFont.truetype(path, size, index=index)
        if path:
            return ImageFont.truetype(path, size)
    except Exception:
        pass
    try:
        return ImageFont.truetype("arial.ttf", size)
    except Exception:
        return ImageFont.load_default()


FONT = _load(FONT_PATH, 29)
CJK = _load(CJK_PATH, 26)

def is_wide(ch):
    o = ord(ch)
    return (0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or
            0x3000 <= o <= 0x303F or 0x3040 <= o <= 0x30FF or
            0xAC00 <= o <= 0xD7A3 or 0xFF00 <= o <= 0xFF65)


class Frame:
    """一块 160x50 的字符画布"""

    def __init__(self):
        self.cache = {}

    # ---------- 字形 ----------
    def glyph(self, ch, inten_key="B"):
        k = (ch, inten_key)
        g = self.cache.get(k)
        if g is not None:
            return g
        wide = is_wide(ch)
        w = CW * 2 if wide else CW
        im = Image.new("L", (w, CH), 0)
        d = ImageDraw.Draw(im)
        d.fontmode = "1"
        try:
            if wide:
                d.text((CW, CH // 2), ch, font=CJK, fill=255, anchor="mm")
            else:
                d.text((CW // 2, CH // 2), ch, font=FONT, fill=255, anchor="mm")
        except Exception:
            pass
        tint = INTENS.get(inten_key, 255)
        g = (np.array(im).astype(np.uint16) * tint // 255).astype(np.uint8)
        self.cache[k] = g
        return g

    # ---------- 文本 ----------
    def put(self, buf, r, c, text, inten="B"):
        cc = c
        for ch in text:
            if is_wide(ch):
                if 0 <= r < H and 0 <= cc < W:
                    g = self.glyph(ch, inten)
                    x0 = cc * CW
                    x1 = min(x0 + CW * 2, IW)
                    buf[r * CH:(r + 1) * CH, x0:x1] = g[:, :x1 - x0]
                cc += 2
            else:
                if 0 <= r < H and 0 <= cc < W:
                    buf[r * CH:(r + 1) * CH, cc * CW:(cc + 1) * CW] = self.glyph(ch, inten)
                cc += 1
        return cc

    def text_width(self, text):
        return sum(2 if is_wide(ch) else 1 for ch in text)

    # ---------- 线条与框 ----------
    def hline(self, buf, r, c0, c1, inten="D"):
        for c in range(c0, c1 + 1):
            self.put(buf, r, c, "─", inten)

    def vline(self, buf, c, r0, r1, inten="D"):
        for r in range(r0, r1 + 1):
            self.put(buf, r, c, "│", inten)

    def box(self, buf, r0, c0, r1, c1, inten="D"):
        self.hline(buf, r0, c0 + 1, c1 - 1, inten)
        self.hline(buf, r1, c0 + 1, c1 - 1, inten)
        self.vline(buf, c0, r0 + 1, r1 - 1, inten)
        self.vline(buf, c1, r0 + 1, r1 - 1, inten)
        self.put(buf, r0, c0, "┌", inten)
        self.put(buf, r0, c1, "┐", inten)
        self.put(buf, r1, c0, "└", inten)
        self.put(buf, r1, c1, "┘", inten)

    def clear(self, buf, r0, c0, r1, c1):
        buf[r0 * CH:r1 * CH, c0 * CW:c1 * CW] = 0

    # ---------- 像素级 ----------
