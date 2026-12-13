# -*- coding: utf-8 -*-
"""封面放大浮层：选歌页和主界面共用同一套画法/交互

用法（在页面里）：
    rect = cover_zoom.draw(buf, f, self, self.covers, key, url)
    # rect 是关闭按钮的字符格矩形 (r, c0, r, c1)
"""
import numpy as np

from ..config import W, CW, CH, IW, IH

PX = 1024          # 放大图边长


def draw(buf, f, page, covers, key, url, px=PX):
    """画放大封面 + 右上角 [ × ]，返回关闭按钮的字符格矩形"""
    img = covers.hires(key, url, px)
    # 整屏压暗
    buf[0:IH, 0:IW] = (buf[0:IH, 0:IW] * 0.15).astype(np.uint8)

    if img is not None:
        h, w = img.shape
        x0 = (IW - w) // 2
        y0 = (IH - h) // 2
        buf[y0:y0 + h, x0:x0 + w] = img
        fr0, fc0 = y0 // CH - 1, x0 // CW - 1
        fr1, fc1 = (y0 + h) // CH + 1, (x0 + w) // CW + 1
        f.box(buf, fr0, fc0, fr1, fc1, "M")
    else:
        f.put(buf, 24, 70, "载入中…", "M")
        fr0, fc0, fr1, fc1 = 10, 40, 40, 120

    # 关闭按钮：图片框右上角，一个叉
    btn = "[ × ]"
    bw = f.text_width(btn)
    br = max(0, fr0 - 1)
    bc = max(0, min(W - 1 - bw, fc1 + 1 - bw))
    hot = page.hot(bc * CW, br * CH, (bc + bw) * CW, (br + 1) * CH - 1)
    f.put(buf, br, bc, btn, "M")
    if hot:
        page.set_glow(br, bc, br, bc + bw - 1)
    return (br, bc, br, bc + bw)
