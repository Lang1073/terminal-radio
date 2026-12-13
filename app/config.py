# -*- coding: utf-8 -*-
"""全局配置：尺寸、布局、参数。改布局只改这里。"""

# ---------- 字符网格 ----------
W, H = 160, 50
CW, CH = 16, 32
IW, IH = W * CW, H * CH

# 亮度档位
INTENS = {"B": 255, "M": 170, "D": 110, "F": 70}

# ---------- 波形区 ----------
WAVE_X0, WAVE_X1 = 64, 956
WAVE_Y0, WAVE_Y1 = 196, 984
FOLLOW_SEC = 2.5          # 跟随模式一屏多少秒

# ---------- 磁带区 ----------
CASS = (112 * CW, 156 * CW, 5 * CH, 20 * CH)
CASS_LABEL_BOX = (9, 117, 12, 151)          # 行, 列, 行, 列
TAPE_BTNS = [(114, 12, "<<"), (128, 12, ">"), (142, 12, ">>")]
TAPE_BTN_ROWS = (6, 8)

# ---------- 顶栏按钮 ----------
BTN_BACK = (14 * CW, 30 * CW, 1 * CH, 2 * CH)
DIALOG = (20, 52, 32, 108)                        # 确认框 行,列,行,列

# ---------- 推子 ----------
FADERS = [
    (12, "音量", 0.80),
    (34, "声场", 0.70),
    (56, "平衡", 0.50),
    (82, "余辉", 0.62),
    (104, "扫描", 0.40),
    (126, "灵敏", 0.68),
    (148, "对比", 0.80),
]
FADER_TOP, FADER_BOT = 38, 45

# ---------- 选歌页 ----------
LIST_COLS = 48
LIST_TOP = 4
LIST_ROWS = 40

# ---------- 歌单架 ----------
RACK_COLS, RACK_ROWS = 3, 2


def fmt_fader(name, v):
    if name == "平衡":
        return " 中" if abs(v - 0.5) < 0.06 else (" 左" if v < 0.5 else " 右")
    if name == "余辉":
        return "短" if v < 0.35 else ("中" if v < 0.7 else "长")
    return f"{int(v * 100):3d}%"


def fmt_time(sec):
    sec = max(0, int(sec))
    if sec >= 3600:
        return f"{sec // 3600}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"
    return f"{sec // 60:02d}:{sec % 60:02d}"
