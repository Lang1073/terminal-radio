# -*- coding: utf-8 -*-
"""歌单架页面"""
import threading

import pygame

from ..config import RACK_COLS, RACK_ROWS
from ..rack import Rack
from .base import Page

PER_PAGE = RACK_COLS * RACK_ROWS


class RackPage(Page):
    name = "rack"

    def __init__(self, app):
        super().__init__(app)
        self.rk = Rack()
        self.loaded = False
        self.source = ''
        self.loading = False
        self._covers_page = -1

    def enter(self, **kwargs):
        source = kwargs.get("source", "user")
        if source != self.source:
            # 换了来源就重来：清空选中与封面
            self.source = source
            self.loaded = False
            self.rk.set_playlists([])
            self._covers_page = -1

        if not self.loaded and not self.loading:
            self._start_load()
        self._sync_page()

    def _start_load(self):
        """网络调用一律放后台，绝不阻塞主线程"""
        self.loading = True
        app = self.app
        source = self.source

        def worker():
            try:
                if source == "radar":
                    from ..ncm import radar
                    items = radar()
                else:
                    from ..ncm import playlists as ncm_playlists, status as ncm_status
                    st = app.login_status or {}
                    if not st.get("loggedIn"):
                        st = ncm_status()
                        app.login_status = st
                    uid = st.get("userId", 0)
                    items = ncm_playlists(uid) if uid else []
                    if items:
                        app.set_liked_from(items)
                if items:
                    self.rk.set_playlists(items)
                    self.loaded = True
                    self._covers_page = -1
                    app.post(self._sync_page)
                else:
                    app.notify("没有拿到歌单", 3)
            except Exception:
                app.log_exc()
                app.notify("加载歌单失败", 3)
            finally:
                self.loading = False

        threading.Thread(target=worker, daemon=True).start()

    def _sync_page(self):
        """选中项决定当前页，并补齐封面"""
        rk = self.rk
        if not rk.playlists:
            return
        page = rk.sel // PER_PAGE
        if page != self._covers_page:
            rk.page = page

            def worker():
                try:
                    rk.ensure_covers()
                except Exception:
                    self.app.log_exc()

            threading.Thread(target=worker, daemon=True).start()
            self._covers_page = page

    # ---------- 绘制 ----------
    def draw(self, buf, dt):
        f = self.frame
        rk = self.rk
        total = len(rk.playlists)
        pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)

        f.put(buf, 1, 2, "终端电台", "B")
        f.put(buf, 1, 14, "· 磁带架" if self.source == "user" else "· 每日雷达", "M")
        f.put(buf, 1, 100, f"共 {total} 个歌单", "F")
        f.put(buf, 1, 118, f"第 {rk.page + 1} / {pages} 页", "F")
        f.put(buf, 48, 2, "方向键 选择   PgUp/PgDn 翻页   回车/点击 进入   ESC 退出", "F")

        if not total:
            f.put(buf, 24, 58, "读取中…" if self.loading else "没有歌单", "M")
            return
        rk.draw(buf, f)

    # ---------- 交互 ----------
    def handle_key(self, k):
        rk = self.rk
        n = len(rk.playlists)
        if n == 0:
            return False
        if k == pygame.K_ESCAPE:
            self.app.back()
            return True
        if k == pygame.K_RIGHT:
            rk.sel = min(n - 1, rk.sel + 1)
        elif k == pygame.K_LEFT:
            rk.sel = max(0, rk.sel - 1)
        elif k == pygame.K_DOWN:
            rk.sel = min(n - 1, rk.sel + RACK_COLS)
        elif k == pygame.K_UP:
            rk.sel = max(0, rk.sel - RACK_COLS)
        elif k in (pygame.K_PAGEDOWN, pygame.K_n):
            rk.sel = min(n - 1, rk.sel + PER_PAGE)
        elif k in (pygame.K_PAGEUP, pygame.K_p):
            rk.sel = max(0, rk.sel - PER_PAGE)
        elif k == pygame.K_HOME:
            rk.sel = 0
        elif k == pygame.K_END:
            rk.sel = n - 1
        elif k in (pygame.K_RETURN, pygame.K_SPACE):
            self._open(rk.sel)
        else:
            return False
        self._sync_page()
        return True

    def handle_wheel(self, dy):
        n = len(self.rk.playlists)
        if n == 0:
            return False
        self.rk.sel = max(0, min(n - 1, self.rk.sel - dy * RACK_COLS))
        self._sync_page()
        return True

    def handle_mouse_down(self, mx, my):
        hit = self.rk.hit(mx, my)
        if hit is not None:
            self.rk.sel = hit
            self._open(hit)
            return True
        return False

    def _open(self, idx):
        pls = self.rk.playlists
        if not (0 <= idx < len(pls)):
            return
        pl = pls[idx]
        app = self.app
        app.busy = "拉取曲目…"

        def worker():
            try:
                from ..ncm import tracks as ncm_tracks
                songs = ncm_tracks(pl["id"])
                if songs:
                    app.tracks = songs
                    app.track_name = pl["name"]
                    app.playlist_id = pl["id"]
                    app.post(lambda: app.go("list"))
                else:
                    app.notify("这个歌单没有曲目", 3)
            except Exception:
                app.log_exc()
                app.notify("拉取曲目失败", 3)
            finally:
                app.busy = None

        threading.Thread(target=worker, daemon=True).start()
