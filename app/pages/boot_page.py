# -*- coding: utf-8 -*-
"""启动页：标志 + 进度条，真实执行初始化步骤"""
import os
import threading
import time

import numpy as np

from ..config import W, H, CH, IW
from ..paths import ERR_LOG
from .base import Page

BAR_W = 64
BAR_ROW = 27
BAR_COL = (W - BAR_W) // 2

# 启动 Logo（80 年代风格：粗、斜、错落、斜向速度线、投影）
LOGO_TEXT = "终端电台"
LOGO_PX = 200          # 字号
LOGO_GAP = 16          # 字间距
LOGO_HEAVY = 1         # 膨胀加粗次数
LOGO_SHEAR = 0.24      # 右斜切斜率
LOGO_PERSP = 0.16      # 透视：底部横向压缩比例
LINE_START = 0.70      # 速度线起始高度比例
LINE_PERIOD = 13       # 速度线周期
LINE_THICK = 4         # 速度线粗细
LINE_SLOPE = 0.60      # 速度线斜度
LINE_FACTOR = 0.45     # 速度线处的亮度系数
ECHO_DX = 11           # 投影偏移
ECHO_DY = 11
ECHO_LEVEL = 0.28      # 投影亮度
LOGO_ROW = 11          # 贴到画布哪一行

_LOGO_CACHE = None     # Logo 只生成一次


def _dilate(m, times=1):
    """膨胀：让字更粗、更像重型字体"""
    for _ in range(times):
        m = np.maximum.reduce([
            m,
            np.roll(m, 1, 0), np.roll(m, -1, 0),
            np.roll(m, 1, 1), np.roll(m, -1, 1),
        ])
    return m


def _compose(parts):
    """直接并排整格：字框保持完整，汉字才能对齐在同一基线上"""
    h = max(p.shape[0] for p in parts)
    total_w = sum(p.shape[1] for p in parts) + LOGO_GAP * (len(parts) - 1)
    canvas = np.zeros((h, total_w), np.uint8)
    x = 0
    for p in parts:
        ph, pw = p.shape
        canvas[0:ph, x:x + pw] = p          # 顶部对齐＝字框对齐
        x += pw + LOGO_GAP
    return canvas


def _shear_persp(m):
    """右斜 + 上宽下窄的透视压缩"""
    from PIL import Image
    h, w = m.shape
    max_shift = int(h * LOGO_SHEAR)
    out_w = w + max_shift + int(w * LOGO_PERSP) + 2
    out = np.zeros((h, out_w), np.uint8)
    for y in range(h):
        t = y / max(1, h - 1)
        nw = max(1, int(w * (1.0 - LOGO_PERSP * t)))
        row = np.asarray(Image.fromarray(m[y:y + 1, :]).resize((nw, 1), Image.BILINEAR))[0]
        off = int((h - 1 - y) * LOGO_SHEAR)
        out[y, off:off + nw] = row[:max(0, out_w - off)]
    return out


def _slant_stripes(m):
    """沿斜向切的速度线（斜度与字体一致，才有 80 年代的味道）"""
    out = m.astype(np.float32)
    h, w = out.shape
    yy, xx = np.mgrid[0:h, 0:w]
    d = (yy + xx * LINE_SLOPE).astype(np.int32)
    band = (d % LINE_PERIOD) < LINE_THICK
    region = yy >= int(h * LINE_START)
    out[band & region] *= LINE_FACTOR
    return out


def _echo(m):
    """投影层：往后错开一点，给出厚度"""
    h, w = m.shape
    canvas = np.zeros((h + ECHO_DY, w + ECHO_DX), np.float32)
    canvas[ECHO_DY:, ECHO_DX:] = m * ECHO_LEVEL
    canvas[:h, :w] = np.maximum(canvas[:h, :w], m)
    return canvas


