# -*- coding: utf-8 -*-
"""应用主体：状态 + 页面栈 + 主循环

扩展方式：
  - 新页面：继承 app.pages.base.Page，在 _register_pages 里注册
  - 新推子：改 app/config.py 的 FADERS
  - 新视觉效果：改 app/ui/gl.py 的着色器
"""
import os
import threading
import time
import traceback

import numpy as np
import pygame

from .config import IW, IH, W, CH, CW, FADERS, DIALOG
from .eq import EQ10
from .lyrics import Lyrics
from .paths import OUT, CACHE, ERR_LOG, build_stamp
from .player import Player
from .queue_mgr import Queue, Prefetcher
from .state import State
from .ui.frame import Frame
from .ui.gl import GLWindow, events

BUSY_ROW = 4
APP_VERSION = "1.0.3"
# 右上角三个按钮：最小化 / 窗口化 / 退出，等宽等距排成一排（每个 5 字符格，间隔 2 格）
WIN_BTNS = (
    ((140 * CW, 1 * CH, 145 * CW, 2 * CH), 140, "[ — ]"),
    ((147 * CW, 1 * CH, 152 * CW, 2 * CH), 147, "[ □ ]"),
    ((154 * CW, 1 * CH, 159 * CW, 2 * CH), 154, "[ × ]"),
)
BTN_MIN = WIN_BTNS[0][0]
BTN_WIN = WIN_BTNS[1][0]
EXIT_RECT = WIN_BTNS[2][0]
# 窗口上沿当标题栏：点这里 → 切小窗并开始拖动（只取第 0 行，避免挡到页面顶栏的按钮）
TITLE_BAR = (0, 0, 128 * CW, 1 * CH)


def in_rect(mx, my, rect):
    """rect = (x0, y0, x1, y1)"""
    x0, y0, x1, y1 = rect
    return x0 <= mx <= x1 and y0 <= my <= y1


def dialog_button_rects():
    """退出确认框里两个按钮的热区（像素），和画出来的文字严格对齐"""
    r0, c0, r1, c1 = DIALOG
    y0 = (r1 - 3) * CH
    y1 = (r1 - 1) * CH - 1
    ok = ((c0 + 3) * CW, y0, (c0 + 18) * CW, y1)
    no = ((c0 + 25) * CW, y0, (c0 + 39) * CW, y1)
    return ok, no


