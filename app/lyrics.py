# -*- coding: utf-8 -*-
"""歌词：拉取 LRC / 逐字 YRC + 翻译、解析、按时间定位当前行

YRC 是网易云的逐字格式：
    [7650,2060](7650,60,0)私(7710,90,0)以(7800,440,0)外…
第一对方括号是整行「起始毫秒, 时长」，后面每个字是「(起点ms, 时长ms, 保留)」。
拿到它就能做卡拉 OK 式逐字高亮。
"""
import re

from . import ncm

_TS = re.compile(r"\[(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\]")
_YRC_LINE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_YRC_WORD = re.compile(r"\((\d+),(\d+),(-?\d+)\)([^()]*)")


def parse_lrc(text):
    """LRC → [(秒, 文本), ...] 按时间排序"""
    out = []
    for line in (text or "").splitlines():
        stamps = list(_TS.finditer(line))
        if not stamps:
            continue
        body = line[stamps[-1].end():].strip()
        if not body:
            continue
        for m in stamps:
            mm, ss, frac = int(m.group(1)), int(m.group(2)), m.group(3) or "0"
            frac = (frac + "00")[:2]
            t = mm * 60 + ss + int(frac) / 100.0
            out.append((t, body))
    out.sort(key=lambda x: x[0])
    return out


def parse_yrc(text):
    """YRC → ([(秒, 文本)], {秒(2位): [(起, 止, 字), ...]})"""
    lines = []
    words = {}
    for raw in (text or "").splitlines():
        m = _YRC_LINE.match(raw.strip())
        if not m:
            continue
        start_ms = int(m.group(1))
        body = m.group(3)
        ts = start_ms / 1000.0
        spans = []
        buf = []
        for wm in _YRC_WORD.finditer(body):
            s = int(wm.group(1)) / 1000.0
            d = int(wm.group(2)) / 1000.0
            ch = wm.group(4)
            if not ch:
                continue
            buf.append(ch)
            spans.append((s, s + max(d, 0.06), ch))
        txt = "".join(buf).strip()
        if not txt:
            continue
        # 逐字起点可能比整行还早，取两者最小值当行时间
        first = min([ts] + [s for s, _, _ in spans])
        lines.append((first, txt))
        words[round(first, 2)] = spans
    lines.sort(key=lambda x: x[0])
    return lines, words


def parse_trans(text):
    """翻译 LRC → {时间戳(取两位小数): 译文}"""
    d = {}
    for t, body in parse_lrc(text):
        d[round(t, 2)] = body
    return d


class Lyrics:
    def __init__(self, song_id):
        self.lines = []          # [(秒, 原文)]
        self.trans = {}          # {秒(2位): 译文}
        self.words = {}          # {秒(2位): [(起, 止, 字), ...]}  逐字
        self.id = str(song_id)
        self.loaded = False
        self.source = ""         # "yrc" / "lrc" / "file"

    # ---------------- 加载 ----------------
    def fetch(self):
        r = ncm.lyric(self.id)
        if not r.get("ok"):
            self.loaded = True
            return False
        self.feed(r.get("lrc", ""), r.get("tlyric", ""), r.get("yrc", ""))
        self.loaded = True
        return bool(self.lines)

    def feed(self, lrc="", tlyric="", yrc=""):
        self.trans = parse_trans(tlyric)
        yrc_lines, yrc_words = parse_yrc(yrc)
        if yrc_lines:
            lines, self.words, self.source = yrc_lines, yrc_words, "yrc"
        else:
            lines, self.words, self.source = parse_lrc(lrc), {}, "lrc"
        self.lines = self._merge_translation(lines)

    def _merge_translation(self, lines):
        """把「同一时间戳的第二行」当译文收进 self.trans，别再算成下一句

        有些歌的 lrc 直接把译文混在正文里：
            [00:12.00]原文
            [00:12.00]译文
        以前两行都会进 lines，界面上就变成「译文 = 下一句歌词」。
        """
        out = []
        for ts, body in lines:
            if out and abs(out[-1][0] - ts) < 0.05:
                key = round(out[-1][0], 2)
                if key not in self.trans:
                    self.trans[key] = body
                continue
            out.append((ts, body))
        return out

    def load_sidecar(self, path):
        """本地歌曲：读同名 .lrc 文件；可选 .yrc"""
        import os
        base, _ = os.path.splitext(path)
        got = False
        for ext, kind in ((".lrc", "lrc"), (".yrc", "yrc")):
            p = base + ext
            if not os.path.exists(p):
                continue
            try:
                with open(p, "r", encoding="utf-8-sig", errors="replace") as fh:
                    raw = fh.read()
            except Exception:
                continue
            if kind == "yrc":
                lines, words = parse_yrc(raw)
                if lines:
                    self.lines = lines
                    self.words = words
                    self.source = "file-yrc"
                    got = True
            else:
                lines = parse_lrc(raw)
                if lines and not got:
                    self.lines = lines
                    self.source = "file"
                    got = True
        self.loaded = True
        return got

    # ---------------- 查询 ----------------
    def translation_of(self, ts):
        """按时间戳找译文（容差 0.06 秒）"""
        if not self.trans:
            return ""
        key = round(ts, 2)
        if key in self.trans:
            return self.trans[key]
        for k, v in self.trans.items():
            if abs(k - ts) < 0.06:
                return v
        return ""

    def _words_of(self, ts):
        if not self.words:
            return None
        key = round(ts, 2)
        if key in self.words:
            return self.words[key]
        for k, v in self.words.items():
            if abs(k - ts) < 0.08:
                return v
        return None

    def sung_count(self, ts, t):
        """这一行唱到第几个字了（没有逐字数据返回 -1）"""
        spans = self._words_of(ts)
        if not spans:
            return -1
        n = 0
        for s, e, _ch in spans:
            if t >= s:
                n += 1
            else:
                break
        return n

    def window(self, t, back=1, fwd=1):
        """返回 (当前行索引, [(索引, 原文, 时间, 译文), ...])"""
        if not self.lines:
            return -1, []
        idx = -1
        for i, (ts, _) in enumerate(self.lines):
            if ts <= t + 0.15:
                idx = i
            else:
                break
        lo = max(0, idx - back)
        hi = min(len(self.lines), idx + fwd + 1)
        rows = []
        for i in range(lo, hi):
            ts, text = self.lines[i]
            rows.append((i, text, ts, self.translation_of(ts)))
        return idx, rows