def build_logo():
    """生成 Logo 灰度图"""
    from PIL import Image, ImageDraw, ImageFont

    from ..ui.frame import BOLD_PATH

    try:
        if BOLD_PATH.lower().endswith(".ttc"):
            font = ImageFont.truetype(BOLD_PATH, int(LOGO_PX * 0.92), index=0)
        else:
            font = ImageFont.truetype(BOLD_PATH, int(LOGO_PX * 0.92))
    except Exception:
        font = ImageFont.load_default()

    pad = LOGO_PX // 22
    cell = LOGO_PX + pad * 2
    parts = []
    for ch in LOGO_TEXT:
        im = Image.new("L", (cell, cell), 0)
        d = ImageDraw.Draw(im)
        d.fontmode = "1"
        d.text((cell // 2, cell // 2), ch, font=font, fill=255, anchor="mm")
        g = _dilate(np.array(im, np.uint8), LOGO_HEAVY)
        if g.max() == 0:
            continue
        parts.append(g)          # 保留整格，不裁墨迹，否则基线会乱

    if not parts:
        return None, None

    # 每个字单独做斜切+透视：整条一起压缩会让右侧的字斜得更狠
    parts = [_shear_persp(p) for p in parts]

    # 变换后每个字框右侧都会有空白，用同一个裁剪框切掉（同一框才不会破坏对齐）
    boxes = []
    for p in parts:
        m = p > 20
        if not m.any():
            continue
        ys = np.where(m.any(axis=1))[0]
        xs = np.where(m.any(axis=0))[0]
        boxes.append((ys.min(), ys.max(), xs.min(), xs.max()))
    if boxes:
        y0 = min(b[0] for b in boxes)
        y1 = max(b[1] for b in boxes)
        x0 = min(b[2] for b in boxes)
        x1 = max(b[3] for b in boxes)
        parts = [p[y0:y1 + 1, x0:x1 + 1] for p in parts]

    img = _compose(parts)
    img = _slant_stripes(img)
    merged = np.clip(_echo(img), 0, 255).astype(np.uint8)

    # 裁到墨迹范围：透视让底部变窄、右侧留白，不裁的话视觉重心会偏
    ys, xs = np.where(merged > 20)
    if len(ys):
        merged = merged[max(0, ys.min() - 2):ys.max() + 3,
                        max(0, xs.min() - 2):xs.max() + 3]
    return merged, None


class BootPage(Page):
    name = "boot"

    def __init__(self, app):
        super().__init__(app)
        self.target = 0.0        # 真实进度
        self.shown = 0.0         # 动画进度
        self.label = "初始化"
        self.done = False
        self.started = False
        self.t0 = time.time()
        self.scan = 0.0          # 扫描线动画
        self.problems = []

    # ---------------- 生命周期 ----------------
    def enter(self, **kwargs):
        if self.started:
            return
        self.started = True
        self.t0 = time.time()
        threading.Thread(target=self._work, daemon=True).start()

    def _step(self, label, target):
        self.label = label
        self.target = max(self.target, target)

    def _work(self):
        app = self.app
        try:
            # 0. 代码自检：找出「用了但没导入」的名字
            self._step("自检代码", 0.08)
            try:
                from .. import selftest
                self.problems = selftest.run()
                if self.problems:
                    os.makedirs(os.path.dirname(ERR_LOG), exist_ok=True)
                    with open(ERR_LOG, "a", encoding="utf-8") as fh:
                        fh.write("\n=== 启动自检发现问题 ===\n")
                        for rel, line, name in self.problems:
                            fh.write(f"{rel}:{line}  未定义 {name}\n")
            except Exception:
                self.problems = []

            # 1. 字形预热：把常用字符先渲染进缓存，避免首帧卡顿
            self._step("载入字形资源", 0.18)
            warm = np.zeros(app.buf.shape, np.uint8)
            common = ("终端电台音乐播放列表歌单曲目波形频谱磁带歌词"
                      "音量声场平衡余辉扫描灵敏对比"
                      "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
                      "abcdefghijklmnopqrstuvwxyz.,:;!?()[]{}<>-+/=*%#@&")
            for ch in common:
                for k in ("B", "M", "D", "F"):
                    app.frame.glyph(ch, k)

            # 2. 本地状态（App 构造时已读取）
            self._step("读取本地状态", 0.34)
            time.sleep(0.25)

            # 3. 检查登录
            self._step("连接网易云", 0.58)
            st = {}
            try:
                from ..ncm import status
                st = status()
            except Exception:
                st = {"ok": False, "loggedIn": False}
            app.login_status = st

            # 4. 登录态判定（接口不通就直接进离线模式，别卡在登录页）
            online = bool(st.get("ok"))
            logged = bool(st.get("loggedIn")) and online
            if not online:
                app.post(lambda: app.set_offline(st.get("msg") or "接口不可用"))
            self._step("校验账号" if logged else ("离线模式" if not online else "等待登录"),
                       0.82)
            time.sleep(0.2)

            self._step("准备界面", 1.0)
            if logged:
                app.load_likes()
            time.sleep(0.2)

            self.done = True
            if logged:
                app.user = st
                app.post(lambda: app.go("home"))
            elif online:
                app.post(lambda: app.go("login"))
            else:
                app.post(lambda: app.go("home"))
        except Exception:
            app.log_exc()
            self.label = "启动失败"
            self.done = True
            time.sleep(1.0)
            app.post(lambda: app.go("login"))

    # ---------------- 绘制 ----------------
    def draw(self, buf, dt):
        f = self.frame
        self.shown += (self.target - self.shown) * min(1.0, dt * 5.0)
        self.scan = (self.scan + dt * 1.2) % 1.0

        # Logo（重型字体 + 斜切 + 速度线，只生成一次）
        global _LOGO_CACHE
        if _LOGO_CACHE is None:
            _LOGO_CACHE = build_logo()[0]
        logo = _LOGO_CACHE
        if logo is not None:
            h, w = logo.shape
            x0 = (IW - w) // 2
            y0 = LOGO_ROW * CH
            sub = buf[y0:y0 + h, x0:x0 + w]
            if sub.shape == logo.shape:
                np.maximum(sub, logo, out=sub)

        # 副标题
        sub_text = "T E R M I N A L   R A D I O"
        f.put(buf, 19, (W - len(sub_text)) // 2, sub_text, "F")

        # 装饰线
        lw = 52
        for c in range((W - lw) // 2, (W + lw) // 2):
            f.put(buf, 21, c, "─", "F")

        # 进度条
        filled = int(self.shown * BAR_W)
        for i in range(BAR_W):
            if i < filled:
                f.put(buf, BAR_ROW, BAR_COL + i, "█", "B" if i > filled - 6 else "M")
            else:
                f.put(buf, BAR_ROW, BAR_COL + i, "░", "F")

        # 百分比
        f.put(buf, BAR_ROW, BAR_COL + BAR_W + 3, f"{int(self.shown * 100):3d}%", "B")

        # 扫描光标在未完成区域游走
        if self.shown < 0.999:
            sx = BAR_COL + filled + int(self.scan * max(1, BAR_W - filled))
            if sx < BAR_COL + BAR_W:
                f.put(buf, BAR_ROW, sx, "█", "M")

        # 状态文字
        dots = "." * (1 + int(time.time() * 2) % 3)
        txt = self.label + dots
        f.put(buf, BAR_ROW + 2, (W - f.text_width(txt)) // 2, txt, "M")

        # 底部版本（带构建时间，方便确认跑的是不是最新版）
        from ..paths import build_stamp
        ver = f"v1.0.3 · 构建 {build_stamp()} · 一个能听的终端"
        f.put(buf, H - 3, (W - f.text_width(ver)) // 2, ver, "F")

        # 自检结果
        if self.problems:
            warn = f"自检发现 {len(self.problems)} 个问题 · 详见 out/err.log"
            f.put(buf, H - 6, (W - f.text_width(warn)) // 2, warn, "M")