class App:
    def __init__(self):
        self.win = GLWindow()
        self.frame = Frame()
        self.buf = np.zeros((IH, IW), np.uint8)

        self.player = Player()
        self.player.on_finish = self._on_track_end
        self.prefetch = Prefetcher()
        self.queue = None
        self.tracks = []
        self.track_name = ""
        self.playlist_id = None
        self.search_kw = ""       # 当前搜索词（用于「下一页」）
        self.search_offset = 0
        self.search_total = 0
        self.search_artists = []
        self.liked = set()
        self.likes_loaded = False
        self.liked_pid = None
        self.liked_name = ""
        self.song = None
        self.lyrics = Lyrics(0)

        self.state = State()
        self.values = [d for (_, _, d) in FADERS]
        if self.state.values and len(self.state.values) == len(FADERS):
            self.values = [float(x) for x in self.state.values]
        self.player.volume = self.values[0]

        # 十段均衡器
        self.eq = EQ10(44100)
        self.eq_preset = self.state.eq_preset or "平直"
        self.eq_custom = self.state.eq_custom      # 手动调出来的「自定义」预设
        gains = self.state.eq or [0.0] * 10
        self.eq.set_gains(gains, self.eq.sr)
        self.player.eq = self.eq

        self.online = True         # 接口是否可用（断网降级用）
        self.offline_reason = ""
        self._last_online_check = 0.0
        self.error_until = 0.0     # 错误行显示到什么时候
        self.lyric_offset = float(self.state.lyric_offset or 0.0)
        self.cache_keep = int(self.state.cache_keep or 8)
        self._moving = None        # 按住标题栏/Alt 拖动时的起点
        self._resizing = None      # 拖边缘改尺寸时的起点
        self._cursor_kind = None   # 当前边缘光标种类（避免每帧重复设置）
        self._update_checked = False
        self.busy = None          # 加载提示文字
        self._busy_span = None    # 上一次提示占用的列范围（用于擦除）
        self.mouse = (-1, -1)     # 当前鼠标位置（像素）
        self.hover_px = None      # 鼠标悬停元素（像素矩形），着色器据此加强辉光
        self.sleep_at = None      # 睡眠定时（时间戳）
        self.sleep_min = 0        # 选定的分钟数（0=关）
        self.notice = None        # (文本, 到期时间)
        self.error = None         # 最近一次异常摘要
        self.login_status = {}
        self.user = {}
        self.show_debug = False
        self.confirm_exit = False
        self._last_save = 0.0
        self._last_dump = 0.0
        self.fps = 0.0

        self.actions = []         # 后台线程 → 主线程的任务
        self.actions_lock = threading.Lock()

        self.stack = []
        self.pages = {}
        self.current = None
        self._register_pages()

    # ---------------- 页面 ----------------
    def _register_pages(self):
        from .pages.boot_page import BootPage
        from .pages.login_page import LoginPage
        from .pages.home_page import HomePage
        from .pages.rack_page import RackPage
        from .pages.list_page import ListPage
        from .pages.player_page import PlayerPage
        from .pages.local_page import LocalPage
        self.pages = {
            "boot": BootPage(self),
            "login": LoginPage(self),
            "home": HomePage(self),
            "rack": RackPage(self),
            "list": ListPage(self),
            "player": PlayerPage(self),
            "local": LocalPage(self),
        }

    def go(self, name, **kwargs):
        page = self.pages.get(name)
        if page is None:
            # 页面名写错就大声报出来，不要静默返回
            raise KeyError(f"未注册的页面: {name}，已有 {list(self.pages)}")
        self.set_ime(False)
        if self.current is not None:
            self.current.leave()
        self.stack.append(name)
        self.current = page
        page.enter(**kwargs)

    def back(self):
        if len(self.stack) <= 1:
            return False
        self.set_ime(False)
        self.stack.pop()
        if self.current is not None:
            self.current.leave()
        self.current = self.pages[self.stack[-1]]
        self.current.enter(resume=True)
        return True

    @staticmethod
    def set_ime(on):
        """输入法开关。

        只有搜索框需要中文输入；其它时候必须把输入法关掉，
        否则中文输入法会把字母键吃掉——SDL 收不到 KEYDOWN，
        表现就是「按 B/R/E/Q 这些键完全没反应」。

        注意：SDL 是单线程的，只能在主线程碰。后台线程要关输入法
        必须 app.post(lambda: app.set_ime(False))，否则会把整个渲染卡死。
        """
        import threading
        if threading.current_thread() is not threading.main_thread():
            return
        try:
            if on:
                pygame.key.start_text_input()
            else:
                pygame.key.stop_text_input()
        except Exception:
            pass

    # ---------------- 线程通信 ----------------
    def post(self, fn):
        """后台线程通过它把动作交回主线程执行"""
        with self.actions_lock:
            self.actions.append(fn)

    def _drain(self):
        with self.actions_lock:
            acts = self.actions[:]
            self.actions.clear()
        for fn in acts:
            try:
                fn()
            except Exception:
                self.log_exc()

    def notify(self, text, secs=3.0):
        self.notice = (text, time.perf_counter() + secs)

    def log_exc(self):
        try:
            path = ERR_LOG
            # 防止同一个错误把日志撑爆
            if os.path.exists(path) and os.path.getsize(path) > 512 * 1024:
                with open(path, "r+", encoding="utf-8", errors="ignore") as fh:
                    tail = fh.read()[-200000:]
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("...(日志过大，已截断)...\n" + tail)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                traceback.print_exc(file=fh)
            line = traceback.format_exc().strip().splitlines()[-1]
            self.error = line[:64]
            self.error_until = time.time() + 25     # 25 秒后自动消失
        except Exception:
            pass

    # ---------------- 音频 ----------------
    def load_current(self, seek_pos=0.0):
        q = self.queue
        if q is None:
            self.busy = None
            return False
        song = q.songs[q.current_index()]
        self.busy = "加载中"
        try:
            local = song.get("path")
            if local:
                path = local if os.path.exists(local) else None
                if not path:
                    # 缓存文件被清理掉了：本地曲目直接跳过
                    self.busy = None
                    self.notify("文件不存在了：" + (song.get("name") or ""), 4)
                    return False
            else:
                path = self.prefetch.cache_path(song["id"])
                if not path:
                    path = self.prefetch.resolve(song)
                if not path:
                    self.busy = None
                    self.notify("取不到音频：可能需会员或网络异常", 4)
                    return False

            self.song = song
            self.player.load_file(path)
            self.pages["player"].build_wave(self.player.buf.mean(axis=1))
            self.busy = None
            self.player.play()
            if seek_pos and seek_pos > 1 and seek_pos < self.player.duration() - 2:
                self.player.seek(seek_pos)
            self.state.record(q.pid, song, self.player.position())
            if not local:
                self.prefetch.warm(q, offsets=(-1, 1, 2, 3))
                self.prefetch.prune({song["id"]}, extra=self.cache_keep)

            def bg():
                try:
                    if local:
                        ly = Lyrics(song["id"])
                        ly.load_sidecar(path)
                        self.lyrics = ly
                    else:
                        ly = Lyrics(song["id"])
                        ly.fetch()
                        self.lyrics = ly
                except Exception:
                    pass

            threading.Thread(target=bg, daemon=True).start()
            return True
        except Exception:
            self.busy = None
            self.log_exc()
            self.notify("加载失败，详见 out/err.log", 4)
            return False

    def load_async(self):
        threading.Thread(target=self.load_current, daemon=True).start()

    def step_song(self, delta):
        if self.queue is None:
            return
        self.queue.step(delta)
        self.load_async()

    SLEEP_STEPS = (0, 15, 30, 60, 120)

    def cycle_sleep(self):
        i = self.SLEEP_STEPS.index(self.sleep_min) if self.sleep_min in self.SLEEP_STEPS else 0
        self.sleep_min = self.SLEEP_STEPS[(i + 1) % len(self.SLEEP_STEPS)]
        if self.sleep_min == 0:
            self.sleep_at = None
            self.notify("睡眠定时：关", 1.5)
        else:
            self.sleep_at = time.time() + self.sleep_min * 60
            self.notify(f"睡眠定时：{self.sleep_min} 分钟后暂停", 2)

    def _check_sleep(self):
        if self.sleep_at and time.time() >= self.sleep_at:
            self.sleep_at = None
            self.sleep_min = 0
            self.player.pause()
            self.notify("睡眠定时到，已暂停", 5)

    def sleep_left(self):
        if not self.sleep_at:
            return ""
        left = max(0, int(self.sleep_at - time.time()))
        return f"{left // 60:02d}:{left % 60:02d}"

    # ---------------- 媒体键 ----------------
    def _start_media_keys(self):
        try:
            from .media import MediaKeys
            self.media = MediaKeys(self.on_media)
            self.media.start()
        except Exception:
            self.media = None

    def on_media(self, action):
        """键盘媒体键回调（在钩子线程里），只投递，不直接动状态"""
        self.post(lambda a=action: self._media_do(a))

    def _media_do(self, action):
        if action == "toggle":
            if self.player.buf is None:
                self.resume_item(self.state.last)
                return
            playing = self.player.toggle()
            self.notify("播放" if playing else "暂停", 1.2)
        elif action == "next":
            self.step_song(1)
        elif action == "prev":
            self.step_song(-1)
        elif action == "stop":
            self.player.pause()

    # ---------------- 在线状态 ----------------
    def set_offline(self, reason=""):
        self.online = False
        self.offline_reason = reason or "网络不可用"
        self.notify("离线模式：可播放本地文件与缓存", 5)

    def set_online(self, st=None):
        was_offline = not self.online
        self.online = True
        self.offline_reason = ""
        if isinstance(st, dict) and st.get("ok"):
            self.login_status = st
        if was_offline:
            self.notify("网络已恢复", 3)

    def _maybe_reconnect(self, now):
        """离线时每 30 秒探一次接口，网络恢复就自动回在线"""
        if self.online:
            return
        if now - self._last_online_check < 30:
            return
        self._last_online_check = now

        def worker():
            try:
                from .ncm import status as _status
                st = _status()
                if st.get("ok"):
                    self.post(lambda: self.set_online(st))
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def check_update(self):
        """启动后查一次新版本（paths.UPDATE_URL 为空时什么都不做）"""
        from .paths import UPDATE_URL
        if not UPDATE_URL or self._update_checked:
            return
        self._update_checked = True

        def worker():
            try:
                import json as _json
                import urllib.request
                req = urllib.request.Request(
                    UPDATE_URL, headers={"User-Agent": "terminal-radio"})
                with urllib.request.urlopen(req, timeout=8) as r:
                    data = _json.loads(r.read().decode("utf-8", "replace"))
                tag = str(data.get("tag_name") or "")
                if tag and tag != "v" + APP_VERSION:
                    self.post(lambda: self.notify(
                        f"发现新版本 {tag}，见 README 下载地址", 6))
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- 窗口拖动 / 最小化 ----------------
    @staticmethod
    def _cursor_and_rect():
        """取屏幕光标位置和当前窗口矩形（Win32）"""
        import ctypes
        import ctypes.wintypes as wt
        pt = wt.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        rect = wt.RECT()
        hwnd = pygame.display.get_wm_info()["window"]
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
        return pt.x, pt.y, rect.left, rect.top, hwnd

    def start_window_move(self):
        """按住 Alt 拖动 = 移动无边框窗口"""
        try:
            cx, cy, wl, wt0, _ = self._cursor_and_rect()
            self._moving = (cx, cy, wl, wt0)
        except Exception:
            self._moving = None

    def drag_window(self):
        if not self._moving:
            return
        try:
            # 鼠标可能是在窗口外松开的（没有捕获），这里兜底判断
            if not pygame.mouse.get_pressed()[0]:
                self._moving = None
                return
            cx, cy, _l, _t, hwnd = self._cursor_and_rect()
            x0, y0, wl, wt0 = self._moving
            import ctypes
            ctypes.windll.user32.SetWindowPos(
                hwnd, 0, wl + cx - x0, wt0 + cy - y0, 0, 0,
                0x0001 | 0x0004)          # SWP_NOSIZE | SWP_NOZORDER
        except Exception:
            self._moving = None

    @staticmethod
    def minimize_window():
        try:
            import ctypes
            hwnd = pygame.display.get_wm_info()["window"]
            ctypes.windll.user32.ShowWindow(hwnd, 6)      # SW_MINIMIZE
        except Exception:
            pass

    def take_screenshot(self):
        """F2：把当前画面存成 PNG（铺满模式走的是 DWM direct-flip，
        第三方截屏工具可能抓不到，所以留一个自己的）"""
        try:
            from .paths import OUT
            os.makedirs(OUT, exist_ok=True)
            name = time.strftime("shot_%Y%m%d_%H%M%S.png")
            path = os.path.join(OUT, name)
            ok = self.win.shot(path, self.buf, *self._shader_params())
            self.notify(f"截图已存 out/{name}" if ok else "截图失败", 3)
        except Exception:
            self.log_exc()

    def _after_window_change(self):
        """窗口重建后让当前页面重新挂输入法（铺满后输入法候选窗不见了就是这个）"""
        try:
            page = self.current
            if page is not None:
                page.on_window_change()
        except Exception:
            pass

    def grab_title_bar(self):
        """点窗口上沿 = 抓标题栏：铺满先切小窗，然后立刻跟着鼠标拖"""
        if not self.win.small:
            self.win.toggle_window()
            self.notify("小窗模式 · 拖动标题栏移动窗口", 1.5)
            self._after_window_change()
        self.start_window_move()

    # ---------------- 小窗边缘改尺寸 ----------------
    RESIZE_EDGE = 10          # 边缘抓取宽度（像素）
    RESIZE_MIN = (480, 320)   # 最小尺寸，再小界面就装不下了

    def edge_at(self, wx, wy):
        """小窗模式下鼠标在窗口哪个边缘/角（n s e w 组合），不在边缘返回 None"""
        w, h = self.win.win_w, self.win.win_h
        e = self.RESIZE_EDGE
        left, right = wx <= e, wx >= w - e
        top, bottom = wy <= e, wy >= h - e
        if bottom and right:
            return "se"
        if bottom and left:
            return "sw"
        if top and right:
            return "ne"
        if top and left:
            return "nw"
        if right:
            return "e"
        if left:
            return "w"
        if bottom:
            return "s"
        if top:
            return "n"
        return None

    def start_resize(self, edge):
        try:
            cx, cy, l, t, hwnd = self._cursor_and_rect()
            self._resizing = (edge, cx, cy, l, t,
                              self.win.win_w, self.win.win_h, hwnd)
        except Exception:
            self._resizing = None

    def drag_resize(self):
        if not self._resizing:
            return
        if not pygame.mouse.get_pressed()[0]:
            self._resizing = None
            self.win._paint_black()
            return
        edge, cx0, cy0, l0, t0, w0, h0, _hwnd = self._resizing
        try:
            import ctypes
            cx, cy, _l, _t, hwnd = self._cursor_and_rect()
            dx, dy = cx - cx0, cy - cy0
            l, t, w, h = l0, t0, w0, h0
            if "e" in edge:
                w = w0 + dx
            if "w" in edge:
                w, l = w0 - dx, l0 + dx
            if "s" in edge:
                h = h0 + dy
            if "n" in edge:
                h, t = h0 - dy, t0 + dy
            mw, mh = self.RESIZE_MIN
            if w < mw:
                if "w" in edge:
                    l = l0 + (w0 - mw)
                w = mw
            if h < mh:
                if "n" in edge:
                    t = t0 + (h0 - mh)
                h = mh
            # 位置用 SetWindowPos（只挪不动尺寸），尺寸走 SDL 的 set_mode，
            # 否则外壳变了 GL 画布不变，画面会错位留残影
            if (l, t) != (l0, t0):
                ctypes.windll.user32.SetWindowPos(hwnd, 0, l, t, 0, 0,
                                                  0x0001 | 0x0004)
            self.win.resize_to(w, h)
        except Exception:
            self._resizing = None

    def _update_resize_cursor(self, pos):
        """鼠标靠到小窗边缘时换成对应的缩放光标"""
        edge = self.edge_at(*pos) if self.win.small else None
        if edge == self._cursor_kind:
            return
        self._cursor_kind = edge
        try:
            kinds = {
                "nw": pygame.SYSTEM_CURSOR_SIZENWSE,
                "se": pygame.SYSTEM_CURSOR_SIZENWSE,
                "ne": pygame.SYSTEM_CURSOR_SIZENESW,
                "sw": pygame.SYSTEM_CURSOR_SIZENESW,
                "n": pygame.SYSTEM_CURSOR_SIZENS,
                "s": pygame.SYSTEM_CURSOR_SIZENS,
                "e": pygame.SYSTEM_CURSOR_SIZEWE,
                "w": pygame.SYSTEM_CURSOR_SIZEWE,
            }
            pygame.mouse.set_cursor(kinds.get(edge, pygame.SYSTEM_CURSOR_ARROW))
        except Exception:
            pass

    # ---------------- 恢复上次播放 ----------------
    def resume_item(self, item):
        if not item:
            self.notify("还没有播放记录", 2)
            return
        local = item.get("path")
        if local:
            from .pages.local_page import songs_of_dir
            folder = os.path.dirname(local)
            songs = songs_of_dir(folder)
            if not songs:
                self.notify("文件不在了", 3)
                return
            idx = next((i for i, s in enumerate(songs)
                        if os.path.normcase(s["path"]) == os.path.normcase(local)), 0)
            q = Queue(songs)
            q.pid = None
            q.pos = idx
            self.queue = q
            self.tracks = songs
            self.track_name = os.path.basename(folder) or "本地"
            self.playlist_id = None
            self.go("player")
            self.load_async(float(item.get("pos") or 0))
            return

        pid = item.get("pid")
        sid = str(item.get("sid"))
        pos = float(item.get("pos") or 0)
        if pid is None:
            self.notify("记录不完整，请重新选歌单", 3)
            return
        self.busy = "恢复中…"

        def worker():
            try:
                from .ncm import tracks as ncm_tracks
                songs = ncm_tracks(pid)
                if not songs:
                    self.notify("歌单已不可用", 3)
                    return
                idx = next((i for i, s in enumerate(songs)
                            if str(s.get("id")) == sid), 0)
                self.tracks = songs
                self.queue = Queue(songs)
                self.queue.pid = pid
                self.playlist_id = pid
                self.queue.pos = idx
                self.post(lambda: self.go("player"))
                self.load_current(pos)
            except Exception:
                self.log_exc()
                self.notify("恢复失败，详见 out/err.log", 3)
            finally:
                self.busy = None

        threading.Thread(target=worker, daemon=True).start()

    def _on_track_end(self):
        """一首播完：按循环模式决定重播 / 下一首 / 停"""
        q = self.queue
        if q is None:
            return
        if not q.advance():
            self.notify("播放完毕", 3)
            return
        self.load_async()

    # ---------------- 收藏 ----------------
    def load_likes(self):
        uid = (self.login_status or {}).get("userId", 0)
        if not uid:
            return
        try:
            from .ncm import likelist
            self.liked = likelist(uid)
            self.likes_loaded = True
        except Exception:
            self.log_exc()

    def is_liked(self, song):
        return bool(song) and song.get("id") in self.liked

    def log_like(self, sid, on, stage):
        """收藏按钮的排查日志（out/like.log）——点不动时靠它判断是没点到还是接口失败"""
        try:
            with open(os.path.join(OUT, "like.log"), "a", encoding="utf-8") as fh:
                fh.write("%s sid=%s like=%s %s\n" % (
                    time.strftime("%m-%d %H:%M:%S"), sid, on, stage))
        except Exception:
            pass

    def toggle_like(self, song):
        if not song:
            self.notify("没有正在播放的歌", 2)
            return
        sid = song.get("id")
        on = sid not in self.liked
        # 先本地翻转：界面立刻有反馈，接口失败再翻回来
        if on:
            self.liked.add(sid)
        else:
            self.liked.discard(sid)
        self.notify("已收藏 ♥" if on else "已取消收藏", 1.6)
        self.log_like(sid, on, "click")

        def worker():
            try:
                from .ncm import like
                ok = like(sid, on)
                self.log_like(sid, on, "ok" if ok else "fail")
                if not ok:
                    if on:
                        self.liked.discard(sid)
                    else:
                        self.liked.add(sid)
                    self.notify("收藏失败（网络或接口），已恢复原状态", 3)
            except Exception:
                self.log_exc()
                if on:
                    self.liked.discard(sid)
                else:
                    self.liked.add(sid)
                self.notify("收藏出错，详见 out/err.log", 3)

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- 推荐 ----------------
    def set_liked_from(self, playlists):
        """从歌单列表里找出「我喜欢的音乐」，供心动模式使用"""
        if not playlists:
            return
        best = None
        for pl in playlists:
            name = pl.get("name") or ""
            if "喜欢" in name:
                best = pl
                break
        if best is None:
            best = max(playlists, key=lambda p: p.get("count") or 0)
        self.liked_pid = best.get("id")
        self.liked_name = best.get("name")

    def start_heart(self, seed):
        """心动模式：以 seed 为种子生成相似歌曲队列"""
        if not seed:
            return
        if self.busy:
            return
        self.busy = "生成心动队列…"
        seed_id = seed.get("id")

        def worker():
            try:
                from .ncm import heart, playlists
                pid = self.liked_pid
                if not pid:
                    # 还没进过歌单架：先拉一次歌单，找出「我喜欢的音乐」
                    from .ncm import status as ncm_status
                    st = self.login_status or {}
                    if not st.get("userId"):
                        st = ncm_status()
                        self.login_status = st
                    uid = st.get("userId", 0)
                    if uid:
                        self.set_liked_from(playlists(uid))
                        pid = self.liked_pid
                songs = heart(seed_id, pid, 60) if pid else []
                if not songs:
                    songs = [seed]
                q = Queue(songs)
                q.pid = pid
                self.queue = q
                self.track_name = "心动模式"
                self.post(lambda: self.go("player"))
                self.load_current()
            except Exception:
                self.log_exc()
                self.notify("心动模式生成失败", 3)
            finally:
                self.busy = None

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- 主循环 ----------------
    def run(self):
        self.set_ime(False)             # 默认关输入法；只有搜索框会临时打开
        if not os.environ.get("RADIO_NO_MEDIA"):
            self._start_media_keys()
        self._remote = None
        if not os.environ.get("RADIO_NO_REMOTE"):
            try:
                from .remote import RemoteBridge
                self._remote = RemoteBridge(self)
                self._remote.start()
            except Exception:
                self._remote = None
                self.log_exc()
        self.check_update()
        if not self.stack:
            self.go("boot")
        clock = pygame.time.Clock()
        last = time.perf_counter()
        running = True
        frames = 0
        fps_t0 = last

        while running:
            try:
                self._drain()

                for e in events():
                    if e.type == pygame.QUIT:
                        running = False
                        break
                    # 鼠标事件：窗口坐标先换算成 2560×1600 的虚拟坐标
                    mp = (self.win.to_virtual(e.pos)
                          if e.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP,
                                        pygame.MOUSEMOTION) else None)
                    if e.type == pygame.KEYDOWN and e.key == pygame.K_F11:
                        mode = self.win.toggle_window()
                        self.notify(f"窗口：{mode}", 1.2)
                        self._after_window_change()
                        continue
                    if self.confirm_exit:
                        # 弹窗期间只吃输入，但鼠标位置必须继续跟踪，
                        # 否则按钮永远不会有悬停辉光
                        if e.type == pygame.MOUSEMOTION:
                            self.mouse = mp
                            continue
                        if e.type == pygame.KEYDOWN:
                            if e.key in (pygame.K_RETURN, pygame.K_y):
                                running = False
                                break
                            if e.key in (pygame.K_ESCAPE, pygame.K_n):
                                self.confirm_exit = False
                        elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                            mx, my = mp
                            ok_rect, no_rect = dialog_button_rects()
                            if in_rect(mx, my, ok_rect):
                                running = False
                                break
                            if in_rect(mx, my, no_rect):
                                self.confirm_exit = False
                        continue
                    if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                        if in_rect(mp[0], mp[1], EXIT_RECT):
                            self.confirm_exit = True
                            continue
                        if in_rect(mp[0], mp[1], BTN_MIN):
                            self.minimize_window()
                            continue
                        if in_rect(mp[0], mp[1], BTN_WIN):
                            mode = self.win.toggle_window()
                            self.notify(f"窗口：{mode}", 1.2)
                            self._after_window_change()
                            continue
                        # 小窗模式下先看是不是在抓边缘（改尺寸）
                        edge = self.edge_at(*e.pos) if self.win.small else None
                        if edge:
                            self.start_resize(edge)
                            continue
                        if in_rect(mp[0], mp[1], TITLE_BAR):
                            self.grab_title_bar()
                            continue
                    # 改尺寸中：跟着鼠标走
                    if e.type == pygame.MOUSEMOTION and self._resizing:
                        self.drag_resize()
                        self.mouse = mp
                        continue
                    if (e.type == pygame.MOUSEBUTTONUP and e.button == 1
                            and self._resizing):
                        self._resizing = None
                        continue
                    # 小窗边缘：换缩放光标
                    if e.type == pygame.MOUSEMOTION:
                        self._update_resize_cursor(e.pos)
                    # 拖动中：鼠标移动就跟手，松开就结束
                    if e.type == pygame.MOUSEMOTION and self._moving:
                        self.drag_window()
                        self.mouse = mp
                        continue
                    if (e.type == pygame.MOUSEBUTTONUP and e.button == 1
                            and self._moving):
                        self._moving = None
                        continue
                    # Alt + 左键拖动 = 随时都能移动窗口
                    if (e.type == pygame.MOUSEBUTTONDOWN and e.button == 1
                            and pygame.key.get_mods() & pygame.KMOD_ALT):
                        self.start_window_move()
                        continue
                    if e.type in (pygame.WINDOWFOCUSGAINED,):
                        continue
                    if e.type in (pygame.WINDOWFOCUSLOST,):
                        continue
                    if e.type == pygame.KEYDOWN:
                        if e.key == pygame.K_F2:
                            self.take_screenshot()
                            continue
                        if e.key == pygame.K_F3:
                            self.show_debug = not self.show_debug
                            continue
                        if e.key == pygame.K_ESCAPE and len(self.stack) <= 1:
                            self.confirm_exit = True
                            continue
                        if self.current and self.current.handle_key(e.key):
                            continue
                    elif e.type == pygame.TEXTINPUT:
                        if self.current and self.current.handle_text(e.text):
                            continue
                    elif e.type == pygame.TEXTEDITING:
                        # 输入法组合中的文字（打拼音还没上屏时）
                        if self.current and self.current.handle_editing(e.text):
                            continue
                    elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                        self.win.focus()          # 点一下就抢回键盘焦点
                        if self.current and self.current.handle_mouse_down(*mp):
                            continue
                    elif e.type == pygame.MOUSEMOTION:
                        self.mouse = mp
                        if self.current:
                            self.current.handle_mouse_move(*mp)
                    elif e.type == pygame.MOUSEBUTTONUP and e.button == 1:
                        if self.current:
                            self.current.handle_mouse_up(*mp)
                    elif e.type == pygame.MOUSEWHEEL:
                        if self.current and self.current.handle_wheel(e.y):
                            continue

                now = time.perf_counter()
                dt = min(0.1, now - last)
                last = now

                # 播放中定期记录进度，每秒落盘一次
                self._check_sleep()
                self._maybe_reconnect(now)
                if self.player.playing:
                    self.state.update_pos(self.player.position())
                if now - self._last_save > 5.0:
                    self._last_save = now
                    self.state.values = list(self.values)
                    self.state.eq = list(self.eq.gains)
                    self.state.eq_preset = self.eq_preset
                    self.state.eq_custom = self.eq_custom
                    self.state.lyric_offset = self.lyric_offset
                    self.state.cache_keep = self.cache_keep
                    if self.queue is not None:
                        self.state.shuffle = bool(self.queue.shuffle)
                    self.state.flush_if_needed()
                    if os.environ.get("RADIO_DEBUG"):
                        hp = self.pages.get("home")
                        cc = getattr(hp, "covers", None)
                        if cc is not None:
                            print("[封面调试]", cc.state, "已缓存", list(cc.images.keys()),
                                  flush=True)

                # 诊断用：设了 RADIO_DUMP=<文件> 就每秒把运行状态写进去
                dump = os.environ.get("RADIO_DUMP")
                if dump and now - self._last_dump > 1.0:
                    self._last_dump = now
                    try:
                        with open(dump, "w", encoding="utf-8") as fh:
                            fh.write(f"page={self.stack} fps={self.fps:.1f} "
                                     f"busy={self.busy} err={self.error} "
                                     f"win={self.win.win_w}x{self.win.win_h}"
                                     f"@{self.win.scale:.2f} "
                                     f"kf={pygame.key.get_focused()}\n")
                    except Exception:
                        pass

                self.buf[:] = 0
                self.hover_px = None       # 每帧由页面重新标记，避免残留
                if self.current:
                    self.current.draw(self.buf, dt)
                self._overlay(dt)

                glow, scan, contrast, mono_rect, hot_rect, hot_boost = \
                    self._shader_params()
                self.win.present(self.buf, glow, scan, contrast, mono_rect,
                                 hot_rect, hot_boost)

                frames += 1
                if frames % 20 == 0:
                    self.fps = frames / max(1e-6, now - fps_t0)
                clock.tick(60)

            except Exception:
                # 任何异常都不能让整个程序死掉，而且必须让人看得见
                self.log_exc()
                try:
                    self.buf[:] = 0
                    msg = (self.error or "未知错误")
                    self.frame.put(self.buf, 22, 8, "程序遇到错误", "B")
                    self.frame.put(self.buf, 24, 8, msg[:52], "M")
                    self.frame.put(self.buf, 26, 8, "详细堆栈见 out/err.log", "F")
                    self.frame.put(self.buf, 28, 8, "按 ESC 返回上一层，或按 [X] 退出", "F")
                    self.win.present(self.buf, 0.4, 0.3, 0.9)
                except Exception:
                    running = False

        try:
            self.state.values = list(self.values)
            if self.queue is not None:
                self.state.shuffle = bool(self.queue.shuffle)
            self.state.save()
        except Exception:
            pass
        self.player.stop()
        self.win.close()

    # ---------------- 叠加层 ----------------
    def _overlay(self, dt):
        f = self.frame
        buf = self.buf

        # 加载提示：右对齐，末尾贴住右边框
        if self._busy_span:
            c0, c1 = self._busy_span
            f.clear(buf, BUSY_ROW, c0, BUSY_ROW + 1, c1 + 1)
            self._busy_span = None
        if self.busy:
            txt = self.busy
            while f.text_width(txt) > 46 and len(txt) > 1:
                txt = txt[:-1]
            w = f.text_width(txt)
            c = max(2, W - 2 - w)          # 末尾固定在右边框内侧
            f.clear(buf, BUSY_ROW, c, BUSY_ROW + 1, min(W, c + w + 1))
            f.put(buf, BUSY_ROW, c, txt, "B")
            self._busy_span = (c, min(W - 1, c + w))

        if self.notice:
            text, expire = self.notice
            if time.perf_counter() > expire:
                self.notice = None
            else:
                f.put(buf, 47, 2, " " * 60, "F")
                f.put(buf, 47, 2, text[:46], "B")

        # 报错行：25 秒后自动消失，鼠标划过或点一下也能立刻清掉
        if self.error and time.time() < self.error_until:
            f.put(buf, 48, 2, " " * 60, "F")
            f.put(buf, 48, 2, ("! " + self.error)[:56], "B")
            mx, my = self.mouse
            if 48 * CH <= my <= 49 * CH and 2 * CW <= mx <= 60 * CW:
                self.error = None
        elif self.error:
            self.error = None

        # 右上角三个窗口键（等宽等距）
        r0, c0, r1, c1 = DIALOG
        if self.confirm_exit:
            # 整屏压暗 + 对话框自己铺一层不透明底（不然会透出下面的页面）
            buf[:] = (buf * 0.25).astype(np.uint8)
            f.clear(buf, r0, c0, r1 + 1, c1 + 1)
            buf[r0 * CH:(r1 + 1) * CH, c0 * CW:(c1 + 1) * CW] = 12
            f.box(buf, r0, c0, r1, c1, "B")
            f.put(buf, r0 + 2, c0 + 6, "确定要退出吗？", "B")
            f.put(buf, r0 + 4, c0 + 4, "退出后音乐停止，缓存保留", "M")

            # 两个按钮的热区与点击判定用同一组矩形（和文字严格对齐）
            mx, my = self.mouse
            ok_rect, no_rect = dialog_button_rects()
            hov_ok = in_rect(mx, my, ok_rect)
            hov_no = in_rect(mx, my, no_rect)
            if hov_ok:
                self.hover_px = ok_rect
            elif hov_no:
                self.hover_px = no_rect
            f.put(buf, r1 - 2, c0 + 4, "[ 回车 ] 退出", "B" if hov_ok else "M")
            f.put(buf, r1 - 2, c0 + 26, "[ ESC ] 取消", "B" if hov_no else "M")
            f.put(buf, r1 - 4, c0 + 4, "也可以按 Alt+F4 直接关闭", "F")
        else:
            # 右上角三个窗口键：等宽等距，悬停亮 + 辉光
            for rect, col, label in WIN_BTNS:
                x0, y0, x1, y1 = rect
                hov = x0 <= self.mouse[0] <= x1 and y0 <= self.mouse[1] <= y1
                f.put(buf, 1, col, label, "B" if hov else "M")
                if hov:
                    self.hover_px = rect

        if self.show_debug:
            q = self.queue
            cache = 0
            try:
                cache = len(os.listdir(CACHE))
            except Exception:
                pass
            lines = [
                f"FPS {self.fps:5.1f}   页 {self.stack[-1] if self.stack else '-'}",
                f"队列 {q.pos + 1 if q else 0}/{len(q) if q else 0}  "
                f"随机 {'开' if (q and q.shuffle) else '关'}",
                f"预取中 {len(self.prefetch.inflight)}  缓存 {cache} 首",
                f"波形 {self.pages['player'].wv.mode}",
                f"音量 {self.values[0]:.2f} 声场 {self.values[1]:.2f}",
                f"EQ {self.eq_preset or '自定义'}  "
                f"{'旁路' if self.eq.bypass else '生效'}",
                f"窗口 {self.win.win_w}×{self.win.win_h} "
                f"×{self.win.scale:.2f}",
                f"版本 {build_stamp()}",
            ]
            for i, s in enumerate(lines):
                f.put(buf, 6 + i, 112, " " * 30, "F")
                f.put(buf, 6 + i, 112, s[:28], "M")

    # 悬停元素额外加强的辉光倍数（1.0 = 辉光翻倍；越大越像「对比拉到底」的糊光）
    HOVER_BOOST = 3.0
    # 辉光比元素本身再向外扩的像素数（让光晕散出去，才看得见）
    HOVER_PAD = 22

    def _shader_params(self):
        """返回 (glow, scan, contrast, mono_rect, hot_rect, hot_boost)"""
        hot_rect = None
        if self.hover_px:
            x0, y0, x1, y1 = self.hover_px
            p = self.HOVER_PAD
            x0, y0 = max(0, x0 - p), max(0, y0 - p)
            x1, y1 = min(IW, x1 + p), min(IH, y1 + p)
            # 缓冲区坐标（原点左上）→ GL 坐标（原点左下）
            hot_rect = (float(x0), float(IH - y1), float(x1), float(IH - y0))
        if self.current is not None:
            if self.current.name == "player":
                return (0.10 + self.values[3] * 0.95,
                        self.values[4] * 0.85,
                        0.55 + self.values[6] * 0.85,
                        None, hot_rect, self.HOVER_BOOST)
            if self.current.name == "boot":
                # 启动页 Logo 要锐利，辉光压低
                return (0.22, 0.30, 0.95, None, hot_rect, 0.0)
            if self.current.name == "login":
                # 只有二维码那一块用黑白输出，其余保持磷光绿
                return (0.30, 0.25, 0.92, self.current.mono_rect(),
                        hot_rect, self.HOVER_BOOST)
        return (0.45, 0.38, 0.92, None, hot_rect, self.HOVER_BOOST)
