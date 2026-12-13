# -*- coding: utf-8 -*-
"""媒体键：用 RegisterHotKey 独占「播放/暂停、上一首、下一首、停止」

为什么不用低级键盘钩子（WH_KEYBOARD_LL）：
  钩子是全系统级的，每一次按键都要进 Python 回调，既慢又容易被系统和
  安全软件盯上，还会牵连到 Win 键这类系统组合键（表现就是开始菜单、截屏
  有时按不出来）。RegisterHotKey 只是向系统登记四个键，命中时由系统
  投递 WM_HOTKEY，不拦截键盘，副作用最小。

  如果这几个键已经被别的播放器注册了，注册会失败，程序照常运行，只是
  媒体键不响应。
"""
import ctypes
import ctypes.wintypes as wt
import threading

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_NOREPEAT = 0x4000

VK_MEDIA_PREV = 0xB1
VK_MEDIA_NEXT = 0xB0
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY = 0xB3

# 注册顺序即热键 id（1 起）
KEYMAP = [
    (VK_MEDIA_PLAY, "toggle"),
    (VK_MEDIA_NEXT, "next"),
    (VK_MEDIA_PREV, "prev"),
    (VK_MEDIA_STOP, "stop"),
]


class MediaKeys:
    """用法：MediaKeys(callback).start()，callback("toggle"/"next"/"prev"/"stop")"""

    def __init__(self, on_key):
        self.on_key = on_key
        self.ok = False
        self.bound = []
        self.thread = None
        self._tid = None
        self._ids = {}

    # ---------- 对外 ----------
    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True,
                                       name="media-keys")
        self.thread.start()
        return True

    def stop(self):
        try:
            if self._tid:
                ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        except Exception:
            pass

    # ---------- 内部 ----------
    def _run(self):
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
        except Exception:
            return
        self._tid = kernel32.GetCurrentThreadId()

        for i, (vk, action) in enumerate(KEYMAP, start=1):
            try:
                if user32.RegisterHotKey(None, i, MOD_NOREPEAT, vk):
                    self._ids[i] = action
            except Exception:
                pass
        if not self._ids:
            return
        self.bound = list(self._ids.values())
        self.ok = True

        msg = wt.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    action = self._ids.get(int(msg.wParam))
                    if action:
                        try:
                            self.on_key(action)
                        except Exception:
                            pass
        except Exception:
            pass
        finally:
            for i in list(self._ids):
                try:
                    user32.UnregisterHotKey(None, i)
                except Exception:
                    pass
            self._ids.clear()
            self.ok = False
