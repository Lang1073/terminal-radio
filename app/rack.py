# -*- coding: utf-8 -*-
"""歌单页：磁带架，3 列 x 2 行大封面"""
import io
import urllib.request

import numpy as np
from PIL import Image

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

# 每张封面在像素层的大小
COVER_W, COVER_H = 640, 640
COLS, ROWS = 3, 2


def _download(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def load_cover(url, size=64):
    """下载封面 → 灰度小图（size x size）"""
    if not url:
        return None
    try:
        raw = _download(url + "?param=%dx%d" % (size * 4, size * 4))
        im = Image.open(io.BytesIO(raw)).convert("L").resize((size, size), Image.LANCZOS)
        a = np.asarray(im, np.uint8).astype(np.float32)
        p1, p2 = np.percentile(a, [2, 98])
        if p2 > p1:
            a = np.clip((a - p1) / (p2 - p1) * 255, 0, 255)
        return a.astype(np.uint8)
    except Exception:
        return None


def upscale(small, w, h):
    """小灰度图 → 目标像素尺寸（最近邻，保留块感）"""
    im = Image.fromarray(small, "L").resize((w, h), Image.NEAREST)
    return np.asarray(im, np.uint8)


class Rack:
    """磁带架：3x2 布局"""

    # 3 列 × 2 行，整块水平居中：(3*640 + 2*60) = 2040，左边距 (2560-2040)/2 = 260
    X0 = 260
    TOP = 5 * 32
    COVER_COLS, COVER_ROWS = 40, 18          # 字符格（640×576 像素）
    GAP_X, GAP_Y = 60, 32                    # 像素间隔
    LABEL_H = 64                             # 封面下留给「歌单名 + 曲目数」两行

    def __init__(self):
        self.playlists = []
        self.covers = {}
        self.sel = 0
        self.page = 0

    def set_playlists(self, items):
        """直接设置歌单列表（用于雷达等外部来源）"""
        self.playlists = list(items or [])
        self.sel = 0
        self.page = 0
        self.covers = {}
        return len(self.playlists)

    def ensure_covers(self, count=6):
        """只下载当前页需要的封面"""
        start = self.page * count
        for pl in self.playlists[start:start + count]:
            if pl["id"] not in self.covers:
                self.covers[pl["id"]] = load_cover(pl.get("cover", ""))

    def cell_rect(self, i):
        cx = i % COLS
        cy = i // COLS
        cw = self.COVER_COLS * 16
        ch = self.COVER_ROWS * 32
        x = self.X0 + cx * (cw + self.GAP_X)
        y = self.TOP + cy * (ch + self.GAP_Y + self.LABEL_H)
        return x, y, cw, ch

    def hit(self, mx, my):
        for i in range(COLS * ROWS):
            x, y, w, h = self.cell_rect(i)
            if x <= mx <= x + w and y <= my <= y + h:
                return self.page * COLS * ROWS + i
        return None

    def draw(self, buf, f, playing_id=None):
        CELL = "B"
        for i in range(COLS * ROWS):
            idx = self.page * COLS * ROWS + i
            if idx >= len(self.playlists):
                break
            pl = self.playlists[idx]
            x, y, w, h = self.cell_rect(i)
            small = self.covers.get(pl["id"])
            if small is not None:
                big = upscale(small, w, h)
                buf[y:y + h, x:x + w] = (big * 0.72).astype(np.uint8)
            sel = (idx == self.sel)
            if sel:
                buf[y - 4:y, x - 4:x + w + 4] = 255
                buf[y + h:y + h + 4, x - 4:x + w + 4] = 255
                buf[y - 4:y + h + 4, x - 4:x] = 255
                buf[y - 4:y + h + 4, x + w:x + w + 4] = 255

        # 文字信息（单独一趟，避免被封面盖住）
        for i in range(COLS * ROWS):
            idx = self.page * COLS * ROWS + i
            if idx >= len(self.playlists):
                break
            pl = self.playlists[idx]
            x, y, w, h = self.cell_rect(i)
            r = (y + h) // 32 + 1
            c = x // 16
            sel = (idx == self.sel)
            f.put(buf, r, c, pl["name"][:18], "B" if sel else "M")
            f.put(buf, r + 1, c, f"{pl['count']} 首", "F")
