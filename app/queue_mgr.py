# -*- coding: utf-8 -*-
"""播放队列 + 预取：随机顺序提前决定，下一首提前下好

缓存目录同时充当「离线曲库」：每下一首就往 out/cache/index.json 里记一条
元数据（歌名/歌手/封面），断网时本地页可以直接把缓存列出来播。
"""
import json
import os
import random
import threading

from . import ncm, player, paths

MIN_BYTES = 100 * 1024
INDEX_LOCK = threading.Lock()


def _valid(path):
    return os.path.exists(path) and os.path.getsize(path) > MIN_BYTES


# ---------------------------------------------------------------- 缓存索引
def load_index():
    try:
        with open(paths.CACHE_INDEX, "r", encoding="utf-8") as fh:
            d = json.load(fh)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return {}


def save_index(idx):
    try:
        os.makedirs(os.path.dirname(paths.CACHE_INDEX), exist_ok=True)
        tmp = paths.CACHE_INDEX + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(idx, fh, ensure_ascii=False)
        os.replace(tmp, paths.CACHE_INDEX)
    except Exception:
        pass


def note_cache(song, ext):
    """下载完成后记一条元数据（给离线列表用）"""
    try:
        sid = str(song.get("id"))
    except Exception:
        return
    if not sid:
        return
    with INDEX_LOCK:
        idx = load_index()
        idx[sid] = {
            "id": song.get("id"),
            "name": song.get("name", ""),
            "artist": song.get("artist", ""),
            "album": song.get("album", ""),
            "dur": song.get("dur", 0),
            "cover": song.get("cover", ""),
            "ext": ext,
        }
        save_index(idx)


def cached_songs():
    """离线缓存目录 → 歌曲列表（带元数据，按最近使用排序）"""
    out = []
    if not os.path.isdir(player.CACHE):
        return out
    idx = load_index()
    files = []
    for name in os.listdir(player.CACHE):
        if name.endswith(".part") or name.lower().endswith(".json"):
            continue
        p = os.path.join(player.CACHE, name)
        if not _valid(p):
            continue
        stem = os.path.splitext(name)[0]
        files.append((stem, p))
    files.sort(key=lambda kv: os.path.getmtime(kv[1]), reverse=True)
    for stem, p in files:
        meta = idx.get(stem) or {}
        out.append({
            "id": meta.get("id", stem),
            "name": meta.get("name") or stem,
            "artist": meta.get("artist", ""),
            "album": meta.get("album", ""),
            "dur": meta.get("dur", 0),
            "cover": meta.get("cover", ""),
            "path": p,
            "cached": True,
        })
    return out


class Queue:
    """曲目顺序管理。随机模式下，整串顺序在开始时决定，所以"下一首"是确定的"""

    def __init__(self, songs):
        self.songs = songs
        self.pid = None          # 所属歌单 id（用于记录播放历史）
        self.order = list(range(len(songs)))
        self.pos = 0
        self.shuffle = False
        self.loop = "all"        # off 不循环 / all 列表循环 / one 单曲循环

    # ---------- 播放推进 ----------
    LOOP_MODES = ("all", "one", "off")

    def cycle_loop(self):
        i = self.LOOP_MODES.index(self.loop)
        self.loop = self.LOOP_MODES[(i + 1) % len(self.LOOP_MODES)]
        return self.loop

    def loop_label(self):
        return {"all": "列表", "one": "单曲", "off": "关"}.get(self.loop, "?")

    def advance(self):
        """播完推进到下一首。返回 False 表示应该停下来"""
        if not self.order:
            return False
        if self.loop == "one":
            return True                     # 位置不动，重播
        if self.pos + 1 < len(self.order):
            self.pos += 1
            return True
        if self.loop == "all":
            if len(self.order) <= 1:
                return False                # 只有一首就别无限循环
            self.pos = 0
            return True
        return False                        # loop == off 且到底了

    # ---------- 顺序 ----------
    def set_shuffle(self, on):
        if on == self.shuffle:
            return
        cur = self.current_index()
        self.shuffle = on
        if on:
            rest = [i for i in self.order if i != cur]
            random.shuffle(rest)
            self.order = [cur] + rest
            self.pos = 0
        else:
            self.order = list(range(len(self.songs)))
            self.pos = self.order.index(cur)

    def current_index(self):
        return self.order[self.pos] if self.order else 0

    def peek(self, offset):
        """看偏移后的曲目索引；不移动当前位置"""
        if not self.order:
            return None
        p = self.pos + offset
        if 0 <= p < len(self.order):
            return self.order[p]
        return None

    def step(self, delta):
        if not self.order:
            return None
        self.pos = (self.pos + delta) % len(self.order)
        return self.current_index()

    def __len__(self):
        return len(self.songs)


