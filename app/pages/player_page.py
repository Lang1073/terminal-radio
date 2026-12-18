# -*- coding: utf-8 -*-
"""播放页：波形 / 频谱 / 磁带 / 歌词 / 推子 + 十段均衡器 / 信息栏 / 状态栏"""
import numpy as np
import pygame

from ..config import (W, CW, CH, IW, IH, CASS, BTN_BACK,
                      CASS_LABEL_BOX, FOLLOW_SEC, TAPE_BTNS, TAPE_BTN_ROWS,
                      fmt_time)
from ..eq import BAND_LABELS, GAIN_MAX, PRESETS
from ..ui import widgets
from ..ui.frame import is_wide
from .base import Page

WX0, WX1 = 64, 956
WY0, WY1 = 196, 984

# ---------------- 均衡器面板（行, 列） ----------------
EQ_BOX = (10, 18, 38, 142)
EQ_TOP, EQ_MID, EQ_BOT = 15, 24, 33
EQ_COL0, EQ_STEP = 25, 11
EQ_PRESET_ROW = 36

# 顶栏三个可点元素的热区（像素）：(x0, y0, x1, y1)
RAND_RECT = (60 * CW, 1 * CH, 69 * CW, 2 * CH - 1)
EQ_RECT = (72 * CW, 1 * CH, 81 * CW, 2 * CH - 1)
WV_RECT = (38 * CW, 3 * CH, 46 * CW, 4 * CH - 1)
# 均衡器面板右上角的关闭叉（行 11，列 136~140）
EQ_CLOSE_RECT = (136 * CW, 11 * CH, 141 * CW, 12 * CH - 1)
FAV_RECT = (139 * CW, 3 * CH, 150 * CW, 4 * CH - 1)     # 顶栏「♡ 收藏」


