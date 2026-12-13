# -*- coding: utf-8 -*-
"""音频播放引擎：下载 → 解码 → sounddevice 输出，支持暂停/跳转/音量"""
import os
import threading
import urllib.request

import numpy as np
import soundfile as sf
import sounddevice as sd

from .paths import CACHE

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def download(url, dest, referer="https://music.163.com/"):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": referer,
    })
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            f.write(chunk)
    return os.path.getsize(dest)


class Player:
    def __init__(self):
        self.buf = None
        self.sr = 44100
        self.pos = 0
        self.playing = False
        self.volume = 0.8
        self.stream = None
        self.lock = threading.Lock()
        self.on_finish = None
        # 可视化用的环形缓冲：回调把输出块写进来，渲染线程读
        self.RING = 131072
        self.ring = np.zeros((self.RING, 2), np.float32)
        self.widx = 0
        self.total_written = 0
        # 可调参数
        self._vol = 0.8       # 平滑后的音量
        self._fade = 0        # 跳转后的淡入剩余采样数
        self.width = 1.0      # 声场宽度 0=单声道 1=原始
        self.balance = 0.5    # 平衡 0=全左 0.5=居中 1=全右
        self.eq = None        # 十段均衡器（app 里注入）

    # ---------- 装载 ----------
    def load_file(self, path):
        data, sr = sf.read(path, dtype="float32", always_2d=True)
        if data.shape[1] == 1:
            data = np.repeat(data, 2, axis=1)
        with self.lock:
            self.buf = data
            self.sr = sr
            self.pos = 0
            self.playing = False
            self._fade = int(0.06 * sr)   # 切歌 60ms 淡入
        if self.eq is not None:
            self.eq.set_gains(self.eq.gains, sr)
            self.eq.reset()
        self._open()

    def _open(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        if self.buf is None:
            return
        self.stream = sd.OutputStream(
            samplerate=self.sr, channels=2, dtype="float32",
            blocksize=1024, callback=self._cb,
        )
        self.stream.start()

    # ---------- 回调 ----------
    def _cb(self, outdata, frames, time_info, status):
        with self.lock:
            if not self.playing or self.buf is None:
                outdata[:] = 0
                return
            i = int(self.pos)
            j = min(i + frames, len(self.buf))
            n = max(0, j - i)
            if n:
                # 音量逐块线性渐变，避免突变爆音
                cur = self._vol
                tgt = self.volume
                ramp = np.linspace(cur, tgt, n, dtype=np.float32)
                self._vol = tgt
                seg = self.buf[i:j]
                # 均衡器：只看整块的 1024 样本（分块滤波要求定长）
                if self.eq is not None and n == 1024:
                    seg = self.eq.process(seg)
                seg = seg * ramp[:, None]
                # 跳转后的淡入
                if self._fade > 0:
                    f = min(self._fade, n)
                    seg[:f] *= np.linspace(0.0, 1.0, f, dtype=np.float32)[:, None]
                    self._fade -= f
                if self.width < 0.999:
                    mid = (seg[:, 0] + seg[:, 1]) * 0.5
                    side = (seg[:, 0] - seg[:, 1]) * 0.5 * self.width
                    seg = np.stack([mid + side, mid - side], axis=1)
                if abs(self.balance - 0.5) > 0.005:
                    gL = min(1.0, 2.0 * (1.0 - self.balance))
                    gR = min(1.0, 2.0 * self.balance)
                    seg = seg * np.array([gL, gR], np.float32)
                outdata[:n] = seg
            if n < frames:
                outdata[n:] = 0
            self.pos = j
            # 写环形缓冲（给可视化用）
            block = outdata[:frames]
            idx = self.widx
            end = idx + frames
            if end <= self.RING:
                self.ring[idx:end] = block
            else:
                cut = self.RING - idx
                self.ring[idx:] = block[:cut]
                self.ring[:end - self.RING] = block[cut:]
            self.widx = end % self.RING
            self.total_written += frames
            finished = self.pos >= len(self.buf) - 1
            if finished:
                self.playing = False
        if finished and self.on_finish:
            threading.Thread(target=self.on_finish, daemon=True).start()

    # ---------- 控制 ----------
    def play(self):
        with self.lock:
            if self.buf is not None and self.pos >= len(self.buf) - 1:
                self.pos = 0
            self.playing = True

    def pause(self):
        with self.lock:
            self.playing = False

    def toggle(self):
        if self.playing:
            self.pause()
        else:
            self.play()
        return self.playing

    def seek(self, sec):
        with self.lock:
            if self.buf is None:
                return
            self.pos = int(np.clip(sec * self.sr, 0, max(0, len(self.buf) - 1)))
            if self.eq is not None:
                self.eq.reset()

            self._fade = int(0.015 * self.sr)   # 15ms 淡入
    def position(self):
        with self.lock:
            return self.pos / self.sr if self.sr else 0.0

    def duration(self):
        return len(self.buf) / self.sr if self.buf is not None else 0.0

    def stop(self):
        with self.lock:
            self.playing = False
            self.buf = None
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None

    # ---------- 可视化数据 ----------
    def latest(self, n=2048):
        """最近 n 个采样的单声道副本"""
        n = int(min(n, self.RING))
        with self.lock:
            end = self.widx
            if end >= n:
                chunk = self.ring[end - n:end].copy()
            else:
                chunk = np.concatenate([self.ring[self.RING - (n - end):], self.ring[:end]])
        return chunk.mean(axis=1)

    def spectrum(self, bands=15, nfft=2048, sr=None):
        """对数分频的能量，归一化到 0..1（带平滑）"""
        sr = sr or self.sr
        x = self.latest(nfft)
        if len(x) < 64:
            return getattr(self, "_spec_last", np.zeros(bands, np.float32))
        w = np.hanning(len(x))
        spec = np.abs(np.fft.rfft(x * w)) / (len(x) * 0.5)   # 归一化到振幅
        freqs = np.fft.rfftfreq(len(x), 1.0 / sr)
        out = np.zeros(bands, np.float32)
        edges = np.geomspace(40.0, 16000.0, bands + 1)
        for i in range(bands):
            m = (freqs >= edges[i]) & (freqs < edges[i + 1])
            out[i] = spec[m].max() if m.any() else 0.0
        db = 20 * np.log10(out + 1e-7)          # 大致落在 -70..0
        norm = np.clip((db + 52) / 34.0, 0, 1)  # -52dB 算静音，-18dB 顶格
        prev = getattr(self, "_spec_last", np.zeros(bands, np.float32))
        sm = np.where(norm > prev, prev * 0.35 + norm * 0.65, prev * 0.82 + norm * 0.18)
        self._spec_last = sm.astype(np.float32)
        return self._spec_last


def fmt_time(sec):
    sec = max(0, int(sec))
    return f"{sec // 60:02d}:{sec % 60:02d}"
