# -*- coding: utf-8 -*-
"""登录页：扫码登录（二维码保持黑底白块原样，保证可扫）"""
import threading
import time

import numpy as np
import pygame

from ..config import W, CW, CH, IH
from ..ncm import call, status as ncm_status
from .base import Page

QR_ROWS = (8, 28)        # 20 行 = 640px
QR_COLS = (62, 102)      # 40 列 = 640px


class LoginPage(Page):
    name = "login"

    def __init__(self, app):
        super().__init__(app)
        self.state = "idle"       # idle/loading/wait/scanned/expired/ok/error
        self.qr = None            # numpy 灰度
        self.msg = ""
        self.key = None
        self.stop = False

    def enter(self, **kwargs):
        if self.state in ("idle", "expired", "error"):
            self.refresh()

    def leave(self):
        self.stop = True

    # ---------------- 流程 ----------------
    def refresh(self):
        self.stop = False
        self.state = "loading"
        self.qr = None
        self.msg = ""
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        k = call("qrkey")
        if not k.get("ok"):
            self.state, self.msg = "error", k.get("msg", "获取 key 失败")
            return
        self.key = k["key"]

        c = call("qrcreate", self.key)
        if not c.get("ok"):
            self.state, self.msg = "error", c.get("msg", "获取二维码失败")
            return
        self._load_qr(c.get("file", ""))
        self.state = "wait"

        for _ in range(150):
            time.sleep(2)
            if self.stop:
                return
            r = call("qrcheck", self.key)
            code = r.get("code", 0)
            if code == 803 and r.get("hasCookie"):
                self.state = "ok"
                time.sleep(0.6)
                try:
                    self.app.login_status = ncm_status()
                except Exception:
                    pass
                self.app.post(lambda: self.app.go("home"))
                return
            if code == 800:
                self.state, self.msg = "expired", "二维码已过期"
                return
            if code == 802:
                self.state = "scanned"

    def mono_rect(self):
        """返回二维码区域（GL 像素坐标，原点左下）；没有二维码时返回 None"""
        r = getattr(self, "_qr_rect", None)
        if not r:
            return None
        x, y, w, h = r
        return (float(x), float(IH - y - h), float(x + w), float(IH - y))

    def _load_qr(self, path):
        if not path:
            return
        try:
            from PIL import Image
            im = Image.open(path).convert("L")
            src = np.asarray(im, np.uint8)
            h, w = src.shape
            box_w = (QR_COLS[1] - QR_COLS[0]) * CW
            box_h = (QR_ROWS[1] - QR_ROWS[0]) * CH
            scale = max(1, min(box_w // w, box_h // h))
            out = np.kron(src, np.ones((scale, scale), np.uint8))
            self.qr = out
        except Exception:
            self.qr = None

    def handle_key(self, k):
        if k == pygame.K_r and self.state in ("expired", "error", "wait"):
            self.refresh()
            return True
        if k == pygame.K_ESCAPE:
            self.app.confirm_exit = True
            return True
        return False

    # ---------------- 绘制 ----------------
    def draw(self, buf, dt):
        f = self.frame

        f.put(buf, 1, 2, "终端电台", "B")
        f.put(buf, 1, 14, "· 登录", "F")
        f.hline(buf, 2, 1, W - 2, "D")

        f.put(buf, 6, 8, "扫 码 登 录", "B")
        f.put(buf, 8, 8, "用网易云音乐 App 扫描右侧二维码", "M")
        f.put(buf, 9, 8, "登录后可以读取你的歌单和喜欢列表", "F")
        f.hline(buf, 11, 8, 52, "F")

        # 右侧二维码面板（白底黑块）
        r0, r1 = QR_ROWS
        c0, c1 = QR_COLS
        x0, x1 = c0 * CW, c1 * CW
        y0, y1 = r0 * CH, r1 * CH
        f.box(buf, r0 - 1, c0 - 1, r1 + 1, c1 + 1, "M")

        if self.qr is not None:
            h, w = self.qr.shape
            px = x0 + (x1 - x0 - w) // 2
            py = y0 + (y1 - y0 - h) // 2
            buf[py:py + h, px:px + w] = self.qr      # 保持原始黑底白块
            self._qr_rect = (px, py, w, h)
        else:
            self._qr_rect = None
            msg = {"loading": "正在获取二维码",
                   "error": "获取失败",
                   "expired": "已过期"}.get(self.state, "—")
            f.put(buf, (r0 + r1) // 2, c0 + 14, msg, "M")

        # 状态提示
        texts = {
            "loading": ("正在获取二维码…", "M"),
            "wait": ("等待扫码", "B"),
            "scanned": ("已扫码，请在手机上确认", "B"),
            "ok": ("登录成功", "B"),
            "expired": ("二维码已过期，按 R 刷新", "M"),
            "error": ("出错：" + self.msg, "M"),
        }
        txt, inten = texts.get(self.state, ("", "F"))
        f.put(buf, 30, 8, txt[:44], inten)

        if self.state in ("wait", "scanned") and self.qr is not None:
            dots = "·" * (1 + int(time.time() * 2) % 3)
            f.put(buf, 32, 8, dots, "D")

        f.put(buf, 47, 8, "R 刷新二维码    ESC 退出", "F")