class WaveView:
    """波形：全览（整曲 + 播放头） / 跟随（滚动柱子）"""

    BAR = 8

    def __init__(self):
        self.mode = "overview"
        self.dim = None
        self.bright = None

    def build_overview(self, mono):
        width = WX1 - WX0
        h = WY1 - WY0
        step = max(1, len(mono) // width)
        env = np.empty(width, np.float32)
        for i in range(width):
            seg = mono[i * step:(i + 1) * step]
            env[i] = np.sqrt((seg ** 2).mean()) if len(seg) else 0.0
        ref = max(np.percentile(env, 96), 1e-6)
        env = np.clip(env / ref, 0, 1)
        cy = h // 2
        maxh = cy - 4
        self.dim = np.zeros((h, width), np.uint8)
        self.bright = np.zeros((h, width), np.uint8)
        for i in range(width):
            hh = max(1, int((env[i] ** 0.62) * maxh))
            self.dim[cy - hh:cy + hh, i] = 55
            self.dim[max(0, cy - hh - 1):cy - hh + 2, i] = 135
            self.dim[cy + hh - 1:cy + hh + 2, i] = 135
            self.bright[cy - hh:cy + hh, i] = 120
            self.bright[max(0, cy - hh - 1):cy - hh + 2, i] = 255
            self.bright[cy + hh - 1:cy + hh + 2, i] = 255

    def _follow(self, reg, samples, sr):
        h, width = reg.shape
        reg[:] = 0
        if len(samples) < 256:
            return
        nbars = width // self.BAR
        need = int(FOLLOW_SEC * sr)
        chunk = samples[-need:] if len(samples) >= need else samples
        if len(chunk) < nbars:
            return
        step = len(chunk) // nbars
        base = h - 2
        maxh = h - 8
        for i in range(nbars):
            seg = chunk[i * step:(i + 1) * step]
            if len(seg) == 0:
                continue
            peak = float(np.abs(seg).max())
            amp = min(1.0, (peak * 1.45) ** 0.70)
            hh = max(1, int(amp * maxh))
            x = i * self.BAR
            reg[base - hh:base, x:x + self.BAR - 1] = 60
            reg[base - hh - 2:base - hh + 1, x:x + self.BAR - 1] = 255

    def draw(self, buf, ratio, samples, sr):
        reg = buf[WY0:WY1, WX0:WX1]
        if self.mode == "overview":
            if self.dim is None:
                return
            np.maximum(reg, self.dim, out=reg)
            head = int(ratio * (WX1 - WX0)) - 1
            if head > 0:
                np.maximum(reg[:, :head], self.bright[:, :head], out=reg[:, :head])
            if 0 <= head < reg.shape[1]:
                reg[:, head:head + 3] = 255
        else:
            self._follow(reg, samples, sr)


class PlayerPage(Page):
    name = "player"

    LYRIC_COL0 = 113
    LYRIC_COLS = 155 - 113 + 1      # 到右边框内侧，43 格（中文 21 字）

    def __init__(self, app):
        super().__init__(app)
        self.wv = WaveView()
        self.scrub = [False, 0.0]
        self.cass = [False, 0, 0.0, False]
        self.phase = 0.0
        self.qview = False
        self.drag = None
        self.eq_view = False       # 均衡器面板
        self.eq_sel = 0            # 当前选中的频段
        self.eq_drag = None
        self._scratch = np.zeros((IH, IW), np.uint8)

    def build_wave(self, mono):
        self.wv.build_overview(mono)

    # ---------------- 绘制 ----------------
    def draw(self, buf, dt):
        f = self.frame
        app = self.app
        p = app.player
        q = app.queue
        dur = p.duration()

        # ---- 顶栏
        f.put(buf, 1, 2, "终端电台", "B")
        back_hot = self.hot(14 * CW, 1 * CH, 26 * CW, 2 * CH - 1)
        widgets.text_btn(buf, f, 1, 14, "[<< 选歌]", hot=back_hot)
        if back_hot:
            self.set_glow(1, 14, 1, 24)
        f.put(buf, 1, 44, "44.1K / FLAC", "F")
        shuf_hot = self.hot(*RAND_RECT)
        if q is not None:
            widgets.text_btn(buf, f, 1, 60,
                             "[随机 开]" if q.shuffle else "[随机 关]",
                             hot=shuf_hot, inten="B" if q.shuffle else "M")
        if shuf_hot:
            self.set_glow(1, 60, 1, 68)
        eq_hot = self.hot(*EQ_RECT)
        widgets.text_btn(buf, f, 1, 72, f"[EQ {app.eq_preset or '自定义'}]",
                         hot=eq_hot, inten="M" if app.eq.bypass else "B")
        if eq_hot:
            self.set_glow(1, 72, 1, 80)
        f.put(buf, 1, 92, fmt_time(p.position()), "B")
        f.put(buf, 1, 98, "/", "D")
        f.put(buf, 1, 100, fmt_time(dur), "M")
        f.hline(buf, 2, 1, W - 2, "D")

        # ---- 三栏标题
        f.vline(buf, 61, 3, 32, "D")
        f.vline(buf, 109, 3, 32, "D")
        f.put(buf, 3, 3, "波形", "B")
        if q is not None:
            f.put(buf, 3, 9, f"{q.pos + 1}/{len(q)}", "F")
        wv_hot = self.hot(*WV_RECT)
        f.put(buf, 3, 38, "[B] ", "B" if wv_hot else "F")
        f.put(buf, 3, 42, "全览" if self.wv.mode == "overview" else "跟随",
              "B" if wv_hot else "M")
        if wv_hot:
            self.set_glow(3, 38, 3, 45)
        f.put(buf, 3, 63, "频谱", "B")
        f.put(buf, 3, 69, "FFT 2048", "F")
        f.put(buf, 3, 111, "磁带", "B")

        if p.buf is None:
            self._bottom(buf, dur)
            if self.qview:
                self._draw_queue(buf, f)
            if self.eq_view:
                self._draw_eq(buf, f)
            return

        # ---- 波形
        if p.playing:
            self.phase += dt * 1.6
        samples = p.latest(int(FOLLOW_SEC * p.sr) + 2048)
        ratio = p.position() / dur if dur > 0 else 0.0
        if self.scrub[0]:
            ratio = self.scrub[1]
        self.wv.draw(buf, ratio, samples, p.sr)

        hx = WX0 + int(ratio * (WX1 - WX0))
        if 0 <= hx < IW:
            buf[WY0 - 15:WY0 - 3, max(0, hx - 7):min(IW, hx + 8)] = 255
            buf[WY0 - 3:WY0, max(0, hx - 3):min(IW, hx + 4)] = 255
            if self.scrub[0]:
                buf[WY0:WY1, max(0, hx - 2):hx + 3] = 255

        # ---- 磁带
        f.box(buf, 5, 112, 20, 156, "M")
        tape_hot = self._tape_hot()
        widgets.draw_tape_buttons(buf, f, p.playing, hot_index=tape_hot)
        if tape_hot is not None:
            # 磁带按键：整块（连同底板）一起发光
            r0, r1 = TAPE_BTN_ROWS
            tc0, tw, _sym = TAPE_BTNS[tape_hot]
            self.set_glow(r0, tc0, r1, tc0 + tw - 1)
        lr0, lc0, lr1, lc1 = CASS_LABEL_BOX
        f.box(buf, lr0, lc0, lr1, lc1, "D")
        sg = app.song or {}
        f.put(buf, lr0 + 1, lc0 + 2, (sg.get("name") or "-")[:16], "B")
        f.put(buf, lr0 + 2, lc0 + 2, (sg.get("artist") or "")[:16], "M")
        f.box(buf, 13, 115, 19, 153, "F")
        widgets.draw_reels(buf, self.phase, 13 * CH, 20 * CH,
                           118 * CW + CW * 7, 137 * CW + CW * 7)

        side = "A" if (dur <= 0 or p.position() < dur / 2) else "B"
        f.put(buf, 3, 150, side + " 面", "M")
        liked = app.is_liked(app.song)
        fav_hot = self.hot(*FAV_RECT)
        # ♡ (U+2661) 在等宽字体里没有，会显示成豆腐块，所以两个状态都用 ♥，
        # 靠亮度区分：未收藏暗、已收藏亮
        widgets.text_btn(buf, f, 3, 139, "♥ 已收藏" if liked else "♥ 收藏",
                         hot=fav_hot,
                         inten="B" if liked else "F")
        if fav_hot:
            self.set_glow(3, 139, 3, 148)

        # ---- 歌词
        self._lyrics(buf, p)

        # ---- 频谱（均衡器面板会盖住它，露出来的几格会显得像画错了，索性不画）
        if not self.eq_view:
            bands = p.spectrum(bands=15) * (0.4 + app.values[5] * 1.2)
            bands = np.clip(bands, 0, 1)
            for i, lvl in enumerate(bands):
                bx = 63 + i * 3
                h = int(lvl * 24)
                for k in range(h):
                    f.put(buf, 31 - k, bx, "█", "B" if k > h - 3 else "M")
                    f.put(buf, 31 - k, bx + 1, "█", "B" if k > h - 3 else "M")

        self._bottom(buf, dur)
        if self.qview:
            self._draw_queue(buf, f)
        if self.eq_view:
            self._draw_eq(buf, f)

    def _lyrics(self, buf, p):
        f = self.frame
        app = self.app
        f.clear(buf, 21, 110, 31, 158)
        f.put(buf, 21, 111, "歌词", "F")
        if not app.lyrics.lines:
            f.put(buf, 23, 113, "无歌词", "F")
            return
        pos = p.position() + app.lyric_offset
        cur_i, rows = app.lyrics.window(pos, back=1, fwd=2)
        f.put(buf, 21, 140, f"{max(0, cur_i) + 1}/{len(app.lyrics.lines)}", "F")
        f.put(buf, 21, 122, "逐字" if app.lyrics.words else "整句", "F")
        if abs(app.lyric_offset) > 0.01:
            f.put(buf, 21, 128, f"偏移 {app.lyric_offset:+.1f}s", "M")

        cols = self.LYRIC_COLS
        r = 23
        for li, text, ts, tr in rows:
            on = (li == cur_i)
            f.put(buf, r, 111, "▸" if on else " ", "B" if on else "F")
            if on:
                # 当前行：按可用宽度折行（最多两行），逐字高亮跟着走
                lines = self.wrap(text, cols, max_rows=2)
                sung = app.lyrics.sung_count(ts, pos)
                idx = 0
                for line in lines:
                    cu = 113
                    for ch in line:
                        if sung >= 0:
                            f.put(buf, r, cu, ch, "B" if idx < sung else "F")
                        else:
                            f.put(buf, r, cu, ch, "B")
                        cu += 2 if is_wide(ch) else 1
                        idx += 1
                    r += 1
                    if r > 30:
                        break
                if tr and r <= 30:
                    f.put(buf, r, 113, self.fit(tr, cols), "F")
                    r += 1
            else:
                f.put(buf, r, 113, self.fit(text, cols),
                      "M" if abs(li - cur_i) <= 1 else "F")
                r += 1
            if r > 30:
                break

    # ---------------- 均衡器 ----------------
    def _eq_hit(self, mx, my):
        """鼠标落在哪个频段上"""
        if not (EQ_TOP * CH - 24 <= my <= (EQ_BOT + 2) * CH):
            return None
        best, bd = None, 1e9
        for i in range(10):
            cx = (EQ_COL0 + i * EQ_STEP) * CW + CW // 2
            d = abs(mx - cx)
            if d < bd:
                best, bd = i, d
        if best is not None and bd <= (EQ_STEP * CW) // 2:
            return best
        return None

    def _eq_value(self, my):
        top = EQ_TOP * CH + CH // 2
        mid = EQ_MID * CH + CH // 2
        span = float(mid - top) or 1.0
        return max(-GAIN_MAX, min(GAIN_MAX, (mid - my) / span * GAIN_MAX))

    def _eq_row(self, db):
        return EQ_MID - int(round(max(-GAIN_MAX, min(GAIN_MAX, db)) / GAIN_MAX
                                * (EQ_MID - EQ_TOP)))

    def _draw_eq(self, buf, f):
        app = self.app
        r0, c0, r1, c1 = EQ_BOX
        # 不透明面板：先把底下那层内容清干净，否则频谱会从缝里透出来
        f.clear(buf, r0, c0, r1 + 1, c1 + 1)
        buf[r0 * CH:(r1 + 1) * CH, c0 * CW:(c1 + 1) * CW] = 10
        f.box(buf, r0, c0, r1, c1, "B")
        f.put(buf, r0 + 1, c0 + 3, "十段均衡器", "B")
        f.put(buf, r0 + 1, c0 + 15, "预设 " + (app.eq_preset or "自定义"), "M")
        if app.eq.preamp < 0.999:
            f.put(buf, r0 + 1, c0 + 30,
                  f"预衰减 {20 * np.log10(app.eq.preamp):+.0f}dB", "F")

        # 右上角关闭叉（可点，和封面放大页一个样子）
        close_hot = self.hot(*EQ_CLOSE_RECT)
        f.put(buf, r0 + 1, EQ_CLOSE_RECT[0] // CW, "[ × ]", "B" if close_hot else "M")
        if close_hot:
            self.set_glow(r0 + 1, EQ_CLOSE_RECT[0] // CW,
                          r0 + 1, EQ_CLOSE_RECT[0] // CW + 4)

        # 0dB 基准线
        f.hline(buf, EQ_MID, c0 + 2, c1 - 2, "D")
        f.put(buf, EQ_MID, c0 + 3, "0dB", "D")

        for i in range(10):
            col = EQ_COL0 + i * EQ_STEP
            v = app.eq.gains[i]
            row = self._eq_row(v)
            sel = (i == self.eq_sel)
            for r in range(EQ_TOP, EQ_BOT + 1):
                if r == row:
                    f.put(buf, r, col, "█", "B" if sel else "M")
                elif v > 0 and row <= r <= EQ_MID:
                    f.put(buf, r, col, "│", "M")
                elif v < 0 and EQ_MID <= r <= row:
                    f.put(buf, r, col, "│", "M")
                elif r == EQ_MID:
                    f.put(buf, r, col, "┼", "B" if sel else "D")
                else:
                    f.put(buf, r, col, "│", "D")
            f.put(buf, EQ_TOP - 2, col - 2, f"{v:+.0f}", "B" if sel else "M")
            f.put(buf, EQ_BOT + 1, col - 2, BAND_LABELS[i], "B" if sel else "F")

        # 预设：5 个固定曲线 + 1 个「自定义」（存你手动调的那套）
        names = list(PRESETS) + ["自定义"]
        f.put(buf, EQ_PRESET_ROW, c0 + 4, "预设", "F")
        for k, nm in enumerate(names):
            cur = (app.eq_preset or "自定义") == nm
            pc = c0 + 10 + k * 12
            ph = self.hot(pc * CW, EQ_PRESET_ROW * CH,
                          (pc + 12) * CW, (EQ_PRESET_ROW + 1) * CH - 1)
            f.put(buf, EQ_PRESET_ROW, pc, f"{k + 1} {nm}", "B" if cur else "M")
            if ph:
                self.set_glow(EQ_PRESET_ROW, pc, EQ_PRESET_ROW, pc + 10)
        f.put(buf, EQ_PRESET_ROW + 1, c0 + 4,
              "拖推杆或 ←→ 选频段、↑↓ 调增益（±12dB）· 1-6 预设 · 0 归零", "F")

    def _eq_key(self, k):
        app = self.app
        if k in (pygame.K_ESCAPE, pygame.K_e, pygame.K_RETURN):
            self.eq_view = False
            return True
        if k == pygame.K_LEFT:
            self.eq_sel = (self.eq_sel - 1) % 10
        elif k == pygame.K_RIGHT:
            self.eq_sel = (self.eq_sel + 1) % 10
        elif k == pygame.K_UP:
            app.eq.set_band(self.eq_sel, app.eq.gains[self.eq_sel] + 1)
            self._save_custom()
        elif k == pygame.K_DOWN:
            app.eq.set_band(self.eq_sel, app.eq.gains[self.eq_sel] - 1)
            self._save_custom()
        elif k == pygame.K_0:
            app.eq.set_gains([0.0] * 10)
            app.eq_preset = "平直"
        elif pygame.K_1 <= k <= pygame.K_6:
            self._apply_preset(k - pygame.K_1)
        return True

    # ---------------- 均衡器预设 ----------------
    @staticmethod
    def preset_names():
        return list(PRESETS) + ["自定义"]

    def _save_custom(self):
        """手动调过就自动记成「自定义」预设，下次一键回来"""
        app = self.app
        app.eq_preset = "自定义"
        app.eq_custom = list(app.eq.gains)

    def _apply_preset(self, k):
        app = self.app
        names = self.preset_names()
        if not (0 <= k < len(names)):
            return
        name = names[k]
        if name == "自定义":
            if app.eq_custom:
                app.eq.set_gains(app.eq_custom)
                app.eq_preset = "自定义"
                app.notify("已载入自定义预设", 1.6)
            else:
                app.notify("还没有自定义预设：拖一下推子就会自动存", 2.2)
            return
        app.eq.set_gains(PRESETS[name])
        app.eq_preset = name
        app.notify(f"均衡预设：{name}", 1.6)

    # ---------------- 队列 ----------------
    Q_ROWS = 12
    Q_BOX = (8, 46, 122)        # r0, c0, c1

    def _draw_queue(self, buf, f):
        """队列视图：接下来要播什么（点哪一首就跳到哪一首）"""
        q = self.app.queue
        if q is None:
            return
        rows = self.Q_ROWS
        r0, c0, c1 = self.Q_BOX
        r1 = r0 + rows + 3
        buf[r0 * CH:r1 * CH, c0 * CW:c1 * CW] = (
            buf[r0 * CH:r1 * CH, c0 * CW:c1 * CW] * 0.15).astype(np.uint8)
        f.box(buf, r0, c0, r1, c1, "B")
        f.put(buf, r0 + 1, c0 + 3, f"接下来（共 {len(q)} 首 · 循环 {q.loop_label()}）", "B")
        f.put(buf, r0 + 1, c1 - 14, "点击跳转 · Q 或 ESC 关闭", "F")
        hot_row = self._queue_hit(*self.app.mouse)
        for i in range(rows):
            nxt = q.peek(i + 1)
            if nxt is None:
                break
            s = q.songs[nxt]
            r = r0 + 3 + i
            on = (hot_row == i)
            if on:
                f.put(buf, r, c0 + 1, "▸", "B")
                self.set_glow(r, c0 + 1, r, c1 - 2)
            f.put(buf, r, c0 + 2, f"{i + 1:02d}", "B" if on else "F")
            f.put(buf, r, c0 + 6, s["name"][:26], "B" if on else "M")
            f.put(buf, r, c0 + 36, s["artist"][:16], "M" if on else "F")
            f.put(buf, r, c0 + 56, fmt_time(s.get("dur", 0)), "D")

    def _queue_hit(self, mx, my):
        """队列面板里鼠标在第几行（从 0 开始），不在面板里返回 None"""
        if not self.qview or self.app.queue is None:
            return None
        r0, c0, c1 = self.Q_BOX
        y0 = (r0 + 3) * CH
        if not (c0 * CW <= mx <= c1 * CW and y0 <= my < y0 + self.Q_ROWS * CH):
            return None
        return int((my - y0) // CH)

    def _queue_click(self, mx, my):
        """点队列里的第 i 行 → 跳到那一首"""
        i = self._queue_hit(mx, my)
        if i is None:
            return False
        q = self.app.queue
        if q.peek(i + 1) is None:
            return False
        q.step(i + 1)
        self.qview = False
        self.app.load_async()
        return True

    def _bottom(self, buf, dur):
        f = self.frame
        app = self.app
        p = app.player

        # 信息栏
        f.hline(buf, 33, 1, W - 2, "D")
        f.clear(buf, 34, 1, 34, W - 2)
        sg = app.song or {}
        q = app.queue
        f.put(buf, 34, 2, "来源", "F")
        f.put(buf, 34, 7, self.fit(sg.get("name") or "-", 18), "M")
        f.put(buf, 34, 26, "44.1K / 16BIT / 立体声", "F")
        if q is not None:
            nxt = q.peek(1)
            if nxt is not None and 0 <= nxt < len(q.songs):
                f.put(buf, 34, 52, "下一首", "F")
                # 歌名可能很长：给固定窗口，超出就滚动
                self.marquee(buf, 34, 59, q.songs[nxt]["name"], 31, "M", speed=5.0)
            f.put(buf, 34, 92, f"循环 {q.loop_label()} · 随机 " + ("开" if q.shuffle else "关"), "F")
            sl = app.sleep_left()
            if sl:
                f.put(buf, 34, 118, f"睡眠 {sl}", "M")
        f.hline(buf, 35, 1, W - 2, "D")

        # 推子（含标签、分组）
        widgets.draw_faders(buf, f, app.values, self.drag)

        # 提示
        f.clear(buf, 47, 1, 47, W - 2)
        f.put(buf, 47, 2, "拖波形=进度 · B 波形 · E 均衡器 · Q 队列 · R 随机 · T 睡眠 · "
                          "[ ] 歌词偏移 · 视觉推子只影响本页", "F")

        # 状态栏（反显）
        self._status(buf)

    def _status(self, buf):
        f = self.frame
        app = self.app
        y0, y1 = 48 * CH, 49 * CH
        buf[y0:y1, CW:IW - CW] = 92
        self._scratch[:] = 0
        f.put(self._scratch, 48, 2, "就绪", "B")
        f.put(self._scratch, 48, 8, f"处理器 {int(app.fps)}fps", "B")
        f.put(self._scratch, 48, 26, "输出 44.1K", "B")
        f.put(self._scratch, 48, 40, "解码 FLAC", "B")
        if app.queue is not None:
            f.put(self._scratch, 48, 56, f"曲目 {app.queue.pos + 1}/{len(app.queue)}", "B")
        f.put(self._scratch, 48, 116, "终端电台 v1.0.3", "B")
        m = self._scratch[y0:y1, :] > 0
        sub = buf[y0:y1, :]
        sub[m] = 0

    # ---------------- 交互 ----------------
    def handle_key(self, k):
        app = self.app
        p = app.player
        if self.eq_view:
            return self._eq_key(k)
        if k == pygame.K_e:
            self.eq_view = True
            self.qview = False
            return True
        if self.qview and k == pygame.K_ESCAPE:
            self.qview = False
            return True
        if k == pygame.K_ESCAPE:
            p.pause()
            app.back()
        elif k == pygame.K_SPACE:
            p.toggle()
        elif k in (pygame.K_b, pygame.K_TAB):
            self.wv.mode = "follow" if self.wv.mode == "overview" else "overview"
        elif k == pygame.K_r:
            if app.queue is not None:
                app.queue.set_shuffle(not app.queue.shuffle)
                app.prefetch.warm(app.queue, offsets=(1, 2, 3))
        elif k == pygame.K_l:
            if app.queue is not None:
                app.notify("循环：" + app.queue.cycle_loop(), 1.5)
        elif k == pygame.K_f:
            app.toggle_like(app.song)
        elif k == pygame.K_q:
            self.qview = not self.qview
        elif k == pygame.K_LEFTBRACKET:          # 歌词提前
            app.lyric_offset = min(5.0, round(app.lyric_offset + 0.1, 2))
            app.notify(f"歌词偏移 {app.lyric_offset:+.1f}s", 1.2)
        elif k == pygame.K_RIGHTBRACKET:         # 歌词延后
            app.lyric_offset = max(-5.0, round(app.lyric_offset - 0.1, 2))
            app.notify(f"歌词偏移 {app.lyric_offset:+.1f}s", 1.2)
        elif k == pygame.K_BACKSLASH:            # 归零
            app.lyric_offset = 0.0
            app.notify("歌词偏移已归零", 1.2)
        elif k == pygame.K_t:
            app.cycle_sleep()
        elif k == pygame.K_LEFT:
            app.step_song(-1)
        elif k == pygame.K_RIGHT:
            app.step_song(1)
        else:
            return False
        return True

    def handle_mouse_down(self, mx, my):
        app = self.app
        p = app.player
        if self.eq_view:
            # 右上角关闭叉
            if self._in_rect(mx, my, EQ_CLOSE_RECT):
                self.eq_view = False
                return True
            i = self._eq_hit(mx, my)
            if i is not None:
                self.eq_sel = i
                self.eq_drag = i
                app.eq.set_band(i, self._eq_value(my))
                self._save_custom()
            elif not (EQ_BOX[1] * CW <= mx <= EQ_BOX[3] * CW and
                      EQ_BOX[0] * CH <= my <= EQ_BOX[2] * CH):
                self.eq_view = False
            else:
                # 面板底部的预设行（5 个固定 + 自定义）
                for k in range(len(self.preset_names())):
                    c = (EQ_BOX[1] + 10 + k * 12) * CW
                    if c <= mx <= c + 12 * CW and \
                            EQ_PRESET_ROW * CH <= my <= (EQ_PRESET_ROW + 1) * CH:
                        self._apply_preset(k)
                        break
            return True
        if self.qview:
            # 点队列里的歌就跳过去；点面板外关闭
            if self._queue_click(mx, my):
                return True
            self.qview = False
            return True
        if widgets.hit_rect(mx, my, BTN_BACK):
            p.pause()
            app.back()
            return True
        # 顶栏三个按键：随机 / EQ / 波形模式
        if self._in_rect(mx, my, RAND_RECT):
            if app.queue is not None:
                app.queue.set_shuffle(not app.queue.shuffle)
                app.prefetch.warm(app.queue, offsets=(1, 2, 3))
            return True
        if self._in_rect(mx, my, EQ_RECT):
            self.eq_view = not self.eq_view
            self.qview = False
            return True
        if self._in_rect(mx, my, WV_RECT):
            self.wv.mode = "follow" if self.wv.mode == "overview" else "overview"
            return True
        if self._in_rect(mx, my, FAV_RECT):
            # 顶栏的「♥ 收藏」——以前只有键 F 能收藏，鼠标点没反应
            app.log_like((app.song or {}).get("id"), None, "btn-hit")
            app.toggle_like(app.song)
            return True
        tb = widgets.tape_button_hit(mx, my)
        if tb is not None:
            if tb == 0:
                app.step_song(-1)
            elif tb == 1:
                p.toggle()
            else:
                app.step_song(1)
            return True
        h = widgets.fader_hit(mx, my)
        if h is not None:
            self.drag = h
            app.values[h] = widgets.fader_value(my)
            self._apply()
            return True
        if CASS[0] <= mx <= CASS[1] and CASS[2] <= my <= CASS[3]:
            self.cass = [True, mx, p.position(), False]
            return True
        if WX0 <= mx <= WX1 and WY0 - 12 <= my <= WY1 + 4:
            self.scrub = [True, max(0.0, min(1.0, (mx - WX0) / float(WX1 - WX0)))]
            p.seek(self.scrub[1] * p.duration())
            return True
        return False

    def handle_mouse_move(self, mx, my):
        app = self.app
        p = app.player
        if self.eq_drag is not None:
            app.eq.set_band(self.eq_drag, self._eq_value(my))
            self._save_custom()
            return
        if self.eq_view:
            return
        if self.drag is not None:
            app.values[self.drag] = widgets.fader_value(my)
            self._apply()
        elif self.scrub[0]:
            self.scrub[1] = max(0.0, min(1.0, (mx - WX0) / float(WX1 - WX0)))
            p.seek(self.scrub[1] * p.duration())
        elif self.cass[0]:
            span = float(CASS[1] - CASS[0])
            delta = (mx - self.cass[1]) / span * p.duration() * 1.5
            if abs(mx - self.cass[1]) > 6 and not self.cass[3]:
                self.cass[3] = True
                # 真拖起来了才响（点一下只是暂停，不出声）
                p.set_mute(True)       # 音乐静音，不然会听到快速刷音频的怪声
                p.set_tape_fx(True, 1.0)
                self._cass_mx = mx
            if self.cass[3]:
                # 拖动速度决定音调：拖得越快越"尖"
                sp = abs(mx - getattr(self, "_cass_mx", mx))
                self._cass_mx = mx
                p.set_tape_fx(True, 1.0 + min(1.6, sp / 28.0))
            before = p.position()
            p.seek(max(0.0, min(p.duration(), self.cass[2] + delta)))
            self.phase += (p.position() - before) * 1.6

    def handle_mouse_up(self, mx, my):
        self.eq_drag = None
        if self.cass[0] and not self.cass[3]:
            self.app.player.toggle()
        if self.cass[3]:
            self.app.player.set_tape_fx(False)
            self.app.player.set_mute(False)
        self.cass[0] = False
        self.scrub[0] = False
        self.drag = None
        return True

    def handle_wheel(self, dy):
        if self.eq_view:
            app = self.app
            app.eq.set_band(self.eq_sel, app.eq.gains[self.eq_sel] + dy)
            self._save_custom()
            return True
        self.app.player.volume = max(0.0, min(1.0, self.app.values[0] + dy * 0.05))
        self.app.values[0] = self.app.player.volume
        return True

    @staticmethod
    def _in_rect(mx, my, rect):
        """rect = (x0, y0, x1, y1)，和 hot() 同一套坐标"""
        x0, y0, x1, y1 = rect
        return x0 <= mx <= x1 and y0 <= my <= y1

    def _tape_hot(self):
        from ..ui.widgets import tape_button_hit
        mx, my = self.app.mouse
        return tape_button_hit(mx, my)

    def _apply(self):
        p = self.app.player
        v = self.app.values
        p.volume = v[0]
        p.width = v[1]
        p.balance = v[2]
