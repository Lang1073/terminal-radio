# -*- coding: utf-8 -*-
"""封面缓存：后台下载 + 失败重试 + 尺寸按需放大

界面线程只调用 get()，永远立即返回，不会阻塞。
"""
import threading
import time

from . import rack as rack_mod


class CoverCache:
    def __init__(self, size=40, retries=3, retry_delay=4.0, px=64):
        self.size = size
        self.retries = retries
        self.retry_delay = retry_delay
        self.px = px
        self.images = {}          # key -> ndarray(px,px)
        self.state = {}           # key -> "loading" | "failed" | "ok"
        self.tries = {}           # key -> 次数
        self.next_try = {}        # key -> 最早重试时间
        self._big = (None, None)  # ((key,w,h), ndarray)
        self._hires = (None, None)   # (key, 高清图)
        self.lock = threading.Lock()

    # ---------- 查询 ----------
    def get(self, key, url):
        """返回 px×px 灰度图；没准备好返回 None（后台自动下载）"""
        if not key:
            return None
        with self.lock:
            img = self.images.get(key)
            if img is not None:
                return img
            now = time.time()
            st = self.state.get(key)
            if st == "loading":
                return None
            if st == "failed":
                if self.tries.get(key, 0) >= self.retries:
                    return None
                if now < self.next_try.get(key, 0):
                    return None
            self.state[key] = "loading"
            self.tries[key] = self.tries.get(key, 0) + 1

        def worker():
            img = None
            try:
                img = rack_mod.load_cover(url, size=self.px)
            except Exception:
                img = None
            with self.lock:
                if img is None:
                    self.state[key] = "failed"
                    self.next_try[key] = time.time() + self.retry_delay
                else:
                    self.images[key] = img
                    self.state[key] = "ok"

        threading.Thread(target=worker, daemon=True).start()
        return None

    def status(self, key):
        with self.lock:
            if self.images.get(key) is not None:
                return "ok"
            if self.state.get(key) == "failed" and \
                    self.tries.get(key, 0) >= self.retries:
                return "failed"
            return "loading"

    def hires(self, key, url, px=1024):
        """高清封面（放大展示用），只缓存一份，不占常驻内存"""
        if not key:
            return None
        with self.lock:
            cached = getattr(self, "_hires", None)
            if cached and cached[0] == key:
                return cached[1]
            if getattr(self, "_hires_busy", None) == key:
                return None
            self._hires_busy = key

        img = None
        try:
            img = rack_mod.load_cover(url, size=px)
        except Exception:
            img = None
        with self.lock:
            self._hires_busy = None
            if img is not None:
                self._hires = (key, img)
        return None if img is None else img

    def big(self, key, w, h):
        """按目标尺寸放大（只缓存一份）"""
        if self._big[0] == (key, w, h) and self._big[1] is not None:
            return self._big[1]
        with self.lock:
            small = self.images.get(key)
        if small is None:
            return None
        big = rack_mod.upscale(small, w, h)
        self._big = ((key, w, h), big)
        return big

