# -*- coding: utf-8 -*-
"""调用 Node 版网易云接口，拿 JSON"""
import json
import os
import subprocess

from . import paths

NODE = paths.node_exe()
CLI = paths.ncm_cli()


def available():
    """node 与接口脚本是否就位（打包后用户可能漏了 tools 目录）"""
    return os.path.exists(NODE) and os.path.exists(CLI)


def call(cmd, *args, timeout=40):
    if not available():
        return {"ok": False, "msg": "缺少 node 或 tools/ncm.js"}
    try:
        r = subprocess.run(
            [NODE, CLI, cmd, *[str(a) for a in args]],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "msg": "接口超时"}
    except Exception as e:
        return {"ok": False, "msg": f"接口异常: {e}"[:300]}

    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except Exception:
                pass
    tail = (r.stderr or r.stdout or "无输出").strip().splitlines()
    return {"ok": False, "msg": (tail[-1] if tail else "无输出")[:300]}




def status():
    return call("status")


def playlists(uid):
    r = call("playlists", uid)
    return r.get("playlists", []) if r.get("ok") else []


def tracks(pid):
    r = call("tracks", pid, timeout=60)
    return r.get("songs", []) if r.get("ok") else []


def song_url(sid):
    return call("url", sid)


def daily():
    """每日推荐歌曲"""
    r = call("daily")
    return r.get("songs", []) if r.get("ok") else []


def search(keyword, limit=40, offset=0):
    """搜索歌曲。返回 (歌曲列表, [匹配的歌手, 最多3个], 命中总数)"""
    r = call("search", keyword, limit, offset)
    if not r.get("ok"):
        return [], [], 0
    return r.get("songs", []), r.get("artists", []), int(r.get("total") or 0)


def artist_songs(artist_id, limit=100):
    """某位歌手的全部（热门）歌曲"""
    r = call("artist_songs", artist_id, limit, timeout=60)
    return r.get("songs", []) if r.get("ok") else []


def album(album_id):
    """专辑：返回 (歌曲列表, 专辑信息)"""
    r = call("album", album_id, timeout=60)
    if not r.get("ok"):
        return [], {}
    return r.get("songs", []), r.get("album", {})


def likelist(uid):
    """我喜欢的音乐里的歌曲 id 列表"""
    r = call("likelist", uid, timeout=60)
    return set(r.get("ids", [])) if r.get("ok") else set()


def like(song_id, on=True):
    """收藏 / 取消收藏"""
    r = call("like", song_id, "1" if on else "0")
    return bool(r.get("ok"))


def radar():
    """每日雷达：推荐歌单列表"""
    r = call("radar")
    return r.get("list", []) if r.get("ok") else []


def heart(song_id, pid, count=60):
    """心动模式：以 song_id 为种子生成相似歌曲队列"""
    r = call("heart", song_id, pid, count, timeout=60)
    return r.get("songs", []) if r.get("ok") else []


def lyric(song_id):
    """歌词原文 / 翻译 / 逐字（yrc）"""
    return call("lyric", song_id)
