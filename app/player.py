# -*- coding: utf-8 -*-
"""音频播放引擎：下载 → 解码 → sounddevice 输出，支持暂停/跳转/音量"""
import os
import threading
import time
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
        self._dev = None          # 当前流打开时用的输出设备编号
        self._cb_time = 0.0       # 最近一次音频回调的时间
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
        # 拖磁带时的「倒带」音效（彩蛋）：程序合成，不占安装包体积
        self._fx = None       # (n,2) float32 循环缓冲
        self._fx_on = False   # 是否正在拖动磁带
        self._fx_gain = 0.0   # 当前音量（做淡入淡出，避免咔哒）
        self._fx_pos = 0
        self._fx_rate = 1.0   # 播放倍率（拖得越快音调越高）
        self._mute = False    # 拖磁带时静音音乐，只留效果声

    # ---------- 磁带拖动音效 ----------
    def set_tape_fx(self, on, rate=1.0):
        """拖动磁带时打开/关闭倒带音效（只有拖动才会有）

        rate：播放倍率，拖得越快音调越高，像真的在快卷
        """
        self._fx_on = bool(on)
        self._fx_rate = max(0.6, min(3.0, float(rate or 1.0)))
        if on and self._fx is None:
            # 质地预设：默认 B（厚重），可用环境变量换 RADIO_TAPE_FX=A / C
            self._make_fx(os.environ.get("RADIO_TAPE_FX", "B"))

    def set_mute(self, on):
        """拖磁带时把音乐静音（否则会听到快速刷音频的怪声）"""
        self._mute = bool(on)

    # 三种质感预设（A 平衡 / B 厚重 / C 机械），方便用耳朵挑
    FX_PROFILES = {
        "A": dict(whine=0.34, clat=0.26, body=0.55, air=0.60,
                  sat=1.9, gain=0.62, scrub=0.20, lp=0.0),
        "B": dict(whine=0.24, clat=0.30, body=1.05, air=0.75,
                  sat=2.8, gain=0.72, scrub=0.26, lp=0.45),
        "C": dict(whine=0.20, clat=0.66, body=0.42, air=0.32,
                  sat=2.2, gain=0.66, scrub=0.18, lp=0.25),
    }

    def _make_fx(self, profile="B"):
        """合成倒带的「机械层」：电机啸叫 + 齿轮颤响 + 箱体低鸣 + 气流

        真正像倒带的主体声音是「磁带内容被高速卷过」——那部分在 _mix_fx 里
        直接从歌曲缓冲高速取样得到，所以这里只做机械噪声和"箱体"厚度。
        """
        prof = self.FX_PROFILES.get(profile, self.FX_PROFILES["B"])
        self._fx_prof = prof
        sr = int(self.sr or 44100)
        t = np.arange(sr) / float(sr)
        rng = np.random.default_rng(11)

        # ① 电机啸叫：2.2k → 4.2k 扫频，叠加 13Hz 颤音和 20Hz 抖动
        f = 2200.0 + 2000.0 * t + 120.0 * np.sin(2 * np.pi * 13.0 * t)
        ph = 2 * np.pi * np.cumsum(f) / sr
        whine = np.sin(ph).astype(np.float32) * (
            0.55 + 0.45 * np.sin(2 * np.pi * 20.0 * t))

        # ② 齿轮颤响：每 0.035 秒一个极短的「哒」，音量随机
        clat = np.zeros(sr, np.float32)
        step = max(1, int(sr * 0.035))
        nlen = max(1, int(sr * 0.003))
        tk = np.linspace(0.0, 1.0, nlen, dtype=np.float32)
        click = (np.sin(2 * np.pi * 3200.0 * tk) * np.exp(-tk * 8.0)).astype(np.float32)
        for k in range(0, sr - nlen, step):
            clat[k:k + nlen] += click * (0.4 + 0.6 * rng.random())

        # ③ 箱体低鸣：底盘/机壳共鸣（88Hz + 132Hz + 176Hz），随转动起伏
        body = ((0.62 * np.sin(2 * np.pi * 88.0 * t)
                 + 0.32 * np.sin(2 * np.pi * 132.0 * t)
                 + 0.16 * np.sin(2 * np.pi * 176.0 * t))
                * (0.55 + 0.45 * np.sin(2 * np.pi * 9.0 * t))).astype(np.float32)

        # ④ 气流/走带摩擦：中频带通噪声（~320Hz），14Hz 起伏，给"厚度"
        noise = rng.standard_normal(sr).astype(np.float32)
        spec = np.fft.rfft(noise)
        fr = np.fft.rfftfreq(sr, 1.0 / sr)
        mask = np.exp(-0.5 * ((np.log(fr + 1.0) - np.log(320.0)) / 0.55) ** 2)
        air = np.fft.irfft(spec * mask, n=sr).astype(np.float32)
        air /= (np.abs(air).max() + 1e-6)
        air *= (0.5 + 0.5 * np.sin(2 * np.pi * 14.0 * t)).astype(np.float32)

        sig = (whine * prof["whine"] + clat * prof["clat"]
               + body * prof["body"] + air * prof["air"])
        # 早期反射（25ms）：听起来像在机壳里有空间，不会"浮在表面"
        refl = int(sr * 0.025)
        sig = sig + 0.28 * np.roll(sig, refl)
        sig *= 0.5 / (np.abs(sig).max() + 1e-6)
        self._fx = np.stack([sig, sig], axis=1).astype(np.float32)
        self._fx_pos = 0
        self._fx_src = 0
        self._fx_lp = 0.0

    def _mix_fx(self, outdata, frames):
        target = 1.0 if self._fx_on else 0.0
        if self._fx is None or (self._fx_gain < 1e-3 and target == 0.0):
            return
        self._fx_gain += (target - self._fx_gain) * 0.25   # 约 4 块淡入淡出
        n = min(frames, len(outdata))
        g = self._fx_gain
        prof = getattr(self, "_fx_prof", self.FX_PROFILES["B"])

        mix = np.zeros((n, 2), np.float32)
        # ① 磁带内容高速卷过（倒带的主体：歌曲被 12 倍速播放）
        buf = self.buf
        if buf is not None and len(buf) > 64:
            sp = 12.0 * self._fx_rate
            src = getattr(self, "_fx_src", 0)
            idx = (src + np.arange(n) * sp).astype(np.int64) % len(buf)
            scr = buf[idx]
            if prof["lp"]:      # 给高速磁带加一点低通，去掉过分的"脆"
                a = float(prof["lp"])
                st = getattr(self, "_fx_lp", 0.0)
                out = np.empty_like(scr)
                for i in range(n):          # 一阶低通（每块 1024 次，开销可以接受）
                    st += a * (float(scr[i, 0]) - st)
                    out[i, 0] = st
                out[:, 1] = out[:, 0]
                scr = out
                self._fx_lp = st
            mix += scr * prof["scrub"]
            self._fx_src = int((src + n * sp) % len(buf))

        # ② 机械层：啸叫 + 齿轮 + 箱体 + 气流
        fx = self._fx
        len_fx = len(fx)
        idx2 = (self._fx_pos + np.arange(n) * self._fx_rate).astype(np.int64) % len_fx
        mix += fx[idx2] * prof["gain"]
        self._fx_pos = int((self._fx_pos + n * self._fx_rate) % len_fx)

        # ③ 轻微饱和：把高频和低频"粘"在一起，听起来更实、不飘
        mix = np.tanh(mix * prof["sat"]) * 0.85
        outdata[:n] += mix * g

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

    @staticmethod
    def _out_device():
        """当前系统默认输出设备的编号；取不到返回 None"""
        try:
            d = sd.query_devices(kind="output")
            return d.get("index") if isinstance(d, dict) else None
        except Exception:
            return None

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
        dev = self._out_device()
        self.stream = sd.OutputStream(
            samplerate=self.sr, channels=2, dtype="float32",
            blocksize=1024, callback=self._cb, device=dev,
        )
        self._dev = dev
        self._cb_time = time.monotonic()
        self.stream.start()

    def ensure_stream(self):
        """输出设备换了（拔插耳机）或流已经停了 → 按当前默认设备重开"""
        if self.buf is None:
            return False
        cur = self._out_device()
        dead = (self.stream is None or not self.stream.active
                or time.monotonic() - self._cb_time > 1.0)
        moved = cur is not None and cur != self._dev
        if not dead and not moved:
            return True
        try:
            self._open()
            return self.stream is not None and self.stream.active
        except Exception:
            self.stream = None
            return False

    # ---------- 回调 ----------
    def _cb(self, outdata, frames, time_info, status):
        with self.lock:
            self._cb_time = time.monotonic()
            outdata[:] = 0
            finished = False
            if self.playing and self.buf is not None and not self._mute:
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
                self.pos = j
                finished = self.pos >= len(self.buf) - 1
                if finished:
                    self.playing = False
            # 拖磁带的倒带音效：叠在音乐上，暂停时也能响
            self._mix_fx(outdata, frames)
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
        if finished and self.on_finish:
            threading.Thread(target=self.on_finish, daemon=True).start()

    # ---------- 控制 ----------
    def play(self):
        if self.buf is not None and not self.ensure_stream():
            return False
        with self.lock:
            if self.buf is not None and self.pos >= len(self.buf) - 1:
                self.pos = 0
            self.playing = True
        return True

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
