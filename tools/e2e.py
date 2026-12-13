# -*- coding: utf-8 -*-
"""端到端自测：把每个功能真跑一遍，失败了会明确报出来

    python tools/e2e.py

覆盖：搜索翻页 / 专辑 / 本地与离线播放 / 均衡器 / 逐字歌词 / 媒体键 / 分辨率换算
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.paths import ensure_dirs

OK, FAIL = [], []


def check(name, cond, detail=""):
    (OK if cond else FAIL).append(name)
    print(("  [OK] " if cond else "  [!!] ") + name + (("  " + detail) if detail else ""),
          flush=True)
    return cond


def wait_for(fn, timeout=25.0, step=0.2):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if fn():
            return True
        time.sleep(step)
    return False


def main():
    ensure_dirs()
    from app.app import App

    app = App()
    app.go("home")
    print("== 1. 搜索翻页", flush=True)
    from app.ncm import search
    songs, artists, total = search("夜に駆ける", 40, 0)
    check("搜索有结果", len(songs) > 0, f"{len(songs)}/{total}")
    check("搜索带总数", total >= len(songs), str(total))
    app.tracks = songs
    app.track_name = "搜索 夜に駆ける"
    app.search_kw = "夜に駆ける"
    app.search_offset = len(songs)
    app.search_total = total or len(songs)
    app.go("list", artists=artists)
    lp = app.pages["list"]
    rows = lp._disp()
    check("列表出现「更多」行", any(r[0] == "more" for r in rows),
          f"共 {len(rows)} 行")
    first = len(app.tracks)
    lp._load_more()
    check("翻页加载成功", wait_for(lambda: len(app.tracks) > first, 30),
          f"{first} → {len(app.tracks)}")
    check("offset 已推进", app.search_offset == len(app.tracks), str(app.search_offset))

    print("== 2. 专辑页", flush=True)
    target = None
    for s in app.tracks:
        if s.get("albumId"):
            target = s
            break
    if check("歌曲带 albumId", target is not None):
        before = len(app.tracks)
        name_before = app.track_name
        lp._goto_album(target)
        ok = wait_for(lambda: app.track_name != name_before, 30)
        check("进入专辑", ok, app.track_name)
        check("专辑曲目非空", len(app.tracks) > 0, f"{len(app.tracks)} 首（原 {before}）")
        check("ESC 能退回搜索结果", lp._pop_history() and app.track_name == name_before,
              app.track_name)

    print("== 3. 逐字歌词", flush=True)
    from app.lyrics import Lyrics
    # 逐字（yrc）不是每首歌都有：多试几首，至少一首能拿到就行
    got_line = got_word = None
    for s in songs[:12]:
        ly = Lyrics(s["id"])
        ly.fetch()
        if ly.lines and got_line is None:
            got_line = ly
        if ly.words:
            got_word = ly
            break
    check("歌词有内容", got_line is not None,
          f"{(got_line.lines if got_line else []) and len(got_line.lines)} 行")
    check("拿到逐字时间轴", got_word is not None,
          (got_word.source if got_word else "都没有 yrc，全部退化为整句"))
    if got_word:
        ts = got_word.lines[0][0]
        n0 = got_word.sung_count(ts, ts)
        n1 = got_word.sung_count(ts, ts + 5)
        check("逐字进度会前进", n1 > n0, f"{n0} → {n1}")

    print("== 4. 本地 / 离线播放", flush=True)
    from app.queue_mgr import cached_songs
    cached = cached_songs()
    check("缓存曲库非空", len(cached) > 0, f"{len(cached)} 首")
    app.go("local")
    lp2 = app.pages["local"]
    check("本地页根列表可用", len(lp2.entries) >= 2, f"{len(lp2.entries)} 项")
    lp2._activate(0)                        # 进入离线缓存
    check("进入离线缓存列表", lp2.mode == "cache" and len(lp2.entries) > 0,
          f"{len(lp2.entries)} 首")
    lp2._activate(0)                        # 播放第一首
    check("进入播放页", app.stack[-1] == "player")
    check("音频已装载", wait_for(lambda: app.player.buf is not None, 30))
    w0 = app.player.total_written
    app.player.play()
    check("音频在走", wait_for(lambda: app.player.total_written > w0, 6),
          f"written={app.player.total_written}")
    check("本地曲目被记录", bool((app.state.last or {}).get("path")),
          str((app.state.last or {}).get("path"))[-40:])

    print("== 5. 均衡器", flush=True)
    app.eq.set_gains([6, 4, 2, 0, 0, 0, 0, 0, 0, 0])
    check("均衡器已生效", not app.eq.bypass)
    check("掩码已生成", app.eq.mask is not None and len(app.eq.mask) > 100,
          str(None if app.eq.mask is None else len(app.eq.mask)))
    w1 = app.player.total_written
    check("开均衡后音频继续", wait_for(lambda: app.player.total_written > w1 + 8000, 6))
    app.eq.set_gains([0.0] * 10)
    check("归零后旁路", app.eq.bypass)

    print("== 6. 媒体键", flush=True)
    from app.media import MediaKeys
    mk = MediaKeys(lambda a: None)
    mk.start()
    time.sleep(1.0)
    check("媒体键注册成功", mk.ok and len(mk.bound) > 0, str(mk.bound))
    mk.stop()

    print("== 7. 分辨率换算", flush=True)
    w = app.win
    mid = (int(w.off_x + 1280 * w.scale), int(w.off_y + 800 * w.scale))
    vx, vy = w.to_virtual(mid)
    check("鼠标坐标往返一致", abs(vx - 1280) <= 1 and abs(vy - 800) <= 1,
          f"{vx},{vy} 窗口 {w.win_w}x{w.win_h} ×{w.scale:.2f}")

    print("== 8. 在线播放 / 收藏接口", flush=True)
    from app.ncm import song_url, likelist
    r = song_url(songs[0]["id"])
    check("能取到播放地址", bool(r.get("ok")), str(r.get("msg") or r.get("br")))
    uid = (app.login_status or {}).get("userId") or 6308588701
    likes = likelist(uid)
    check("能取到喜欢列表", isinstance(likes, set), f"{len(likes)} 首")

    print("== 9. 帧率", flush=True)
    app.go("home")
    t0 = time.perf_counter()
    frames = 0
    while time.perf_counter() - t0 < 2.0:
        app.buf[:] = 0
        app.current.draw(app.buf, 0.016)
        app._overlay(0.016)
        params = app._shader_params()
        app.win.present(app.buf, *params)
        frames += 1
    fps = frames / (time.perf_counter() - t0)
    check("帧率 ≥ 50", fps >= 50, f"{fps:.0f} fps")

    app.player.stop()
    app.win.close()

    print()
    print(f"通过 {len(OK)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败清单：")
        for name in FAIL:
            print("  -", name)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
