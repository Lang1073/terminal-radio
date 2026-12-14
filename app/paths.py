# -*- coding: utf-8 -*-
"""路径层：开发态与打包态（PyInstaller 冻结）统一入口

开发态：
    ROOT = 项目根（含 app/ tools/ node_modules/ out/）
打包态（one-folder）：
    ROOT = exe 所在目录（含 tools/ node_modules/ out/ _internal/）
    RES  = {ROOT}/_internal（PyInstaller 解包目录，只读）

所有模块都必须从这里取路径，不要在别处用 __file__ 推导。
"""
import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))

if FROZEN:
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
    RES = getattr(sys, "_MEIPASS", os.path.join(ROOT, "_internal"))
    APP_DIR = RES                    # 代码在 _internal 里
else:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    RES = ROOT
    APP_DIR = os.path.join(ROOT, "app")

OUT = os.path.join(ROOT, "out")
CACHE = os.path.join(OUT, "cache")
TOOLS = os.path.join(ROOT, "tools")
MUSIC = os.path.join(ROOT, "music")

COOKIE = os.path.join(ROOT, ".cookie")
STATE = os.path.join(OUT, "state.json")
ERR_LOG = os.path.join(OUT, "err.log")
CACHE_INDEX = os.path.join(CACHE, "index.json")

# 更新检查地址（填 GitHub 的 releases/latest API 就会在启动时提示新版本）
# 例：https://api.github.com/repos/用户名/terminal-radio/releases/latest
UPDATE_URL = "https://api.github.com/repos/Lang1073/terminal-radio/releases/latest"

# 网易云接口依赖的 node
NODE_CANDIDATES = (
    os.path.join(TOOLS, "node-v22.15.0-win-x64", "node.exe"),
    os.path.join(TOOLS, "node.exe"),
)

AUDIO_EXTS = (".mp3", ".flac", ".wav", ".ogg", ".m4a", ".opus", ".aiff", ".aif")


def ensure_dirs():
    for d in (OUT, CACHE, MUSIC):
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass


def node_exe():
    for p in NODE_CANDIDATES:
        if os.path.exists(p):
            return p
    # 最后兜底：系统 PATH 里的 node
    for d in (os.environ.get("PATH") or "").split(os.pathsep):
        p = os.path.join(d, "node.exe")
        if os.path.exists(p):
            return p
    return NODE_CANDIDATES[0]


def ncm_cli():
    return os.path.join(TOOLS, "ncm.js")


def build_stamp():
    """构建时间（取主程序文件的修改时间），用来确认用户跑的是不是最新版"""
    try:
        import time as _t
        main = sys.executable if FROZEN else os.path.join(ROOT, "main.py")
        return _t.strftime("%m-%d %H:%M", _t.localtime(os.path.getmtime(main)))
    except Exception:
        return ""
