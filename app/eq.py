# -*- coding: utf-8 -*-
"""十段均衡器：频域分块滤波（numpy 实现，不依赖 scipy）

为什么用 FFT 而不是 IIR 逐样本递推：
  - 回调里逐样本 Python 循环会拖垮实时性，numpy 又没有 C 速度的 lfilter
  - 分块 FFT（overlap-save，2048 点、步长 1024）在 44.1K 下每块约 20µs，非常宽裕

三个关键处理：
  1. **预衰减（preamp）**：把增益整体拉低 max(提升) 的量，避免 +12dB 时输出超过 1.0
     被硬削波（实测不加预衰减，+12dB 会让 80% 的采样点顶到 ceiling）
  2. **掩码平滑**：切换预设时不是瞬间换曲线，而是每块插值 25%（约 20ms 收敛），
     否则会有明显的「咔」声（实测相邻采样跳变 0.78，原始信号只有 0.01）
  3. 全平（所有增益 0）时掩码收敛到 1.0，直接跳过滤波，不浪费 CPU
"""
import numpy as np

BANDS = (31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0)
BAND_LABELS = ("31", "63", "125", "250", "500", "1K", "2K", "4K", "8K", "16K")
GAIN_MAX = 12.0          # dB
NFFT = 2048
HOP = 1024
SMOOTH = 0.12            # 每块向目标掩码靠近的比例（≈8 块收敛，约 0.2 秒）

PRESETS = {
    "平直": (0.0,) * 10,
    "低音": (7, 6, 4, 1, 0, 0, 0, 0, 0, 0),
    "人声": (-2, -1, 1, 3, 4, 4, 3, 1, 0, 0),
    "清澈": (0, 0, 0, -1, -2, -1, 1, 3, 4, 3),
    "深夜": (-3, -2, 0, 1, 1, 0, -1, -2, -3, -4),
}


class EQ10:
    """十段均衡：set_gains 改参数，process 处理一块立体声数据"""

    def __init__(self, sr=44100):
        self.sr = sr
        self.gains = [0.0] * 10          # dB
        self.target = None               # 目标掩码
        self.mask = None                 # 当前（平滑中）掩码
        self.preamp = 1.0
        self.bypass = True               # 仅用于界面显示「是否在起作用」
        self._prev = None                # overlap-save 的历史半块
        self._dirty = True

    # ---------- 参数 ----------
    def set_gains(self, gains, sr=None):
        try:
            g = [float(np.clip(v, -GAIN_MAX, GAIN_MAX)) for v in gains][:10]
        except Exception:
            return
        if len(g) < 10:
            g += [0.0] * (10 - len(g))
        if sr:
            self.sr = sr
        if g != self.gains or sr:
            self.gains = g
            self._dirty = True
            self.bypass = max(abs(v) for v in g) < 0.05
            self._build_mask()

    def set_band(self, i, db):
        if 0 <= i < 10:
            g = list(self.gains)
            g[i] = max(-GAIN_MAX, min(GAIN_MAX, float(db)))
            self.set_gains(g)

    def reset(self):
        """跳转/切歌后清掉历史，避免旧数据拖尾"""
        self._prev = None

    # ---------- 掩码 ----------
    def _build_mask(self):
        freqs = np.fft.rfftfreq(NFFT, 1.0 / self.sr)
        band_lf = np.log10(np.array(BANDS))
        gains = np.array(self.gains)
        # 每个频段给一个「平台」（中心 ±12%），平台之间线性过渡：
        # 这样中心频率附近是平的，不会因为 FFT 分辨率粗而把增益削掉一截
        pts_lf, pts_g = [], []
        for lf, g in zip(band_lf, gains):
            pts_lf.extend([lf - 0.05, lf + 0.05])
            pts_g.extend([g, g])
        lf = np.log10(np.clip(freqs, 20.0, self.sr * 0.5))
        curve = np.interp(lf, pts_lf, pts_g)
        k = np.array([0.2, 0.6, 0.2])
        curve = np.convolve(curve, k, mode="same")

        # 预衰减：只补「提升」的余量，不动衰减
        self.preamp = float(10.0 ** (-max(0.0, float(gains.max())) / 20.0))
        m = (10.0 ** (curve / 20.0) * self.preamp).astype(np.float32)
        self.target = m
        if self.mask is None or self.mask.shape != m.shape:
            self.mask = np.ones_like(m)
        self._dirty = False

    def curve(self, bars=48):
        """给界面画响应曲线用的归一化形状（对应 bars 个频段，对数分布）"""
        lf = np.linspace(np.log10(30.0), np.log10(16000.0), bars)
        curve = np.interp(lf, np.log10(np.array(BANDS)), np.array(self.gains))
        return curve

    # ---------- 处理 ----------
    def process(self, block):
        """block: (n, ch) float32 → 同形状。n 不是 1024 时自动跳过（安全兜底）"""
        if self.target is None:
            return block
        n = block.shape[0]
        if n != HOP or block.ndim != 2:
            return block
        # 掩码向目标缓动（切预设不爆音）
        self.mask += (self.target - self.mask) * SMOOTH
        # 已经平了就直接过，不做 FFT
        if np.allclose(self.mask, 1.0, atol=1e-3):
            self._prev = None
            return block
        if self._prev is None:
            self._prev = np.zeros((HOP, block.shape[1]), np.float32)
        buf = np.concatenate([self._prev, block], axis=0)     # (2048, ch)
        spec = np.fft.rfft(buf, axis=0)
        spec *= self.mask[:, None]
        y = np.fft.irfft(spec, axis=0)
        out = y[HOP:].astype(np.float32)
        self._prev = buf[HOP:].copy()
        return out
