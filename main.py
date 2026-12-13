# -*- coding: utf-8 -*-
"""终端电台 —— 启动入口

开发态： python main.py
打包态： 直接双击 终端电台.exe
自检：   终端电台.exe --selftest   （结果写在 out/selftest.txt）
"""
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _fatal(exc):
    """启动期崩溃要让人看得见，而不是窗口一闪就没了"""
    from app.paths import ERR_LOG
    try:
        os.makedirs(os.path.dirname(ERR_LOG), exist_ok=True)
        with open(ERR_LOG, "a", encoding="utf-8") as fh:
            fh.write("\n=== 启动失败 ===\n")
            fh.write(traceback.format_exc())
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None,
            "启动失败：%s\n\n详细信息见 out\\err.log" % str(exc)[:200],
            "终端电台", 0x10)
    except Exception:
        pass


def _selftest():
    """打包后也能跑的功能自检：逐项真跑，结果落盘"""
    from app.paths import OUT
    lines = []
    fails = []

    def check(name, cond, detail=""):
        lines.append(("  [OK] " if cond else "  [!!] ") + name +
                     (("  " + str(detail)) if detail else ""))
        if not cond:
            fails.append(name)

    import platform
    import time
    from app import paths
    lines.append("终端电台 自检报告")
    lines.append(f"  路径 {paths.ROOT}")
    lines.append(f"  打包态 {paths.FROZEN} · Python {platform.python_version()}"
                 f" · {platform.machine()}")

    # --- 依赖
    check("tools/ncm.js 存在", os.path.exists(paths.ncm_cli()))
    check("node 存在", os.path.exists(paths.node_exe()), paths.node_exe())
    check("node_modules 存在",
          os.path.isdir(os.path.join(paths.ROOT, "node_modules")))
    check("cookie 存在", os.path.exists(paths.COOKIE))

    from app import ncm
    st = ncm.status()
    check("接口可用", bool(st.get("ok")), st.get("msg", ""))
    check("已登录", bool(st.get("loggedIn")), st.get("nickname", ""))

    from app.ui.frame import FONT_PATH, CJK_PATH, BOLD_PATH
    check("等宽字体", bool(FONT_PATH), FONT_PATH)
    check("中文字体", bool(CJK_PATH), CJK_PATH)
    check("标题字体", bool(BOLD_PATH), BOLD_PATH)

    try:
        import sounddevice as sd
        dev = sd.query_devices(kind="output")
        check("音频输出设备", True, dev.get("name", "?"))
    except Exception as e:
        check("音频输出设备", False, str(e)[:80])

    # --- 界面
    try:
        from app.app import App
        app = App()
        app.go("home")
        for _ in range(3):
            app.buf[:] = 0
            app.current.draw(app.buf, 0.016)
            app._overlay(0.016)
            g, s, c, mr, hr, hb = app._shader_params()
            app.win.present(app.buf, g, s, c, mr, hr, hb)
        shot = os.path.join(OUT, "selftest.png")
        check("能渲染并截图", app.win.shot(shot, app.buf, *app._shader_params()), shot)
        check("窗口尺寸合理", app.win.win_w >= 320 and app.win.win_h >= 200,
              f"{app.win.win_w}x{app.win.win_h} ×{app.win.scale:.2f}")

        from app.queue_mgr import cached_songs
        cached = cached_songs()
        check("离线缓存可读", True, f"{len(cached)} 首")

        app.go("local")
        lp = app.pages["local"]
        check("本地页可用", len(lp.entries) >= 2, f"{len(lp.entries)} 项")
        lp._activate(0)
        check("离线列表可进入", lp.mode == "cache", f"{len(lp.entries)} 首")

        # 在线链路：搜索 → 取播放地址 → 下载 → 解码 → 记缓存索引
        # （打包后最容易出问题的一段：https 证书、urllib、soundfile 解码）
        try:
            songs, artists, total = ncm.search("夜に駆ける", 5, 0)
            check("搜索接口", len(songs) > 0, f"{len(songs)} 首 / 共 {total} 条")
            if songs:
                from app.queue_mgr import Prefetcher, load_index
                pf = Prefetcher()
                path = pf.resolve(songs[0])
                okdl = bool(path) and os.path.getsize(path) > 100 * 1024
                check("下载音频", okdl,
                      (os.path.basename(path) + f" {os.path.getsize(path)//1024}KB")
                      if path else "取不到地址（可能需会员）")
                if okdl:
                    import soundfile as sf
                    inf = sf.info(path)
                    check("解码音频", inf.frames > 0,
                          f"{inf.samplerate}Hz {inf.channels}ch {inf.duration:.0f}s")
                    check("缓存索引", str(songs[0]["id"]) in load_index())
                    app.player.load_file(path)
                    app.player.play()
                    t0 = time.time()
                    while time.time() - t0 < 8 and app.player.total_written < 4096:
                        time.sleep(0.2)
                    check("在线歌曲能出声", app.player.total_written > 0,
                          f"{app.player.total_written} 采样")
                    app.player.stop()
        except Exception:
            check("在线链路", False,
                  traceback.format_exc().strip().splitlines()[-1][:100])

        import numpy as np
        from app.eq import EQ10
        eq = EQ10(44100)
        eq.set_gains([6, 4, 2, 0, 0, 0, 0, 0, 0, 0])
        blk = np.zeros((1024, 2), np.float32)
        out = eq.process(blk)
        check("均衡器可运算", out.shape == (1024, 2) and eq.mask is not None)

        # 真播一首缓存（如果能）
        if cached:
            lp._activate(0)
            app.player.play()
            t0 = time.time()
            while time.time() - t0 < 8 and app.player.total_written < 4096:
                time.sleep(0.2)
            check("能解码并出声", app.player.total_written > 0,
                  f"{app.player.total_written} 采样")
        app.player.stop()
        app.win.close()
    except Exception:
        check("界面启动", False, traceback.format_exc().strip().splitlines()[-1][:100])

    lines.append("")
    lines.append(f"失败 {len(fails)} 项" + ("：" + "、".join(fails) if fails else ""))
    text = "\n".join(lines)
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, "selftest.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    try:
        print(text, flush=True)
    except Exception:
        pass
    # 结果落盘就够了；不弹窗，否则自动化跑的时候会卡住等人点确定
    return 0 if not fails else 1


