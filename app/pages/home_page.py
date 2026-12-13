# -*- coding: utf-8 -*-
"""主界面：继续播放 + 最近播放 + 入口按钮"""
import threading
import time

import numpy as np
import pygame

from ..config import W, CW, CH, fmt_time
from ..covers import CoverCache
from .base import Page


def _log_search(kw, secs, n, err):
    """把每次搜索记一行，出问题能查（out/search.log）"""
    try:
        from ..paths import OUT
        import os as _os
        _os.makedirs(OUT, exist_ok=True)
        with open(_os.path.join(OUT, "search.log"), "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%m-%d %H:%M:%S')} kw={kw!r} "
                     f"{secs:.1f}s 结果={n} {err}\n")
    except Exception:
        pass

# 布局（行, 列）
COVER_BOX = (4, 3, 24, 43)      # 20 行 × 40 列 = 640×640，必须正方形
TITLE_ROW = 26
ARTIST_ROW = 27
POS_ROW = 28
BTN_CONT = (30, 3, 32, 30)      # 继续播放
BTN_OPEN = (21, 3, 3, 20)       # 空状态下的「打开歌单架」（行, 列, 行数, 列数）
SEARCH_BOX = (3, 58, 5, 156)    # 搜索框
RECENT_COL = 60
RECENT_HDR = 7                  # 「最近播放」标题行
RECENT_TOP = 9                  # 列表首行
RECENT_ROWS = 13
HELP_TOP = 26
ENTRY_ROW = 42

# 推荐卡片：(key, 标题, 副标题, (r0,c0,r1,c1), 提示)
CARDS = [
    ("daily", "每日推荐", "33 首/天", (34, 3, 37, 17), "3"),
    ("radar", "每日雷达", "20 歌单", (34, 19, 37, 33), "4"),
    ("heart", "心动模式", "选歌生成", (34, 35, 37, 49), "5"),
]


