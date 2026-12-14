# -*- coding: utf-8 -*-
"""选歌页：左侧详情（可点击）+ 右侧列表（可含「歌手」区块）"""
import threading

import numpy as np
import pygame

from ..config import W, CW, CH, LIST_COLS, LIST_TOP, LIST_ROWS, fmt_time
from ..covers import CoverCache
from ..ui import widgets
from .base import Page

COVER_CACHE = 40
COVER_BOX = (7, 2, 27, 42)      # 行, 列, 行, 列（20 行 × 40 列 = 640×640）
TITLE_ROW = 28
ARTIST_ROW = 29
ALBUM_ROW = 30
EXTRA_ROW = 32
ZOOM_PX = 1024                  # 放大展示的边长（原尺寸）


class ListPage(Page):
    name = "list"

    def __init__(self, app):
        super().__init__(app)
        self.sel = 0
        self.start = 0
        self.covers = CoverCache(size=COVER_CACHE)
        self.artists = []       # 搜索命中的歌手（最多 3 个）
        self.pick = False       # 心动模式的选种子模式
        self.input_mode = False  # 页内搜索框是否展开
        self.query = ""
        self.composing = ""
        self.hover = None       # 鼠标悬停的歌曲在 tracks 里的下标
        self.zoom = False       # 封面放大展示
        self._click = (-1, 0.0)  # 上次点击（行, 时间）用于识别双击
        self.preview = None      # 悬停预览的歌曲下标（粘住，移开不丢）
        self.hover_row = None    # 光标当前所在显示行（只用于画标记）
        self.picker = None       # 多歌手选择框
        self.picker_sel = 0
        self._zoom_btn = None
        self.history = []        # 页内跳转历史（歌手 → 专辑 → 搜索）
        self.loading_more = False
        self.album_id = None

    def enter(self, **kwargs):
        self.pick = bool(kwargs.get("pick"))
        self.input_mode = False
        self.composing = ""
        artists = kwargs.get("artists")
        if artists is None:
            single = kwargs.get("artist")
            artists = [single] if single else []
        self.artists = list(artists or [])[:3]
        if not kwargs.get("resume"):
            self.sel = 0
            self.start = 0
            self.zoom = False
            self.history = []
            self.album_id = kwargs.get("album_id")
            self._refresh_context()
        self.hover = None

    # ---------------- 行模型 ----------------
    def _refresh_context(self):
        """判断这页是「全网搜索结果」还是「一个歌单/专辑/歌手列表」

        搜索结果的列表再搜就是搜全网；歌单里的列表再搜只在本列表里过滤。
        """
        app = self.app
        self.local_filter = not bool(getattr(app, "search_kw", ""))
        self.base_tracks = list(app.tracks or []) if self.local_filter else None
        self.base_title = app.track_name

    def _filter_local(self, kw):
        """在本地列表里按 歌名/歌手/专辑 过滤（不联网）"""
        app = self.app
        kw = (kw or "").strip()
        self._close_input()
        base = self.base_tracks or []
        if not kw:
            app.tracks = list(base)
            app.track_name = self.base_title
            self.sel = 0
            self.start = 0
            self.hover_row = None
            app.notify("已恢复整个列表", 1.8)
            return
        q = kw.lower()
        hits = [s for s in base
                if q in (s.get("name") or "").lower()
                or q in (s.get("artist") or "").lower()
                or q in (s.get("album") or "").lower()]
        app.tracks = hits
        app.track_name = f"{self.base_title} · {kw}"
        self.sel = 0
        self.start = 0
        self.zoom = False
        self.hover_row = None
        app.notify(f"本列表匹配 {len(hits)} 首" if hits
                   else f"本列表里没有「{kw}」", 2.5)

    def _row_frame(self, buf, r):
        """给悬停的整行套一个细线方框（像素级画，不占字符格、不碰文字）

        列表里「歌名 / 歌手 / 时长」隔得远，只有个小箭头容易看串行，
        所以整行框起来，一眼就能对上。
        """
        y0, y1 = r * CH + 2, (r + 1) * CH - 2
        x0, x1 = (LIST_COLS - 3) * CW + 8, 157 * CW
        v = 64
        buf[y0:y0 + 2, x0:x1] = v          # 上
        buf[y1 - 2:y1, x0:x1] = v          # 下
        buf[y0:y1, x0:x0 + 2] = v          # 左
        buf[y0:y1, x1 - 2:x1] = v          # 右

    def _disp(self):
        """显示行：('hdr', 文字) / ('artist', 歌手) / ('song', 曲目下标) / ('more', 剩余数)"""
        rows = []
        tracks = self.app.tracks
        if self.artists:
            rows.append(("hdr", "歌手"))
            for a in self.artists:
                rows.append(("artist", a))
            if tracks:
                rows.append(("hdr", "歌曲"))
        for i in range(len(tracks)):
            rows.append(("song", i))
        left = self._search_left()
        if left > 0:
            rows.append(("more", left))
        return rows

    def _search_left(self):
        """搜索结果还剩多少首没加载（非搜索来源返回 0）"""
        app = self.app
        if not getattr(app, "search_kw", ""):
            return 0
        total = int(getattr(app, "search_total", 0) or 0)
        return max(0, total - len(app.tracks))

    @staticmethod
    def _selectable(disp):
        return [i for i, r in enumerate(disp) if r[0] != "hdr"]

    def _move(self, delta):
        self.preview = None          # 键盘/滚轮接管后，详情回到跟随选中
        disp = self._disp()
        sel = self._selectable(disp)
        if not sel:
            return
        cur = self.sel if self.sel in sel else sel[0]
        i = sel.index(cur)
        self.sel = sel[max(0, min(len(sel) - 1, i + delta))]

    def _item(self, idx=None):
        disp = self._disp()
        i = self.sel if idx is None else idx
        return disp[i] if 0 <= i < len(disp) else (None, None)

    def _detail_song(self):
        """左侧详情：悬停预览优先（粘住），否则跟着选中项"""
        tracks = self.app.tracks
        if self.preview is not None and 0 <= self.preview < len(tracks):
            return tracks[self.preview]
        kind, val = self._item()
        if kind == "song" and 0 <= val < len(tracks):
            return tracks[val]
        return tracks[0] if tracks else None

    # ---------------- 绘制 ----------------
    def draw(self, buf, dt):
        f = self.frame
        app = self.app
        disp = self._disp()
        tracks = app.tracks

        f.put(buf, 1, 2, "终端电台", "B")
        from ..ui import widgets
        widgets.text_btn(buf, f, 1, 14, "[<< 磁带架]",
                         hot=self.hot(14 * CW, 1 * CH, 26 * CW, 2 * CH - 1))
        if self.input_mode:
            self._draw_search_input(buf, f)
        else:
            self._draw_search_bar(buf, f)
        f.put(buf, 1, 100, f"共 {len(tracks)} 首", "F")
        if tracks:
            idx = self._song_index_of_sel()
            f.put(buf, 1, 130, f"{idx + 1:02d} / {len(tracks)}", "F")
        f.hline(buf, 2, 1, W - 2, "D")

        # 左侧详情
        song = self._detail_song()
        r0, c0, r1, c1 = COVER_BOX
        if song is not None:
            key = str(song["id"])
            self.covers.get(key, song.get("cover", ""))
            tw, th = (c1 - c0) * CW, (r1 - r0) * CH
            big = self.covers.big(key, tw, th)
            if big is not None:
                buf[r0 * CH:r1 * CH, c0 * CW:c1 * CW] = (big * 0.78).astype(np.uint8)
            else:
                f.put(buf, (r0 + r1) // 2, c0 + 18, "载入中", "F")
            cov_hot = self.hot(c0 * CW, r0 * CH, c1 * CW, r1 * CH)
            f.box(buf, r0, c0, r1, c1, "B" if cov_hot else "M")
            if cov_hot:
                self.set_glow(r0, c0, r1, c1)

            from ..ui import widgets
            tn = song["name"][:18]
            tw2 = f.text_width(tn)
            # 标题常驻显示；鼠标停上去才点亮（之前只在悬停时画，平时整行是空的）
            hot_t = self.hot(c0 * CW, TITLE_ROW * CH,
                             (c0 + tw2) * CW, (TITLE_ROW + 1) * CH - 1)
            f.put(buf, TITLE_ROW, c0, tn, "B" if hot_t else "M")
            if hot_t:
                widgets.fill_empty(buf, TITLE_ROW, c0, TITLE_ROW, c0 + tw2 - 1, 66)
                self.set_glow(TITLE_ROW, c0, TITLE_ROW, c0 + tw2 - 1)
            # 歌手名逐个绘制，各自可点，同样常驻显示
            names = song.get("artistNames") or (
                [song["artist"]] if song.get("artist") else [])
            self._artist_spans = []
            cu = c0
            limit = c0 + 30
            for i, nm in enumerate(names[:4]):
                t2 = nm[:12]
                w2 = f.text_width(t2)
                if cu + w2 > limit:
                    break
                hot_a = self.hot(cu * CW, ARTIST_ROW * CH,
                                 (cu + w2) * CW, (ARTIST_ROW + 1) * CH - 1)
                f.put(buf, ARTIST_ROW, cu, t2, "B" if hot_a else "M")
                if hot_a:
                    widgets.fill_empty(buf, ARTIST_ROW, cu, ARTIST_ROW,
                                   cu + w2 - 1, 66)
                    self.set_glow(ARTIST_ROW, cu, ARTIST_ROW, cu + w2 - 1)
                self._artist_spans.append((cu, cu + w2, i))
                cu += w2
                if i < len(names) - 1:
                    f.put(buf, ARTIST_ROW, cu, " / ", "D")
                    cu += 3
            f.put(buf, ARTIST_ROW, cu + 1, "›", "B")
            album = (song.get("album") or "").strip()
            if album:
                at = album[:14]
                aw = f.text_width(at)
                ah = self.hot(c0 * CW, ALBUM_ROW * CH,
                              (c0 + aw) * CW, (ALBUM_ROW + 1) * CH - 1)
                f.put(buf, ALBUM_ROW, c0, at, "M" if ah else "F")
                f.put(buf, ALBUM_ROW, c0 + aw, " ›", "M" if ah else "F")
                if ah:
                    widgets.fill_empty(buf, ALBUM_ROW, c0, ALBUM_ROW, c0 + aw - 1, 66)
                    self.set_glow(ALBUM_ROW, c0, ALBUM_ROW, c0 + aw - 1)
                self._album_span = (c0, c0 + aw)
            else:
                self._album_span = None
            f.put(buf, EXTRA_ROW, c0, "FLAC 44.1K", "F")
            f.put(buf, EXTRA_ROW, c0 + 15, fmt_time(song.get("dur", 0)), "F")
            f.put(buf, EXTRA_ROW + 1, c0, "点封面放大 · 点歌手看全部", "F")

        # 右侧列表
        if not disp:
            f.put(buf, LIST_TOP + 4, LIST_COLS, "没有曲目", "M")
            return

        total = len(disp)
        self.start = max(0, min(self.sel - LIST_ROWS // 2, max(0, total - LIST_ROWS)))
        for i in range(LIST_ROWS):
            di = self.start + i
            if di >= total:
                break
            kind, val = disp[di]
            r = LIST_TOP + i
            on = (di == self.sel)

            if kind == "hdr":
                f.put(buf, r, LIST_COLS - 2, "── " + val + " ──────────────", "F")
                continue

            # 鼠标停在这行：整行套个细线框，免得看串行
            if di == self.hover_row and not on:
                self._row_frame(buf, r)

            if kind == "more":
                hov = (self.hover_row == di and not on)
                f.put(buf, r, LIST_COLS - 2, ">" if on else ("▸" if hov else " "), "B")
                f.put(buf, r, LIST_COLS, "▾ 加载下一页", "B" if (on or hov) else "M")
                f.put(buf, r, LIST_COLS + 16, f"还剩 {val} 首",
                      "B" if (on or hov) else "F")
                f.put(buf, r, LIST_COLS + 30,
                      f"共 {getattr(app, 'search_total', 0)} 条结果",
                      "M" if hov else "F")
                if on or hov:
                    self.set_glow(r, LIST_COLS - 2, r, 156)
                continue

            if kind == "artist":
                # 歌手行也按歌曲行那套来：▸ 标记 + 提亮 + 辉光
                hov = (self.hover_row == di and not on)
                if hov:
                    f.put(buf, r, LIST_COLS - 2, "▸", "M")
                    self.set_glow(r, LIST_COLS - 2, r, 156)
                else:
                    f.put(buf, r, LIST_COLS - 2, ">" if on else " ", "B")
                f.put(buf, r, LIST_COLS, "♪", "B" if on else ("M" if hov else "D"))
                f.put(buf, r, LIST_COLS + 3, val.get("name", "")[:18],
                      "B" if on else ("M" if hov else "M"))
                n = val.get("songSize") or 0
                if n:
                    f.put(buf, r, LIST_COLS + 40, f"{n} 首", "M" if (on or hov) else "F")
                f.put(buf, r, LIST_COLS + 56, "全部歌曲 →",
                      "B" if (on or hov) else "F")
                continue

            s = tracks[val]
            hov = (self.hover_row == di and not on)
            if hov:
                f.put(buf, r, LIST_COLS - 2, "▸", "M")
                self.set_glow(r, LIST_COLS - 2, r, 156)
            else:
                f.put(buf, r, LIST_COLS - 2, ">" if on else " ", "B")

            s = tracks[val]
            hov = (self.hover_row == di and not on)
            if hov:
                f.put(buf, r, LIST_COLS - 2, "▸", "M")
                self.set_glow(r, LIST_COLS - 2, r, 156)
            f.put(buf, r, LIST_COLS, f"{val + 1:02d}", "B" if on else "F")
            f.put(buf, r, LIST_COLS + 4, s["name"][:22],
                  "B" if on else ("M" if hov else "F"))
            f.put(buf, r, LIST_COLS + 58, s["artist"][:14], "M" if (on or hov) else "F")
            f.put(buf, r, LIST_COLS + 92, fmt_time(s.get("dur", 0)), "B" if on else "D")
            if self.app.is_liked(s):
                f.put(buf, r, LIST_COLS + 104, "♥", "M")

        f.hline(buf, 45, 1, W - 2, "D")
        f.put(buf, 46, 2, "方向键/滚轮 选择   双击/回车 播放   / 再搜一次   A 歌手   D 专辑   "
                          "F 收藏   N 下一页   ESC 返回", "F")

        # 封面放大展示
        if self.zoom and song is not None:
            self._draw_zoom(buf, f, song)

        # 多歌手选择框
        if self.picker:
            self._draw_picker(buf, f)

    def _draw_picker(self, buf, f):
        n = len(self.picker)
        r0 = 18
        c0, c1 = 62, 102
        r1 = r0 + n + 3
        buf[r0 * CH:r1 * CH, c0 * CW:c1 * CW] = (
            buf[r0 * CH:r1 * CH, c0 * CW:c1 * CW] * 0.18).astype(np.uint8)
        f.box(buf, r0, c0, r1, c1, "B")
        f.put(buf, r0 + 1, c0 + 3, "选择歌手", "B")
        for i, a in enumerate(self.picker):
            r = r0 + 3 + i
            on = (i == self.picker_sel)
            f.put(buf, r, c0 + 2, ">" if on else " ", "B")
            f.put(buf, r, c0 + 4, a["name"][:20], "B" if on else "M")
        f.put(buf, r0 + 3 + n, c0 + 3, "回车进入 · ESC 取消", "F")

    def _draw_zoom(self, buf, f, song):
        from . import cover_zoom
        self._zoom_btn = cover_zoom.draw(
            buf, f, self, self.covers, str(song["id"]),
            song.get("cover", ""), ZOOM_PX)

    # ---------------- 行/索引换算 ----------------
    def _song_index_of_sel(self):
        kind, val = self._item()
        return val if kind == "song" else 0

    def _activate(self, di):
        kind, val = self._item(di)
        if kind == "artist":
            self._goto_artist(val)
        elif kind == "song":
            self._play(val)
        elif kind == "more":
            self._load_more()

    # ---------------- 交互 ----------------
    def handle_key(self, k):
        if self.input_mode:
            if k == pygame.K_ESCAPE:
                self._close_input()
            elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self._start_search(self.query)
            elif k == pygame.K_BACKSPACE:
                self.query = self.query[:-1]
            elif k == pygame.K_s and (pygame.key.get_mods() & pygame.KMOD_CTRL):
                self._close_input()
            return True
        if self.picker:
            if k == pygame.K_DOWN:
                self.picker_sel = min(len(self.picker) - 1, self.picker_sel + 1)
            elif k == pygame.K_UP:
                self.picker_sel = max(0, self.picker_sel - 1)
            elif k in (pygame.K_RETURN, pygame.K_SPACE):
                a = self.picker[self.picker_sel]
                self.picker = None
                self._goto_artist(a)
            elif k == pygame.K_ESCAPE:
                self.picker = None
            return True
        if self.zoom:
            if k in (pygame.K_ESCAPE, pygame.K_RETURN, pygame.K_SPACE):
                self.zoom = False
                return True
            return True
        if k == pygame.K_ESCAPE:
            if not self._pop_history():
                self.app.back()
        elif k == pygame.K_DOWN:
            self._move(1)
        elif k == pygame.K_UP:
            self._move(-1)
        elif k == pygame.K_PAGEDOWN:
            self._move(LIST_ROWS)
        elif k == pygame.K_PAGEUP:
            self._move(-LIST_ROWS)
        elif k == pygame.K_HOME:
            self.sel = 0
        elif k == pygame.K_END:
            self.sel = max(0, len(self._disp()) - 1)
        elif k == pygame.K_a:
            self._artist_of_current()
        elif k == pygame.K_d:
            self._album_of_current()
        elif k == pygame.K_n:
            self._load_more()
        elif k == pygame.K_f:
            self.app.toggle_like(self._detail_song())
        elif k == pygame.K_SLASH:          # 就在本页再搜一次
            self._open_input()
        elif k in (pygame.K_RETURN, pygame.K_SPACE):
            self._activate(self.sel)
        else:
            return False
        return True

    def handle_text(self, text):
        if self.input_mode and text:
            self.query = (self.query + text)[:40]
            self.composing = ""
            return True
        return False

    def handle_editing(self, text):
        if self.input_mode:
            self.composing = text or ""
            return True
        return False

    def handle_wheel(self, dy):
        if not self._disp():
            return False
        self._move(-dy)
        return True

    def handle_mouse_move(self, mx, my):
        # 放大/选择框弹层期间，鼠标不穿透到后面的列表
        if self.zoom or self.picker:
            return
        # 只更新「预览」，不动选中——否则滚轮滚出来的行会被光标拽回去
        if mx < (LIST_COLS - 2) * CW:
            self.hover_row = None
            return
        row = (my // CH) - LIST_TOP
        if not (0 <= row < LIST_ROWS):
            self.hover_row = None
            return
        di = self.start + row
        disp = self._disp()
        if 0 <= di < len(disp) and disp[di][0] in ("song", "artist", "more"):
            self.hover_row = di
            if disp[di][0] == "song":
                self.preview = disp[di][1]
        else:
            self.hover_row = None

    def handle_mouse_down(self, mx, my):
        from ..ui.widgets import hit_rect
        # 常驻搜索栏：点框里就聚焦输入
        r0, c0, r1, c1 = self.SEARCH_BOX
        if (c0 * CW <= mx <= c1 * CW and r0 * CH <= my <= r1 * CH + CH):
            if not self.input_mode:
                self._open_input()
            return True
        if self.input_mode:
            self._close_input()
        if self.picker:
            # 点哪一行就选哪个歌手，点外面等于取消
            r0, c0, c1 = 18, 62, 102
            row = (my // CH) - (r0 + 3)
            if c0 * CW <= mx <= c1 * CW and 0 <= row < len(self.picker):
                a = self.picker[row]
                self.picker = None
                self._goto_artist(a)
            else:
                self.picker = None
            return True
        if self.zoom:
            self.zoom = False
            return True
        if hit_rect(mx, my, (14 * CW, 30 * CW, 1 * CH, 2 * CH)):
            self.app.back()
            return True

        # 左侧详情热区
        r0, c0, r1, c1 = COVER_BOX
        if c0 * CW <= mx <= c1 * CW:
            if r0 * CH <= my <= r1 * CH:
                if self._detail_song() is not None:
                    self.zoom = True
                return True
            if ARTIST_ROW * CH <= my <= (ARTIST_ROW + 1) * CH:
                col = mx // CW
                for a0, a1, idx in getattr(self, "_artist_spans", []):
                    if a0 <= col <= a1:
                        self._jump_artist_at(idx)
                        return True
                self._artist_of_current()      # 点空白处就退化成第一个
                return True
            if ALBUM_ROW * CH <= my <= (ALBUM_ROW + 1) * CH:
                span = getattr(self, "_album_span", None)
                if span and span[0] * CW <= mx <= (span[1] + 1) * CW:
                    self._goto_album(self._detail_song())
                    return True
                return False
            if TITLE_ROW * CH <= my <= (TITLE_ROW + 1) * CH:
                song = self._detail_song()
                if song is not None:
                    idx = self.app.tracks.index(song)
                    self._play(idx)
                return True

        # 列表
        if not ((LIST_COLS - 2) * CW <= mx <= 157 * CW):
            return False
        if not (LIST_TOP * CH <= my <= (LIST_TOP + LIST_ROWS) * CH):
            return False
        row = (my // CH) - LIST_TOP
        di = self.start + row
        disp = self._disp()
        if 0 <= di < len(disp) and disp[di][0] != "hdr":
            self.sel = di
            if self.dbl_click(di):
                self._activate(di)
            return True
        return False

    # ---------------- 动作 ----------------
    def _jump_artist_at(self, idx):
        """按「第几个署名」跳到对应歌手"""
        song = self._detail_song()
        if not song:
            return
        ids = song.get("artistIds") or []
        names = song.get("artistNames") or []
        if not (0 <= idx < len(ids)):
            self.app.notify("这首歌没有这个歌手的信息", 2)
            return
        nm = names[idx] if idx < len(names) else song.get("artist", "")
        self._goto_artist({"id": ids[idx], "name": nm})

    def _artist_of_current(self):
        """看「当前这首歌」的歌手；多歌手时弹出选择"""
        song = self._detail_song()
        if not song:
            return
        ids = song.get("artistIds") or []
        names = song.get("artistNames") or []
        if not ids:
            self.app.notify("这首歌没有歌手信息", 2)
            return
        if len(ids) == 1:
            self._jump_artist_at(0)
            return
        # 多个歌手：弹出选择框
        self.picker = [
            {"id": ids[i], "name": names[i] if i < len(names) else str(ids[i])}
            for i in range(min(len(ids), 5))
        ]
        self.picker_sel = 0

    def _goto_artist(self, artist):
        app = self.app
        aid = artist.get("id")
        if not aid:
            return
        app.busy = f"载入 {artist.get('name','')} 的歌曲…"
        self._push_history()

        def worker():
            try:
                from ..ncm import artist_songs
                songs = artist_songs(aid, 100)
                if songs:
                    app.tracks = songs
                    app.track_name = artist.get("name") or "歌手"
                    app.playlist_id = None
                    app.search_kw = ""
                    app.search_offset = 0
                    app.search_total = 0
                    app.post(self._after_artist_load)
                else:
                    app.notify("这个歌手没有拿到歌曲", 3)
            except Exception:
                app.log_exc()
            finally:
                app.busy = None

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- 页内跳转历史 ----------------
    SNAP_KEYS = ("track_name", "playlist_id", "search_kw",
                 "search_offset", "search_total", "album_id")

    def _push_history(self):
        app = self.app
        snap = {k: getattr(app, k, None) for k in self.SNAP_KEYS}
        snap["tracks"] = list(app.tracks or [])
        snap["artists"] = list(self.artists or [])
        snap["sel"] = self.sel
        snap["start"] = self.start
        snap["album_id"] = self.album_id
        if len(self.history) < 12:
            self.history.append(snap)

    def _pop_history(self):
        if not self.history:
            return False
        snap = self.history.pop()
        app = self.app
        app.tracks = snap.get("tracks") or []
        for k in self.SNAP_KEYS:
            setattr(app, k, snap.get(k))
        self.artists = list(snap.get("artists") or [])
        self.album_id = snap.get("album_id")
        self.sel = min(int(snap.get("sel") or 0), max(0, len(app.tracks) - 1))
        self.start = int(snap.get("start") or 0)
        self.preview = None
        self.hover_row = None
        return True

    # ---------------- 专辑 ----------------
    def _album_of_current(self):
        song = self._detail_song()
        if not song:
            return
        aid = song.get("albumId") or 0
        if not aid:
            self.app.notify("这首歌没有专辑信息", 2)
            return
        self._goto_album(song)

    def _goto_album(self, song):
        app = self.app
        if song is None or not song.get("albumId"):
            app.notify("这首歌没有专辑信息", 2)
            return
        if app.busy:
            return
        aid = song["albumId"]
        name = (song.get("album") or "专辑")[:16]
        app.busy = f"载入专辑《{name}》…"
        self._push_history()

        def worker():
            try:
                from ..ncm import album as ncm_album
                songs, al = ncm_album(aid)
                if songs:
                    app.tracks = songs
                    app.track_name = ((al or {}).get("name") or name)[:16]
                    app.playlist_id = None
                    app.search_kw = ""
                    app.search_offset = 0
                    app.search_total = 0
                    self.album_id = aid
                    app.post(self._after_album_load)
                else:
                    app.post(lambda: app.notify("专辑取不到（可能要会员）", 3))
                    app.post(self._pop_history)
            except Exception:
                app.log_exc()
                app.post(lambda: app.notify("专辑加载失败", 3))
            finally:
                app.busy = None

        threading.Thread(target=worker, daemon=True).start()

    def _after_album_load(self):
        self.artists = []
        self.sel = 0
        self.start = 0
        self.preview = None
        self.hover_row = None
        self._refresh_context()

    # ---------------- 搜索翻页 ----------------
    def _load_more(self):
        app = self.app
        left = self._search_left()
        if left <= 0:
            app.notify("已经是全部结果了", 2)
            return
        if self.loading_more or app.busy:
            return
        self.loading_more = True
        app.busy = "加载下一页…"
        kw = app.search_kw
        off = int(app.search_offset or len(app.tracks))

        def worker():
            try:
                from ..ncm import search as ncm_search
                songs, artists, total = ncm_search(kw, 40, off)
                if songs:
                    app.tracks = list(app.tracks) + songs
                    app.search_offset = off + len(songs)
                    app.search_total = int(total or app.search_total or 0)
                    if artists:
                        app.post(lambda a=artists: self._merge_artists(a))
                    app.post(lambda: app.notify(f"已加载 {len(songs)} 首", 1.6))
                else:
                    app.search_total = len(app.tracks)
                    app.post(lambda: app.notify("没有更多结果了", 2))
            except Exception:
                app.log_exc()
            finally:
                self.loading_more = False
                app.busy = None

        threading.Thread(target=worker, daemon=True).start()

    def _merge_artists(self, artists):
        have = {a.get("id") for a in self.artists}
        for a in artists:
            if a.get("id") not in have and len(self.artists) < 3:
                self.artists.append(a)

    def _after_artist_load(self):
        self.artists = []
        self.sel = 0
        self.start = 0
        self.hover = None
        self.preview = None
        self._refresh_context()

    # ---------------- 页内搜索（和主界面同一个位置/尺寸） ----------------
    SEARCH_BOX = (3, 58, 5, 156)     # r0, c0, r1, c1（常驻）

    def _open_input(self):
        app = self.app
        self.input_mode = True
        self.query = ""
        self.composing = ""
        self.ime_focus(self.SEARCH_BOX)     # 打开输入法 + 把候选窗摆到框下面

    def _close_input(self):
        self.input_mode = False
        self.composing = ""
        self.app.set_ime(False)

    def on_window_change(self):
        """切了铺满/小窗之后窗口是新的，输入法要重新挂上"""
        if self.input_mode:
            self.ime_focus(self.SEARCH_BOX)

    def _draw_search_bar(self, buf, f):
        """常驻搜索栏：外观和主界面那个一致"""
        r0, c0, r1, c1 = self.SEARCH_BOX
        hot = self.hot(c0 * CW, r0 * CH, c1 * CW, (r1 + 1) * CH - 1)
        f.box(buf, r0, c0, r1, c1, "B" if hot else "M")
        f.put(buf, r0 + 1, c0 + 2, "搜索", "F")
        cur = (self.app.search_kw or "").strip()
        if cur:
            f.put(buf, r0 + 1, c0 + 7, self.fit(cur, c1 - c0 - 20), "M")
        elif getattr(self, "local_filter", False):
            # 在歌单/专辑/歌手列表里：只过滤本列表，提示写清楚
            f.put(buf, r0 + 1, c0 + 7, "在列表里搜 歌名/歌手/专辑", "F")
        else:
            f.put(buf, r0 + 1, c0 + 7, "输入歌名，回车搜索全网", "F")
        if getattr(self, "local_filter", False):
            f.put(buf, r0 + 1, c1 - 8, "本列表", "D")

    def _draw_search_input(self, buf, f):
        import time
        r0, c0, r1, c1 = self.SEARCH_BOX
        f.box(buf, r0, c0, r1, c1, "B")
        f.put(buf, r0 + 1, c0 + 2, "搜索", "F")
        shown = (self.query + self.composing)[-(c1 - c0 - 12):]
        end_c = c0 + 7
        if shown:
            f.put(buf, r0 + 1, c0 + 7, shown, "B")
            end_c = c0 + 7 + f.text_width(shown)
        if int(time.time() * 2) % 2 == 0:
            f.put(buf, r0 + 1, end_c, "▌", "B")

    def _start_search(self, kw):
        """在当前页发起搜索：
        - 这页是歌单/专辑/歌手列表 → 只在本列表里过滤（不联网）
        - 这页本身就是全网搜索结果 → 重新搜全网
        """
        import threading
        app = self.app
        kw = (kw or "").strip()
        if not kw:
            # 空词 = 恢复整个列表
            if self.local_filter:
                self._filter_local("")
            else:
                self._close_input()
            return
        if self.local_filter and self.base_tracks is not None:
            self._filter_local(kw)
            return
        if app.busy:
            app.notify("上一个操作还没结束", 2)
            return
        self._close_input()
        app.busy = f"搜索「{kw}」…"

        def worker():
            try:
                from ..ncm import search
                songs, artists, total = search(kw, 40, 0)
                if not songs:
                    app.notify(f"没找到「{kw}」", 3)
                    return

                def done():
                    app.tracks = songs
                    app.track_name = f"搜索 {kw}"
                    app.search_kw = kw
                    app.search_offset = len(songs)
                    app.search_total = total or len(songs)
                    app.search_artists = artists or []
                    app.playlist_id = None
                    self.artists = list(artists or [])[:3]
                    self.sel = 0
                    self.start = 0
                    self.zoom = False
                    self.history = []
                    self.album_id = None
                    self.hover_row = None
                    app.notify(f"「{kw}」{len(songs)} 首", 2)

                app.post(done)
            except Exception:
                app.log_exc()
                app.notify("搜索失败", 3)
            finally:
                app.busy = None

        threading.Thread(target=worker, daemon=True).start()

    def _play(self, idx):
        from ..queue_mgr import Queue
        app = self.app
        tracks = app.tracks
        if not (0 <= idx < len(tracks)):
            return
        if getattr(self, "pick", False):
            app.start_heart(tracks[idx])
            return
        q = Queue(tracks)
        q.pid = app.playlist_id
        q.pos = idx
        app.queue = q
        app.go("player")
        app.load_async()
