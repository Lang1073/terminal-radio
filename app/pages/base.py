# -*- coding: utf-8 -*-
"""页面基类与页面栈

新增页面：继承 Page，实现 draw + 需要的 handle_xxx，
然后在 app.py 的 PAGES 里注册即可（App 会把事件分发给 handle_key /
handle_text / handle_editing / handle_mouse_down / handle_mouse_move /
handle_mouse_up / handle_wheel，返回 True 表示已消费）。
"""


class Page:
    name = "base"

    def __init__(self, app):
        self.app = app
        self.frame = app.frame

    # ---------- 生命周期 ----------
    def enter(self, **kwargs):
        """切入本页时调用，可传参"""

    def leave(self):
        """离开本页时调用"""

    # ---------- 事件 ----------
    def handle_mouse_down(self, mx, my):
        return False

    def handle_mouse_move(self, mx, my):
        return False

    def handle_mouse_up(self, mx, my):
        return False

    def handle_wheel(self, dy):
        """dy > 0 向上滚"""
        return False

    def handle_key(self, k):
        return False

    def handle_text(self, text):
        """输入法/键盘产生的文本（含中文）"""
        return False

    def handle_editing(self, text):
        """输入法组合中的文字（打拼音还没选字时）"""
        return False

    # ---------- 悬停 ----------
    def hot(self, x0, y0, x1, y1):
        """鼠标是否在给定像素矩形内"""
        mx, my = getattr(self.app, "mouse", (-1, -1))
        return x0 <= mx <= x1 and y0 <= my <= y1

    def glow(self, buf, r0, c0, r1, c1):
        """悬停暗光：给一块区域铺一层暗底"""
        from ..config import CW, CH, INTENS
        buf[r0 * CH:(r1 + 1) * CH, c0 * CW:(c1 + 1) * CW] = INTENS["F"] // 3 * 2

    def set_glow(self, r0, c0, r1, c1):
        """标记当前鼠标悬停的元素（字符格坐标），App 会在这一块加强辉光"""
        from ..config import CW, CH
        self.app.hover_px = (c0 * CW, r0 * CH, (c1 + 1) * CW, (r1 + 1) * CH)

    def hot_text(self, buf, r, c, text, hot, on="B", off="M", glow=True):
        """画可悬停的文字：悬停时提亮 + 整段辉光（热区就是这段文字本身）

        全项目十几处「悬停文字」都走这里，样式改一次就全变。
        """
        self.frame.put(buf, r, c, text, on if hot else off)
        if hot and glow:
            self.set_glow(r, c, r, c + max(0, self.frame.text_width(text) - 1))

    def dbl_click(self, idx):
        """在 0.4 秒内第二次点同一行算双击（选歌页、本地页共用）"""
        import time
        now = time.time()
        last = getattr(self, "_click", (-1, 0.0))
        dbl = (idx == last[0] and now - last[1] < 0.40)
        self._click = (idx, now)
        return dbl

    # ---------- 绘制 ----------
    def draw(self, buf):
        pass