class HomePage(Page):
    name = "home"

    def __init__(self, app):
        super().__init__(app)
        self.covers = CoverCache(size=12)
        self.hover = None
        self.card_hover = None
        self.query = ''
        self.search_focus = False
        self.searching = False
        self.search_t0 = 0.0
        self.composing = ""      # 输入法正在拼的字
        self.zoom = False        # 封面放大浮层
        self._zoom_btn = None

    def enter(self, **kwargs):
        self.hover = None
        self.zoom = False
        self._ensure_cover(self.app.state.last)

    # ---------------- 封面 ----------------
    def _ensure_cover(self, item):
        if not item:
            return
        self.covers.get(item.get("sid"), item.get("cover", ""))

    def _big_cover(self, key, w, h):
        return self.covers.big(key, w, h)

    # ---------------- 推荐卡片 ----------------
    def _draw_cards(self, buf, f):
        for key, title, sub, (r0, c0, r1, c1), hint in CARDS:
            hot = (self.card_hover == key)
            f.hline(buf, r0, c0 + 1, c1 - 1, "M")
            f.hline(buf, r1, c0 + 1, c1 - 1, "M")
            f.vline(buf, c0, r0 + 1, r1 - 1, "M")
            f.vline(buf, c1, r0 + 1, r1 - 1, "M")
            f.put(buf, r0, c0, "┌", "M")
            f.put(buf, r0, c1, "┐", "M")
            f.put(buf, r1, c0, "└", "M")
            f.put(buf, r1, c1, "┘", "M")
            f.put(buf, r0 + 1, c0 + 2, title, "B")
            f.put(buf, r0 + 2, c0 + 2, sub, "M")
            if hot:
                self.set_glow(r0, c0, r1, c1)

    # ---------------- 绘制 ----------------
    def draw(self, buf, dt):
        f = self.frame
        app = self.app
        st = app.state

        f.put(buf, 1, 2, "终端电台", "B")
        f.put(buf, 1, 14, "· 主界面", "F")
        f.hline(buf, 2, 1, W - 2, "D")

        last = st.last
        r0, c0, r1, c1 = COVER_BOX

        if not last:
            self._draw_empty(buf, f)
        else:
            self._ensure_cover(last)
            tw, th = (c1 - c0) * CW, (r1 - r0) * CH
            big = self._big_cover(last.get("sid"), tw, th)
            if big is not None:
                buf[r0 * CH:r1 * CH, c0 * CW:c1 * CW] = (big * 0.78).astype(np.uint8)
            else:
                stt = self.covers.status(last.get("sid"))
                f.put(buf, (r0 + r1) // 2, c0 + 18, "载入中" if stt != "failed" else "无封面", "F")
            cov_hot = self.hot(c0 * CW, r0 * CH, c1 * CW, r1 * CH)
            f.box(buf, r0, c0, r1, c1, "B" if cov_hot else "M")
            if cov_hot:
                self.set_glow(r0, c0, r1, c1)

            f.put(buf, TITLE_ROW, c0, (last.get("name") or "-")[:18], "B")
            f.put(buf, ARTIST_ROW, c0, (last.get("artist") or "")[:18], "M")
            f.put(buf, POS_ROW, c0, "上次听到", "F")
            f.put(buf, POS_ROW, c0 + 11, fmt_time(last.get("pos", 0)), "M")

            br0, bc0, br1, bc1 = BTN_CONT
            self._button(buf, f, br0, bc0, br1 - br0, bc1 - bc0,
                         "> 继续播放（回车）", highlight=True,
                         hot=self.hot(bc0 * CW, br0 * CH,
                                      bc1 * CW, (br1 + 1) * CH - 1))

        # 推荐入口（三张卡片）
        self._draw_cards(buf, f)

        # 搜索框
        self._draw_search(buf, f, dt)

        # 最近播放
        f.vline(buf, 50, 4, 40, "F")
        f.put(buf, RECENT_HDR, RECENT_COL, "最近播放", "B")
        f.hline(buf, RECENT_HDR + 1, RECENT_COL, 156, "D")
        recent = st.recent
        if not recent:
            f.put(buf, RECENT_TOP, RECENT_COL + 1, "还没有播放记录", "F")
        for i, item in enumerate(recent[:RECENT_ROWS]):
            r = RECENT_TOP + i
            on = (self.hover == i)
            f.put(buf, r, RECENT_COL, ">" if on else " ", "B")
            f.put(buf, r, RECENT_COL + 2, f"{i + 1:02d}", "F")
            f.put(buf, r, RECENT_COL + 5, (item.get("name") or "")[:24],
                  "B" if on else "M")
            f.put(buf, r, RECENT_COL + 32, (item.get("artist") or "")[:14],
                  "M" if on else "F")
            f.put(buf, r, RECENT_COL + 50, fmt_time(item.get("dur", 0)), "D")
            if on:
                self.set_glow(r, RECENT_COL, r, 156)

        # 右下：快捷键（没有播放记录时往下让一行，别和「最近播放」标题打架）
        self._help_block(buf, f, HELP_TOP if last else 20)

        # 底部入口（鼠标悬停时点亮，和「继续播放」一个待遇）
        self._button(buf, f, ENTRY_ROW, 3, 3, 16, "[1] 歌单架",
                     hot=self._entry_hot(3, 16))
        self._button(buf, f, ENTRY_ROW, 22, 3, 16, "[2] 曲目列表",
                     hot=self._entry_hot(22, 16))
        self._button(buf, f, ENTRY_ROW, 41, 3, 16, "[6] 本地/离线",
                     hot=self._entry_hot(41, 16))
        self._button(buf, f, ENTRY_ROW, 60, 3, 12, "[X] 退出",
                     hot=self._entry_hot(60, 12))
        if not app.online:
            f.put(buf, 45, 3, "离线模式：网络接口不可用，本地文件与缓存照常播放"
                              f"（{app.offline_reason[:20]}）", "M")
        f.put(buf, 47, 3, "回车 继续播放   ↑↓ 选最近   6 本地/离线   ESC 退出", "F")

        # 封面放大浮层（点左上的封面打开）
        if self.zoom and last:
            from . import cover_zoom
            self._zoom_btn = cover_zoom.draw(
                buf, f, self, self.covers, last.get("sid"),
                last.get("cover", ""))

    def _entry_hot(self, c, cols):
        """底部入口的悬停判定（像素矩形要和点击热区一致）"""
        return self.hot(c * CW, ENTRY_ROW * CH,
                        (c + cols) * CW, (ENTRY_ROW + 3) * CH - 1)

    def _open_hot(self):
        """空状态「打开歌单架」的悬停判定"""
        r, c, rows, cols = BTN_OPEN
        return self.hot(c * CW, r * CH, (c + cols) * CW, (r + rows) * CH - 1)

    def _hit_open(self, mx, my):
        r, c, rows, cols = BTN_OPEN
        return (c * CW <= mx <= (c + cols) * CW and
                r * CH <= my <= (r + rows) * CH)

    def _draw_empty(self, buf, f):
        # 左：欢迎 + 引导
        f.box(buf, 6, 3, 10, 24, "F")
        f.put(buf, 8, 6, "终 端 电 台", "B")

        f.put(buf, 13, 3, "一个能听的终端。", "M")
        f.put(buf, 15, 3, "这里还没有播放记录。", "F")
        f.put(buf, 16, 3, "点下面的「歌单架」挑一个歌单，", "F")
        f.put(buf, 17, 3, "选歌之后它会记住你听到哪。", "F")
        self._button(buf, f, 21, 3, 3, 20, "> 打开歌单架", highlight=True,
                     hot=self._open_hot())

    def _help_block(self, buf, f, top):
        f.put(buf, top, 68, "操 作", "B")
        f.hline(buf, top + 1, 68, 150, "F")
        helps = [
            ("回车", "继续播放 / 进入"),
            ("方向键", "选择"),
            ("空格", "暂停 / 继续"),
            ("← →", "上一首 / 下一首"),
            ("B", "切换波形模式"),
            ("R", "随机播放"),
            ("F3", "诊断面板"),
            ("ESC", "返回上一层"),
        ]
        for i, (k, v) in enumerate(helps):
            f.put(buf, top + 2 + i, 68, k, "B")
            f.put(buf, top + 2 + i, 78, v, "F")

    def _button(self, buf, f, r, c, rows, cols, label, highlight=False, hot=False):
        # 所有按键同一亮度：边框 M、文字 B；悬停只加辉光，不再改亮度
        key = "M"
        f.put(buf, r, c, "┌" + "─" * (cols - 2) + "┐", key)
        f.put(buf, r + rows - 1, c, "└" + "─" * (cols - 2) + "┘", key)
        for rr in range(r + 1, r + rows - 1):
            f.put(buf, rr, c, "│", key)
            f.put(buf, rr, c + cols - 1, "│", key)
        f.put(buf, r + rows // 2, c + 2, label, "B")
        if hot:
            self.set_glow(r, c, r + rows - 1, c + cols - 1)

    # ---------------- 交互 ----------------
    def handle_key(self, k):
        app = self.app
        st = app.state
        # 封面放大浮层打开时吃掉所有按键，任意键关闭
        if self.zoom:
            self.zoom = False
            return True
        # 搜索框优先处理
        if self.search_focus:
            if k == pygame.K_BACKSPACE:
                self.query = self.query[:-1]
                return True
            if k == pygame.K_RETURN:
                self._run_search()
                return True
            if k == pygame.K_ESCAPE:
                self.search_focus = False
                app.set_ime(False)
                self.query = ""
                return True
            # 其余按键全部吃掉：不然想输「1」会触发歌单架快捷键
            return True
        if k == pygame.K_SLASH or k == pygame.K_2:
            self.search_focus = True
            self._ime_focus()          # 只有搜索框需要输入法
            return True
        if k in (pygame.K_RETURN, pygame.K_SPACE):
            if st.last:
                self._resume(st.last)
            else:
                app.go("rack")
        elif k == pygame.K_1:
            app.go("rack")
        elif k == pygame.K_3:
            self._open_daily()
        elif k == pygame.K_4:
            self._open_radar()
        elif k == pygame.K_5:
            self._open_heart()
        elif k == pygame.K_6:
            app.go("local")
        elif k == pygame.K_DOWN:
            if st.recent:
                self.hover = min(len(st.recent) - 1, (self.hover or 0) + 1)
        elif k == pygame.K_UP:
            if st.recent:
                self.hover = max(0, (self.hover or 0) - 1)
        elif k == pygame.K_ESCAPE:
            app.confirm_exit = True
        else:
            return False
        return True

    def handle_mouse_move(self, mx, my):
        # 推荐卡片高亮
        self.card_hover = None
        for key, title, sub, (r0, c0, r1, c1), hint in CARDS:
            if c0 * CW <= mx <= c1 * CW and r0 * CH <= my <= r1 * CH:
                self.card_hover = key
                break
        if mx < RECENT_COL * CW:
            self.hover = None
            return
        row = (my // CH) - RECENT_TOP
        self.hover = row if 0 <= row < min(len(self.app.state.recent), RECENT_ROWS) else None

    def handle_mouse_down(self, mx, my):
        app = self.app
        st = app.state
        # 封面放大浮层：点哪都关
        if self.zoom:
            self.zoom = False
            return True
        # 搜索框
        r0, c0, r1, c1 = SEARCH_BOX
        if c0 * CW <= mx <= c1 * CW and r0 * CH <= my <= (r1 + 1) * CH:
            self.search_focus = True
            self._ime_focus()
            return True
        self.search_focus = False
        app.set_ime(False)
        # 左上封面：点开看大图
        r0, c0, r1, c1 = COVER_BOX
        if st.last and c0 * CW <= mx <= c1 * CW and r0 * CH <= my <= r1 * CH:
            self.zoom = True
            return True
        # 推荐卡片
        for key, title, sub, (r0, c0, r1, c1), hint in CARDS:
            if c0 * CW <= mx <= c1 * CW and r0 * CH <= my <= r1 * CH:
                if key == "daily":
                    self._open_daily()
                elif key == "radar":
                    self._open_radar()
                else:
                    self._open_heart()
                return True
        # 继续播放
        br0, bc0, br1, bc1 = BTN_CONT
        if bc0 * CW <= mx <= bc1 * CW and br0 * CH <= my <= (br1 + 1) * CH:
            if st.last:
                self._resume(st.last)
            else:
                app.go("rack")
            return True
        # 空状态下的「打开歌单架」
        if not st.last and self._hit_open(mx, my):
            app.go("rack")
            return True
        # 最近播放
        if mx >= RECENT_COL * CW:
            row = (my // CH) - RECENT_TOP
            if 0 <= row < min(len(st.recent), RECENT_ROWS):
                self._resume(st.recent[row])
                return True
        # 底部入口
        if ENTRY_ROW * CH <= my <= (ENTRY_ROW + 3) * CH:
            if 3 * CW <= mx <= 19 * CW:
                app.go("rack")
                return True
            if 22 * CW <= mx <= 38 * CW:
                if app.tracks:
                    app.go("list")
                else:
                    app.notify("先从歌单架选一个歌单", 2.5)
                return True
            if 41 * CW <= mx <= 57 * CW:
                app.go("local")
                return True
            if 60 * CW <= mx <= 72 * CW:
                app.confirm_exit = True
                return True
        return False

    # ---------------- 搜索框 ----------------
    def _ime_focus(self):
        """聚焦搜索框：打开输入法，并把输入法候选窗挪到搜索框下面

        SDL 只负责把输入法挂到窗口上，候选窗位置默认在窗口左上角附近，
        看着就像"没弹出输入法"。这里直接调 IMM32 把它摆到搜索框下方。
        """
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

            r0, c0, r1, c1 = SEARCH_BOX
            # 候选窗要的是「窗口像素」，不是虚拟画布像素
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

    def _draw_search(self, buf, f, dt):
        r0, c0, r1, c1 = SEARCH_BOX
        hov = self.hot(c0 * CW, r0 * CH, c1 * CW, (r1 + 1) * CH - 1)
        hot = self.search_focus or hov
        f.box(buf, r0, c0, r1, c1, "B" if hot else "M")
        f.put(buf, r0 + 1, c0 + 2, "搜索", "F")

        if self.query:
            shown = self.query[-(c1 - c0 - 12):]
            f.put(buf, r0 + 1, c0 + 7, shown, "B")
            end_c = c0 + 7 + f.text_width(shown)
        elif hot:
            end_c = c0 + 7
        else:
            f.put(buf, r0 + 1, c0 + 7, "输入歌名，回车搜索", "F")
            end_c = c0 + 7

        # 输入法组合中的拼音：画在框里，系统候选窗不弹也能看见自己打了什么
        if hot and self.composing:
            comp = self.composing[:14]
            f.put(buf, r0 + 1, end_c + 1, comp, "D")
            end_c += 1 + f.text_width(comp)

        # 光标闪烁
        if hot and int(time.time() * 2) % 2 == 0:
            f.put(buf, r0 + 1, end_c, "▌", "B")

        if self.searching:
            # 兜底：万一接口卡死，10 秒后放开搜索框，别一直挂在「搜索中」
            if self.search_t0 and time.time() - self.search_t0 > 10:
                self.searching = False
                self.search_focus = False
                self.app.set_ime(False)
                self.app.notify("搜索超时，请再试一次", 3)
            else:
                f.put(buf, r0 + 1, c1 - 8, "搜索中", "F")

        if hot:
            self.set_glow(r0, c0, r1, c1)

    def _run_search(self):
        kw = self.query.strip()
        if not kw or self.searching:
            return
        app = self.app
        self.searching = True
        self.search_t0 = time.time()

        def worker():
            t0 = time.time()
            try:
                from ..ncm import search
                songs, artists, total = search(kw, 40, 0)
                _log_search(kw, time.time() - t0, len(songs), "")
                if songs:
                    app.tracks = songs
                    app.track_name = f"搜索 {kw}"
                    app.playlist_id = None
                    app.search_kw = kw
                    app.search_offset = len(songs)
                    app.search_total = total or len(songs)
                    app.search_artists = list(artists or [])
                    app.post(lambda: app.go("list", artists=artists))
                else:
                    app.notify(f"没有找到「{kw}」", 3)
            except Exception as e:
                _log_search(kw, time.time() - t0, 0, repr(e))
                app.log_exc()
                app.notify("搜索失败", 3)
            finally:
                self.searching = False
                self.search_focus = False
                # SDL 只能在主线程碰，这里必须投递回主线程
                app.post(lambda: app.set_ime(False))

        threading.Thread(target=worker, daemon=True).start()

    def handle_text(self, text):
        if not self.search_focus:
            return False
        self.composing = ""
        if len(self.query) < 28:
            self.query += text
        return True

    def handle_editing(self, text):
        """输入法组合中的拼音：直接显示在搜索框里，不依赖系统候选窗"""
        if not self.search_focus:
            return False
        self.composing = text or ""
        return True

    # ---------------- 推荐入口 ----------------
    def _open_daily(self):
        app = self.app
        if app.busy:
            return
        app.busy = "拉取每日推荐…"

        def worker():
            try:
                from ..ncm import daily
                songs = daily()
                if not songs:
                    app.notify("每日推荐取不到（可能需要重新登录）", 3)
                    return
                app.tracks = songs
                app.track_name = "每日推荐"
                app.playlist_id = None
                app.post(lambda: app.go("list"))
            except Exception:
                app.log_exc()
                app.notify("拉取失败", 3)
            finally:
                app.busy = None

        threading.Thread(target=worker, daemon=True).start()

    def _open_radar(self):
        app = self.app
        app.go("rack", source="radar")

    def _open_heart(self):
        app = self.app
        # 先挑一首当种子：有当前列表就用当前列表，否则拉每日推荐
        if app.tracks:
            app.go("list", pick=True)
            return
        app.busy = "准备候选歌曲…"

        def worker():
            try:
                from ..ncm import daily
                songs = daily()
                if not songs:
                    app.notify("取不到候选歌曲", 3)
                    return
                app.tracks = songs
                app.track_name = "选一首当种子"
                app.playlist_id = None
                app.post(lambda: app.go("list", pick=True))
            except Exception:
                app.log_exc()
            finally:
                app.busy = None

        threading.Thread(target=worker, daemon=True).start()

    def _resume(self, item):
        """恢复上次播放（含本地文件、离线缓存）——逻辑统一放在 App 里"""
        self.app.resume_item(item)