class Prefetcher:
    """后台预取：取地址 + 下载，避免切歌时干等"""

    def __init__(self, keep=6):
        self.lock = threading.Lock()
        self.inflight = set()
        self.ready = {}
        self.keep = keep

    # ---------- 单曲取地址 + 缓存 ----------
    def cache_path(self, song_id):
        base = os.path.join(player.CACHE, str(song_id))
        for ext in (".flac", ".mp3", ".wav", ".ogg", ".m4a"):
            if _valid(base + ext):
                return base + ext
        return None

    def resolve(self, song):
        """同步：已有缓存就直接返回，否则取地址并下载"""
        if song.get("path"):
            # 本地文件 / 缓存文件，不需要联网
            return song["path"] if os.path.exists(song["path"]) else None

        hit = self.cache_path(song["id"])
        if hit:
            return hit

        r = ncm.song_url(song["id"])
        if not r.get("ok"):
            self.ready[song["id"]] = None
            return None

        url = r["url"]
        ext = ".flac" if ".flac" in url.lower() else ".mp3"
        dest = os.path.join(player.CACHE, str(song["id"]) + ext)
        part = dest + ".part"
        try:
            player.download(url, part)
            os.replace(part, dest)
        except Exception:
            try:
                os.remove(part)
            except OSError:
                pass
            return None
        note_cache(song, ext)
        return dest

    # ---------- 后台预取 ----------
    def prefetch(self, song):
        if song is None or song.get("path"):
            return
        sid = song["id"]
        if self.cache_path(sid):
            return
        with self.lock:
            if sid in self.inflight:
                return
            self.inflight.add(sid)

        def work():
            try:
                self.resolve(song)
            finally:
                with self.lock:
                    self.inflight.discard(sid)

        threading.Thread(target=work, daemon=True).start()

    def warm(self, queue, offsets=(-1, 1, 2)):
        """预热当前曲目附近若干首"""
        for off in offsets:
            idx = queue.peek(off)
            if idx is not None:
                self.prefetch(queue.songs[idx])

    # ---------- 缓存清理 ----------
    def prune(self, protect_ids, extra=6):
        """保护当前曲目与预取中的，另外按时间留最近 extra 首（离线时能听）

        index.json 永远不动。extra=0 就退化成「只留当前」。
        """
        if not os.path.isdir(player.CACHE):
            return
        keep = {str(i) for i in protect_ids}
        with self.lock:
            busy = set(self.inflight)
        items = []
        for name in os.listdir(player.CACHE):
            if name.endswith(".part") or name.lower().endswith(".json"):
                continue
            p = os.path.join(player.CACHE, name)
            items.append((os.path.splitext(name)[0], p))
        items.sort(key=lambda kv: os.path.getmtime(kv[1]), reverse=True)
        for i, (stem, p) in enumerate(items):
            if stem in keep or int_safe(stem) in busy or i < extra:
                continue
            try:
                os.remove(p)
            except OSError:
                pass
        self.trim_index()

    def trim_index(self):
        """索引里只留文件还在的条目，避免越积越多"""
        if not os.path.isdir(player.CACHE):
            return
        with INDEX_LOCK:
            idx = load_index()
            alive = {os.path.splitext(n)[0] for n in os.listdir(player.CACHE)
                     if not n.lower().endswith(".json")}
            new = {k: v for k, v in idx.items() if k in alive}
            if len(new) != len(idx):
                save_index(new)


def int_safe(s):
    try:
        return int(s)
    except (TypeError, ValueError):
        return -1
