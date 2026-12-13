# -*- coding: utf-8 -*-
"""离屏渲染一帧并存成 PNG，用来确认界面真的画出来了

用法：
    python tools/shot.py              # 主界面
    python tools/shot.py boot         # 启动页（固定到 62% 进度）
    python tools/shot.py login        # 登录页（真实拉取二维码）
    python tools/shot.py rack         # 歌单架
    python tools/shot.py list         # 选歌页
    python tools/shot.py player       # 播放页（需要先有队列）
    python tools/shot.py eq           # 播放页 + 均衡器面板
    python tools/shot.py local        # 本地/离线页
    python tools/shot.py search 关键词  # 搜索结果页
输出在 out/shot_<名字>.png
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.paths import OUT, ensure_dirs


def save(app, name):
    """按当前页面的 shader 参数渲染，截图与真实显示一致"""
    ensure_dirs()
    g, s, c, rect = app._shader_params()
    path = os.path.join(OUT, f"shot_{name}.png")
    ok = app.win.shot(path, app.buf, g, s, c, rect)
    print(("已保存 " if ok else "保存失败 ") + path, flush=True)
    return path


def render(app, dt=0.016, times=2):
    for _ in range(times):
        app.buf[:] = 0
        if app.current:
            app.current.draw(app.buf, dt)
        app._overlay(dt)


def with_last_songs(app):
    """用「上次播放的歌单」造一个队列，给播放页/选歌页截图用"""
    from app.ncm import tracks as ncm_tracks
    from app.queue_mgr import Queue
    pid = (app.state.last or {}).get("pid") or 7067368161
    songs = ncm_tracks(pid)
    if not songs:
        raise RuntimeError("歌单为空")
    app.tracks = songs
    app.queue = Queue(songs)
    app.queue.pid = pid
    app.playlist_id = pid
    sid = str((app.state.last or {}).get("sid"))
    app.queue.pos = next((i for i, s in enumerate(songs)
                          if str(s.get("id")) == sid), 0)
    return songs


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else "home"
    from app.app import App

    app = App()
    app.go("home")

    if target == "boot":
        app.go("boot")
        pg = app.pages["boot"]
        pg.target = 0.62
        pg.shown = 0.62
        pg.label = "连接网易云"
        render(app)
        save(app, "boot")

    elif target == "login":
        app.go("login")
        pg = app.pages["login"]
        pg.refresh()
        for _ in range(60):
            time.sleep(0.3)
            if pg.qr is not None:
                break
        render(app)
        save(app, "login")
        print(f"  二维码 {None if pg.qr is None else pg.qr.shape} 状态={pg.state}",
              flush=True)

    elif target == "rack":
        app.go("rack")
        time.sleep(2.5)
        render(app)
        save(app, "rack")

    elif target == "list":
        with_last_songs(app)
        app.go("list")
        time.sleep(1.2)
        render(app)
        save(app, "list")

    elif target in ("player", "eq"):
        try:
            with_last_songs(app)
            app.go("player")
            app.load_current((app.state.last or {}).get("pos", 0))
            time.sleep(6.0)
            if target == "eq":
                app.pages["player"].eq_view = True
            render(app)
            save(app, target)
        except Exception:
            import traceback
            traceback.print_exc()
            raise

    elif target == "local":
        app.go("local")
        time.sleep(0.4)
        render(app)
        save(app, "local")

    elif target == "search":
        kw = sys.argv[2] if len(sys.argv) > 2 else "夜に駆ける"
        from app.ncm import search
        songs, artists, total = search(kw, 40, 0)
        app.tracks = songs
        app.track_name = f"搜索 {kw}"
        app.search_kw = kw
        app.search_offset = len(songs)
        app.search_total = total or len(songs)
        app.go("list", artists=artists)
        time.sleep(0.6)
        render(app)
        save(app, "search")

    else:
        render(app)
        time.sleep(5.0)
        render(app)
        save(app, "home")

    time.sleep(0.2)
    app.win.close()


if __name__ == "__main__":
    main()
