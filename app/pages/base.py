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

    def on_window_change(self):
        """窗口重建过（切铺满/小窗）之后回调：需要输入法的页面在这里重新挂 IME"""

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

    # ---------- 输入法 ----------
    def ime_focus(self, box):
        """聚焦某个输入框：打开输入法，并把候选窗挪到框下面

        SDL 只把输入法挂到窗口上，候选窗默认位置在窗口附近乱飘，看着像"没弹出输入法"。
        这里直接调 IMM32 按「窗口像素」把它摆到框正下方。
        """
        from ..config import CW, CH
        app = self.app
        app.set_ime(True)
        try:
            import ctypes
            import ctypes.wintypes as wt
            import pygame
            hwnd = pygame.display.get_wm_info()["window"]
            imm = ctypes.windll.imm32
            himc = imm.ImmGetContext(hwnd)
            if not himc:
                return

            class POINT(ctypes.Structure):
                _fields_ = [("x", wt.LONG), ("y", wt.LONG)]

            class COMP(ctypes.Structure):
                _fields_ = [("dwStyle", wt.DWORD), ("ptCurrentPos", POINT),
                            ("rcArea", wt.RECT)]

            class CAND(ctypes.Structure):
                _fields_ = [("dwIndex", wt.DWORD), ("dwStyle", wt.DWORD),
                            ("ptCurrentPos", POINT), ("rcArea", wt.RECT)]

            r0, c0, r1, c1 = box
            win = app.win
            px = int(win.off_x + (c0 + 7) * CW * win.scale)
            py = int(win.off_y + ((r1 + 1) * CH + 4) * win.scale)

            comp = COMP()
            comp.dwStyle = 0x0002                    # CFS_POINT
            comp.ptCurrentPos.x, comp.ptCurrentPos.y = px, py
            imm.ImmSetCompositionWindow(himc, ctypes.byref(comp))

            cand = CAND()
            cand.dwIndex = 0
            cand.dwStyle = 0x0001                    # CFS_CANDIDATEPOS
            cand.ptCurrentPos.x, cand.ptCurrentPos.y = px, py
            imm.ImmSetCandidateWindow(himc, ctypes.byref(cand))
            imm.ImmReleaseContext(hwnd, himc)
        except Exception:
            pass

    # ---------- 文本排布 ----------
    def marquee(self, buf, r, c, text, cols, inten="M", speed=6.0,
                gap="   ·   "):
        """宽度不够时横向滚动（够长就直接画）"""
        import time
        from ..ui.frame import is_wide
        f = self.frame
        text = text or ""
        if f.text_width(text) <= cols:
            f.put(buf, r, c, text, inten)
            return
        loop = text + gap
        widths = [2 if is_wide(ch) else 1 for ch in loop]
        total = sum(widths) or 1
        phase = int(time.time() * speed) % total
        i, acc = 0, 0
        while i < len(loop) and acc + widths[i] <= phase:
            acc += widths[i]
            i += 1
        out, used, j = [], 0, i
        while used < cols and len(out) < len(loop):
            ch = loop[j % len(loop)]
            w = widths[j % len(loop)]
            if used + w > cols:
                break
            out.append(ch)
            used += w
            j += 1
        f.put(buf, r, c, "".join(out).rstrip(), inten)

    def fit(self, text, cols, ellipsis="…"):
        """按显示宽度截断（中文 2 格），超长补省略号"""
        from ..ui.frame import is_wide
        text = text or ""
        if self.frame.text_width(text) <= cols:
            return text
        out, used = [], 0
        limit = cols - 1
        for ch in text:
            w = 2 if is_wide(ch) else 1
            if used + w > limit:
                break
            out.append(ch)
            used += w
        return "".join(out) + ellipsis

    def wrap(self, text, cols, max_rows=2, ellipsis="…"):
        """按显示宽度折行，返回最多 max_rows 行（最后一行超长补省略号）"""
        from ..ui.frame import is_wide
        text = text or ""
        rows, cur, used = [], [], 0
        for i, ch in enumerate(text):
            w = 2 if is_wide(ch) else 1
            if used + w > cols:
                rows.append("".join(cur))
                cur, used = [], 0
                if len(rows) == max_rows:
                    # 还有剩下的：把最后一行末尾换成省略号
                    rest = text[i:]
                    if rest:
                        rows[-1] = self.fit(rows[-1], cols - 1) + ellipsis
                    return rows
            cur.append(ch)
            used += w
        if cur:
            rows.append("".join(cur))
        return rows[:max_rows]

    # ---------- 绘制 ----------
    def draw(self, buf):
        pass
