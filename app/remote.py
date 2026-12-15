# -*- coding: utf-8 -*-
"""本地状态/控制 HTTP 接口（供「终端面板」电脑端 daemon 读取/控制）

只监听 127.0.0.1，默认端口 8767（可用环境变量 RADIO_REMOTE_PORT 覆盖）。
  GET  /status  -> 当前曲目/进度/播放状态/歌词当前行/收藏状态
  POST /ctl     -> {"action": "toggle"|"next"|"prev"|"like"}
不依赖额外库，全部标准库；start() 失败不会影响播放器主循环。
"""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_PORT = 8767


def _snapshot(app):
    song = getattr(app, "song", None)
    player = getattr(app, "player", None)
    playing = bool(getattr(player, "playing", False))
    pos = 0.0
    dur = 0.0
    try:
        pos = float(player.position() or 0.0)
    except Exception:
        pass
    try:
        dur = float(player.duration() or 0.0)
    except Exception:
        pass
    if not dur and song:
        try:
            dur = float(song.get("dur") or 0.0)
        except Exception:
            pass
    lyric = ""
    try:
        ly = getattr(app, "lyrics", None)
        if ly is not None and song:
            p = pos + float(getattr(app, "lyric_offset", 0.0) or 0.0)
            cur_i, rows = ly.window(p, back=1, fwd=2)
            for li, text, ts, tr in rows:
                if li == cur_i:
                    lyric = str(text or "").strip()
                    break
    except Exception:
        pass
    info = None
    if song:
        info = {
            "id": song.get("id"),
            "name": song.get("name") or "",
            "artist": song.get("artist") or "",
            "album": song.get("album") or "",
            "dur": dur,
            "local": bool(song.get("path")),
        }
    liked = False
    try:
        if song and hasattr(app, "is_liked"):
            liked = bool(app.is_liked(song))
    except Exception:
        pass
    return {
        "ok": True,
        "app": "terminal-radio",
        "version": 1,
        "page": getattr(getattr(app, "current", None), "name", ""),
        "has_song": bool(song),
        "song": info,
        "playing": playing,
        "position": round(pos, 3),
        "duration": round(dur, 3),
        "lyric": lyric,
        "liked": liked,
        "liked_known": bool(getattr(app, "likes_loaded", False)),
        "ts": time.time(),
    }


class RemoteBridge:
    def __init__(self, app, host="127.0.0.1", port=None):
        self.app = app
        self.host = host
        try:
            self.port = int(port or os.environ.get("RADIO_REMOTE_PORT") or DEFAULT_PORT)
        except Exception:
            self.port = DEFAULT_PORT
        self._server = None
        self._thread = None

    def start(self):
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                try:
                    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                except Exception:
                    body = b'{"ok":false}'
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body)
                except Exception:
                    pass

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                if path in ("/status", "/state", "/"):
                    try:
                        self._send(200, _snapshot(bridge.app))
                    except Exception as e:
                        self._send(500, {"ok": False, "msg": str(e)[:200]})
                elif path == "/ping":
                    self._send(200, {"ok": True, "app": "terminal-radio"})
                else:
                    self._send(404, {"ok": False, "msg": "not found"})

            def do_POST(self):
                path = self.path.split("?", 1)[0]
                if path not in ("/ctl", "/control"):
                    self._send(404, {"ok": False, "msg": "not found"})
                    return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    raw = self.rfile.read(n) if n > 0 else b""
                    data = json.loads(raw.decode("utf-8") or "{}")
                    action = str(data.get("action") or data.get("type") or "").lower()
                    ok = bridge._cmd(action)
                    if ok:
                        self._send(200, {"ok": True, "action": action})
                    else:
                        self._send(200, {"ok": False, "msg": "unknown action"})
                except Exception as e:
                    self._send(500, {"ok": False, "msg": str(e)[:200]})

        srv = ThreadingHTTPServer((self.host, self.port), Handler)
        srv.daemon_threads = True
        self._server = srv
        self._thread = threading.Thread(target=srv.serve_forever,
                                        kwargs={"poll_interval": 0.3},
                                        name="radio-remote", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        try:
            if self._server is not None:
                self._server.shutdown()
                self._server.server_close()
        except Exception:
            pass
        self._server = None

    def _cmd(self, action):
        app = self.app
        if action in ("toggle", "playpause"):
            app.post(lambda: app._media_do("toggle"))
            return True
        if action == "next":
            app.post(lambda: app._media_do("next"))
            return True
        if action == "prev":
            app.post(lambda: app._media_do("prev"))
            return True
        if action == "pause":
            app.post(lambda: app.player.pause())
            return True
        if action == "play":
            def do_play():
                try:
                    if getattr(app.player, "buf", None) is None:
                        app._media_do("toggle")
                    else:
                        app.player.play()
                except Exception:
                    app.log_exc()
            app.post(do_play)
            return True
        if action in ("like", "toggle_like", "favorite"):
            def do_like():
                try:
                    s = getattr(app, "song", None)
                    if s:
                        app.toggle_like(s)
                except Exception:
                    app.log_exc()
            app.post(do_like)
            return True
        if action == "stop":
            app.post(lambda: app.player.pause())
            return True
        return False
