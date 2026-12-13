# -*- coding: utf-8 -*-
"""可复用控件：推子、按钮、磁带卷轴"""
import math

import numpy as np

from ..config import (FADERS, FADER_TOP, FADER_BOT, CW, CH, fmt_fader,
                      TAPE_BTNS, TAPE_BTN_ROWS)


# ---------------------------------------------------------------- 悬停暗光
def hot_fill(buf, f, r0, c0, r1, c1, level=62):
    """给一块字符区域铺暗底（悬停效果）"""
    buf[r0 * CH:(r1 + 1) * CH, c0 * CW:(c1 + 1) * CW] = level


def fill_empty(buf, r0, c0, r1, c1, level=62):
    """只填空白像素。必须在文字画完之后调用——字形会整格覆盖，先铺会被擦掉"""
    reg = buf[r0 * CH:(r1 + 1) * CH, c0 * CW:(c1 + 1) * CW]
    reg[reg == 0] = level


def text_btn(buf, f, r, c, text, hot=False, inten="B"):
    """文本按钮：先写字，再把空白处补成暗底"""
    w = f.text_width(text)
    end = f.put(buf, r, c, text, inten)
    if hot:
        fill_empty(buf, r, c, r, c + max(1, w) - 1)
    return end


# ---------------------------------------------------------------- 推子
def draw_faders(buf, f, values, active=None):
    # 分组标题与分隔
    f.put(buf, 36, 26, "音 频", "F")
    f.put(buf, 36, 104, "视 觉", "F")
    for r in range(36, 47):
        f.put(buf, r, 70, "│", "F")
    # 每根推子的名称
    for i, (x, name, _) in enumerate(FADERS):
        f.put(buf, 37, x - 2, name, "M")
    for i, (x, name, _) in enumerate(FADERS):
        v = values[i]
        pos = FADER_BOT - int(round(v * (FADER_BOT - FADER_TOP)))
        for r in range(FADER_TOP, FADER_BOT + 1):
            if r == pos:
                f.put(buf, r, x, "█", "B")
            else:
                f.put(buf, r, x, "│", "M" if r > pos else "F")
        f.put(buf, 46, x - 2, fmt_fader(name, v), "B" if i == active else "M")


def fader_hit(px, py):
    if not (FADER_TOP * CH - 10 <= py <= (FADER_BOT + 1) * CH + 10):
        return None
    for i, (x, name, _) in enumerate(FADERS):
        if abs(px - (x * CW + CW // 2)) <= 70:
            return i
    return None


def fader_value(py):
    top = FADER_TOP * CH + CH // 2
    bot = FADER_BOT * CH + CH // 2
    return max(0.0, min(1.0, (bot - py) / float(bot - top)))


# ---------------------------------------------------------------- 按钮
def draw_button(buf, f, r0, c0, width, label, inten="M", active=False):
    """在字符网格上画一个矩形按钮"""
    key = "B" if active else inten
    f.put(buf, r0, c0, "┌" + "─" * (width - 2) + "┐", key)
    f.put(buf, r0 + 1, c0, "│", key)
    f.put(buf, r0 + 1, c0 + width - 1, "│", key)
    f.put(buf, r0 + 2, c0, "└" + "─" * (width - 2) + "┘", key)
    pad = max(0, (width - 2 - f.text_width(label)) // 2)
    f.put(buf, r0 + 1, c0 + 1 + pad, label, "B" if active else "M")


def hit_rect(mx, my, rect):
    x0, x1, y0, y1 = rect
    return x0 <= mx <= x1 and y0 <= my <= y1


# ---------------------------------------------------------------- 磁带按键
def draw_tape_buttons(buf, f, playing, hot_index=None):
    r0, r1 = TAPE_BTN_ROWS
    for i, (c0, w, sym) in enumerate(TAPE_BTNS):
        label = ("||" if playing else ">") if i == 1 else sym
        if hot_index == i:
            hot_fill(buf, f, r0, c0, r1, c0 + w - 1, 66)
        draw_button(buf, f, r0, c0, w, label, active=(hot_index == i))


def tape_button_hit(mx, my):
    r0, r1 = TAPE_BTN_ROWS
    if not (r0 * CH <= my <= (r1 + 1) * CH):
        return None
    for i, (c0, w, sym) in enumerate(TAPE_BTNS):
        if c0 * CW <= mx <= (c0 + w) * CW:
            return i
    return None


# ---------------------------------------------------------------- 卷轴
def draw_reels(buf, phase, y0, y1, x_left, x_right):
    h = y1 - y0
    r = min(h // 2 - 4, 88)
    cy = y0 + h // 2 - 2
    for cx in (x_left, x_right):
        yy, xx = np.mgrid[y0:y1, cx - r - 2:cx + r + 3]
        d = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2)
        sub = buf[y0:y1, cx - r - 2:cx + r + 3]
        sub[np.abs(d - r) <= 2.5] = 200
        sub[d < r - 3] = 60
        for k in range(3):
            a = phase + k * (2 * math.pi / 3)
            for rr in range(6, int(r) - 3, 2):
                px = int(cx + rr * math.cos(a))
                py = int(cy + rr * math.sin(a))
                if y0 <= py < y1:
                    buf[py:py + 3, px:px + 3] = 220
        buf[cy - 6:cy + 6, cx - 6:cx + 6] = 255
