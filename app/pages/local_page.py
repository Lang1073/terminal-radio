# -*- coding: utf-8 -*-
"""本地文件 / 离线缓存页

为什么需要它：
  1. 断网降级——缓存里的歌（out/cache）照样能听
  2. 自己的 mp3/flac 也能听，不用走网易云
  3. 别人拿到这个程序后，不登录也能马上有得听

浏览模型：
  roots（离线缓存 / 音乐库 / 各个磁盘）→ 目录 → 文件
  回车 = 进目录或放歌（放歌时把整个目录当播放列表）
"""
import os
import threading

import pygame

from ..config import W, LIST_COLS, LIST_TOP, LIST_ROWS, CH, CW, fmt_time
from ..paths import AUDIO_EXTS, CACHE, MUSIC
from .base import Page

LEFT_C = 2          # 左栏起始列
LEFT_W = 42         # 左栏宽度（字符）
DETAIL_ROW = 12


def human_size(n):
    try:
        n = float(n)
    except Exception:
        return "-"
    for unit in ("B", "K", "M", "G"):
        if n < 1024 or unit == "G":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024.0
    return "-"


def _sort_key(name):
    """让「2 首」「10 首」按数字顺序排，而不是 10 在 2 前面"""
    out = []
    num = ""
    for ch in name.lower():
        if ch.isdigit():
            num += ch
        else:
            if num:
                out.append((0, int(num), ""))
                num = ""
            out.append((1, 0, ch))
    if num:
        out.append((0, int(num), ""))
    return out


def songs_of_dir(folder):
    """目录下所有音频 → 歌曲列表（给队列用）"""
    out = []
    try:
        names = sorted(os.listdir(folder), key=_sort_key)
    except Exception:
        return out
    for name in names:
        if not name.lower().endswith(AUDIO_EXTS):
            continue
        p = os.path.join(folder, name)
        if not os.path.isfile(p):
            continue
        out.append({
            "id": "file:" + p,
            "name": os.path.splitext(name)[0],
            "artist": "",
            "artistIds": [], "artistNames": [],
            "album": "",
            "cover": "",
            "dur": 0,
            "path": p,
        })
    return out


