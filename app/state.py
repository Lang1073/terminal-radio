# -*- coding: utf-8 -*-
"""应用状态持久化：上次播放、最近播放、推子位置、均衡器

存 out/state.json，体积很小（最多 20 首记录）。
"""
import json
import os
import threading

from .paths import STATE as PATH

MAX_RECENT = 20


class State:
    def __init__(self):
        self.last = None          # {pid, sid, pos, name, artist, dur, cover, path?}
        self.recent = []          # 同上结构的列表，最新的在前
        self.values = None        # 推子位置
        self.eq = None            # 十段均衡增益（dB）
        self.eq_preset = ""
        self.eq_custom = None      # 自定义均衡预设（手动调出来后自动存）
        self.last_dir = ""        # 本地播放页上次停留的目录
        self.lyric_offset = 0.0   # 歌词手动对齐偏移（秒）
        self.cache_keep = 8       # 离线缓存保留几首
        self.shuffle = False
        self._lock = threading.Lock()
        self._dirty = False
        self.load()

    # ---------- 读写 ----------
    def load(self):
        try:
            with open(PATH, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            self.last = d.get("last")
            self.recent = (d.get("recent") or [])[:MAX_RECENT]
            self.values = d.get("values")
            self.eq = d.get("eq")
            self.eq_preset = d.get("eq_preset") or ""
            self.eq_custom = d.get("eq_custom")
            self.lyric_offset = float(d.get("lyric_offset") or 0.0)
            self.cache_keep = int(d.get("cache_keep") or 8)
            self.last_dir = d.get("last_dir") or ""
            self.shuffle = bool(d.get("shuffle"))
        except Exception:
            pass

    def save(self):
        data = {
            "last": self.last,
            "recent": self.recent[:MAX_RECENT],
            "values": self.values,
            "eq": self.eq,
            "eq_preset": self.eq_preset,
            "eq_custom": self.eq_custom,
            "lyric_offset": self.lyric_offset,
            "cache_keep": self.cache_keep,
            "last_dir": self.last_dir,
            "shuffle": self.shuffle,
        }
        try:
            os.makedirs(os.path.dirname(PATH), exist_ok=True)
            tmp = PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False)
            os.replace(tmp, PATH)
        except Exception:
            pass

    # ---------- 记录 ----------
    @staticmethod
    def song_key(s):
        return str(s.get("id"))

    def record(self, pid, song, pos=0.0):
        """开始播放某首时调用"""
        item = {
            "pid": pid,
            "sid": self.song_key(song),
            "name": song.get("name", ""),
            "artist": song.get("artist", ""),
            "dur": song.get("dur", 0),
            "cover": song.get("cover", ""),
            "pos": float(pos),
        }
        if song.get("path"):
            item["path"] = song["path"]
        with self._lock:
            self.last = item
            self.recent = [r for r in self.recent
                           if not (r.get("pid") == pid and r.get("sid") == item["sid"])]
            self.recent.insert(0, dict(item))
            del self.recent[MAX_RECENT:]
            self._dirty = True

    def update_pos(self, pos):
        with self._lock:
            if self.last:
                self.last["pos"] = float(pos)
                self._dirty = True

    def mark_dirty(self):
        self._dirty = True

    def flush_if_needed(self):
        if self._dirty:
            self._dirty = False
            self.save()