def _searchtest(kw):
    """打包后验证「主界面搜索」整条链路（后台线程→投递→跳页）"""
    import time
    from app.paths import OUT
    from app.app import App
    app = App()
    app.go("home")
    hp = app.pages["home"]
    hp.query = kw
    hp.search_focus = True
    hp._run_search()
    t0 = time.time()
    while time.time() - t0 < 20:
        app._drain()
        app.buf[:] = 0
        if app.current:
            app.current.draw(app.buf, 0.016)
        app._overlay(0.016)
        time.sleep(0.05)
        if app.stack[-1] == "list":
            break
    text = (f"关键词={kw!r} 页面={app.stack} 结果={len(app.tracks)} "
            f"searching={hp.searching} 耗时={time.time() - t0:.1f}s\n")
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "searchtest.txt"), "w", encoding="utf-8") as fh:
        fh.write(text)
    app.win.close()
    return 0 if app.stack[-1] == "list" else 1


def main():
    from app import paths
    paths.ensure_dirs()
    if "--selftest" in sys.argv:
        return _selftest()
    if "--searchtest" in sys.argv:
        i = sys.argv.index("--searchtest")
        kw = sys.argv[i + 1] if len(sys.argv) > i + 1 else "ado"
        return _searchtest(kw)
    from app.app import App
    try:
        App().run()
    except Exception as exc:
        _fatal(exc)
        raise


if __name__ == "__main__":
    sys.exit(main() or 0)