class LocalPage(Page):
    name = "local"

    def __init__(self, app):
        super().__init__(app)
        self.mode = "roots"         # roots / fs / cache
        self.path = ""
        self.sel = 0
        self.start = 0
        self.entries = []           # 当前显示行
        self.hover = None
        self.scanning = False
        self.info = {}              # path -> 详情文本
        self._click = (-1, 0.0)
        self._info_busy = set()

    # ---------------- 生命周期 ----------------
    def enter(self, **kwargs):
        self.hover = None
        if kwargs.get("resume"):
            self._refresh()
            return
        last = self.app.state.last_dir
        if kwargs.get("path"):
            self._goto_dir(kwargs["path"])
        elif last and os.path.isdir(last):
            self._goto_dir(last)
        else:
            self.mode = "roots"
            self.path = ""
            self._refresh()

    def leave(self):
        try:
            self.app.state.last_dir = self.path if self.mode == "fs" else ""
        except Exception:
            pass

    # ---------------- 数据 ----------------
    def _roots(self):
        rows = [
            {"kind": "cache", "label": "离线缓存", "sub": "断网也能听"},
            {"kind": "dir", "label": "音乐库", "path": MUSIC,
             "sub": "把 mp3/flac 丢进 music 文件夹"},
        ]
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZAB":
            root = letter + ":\\"
            if os.path.exists(root):
                rows.append({"kind": "dir", "label": root, "path": root,
                             "sub": "本地磁盘"})
        return rows

    def _refresh(self):
        if self.mode == "roots":
            self.entries = self._roots()
        elif self.mode == "cache":
            from ..queue_mgr import cached_songs
            songs = cached_songs()
            self.entries = [{"kind": "song", "song": s, "label": s.get("name", ""),
                             "sub": s.get("artist", "")} for s in songs]
        else:
            self.entries = self._scan_dir(self.path)
        if self.entries:
            self.sel = max(0, min(self.sel, len(self.entries) - 1))
        else:
            self.sel = 0

    def _scan_dir(self, folder):
        rows = []
        parent = os.path.dirname(os.path.abspath(folder).rstrip("\\/"))
        if parent and parent != folder:
            rows.append({"kind": "up", "label": "..  上一级", "sub": parent})
        else:
            rows.append({"kind": "up", "label": "..  返回位置列表", "sub": ""})
        dirs, files = [], []
        try:
            for name in sorted(os.listdir(folder), key=_sort_key):
                p = os.path.join(folder, name)
                try:
                    if os.path.isdir(p):
                        dirs.append({"kind": "dir", "label": name, "path": p,
                                     "sub": ""})
                    elif name.lower().endswith(AUDIO_EXTS):
                        sub = ""
                        if os.path.exists(os.path.splitext(p)[0] + ".lrc"):
                            sub = "有歌词"
                        files.append({"kind": "file", "label": name, "path": p,
                                      "sub": sub})
                except OSError:
                    continue
        except Exception:
            pass
        return rows + dirs + files

    # ---------------- 交互 ----------------
    def _move(self, delta):
        if not self.entries:
            return
        self.sel = max(0, min(len(self.entries) - 1, self.sel + delta))

    def _current(self):
        if 0 <= self.sel < len(self.entries):
            return self.entries[self.sel]
        return None

    def _goto_dir(self, folder):
        try:
            if not os.path.isdir(folder):
                raise OSError
            os.listdir(folder)
        except Exception:
            self.app.notify("打不开这个目录", 2.5)
            return
        self.mode = "fs"
        self.path = folder
        self.sel = 0
        self.start = 0
        self._refresh()

    def _up(self):
        if self.mode == "cache":
            self.mode = "roots"
            self.path = ""
            self._refresh()
            return
        if self.mode == "fs":
            parent = os.path.dirname(os.path.abspath(self.path).rstrip("\\/"))
            if parent and os.path.isdir(parent) and parent != self.path:
                # 磁盘根（C:\) 的上一级就是位置列表
                if len(os.path.abspath(parent)) <= 3:
                    self.mode = "roots"
                    self.path = ""
                    self._refresh()
                else:
                    self._goto_dir(parent)
                return
        self.app.back()

    def _activate(self, idx=None):
        row = self._current() if idx is None else (
            self.entries[idx] if 0 <= idx < len(self.entries) else None)
        if not row:
            return
        kind = row["kind"]
        if kind == "up":
            self._up()
        elif kind == "cache":
            self.mode = "cache"
            self.path = CACHE
            self.sel = 0
            self._refresh()
        elif kind == "dir":
            self._goto_dir(row["path"])
        elif kind == "file":
            self._play_dir(os.path.dirname(row["path"]), row["path"])
        elif kind == "song":
            self._play_cached(row["song"])

    # ---------------- 播放 ----------------
    def _play_dir(self, folder, first_path=None):
        songs = songs_of_dir(folder)
        if not songs:
            self.app.notify("这个目录里没有可播的音频", 2.5)
            return
        idx = 0
        if first_path:
            idx = next((i for i, s in enumerate(songs)
                        if os.path.normcase(s["path"]) == os.path.normcase(first_path)), 0)
        self._start(songs, idx, os.path.basename(folder) or folder)

    def _play_cached(self, song):
        from ..queue_mgr import cached_songs
        songs = cached_songs()
        if not songs:
            self.app.notify("缓存是空的", 2)
            return
        idx = next((i for i, s in enumerate(songs)
                    if str(s.get("id")) == str(song.get("id"))), 0)
        self._start(songs, idx, "离线缓存")

    def _start(self, songs, idx, name):
        from ..queue_mgr import Queue
        app = self.app
        q = Queue(songs)
        q.pid = None
        q.pos = max(0, min(idx, len(songs) - 1))
        app.queue = q
        app.tracks = songs
        app.track_name = name[:16]
        app.playlist_id = None
        app.go("player")
        app.load_async()

    # ---------------- 绘制 ----------------
    def draw(self, buf, dt):
        f = self.frame
        app = self.app

        f.put(buf, 1, LEFT_C, "终端电台", "B")
        from ..ui import widgets
        widgets.text_btn(buf, f, 1, 14, "[<< 返回]",
                         hot=self.hot(14 * CW, 1 * CH, 26 * CW, 2 * CH - 1))
        where = {"roots": "本地 / 离线", "cache": "离线缓存", "fs": "本地文件"}[self.mode]
        f.put(buf, 1, 30, "· " + where, "F")
        if not app.online:
            f.put(buf, 1, 46, "[离线模式]", "M")
        f.put(buf, 1, 100, f"{len(self.entries)} 项", "F")
        f.hline(buf, 2, 1, W - 2, "D")

        self._left(buf, f)
        self._list(buf, f)

        f.hline(buf, 45, 1, W - 2, "D")
        f.put(buf, 46, 2, "方向键/滚轮 选择   回车/双击 进入或播放   P 播放整个目录   "
                          "退格 上一级   ESC 返回", "F")

    def _left(self, buf, f):
        app = self.app
        c = LEFT_C
        f.put(buf, 4, c, "位置", "F")
        loc = {"roots": "（未进入目录）", "cache": CACHE, "fs": self.path}[self.mode]
        shown = loc if len(loc) <= LEFT_W + 6 else "…" + loc[-(LEFT_W + 4):]
        f.put(buf, 5, c, shown[:LEFT_W + 8], "M")

        nfile = sum(1 for e in self.entries if e["kind"] == "file")
        ndir = sum(1 for e in self.entries if e["kind"] == "dir")
        if self.mode == "cache":
            f.put(buf, 7, c, f"缓存曲目 {len(self.entries)} 首", "F")
            f.put(buf, 8, c, f"上限 {self.app.cache_keep} 首（+ / - 调整）", "F")
        else:
            f.put(buf, 7, c, f"目录 {ndir} 个 · 音频 {nfile} 个", "F")

        f.put(buf, 10, c, "选中", "F")
        row = self._current()
        if row is None:
            f.put(buf, DETAIL_ROW, c, "（空）", "F")
            return

        if row["kind"] in ("file", "song"):
            name = row["label"]
            f.put(buf, DETAIL_ROW, c, name[:LEFT_W], "B")
            if len(name) > LEFT_W:
                f.put(buf, DETAIL_ROW + 1, c, name[LEFT_W:LEFT_W * 2], "B")
                self._detail_row = DETAIL_ROW + 2
            else:
                self._detail_row = DETAIL_ROW + 1
            info = self._info_for(row)
            r = self._detail_row
            f.put(buf, r, c, info[:LEFT_W], "M")
            f.put(buf, r + 1, c, self._size_line(row), "F")
            if row.get("sub"):
                f.put(buf, r + 2, c, row["sub"], "F")
        else:
            f.put(buf, DETAIL_ROW, c, row["label"][:LEFT_W], "B")
            f.put(buf, DETAIL_ROW + 1, c, (row.get("sub") or "")[:LEFT_W], "M")
            if row["kind"] == "cache":
                from ..queue_mgr import cached_songs
                n = len(cached_songs())
                f.put(buf, DETAIL_ROW + 3, c, f"共 {n} 首缓存", "F")
                f.put(buf, DETAIL_ROW + 4, c, "断网时也能播这些", "F")

        # 底部小贴士
        tip_row = 34
        f.put(buf, tip_row, c, "提示", "F")
        tips = {
            "roots": ["「音乐库」= 程序目录下的 music 文件夹",
                      "把 mp3/flac 丢进去就能在这里看到",
                      "同目录放同名 .lrc 会自动显示歌词"],
            "cache": [f"缓存 = 联网听过的歌，最多留 {self.app.cache_keep} 首",
                      "想留更多可以把文件挪到 music/"],
            "fs": ["回车播放整个目录（当前文件起）",
                   "有 .lrc 同名文件的会显示歌词"],
        }.get(self.mode, [])
        for i, s in enumerate(tips):
            f.put(buf, tip_row + 1 + i, c, s[:LEFT_W], "F")

    def _info_for(self, row):
        """格式/采样率/声道（只对选中项算一次，不卡列表）"""
        p = row.get("path")
        if not p:
            dur = row.get("song", {}).get("dur") or 0
            return f"网易云缓存 · {fmt_time(dur)}" if dur else "网易云缓存"
        cached = self.info.get(p)
        if cached:
            return cached
        if p not in self._info_busy:
            self._info_busy.add(p)

            def worker():
                txt = "读取失败"
                try:
                    import soundfile as sf
                    inf = sf.info(p)
                    txt = (f"{inf.format} · {inf.samplerate // 1000}K · "
                           f"{'立体声' if inf.channels > 1 else '单声道'} · "
                           f"{fmt_time(inf.frames / inf.samplerate)}")
                except Exception:
                    pass
                self.info[p] = txt
                self._info_busy.discard(p)

            threading.Thread(target=worker, daemon=True).start()
        return "读取中…"

    def _size_line(self, row):
        p = row.get("path")
        if not p:
            return ""
        try:
            return human_size(os.path.getsize(p))
        except Exception:
            return "-"

    def _list(self, buf, f):
        c = LIST_COLS
        if not self.entries:
            f.put(buf, LIST_TOP + 2, c, "这里什么都没有", "F")
            if self.mode == "cache":
                f.put(buf, LIST_TOP + 4, c, "先联网听几首，缓存就有了", "F")
            return
        total = len(self.entries)
        self.start = max(0, min(self.sel - LIST_ROWS // 2, max(0, total - LIST_ROWS)))
        for i in range(LIST_ROWS):
            di = self.start + i
            if di >= total:
                break
            e = self.entries[di]
            r = LIST_TOP + i
            on = (di == self.sel)
            hov = (self.hover == di and not on)
            f.put(buf, r, c - 2, ">" if on else ("▸" if hov else " "), "B")
            f.put(buf, r, c, f"{di + 1:02d}", "B" if on else "F")
            if hov:
                self.set_glow(r, c - 2, r, 156)
            kind = e["kind"]
            if kind == "up":
                f.put(buf, r, c + 4, e["label"], "B" if on else "M")
                continue
            if kind == "cache":
                f.put(buf, r, c + 4, "[缓存]", "B" if on else "M")
                f.put(buf, r, c + 12, e["label"], "B" if on else "M")
                f.put(buf, r, c + 34, "断网可播", "F")
                continue
            if kind == "dir":
                f.put(buf, r, c + 4, "DIR", "D")
                nm = e["label"]
                if not nm.endswith(("\\", "/", ":")):
                    nm += "\\"
                f.put(buf, r, c + 8, nm[:30], "B" if on else "M")
                continue
            # 文件 / 缓存曲目
            f.put(buf, r, c + 4, "AUD", "D")
            f.put(buf, r, c + 8, e["label"][:40], "B" if on else ("M" if hov else "F"))
            if kind == "song":
                s = e["song"]
                f.put(buf, r, c + 52, (s.get("artist") or "")[:22], "M" if on else "F")
                f.put(buf, r, c + 78, fmt_time(s.get("dur", 0)), "B" if on else "D")
            else:
                if e.get("sub"):
                    f.put(buf, r, c + 52, e["sub"], "M" if on else "F")
                f.put(buf, r, c + 78, self._size_line(e), "D")

    # ---------------- 事件 ----------------
    def handle_key(self, k):
        if k == pygame.K_ESCAPE:
            self._up()
        elif k == pygame.K_BACKSPACE:
            self._up()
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
            self.sel = max(0, len(self.entries) - 1)
        elif k in (pygame.K_RETURN, pygame.K_SPACE):
            self._activate()
        elif k == pygame.K_p:
            self._play_all()
        elif k == pygame.K_r:
            self._refresh()
            self.app.notify("已刷新", 1.2)
        elif k in (pygame.K_PLUS, pygame.K_EQUALS, pygame.K_KP_PLUS):
            self._set_cache_keep(self.app.cache_keep + 1)
        elif k in (pygame.K_MINUS, pygame.K_KP_MINUS):
            self._set_cache_keep(self.app.cache_keep - 1)
        else:
            return False
        return True

    def _set_cache_keep(self, n):
        app = self.app
        app.cache_keep = max(1, min(50, int(n)))
        app.state.mark_dirty()
        app.notify(f"缓存上限 {app.cache_keep} 首（下次清理生效）", 2)

    def _play_all(self):
        if self.mode == "cache":
            from ..queue_mgr import cached_songs
            songs = cached_songs()
            if songs:
                self._start(songs, 0, "离线缓存")
            else:
                self.app.notify("缓存是空的", 2)
            return
        if self.mode == "fs":
            self._play_dir(self.path)
            return
        self.app.notify("先进入一个目录", 2)

    def handle_wheel(self, dy):
        if not self.entries:
            return False
        self._move(-dy)
        return True

    def handle_mouse_move(self, mx, my):
        if mx < (LIST_COLS - 2) * CW or not (LIST_TOP * CH <= my <= (LIST_TOP + LIST_ROWS) * CH):
            self.hover = None
            return
        row = (my // CH) - LIST_TOP
        di = self.start + row
        self.hover = di if 0 <= di < len(self.entries) else None

    def handle_mouse_down(self, mx, my):
        if 14 * CW <= mx <= 26 * CW and 1 * CH <= my <= 2 * CH:
            self._up()
            return True
        if mx < (LIST_COLS - 2) * CW:
            return False
        if not (LIST_TOP * CH <= my <= (LIST_TOP + LIST_ROWS) * CH):
            return False
        row = (my // CH) - LIST_TOP
        di = self.start + row
        if not (0 <= di < len(self.entries)):
            return False
        self.sel = di
        if self.dbl_click(di):
            self._activate(di)
        return True
