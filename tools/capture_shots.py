# -*- coding: utf-8 -*-
"""一次性重拍发布用的 6 张界面截图（2560×1600，真实歌单数据）

和 tools/shot.py 的区别：
  shot.py 一页一个进程、数据靠一半运气；这个脚本在一个进程里把 6 页都跑完，
  并且会「等数据到位」——封面下好、音频解码完、歌词拉回来、缓存攒够几首，
  才开始截图。之前 rack.png 只有空框、local.png 只有一个空列表，就是没等。

用法（在源码根目录跑）：
    .venv\\Scripts\\python.exe tools\\capture_shots.py [输出目录]

默认输出到 ..\\终端电台_发布\\screenshots。
前置条件：本目录有 .cookie（登录态）和 node_modules（网易云接口依赖）。
"""
import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

DEFAULT_DEST = os.path.join(os.path.dirname(ROOT), "终端电台_发布", "screenshots")
SEEK = 42.0          # 播放页停在第几秒（进度条不贴边，波形也看得出来）
CACHE_WANT = 7       # 离线缓存至少攒几首，本地页截图才有内容


def log(msg):
    print(msg, flush=True)


def render(app, times=3, dt=0.016):
    """按当前页面画几帧（不打开窗口，只写字符网格）"""
    for _ in range(times):
        app.buf[:] = 0
        if app.current is not None:
            app.current.draw(app.buf, dt)
        app._overlay(dt)
    time.sleep(0.05)


def save(app, dest, name):
    g, s, c, mono, hot, boost = app._shader_params()
    path = os.path.join(dest, name + ".png")
    ok = app.win.shot(path, app.buf, g, s, c, mono, hot, boost)
    log(("  已保存 " if ok else "  保存失败 ") + os.path.basename(path))
    return ok


def fill_visual_ring(app, vol=0.8):
    """把整曲数据灌进可视化环形缓冲，让频谱有内容。

    频谱读的是声卡回调写进 ring 的「实际输出块」；截图时音量是 0（别真出声），
    声卡回调写进去的全是 0，于是频谱面板一片空白。这里停掉流、直接按当前位置
    把解码数据填进 ring——画出来的就是正常播放时的样子。
    """
    p = app.player
    if p.buf is None:
        return
    try:
        if p.stream is not None:
            p.stream.stop()
    except Exception:
        pass
    with p.lock:
        n = int(min(p.RING, max(0, len(p.buf) - p.pos)))
        if n <= 0:
            return
        p.ring[:n] = np.asarray(p.buf[p.pos:p.pos + n], np.float32) * float(vol)
        p.ring[n:] = 0.0
        p.widx = n % p.RING
    for _ in range(3):          # 让频谱平滑收敛一下
        p.spectrum(15)


def wait_for(app, cond, limit, note, step=0.25):
    """边等边把后台线程投递的动作跑掉（app.post 只有主循环里才会执行）"""
    t0 = time.time()
    while time.time() - t0 < limit:
        app._drain()
        if cond():
            return True
        time.sleep(step)
    log("  超时：" + note)
    return False


def main():
    dest = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DEST
    os.makedirs(dest, exist_ok=True)

    from app import ncm
    from app.app import App
    from app.queue_mgr import Queue

    st = ncm.status()
    if not st.get("loggedIn"):
        raise SystemExit("没有登录态：.cookie 缺失或已过期（先启动程序扫码登录一次）")
    log(f"账号：{st.get('nickname')}（VIP {st.get('vipType')}）")

    pls = ncm.playlists(st.get("userId", 0))
    if not pls:
        raise SystemExit("没拿到歌单，接口异常")
    liked = pls[0]
    pid = liked["id"]
    songs = ncm.tracks(pid)
    if not songs:
        raise SystemExit("歌单里没有曲目")
    log(f"歌单：{liked.get('name')}（{len(songs)} 首）")

    app = App()
    app.login_status = st
    app.player.volume = 0.0          # 截图时别真出声
    app.fps = 60.0                   # 状态栏别显示 0fps（脚本没跑主循环）

    # 队列 + 最近播放（主界面右侧那一列）
    app.tracks = songs
    app.track_name = liked.get("name") or ""
    app.playlist_id = pid
    app.queue = Queue(songs)
    app.queue.pid = pid
    app.state.recent = []
    for s in reversed(songs[:8]):
        app.state.record(pid, s, 0.0)
    app.state.last["pos"] = SEEK

    # ---------------- 1. 主界面 ----------------
    log("[1/6] 主界面")
    app.go("home")
    home = app.pages["home"]
    sid = str(app.state.last.get("sid"))
    wait_for(app, lambda: home.covers.status(sid) == "ok", 25, "封面下载", step=0.2)
    app.mouse = (16 * 16, 31 * 32)   # 悬停在「继续播放」上，出一圈辉光
    render(app)
    save(app, dest, "home")

    # ---------------- 2. 选歌页 ----------------
    log("[2/6] 曲目列表")
    app.mouse = (-1, -1)
    app.go("list")
    lst = app.pages["list"]
    lst.covers.get(sid, app.state.last.get("cover", ""))   # 先发起下载，draw 里才不会被判成「载入中」
    wait_for(app, lambda: lst.covers.status(sid) == "ok", 20, "选歌页封面", step=0.2)
    render(app, times=2)
    save(app, dest, "list")

    # ---------------- 3/4. 播放页 + 均衡器 ----------------
    log("[3/6] 播放页（先去把音频和歌词拉下来）")
    app.go("player")
    if not app.load_current(SEEK):
        raise SystemExit("加载失败，看 out/err.log")
    pp = app.pages["player"]
    wait_for(app, lambda: app.lyrics.lines and app.player.position() > 1.0,
             45, "歌词 / 播放位置", step=0.3)
    app.player.seek(SEEK)
    fill_visual_ring(app)            # 频谱要有内容
    render(app, times=4)
    save(app, dest, "player")

    log("[4/6] 均衡器")
    from app.eq import PRESETS
    g = list(PRESETS["低音"])        # 平直时十根推子一条线，看不出是均衡器
    app.eq.set_gains(g, app.eq.sr)
    app.eq_preset = "低音"
    app.state.eq, app.state.eq_preset = g, "低音"
    pp.eq_view = True
    render(app, times=3)
    save(app, dest, "eq")
    pp.eq_view = False

    # ---------------- 5. 歌单架 ----------------
    log("[5/6] 歌单架（等 6 张封面全部落地）")
    app.go("rack")
    rk = app.pages["rack"]
    wait_for(app, lambda: rk.loaded, 25, "歌单列表")
    try:
        rk.rk.ensure_covers()        # 同步补齐当前页 6 张
    except Exception:
        app.log_exc()
    render(app, times=2)
    save(app, dest, "rack")

    # ---------------- 6. 本地 / 离线 ----------------
    log(f"[6/6] 本地 / 离线（先攒 {CACHE_WANT} 首缓存）")
    for s in songs[:CACHE_WANT]:
        try:
            app.prefetch.resolve(s)
        except Exception:
            app.log_exc()
    app.prefetch.prune({app.state.last.get("sid")}, extra=CACHE_WANT)
    app.go("local")
    lp = app.pages["local"]
    lp.mode = "cache"
    lp.path = ""
    lp.sel = 0
    lp._refresh()
    render(app, times=2)
    save(app, dest, "local")

    app.player.close() if hasattr(app.player, "close") else None
    app.win.close()
    log("完成，输出目录：" + dest)


if __name__ == "__main__":
    main()
