# -*- coding: utf-8 -*-
"""OpenGL 渲染层：虚拟画布 + CRT 着色 + 窗口自适应

分辨率策略：
  内容永远画在 2560×1600 的虚拟画布上（160×50 个 16×32 字符格），
  然后整幅按显示器等比缩放到窗口里，多余的边用黑边补（letterbox）。
  这样换任何显示器都不会错位，也不会有半行半列的裁切。
  鼠标坐标进城时会被换算回虚拟坐标，所有命中判定继续按虚拟像素写。
"""
import os

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
# SDL 2.0.18 起默认隐藏输入法候选窗，这里显式打开，否则打拼音看不到提示框
os.environ.setdefault("SDL_IME_SHOW_UI", "1")

import numpy as np
import pygame

from ..config import IW, IH
from ..paths import RES as RES_DIR

VS = """
#version 330
in vec2 in_pos;
in vec2 in_uv;
out vec2 uv;
void main() {
    gl_Position = vec4(in_pos, 0.0, 1.0);
    uv = in_uv;
}
"""

FS = """
#version 330
uniform sampler2D tex;
uniform float glow_amt;
uniform float scan_amt;
uniform float contrast;
uniform vec4  mono_rect;      // x0,y0,x1,y1（像素，GL 坐标系）；x1<=x0 表示关闭
uniform vec4  hot_rect;       // 鼠标悬停的元素，在这里额外加强辉光
uniform float hot_boost;
in vec2 uv;
out vec4 out_color;

void main() {
    // 该像素是否落在需要黑白输出的区域里
    float mask = 0.0;
    if (mono_rect.z > mono_rect.x) {
        if (gl_FragCoord.x >= mono_rect.x && gl_FragCoord.x <= mono_rect.z &&
            gl_FragCoord.y >= mono_rect.y && gl_FragCoord.y <= mono_rect.w) {
            mask = 1.0;
        }
    }

    // 悬停元素：辉光放大，做出「按键在发光」的感觉
    float hb = 0.0;
    if (hot_rect.z > hot_rect.x) {
        if (gl_FragCoord.x >= hot_rect.x && gl_FragCoord.x <= hot_rect.z &&
            gl_FragCoord.y >= hot_rect.y && gl_FragCoord.y <= hot_rect.w) {
            hb = 1.0;
        }
    }

    float sharp = texture(tex, uv).r;

    // 光晕：黑白区关掉，否则二维码模块边缘会糊
    float glow = textureLod(tex, uv, 1.5).r * 0.10
               + textureLod(tex, uv, 2.5).r * 0.18
               + textureLod(tex, uv, 3.5).r * 0.24
               + textureLod(tex, uv, 4.5).r * 0.26
               + textureLod(tex, uv, 5.5).r * 0.22;
    glow *= (1.0 - mask);

    float v = sharp + glow * glow_amt * (1.0 + hb * hot_boost);

    float sy = mod(gl_FragCoord.y, 3.0);
    float scanLine = (sy < 1.0) ? 1.0 : (sy < 2.0 ? 0.86 : (1.0 - scan_amt));
    scanLine = mix(scanLine, 1.0, mask);

    vec2 d = uv - 0.5;
    float vig = clamp(1.0 - 0.16 * dot(d, d) * 4.0 - 0.05, 0.55, 1.0);
    vig = mix(vig, 1.0, mask);

    v = clamp(v * scanLine * vig, 0.0, 1.0);
    v = pow(v, mix(contrast, 1.0, mask));

    vec3 green = vec3(v * 0.12, v, v * 0.42);
    vec3 gray  = vec3(v, v, v);
    out_color = vec4(mix(green, gray, mask), 1.0);
}
"""

FS_BLIT = """
#version 330
uniform sampler2D tex;
in vec2 uv;
out vec4 out_color;
void main() {
    // 离屏 FBO 的 v=0 在画面底部（GL 约定），这一趟要翻回来
    out_color = vec4(texture(tex, vec2(uv.x, 1.0 - uv.y)).rgb, 1.0);
}
"""


def setup_dpi():
    """按物理像素工作，避免 Windows 150% 缩放把窗口放大"""
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class GLWindow:
    """无边框窗口 + CRT 着色 + 等比缩放

    几何关系：
        scale   = min(win_w/IW, win_h/IH)
        off_x/y = 居中留出的黑边（窗口模式恒为 0）
    """

    def __init__(self, title="终端电台", raise_window=True):
        setup_dpi()
        pygame.init()
        pygame.display.set_caption(title)
        self.title = title
        self.small = False        # False=铺满屏幕  True=小窗
        self.small_size = (1280, 800)   # 小窗尺寸（可拖边改，会记住）
        self.win_w, self.win_h = IW, IH
        self.scale = 1.0
        self.off_x = 0.0
        self.off_y = 0.0
        self.desk_w, self.desk_h = self._desktop_size()
        self._open_window()
        self._init_gl()
        # 窗口一出来就先刷一帧纯黑：否则第一帧画出来之前会闪一下桌面
        self._paint_black()
        self._raise_window()
        self._set_icon()

    def _set_icon(self):
        """把窗口/任务栏图标换成 radio.ico（SDL 默认给的是通用小图标）"""
        try:
            import os
            import ctypes
            path = os.path.join(RES_DIR, "radio.ico")
            if not os.path.exists(path):
                return
            u = ctypes.windll.user32
            hwnd = pygame.display.get_wm_info()["window"]
            IMAGE_ICON, LR_LOADFROMFILE = 1, 0x0010
            big = u.LoadImageW(None, path, IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
            small = u.LoadImageW(None, path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
            if big:
                u.SendMessageW(hwnd, 0x0080, 1, big)     # WM_SETICON, ICON_BIG
            if small:
                u.SendMessageW(hwnd, 0x0080, 0, small)   # WM_SETICON, ICON_SMALL
        except Exception:
            pass

    # ---------------- 窗口 ----------------
    def _desktop_size(self):
        try:
            info = pygame.display.Info()
            w, h = int(info.current_w), int(info.current_h)
            if w > 100 and h > 100:
                return w, h
        except Exception:
            pass
        return IW, IH

    def _monitor_rect(self):
        """当前窗口所在显示器的矩形 (left, top, w, h)；换到副屏也能算对"""
        try:
            import ctypes
            import ctypes.wintypes as wt
            u = ctypes.windll.user32
            hwnd = pygame.display.get_wm_info().get("window")
            if hwnd:
                mon = u.MonitorFromWindow(hwnd, 2)      # MONITOR_DEFAULTTONEAREST
            else:
                mon = u.MonitorFromPoint(wt.POINT(0, 0), 1)   # MONITOR_DEFAULTTOPRIMARY

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wt.DWORD),
                            ("rcMonitor", wt.RECT),
                            ("rcWork", wt.RECT),
                            ("dwFlags", wt.DWORD)]

            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if mon and u.GetMonitorInfoW(mon, ctypes.byref(mi)):
                r = mi.rcMonitor
                return (r.left, r.top, r.right - r.left, r.bottom - r.top)
        except Exception:
            pass
        return (0, 0, self.desk_w, self.desk_h)

    def _flags(self):
        f = pygame.OPENGL | pygame.DOUBLEBUF | pygame.NOFRAME
        if self.small:
            f |= pygame.RESIZABLE
        return f

    def _size_for_mode(self, mon=None):
        ml, mt, mw, mh = mon or self._monitor_rect()
        if self.small:
            force = os.environ.get("RADIO_WINSCALE")
            if force:
                try:
                    s = max(0.25, min(2.0, float(force)))
                    return (max(320, int(round(IW * s))),
                            max(200, int(round(IH * s))))
                except ValueError:
                    pass
            # 小窗尺寸记住上次的，但不能超出显示器
            w, h = self.small_size
            return (min(w, max(320, mw - 40)), min(h, max(200, mh - 40)))
        # 铺满 = 比显示器大 1px 并向外偏移 1px（贴边、露出屏幕外的部分看不见）。
        # 为什么这样：窗口尺寸和屏幕完全一致时，DWM 会把这一帧交给显卡直出
        # （direct-flip），输入法候选窗和第三方截屏都会被它挡在后面看不见；
        # 而窗口小 2px 又会在边缘露出桌面。比屏幕大一点点两个问题都没有。
        return (mw + 2, mh + 2)

    def _open_window(self):
        self.desk_w, self.desk_h = self._desktop_size()
        mon = self._monitor_rect()
        w, h = self._size_for_mode(mon)
        x, y = self._place(mon, w, h)
        os.environ["SDL_VIDEO_WINDOW_POS"] = f"{x},{y}"
        pygame.display.set_mode((w, h), self._flags())
        self.win_w, self.win_h = pygame.display.get_surface().get_size()
        self._rescale()

    def _place(self, mon, w, h):
        """铺满时向外偏 1px（多余部分在屏幕外），小窗居中"""
        ml, mt, mw, mh = mon
        if not self.small:
            return ml - 1, mt - 1
        return ml + max(0, (mw - w) // 2), mt + max(0, (mh - h) // 2)

    def _resize_window(self, w, h, mon=None):
        """改尺寸最可靠的办法是重建窗口：外部 SetWindowPos 只改外壳，
        SDL 的 GL 画布不会跟着变（会留下错位的残影）"""
        ml, mt, mw, mh = mon or self._monitor_rect()
        x, y = self._place(mon or (ml, mt, mw, mh), w, h)
        try:
            pygame.display.quit()
            pygame.init()
            pygame.display.set_caption(self.title)
            os.environ["SDL_VIDEO_WINDOW_POS"] = f"{x},{y}"
            pygame.display.set_mode((w, h), self._flags())
            self.win_w, self.win_h = pygame.display.get_surface().get_size()
            self._init_gl()
        except Exception:
            self.win_w, self.win_h = w, h
        self._sdl = False          # 窗口重建过，SDL 指针要重新找
        self._rescale()

    def resize_to(self, w, h):
        """拖动改尺寸时用。

        pygame 的 set_mode 对已存在的窗口不生效（尺寸不变），而外部
        SetWindowPos 只改外壳、不动 GL 画布（画面会错位留残影）。
        所以直接调 SDL_SetWindowSize：SDL 会正确处理 WM_SIZE 和画布。
        """
        w, h = max(320, int(w)), max(200, int(h))
        if (w, h) == (self.win_w, self.win_h):
            return
        lib, win = self._sdl_window()
        if lib is not None and win:
            try:
                lib.SDL_SetWindowSize(win, w, h)
            except Exception:
                pass
        self.set_size(w, h)

    def _sdl_window(self):
        """取 SDL2 库句柄和当前窗口指针（缓存）"""
        if getattr(self, "_sdl", False):
            return getattr(self, "_sdl_lib", None), getattr(self, "_sdl_win", None)
        self._sdl = True
        self._sdl_lib = None
        self._sdl_win = None
        try:
            import ctypes
            import os as _os
            import pygame as _pg
            path = _os.path.join(_os.path.dirname(_pg.__file__), "SDL2.dll")
            lib = ctypes.CDLL(path)
            lib.SDL_GetWindowFromID.restype = ctypes.c_void_p
            lib.SDL_GetWindowFromID.argtypes = [ctypes.c_uint32]
            lib.SDL_SetWindowSize.argtypes = [ctypes.c_void_p,
                                              ctypes.c_int, ctypes.c_int]
            self._sdl_lib = lib
        except Exception:
            return None, None
        return self._sdl_lib, self._find_sdl_win()

    def _find_sdl_win(self):
        """SDL 窗口 id 每次重建都会变，扫一遍取最新的那个"""
        lib = getattr(self, "_sdl_lib", None)
        if lib is None:
            return None
        best = None
        for wid in range(1, 33):
            try:
                p = lib.SDL_GetWindowFromID(wid)
            except Exception:
                continue
            if p:
                best = p
        self._sdl_win = best
        return best

    def sync_size(self):
        """从 SDL 读回真实窗口尺寸（系统改了大小之后调）"""
        try:
            surf = pygame.display.get_surface()
            if surf is not None:
                self.win_w, self.win_h = surf.get_size()
        except Exception:
            pass
        if self.small:
            self.small_size = (self.win_w, self.win_h)
        self._rescale()

    def set_size(self, w, h):
        """按已知尺寸同步（自己 SetWindowPos 之后用，比读 SDL 稳）"""
        self.win_w, self.win_h = max(320, int(w)), max(200, int(h))
        if self.small:
            self.small_size = (self.win_w, self.win_h)
        self._rescale()

    def _rescale(self):
        """算出缩放比与黑边偏移（虚拟像素 → 窗口像素）"""
        self.scale = min(self.win_w / float(IW), self.win_h / float(IH))
        self.off_x = (self.win_w - IW * self.scale) / 2.0
        self.off_y = (self.win_h - IH * self.scale) / 2.0

    def _paint_black(self):
        """立刻把整个窗口刷成纯黑（避免启动瞬间透出桌面/壁纸）"""
        try:
            self.ctx.screen.use()
            self.ctx.viewport = (0, 0, max(1, self.win_w), max(1, self.win_h))
            self.ctx.clear(0.0, 0.0, 0.0, 1.0)
            pygame.display.flip()
        except Exception:
            pass

    def _raise_window(self):
        """把窗口提到前台一次。不做置顶——置顶会把开始菜单、截屏浮层压到下面"""
        try:
            import ctypes
            hwnd = pygame.display.get_wm_info()["window"]
            ctypes.windll.user32.BringWindowToTop(hwnd)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def toggle_window(self):
        """F11 / 右上角 [□]：铺满屏幕 ↔ 小窗（都是无边框普通窗口，不碰系统全屏）"""
        mon = self._monitor_rect()      # 先记下当前在哪个屏（重建窗口后 hwnd 会变）
        self.small = not self.small
        w, h = self._size_for_mode(mon)
        self._resize_window(w, h, mon)
        self._paint_black()
        self._raise_window()
        return "小窗" if self.small else "铺满"

    # ---------------- GL ----------------
    def _init_gl(self):
        import moderngl
        self.gl = moderngl
        self.ctx = moderngl.create_context()
        self.prog = self.ctx.program(vertex_shader=VS, fragment_shader=FS)
        self.blit = self.ctx.program(vertex_shader=VS, fragment_shader=FS_BLIT)
        quad = self.ctx.buffer(np.array([
            -1, -1, 0, 1, 1, -1, 1, 1,
            -1, 1, 0, 0, 1, 1, 1, 0], dtype="f4").tobytes())
        self.vao = self.ctx.vertex_array(self.prog, [(quad, "2f 2f", "in_pos", "in_uv")])
        self.blit_vao = self.ctx.vertex_array(self.blit, [(quad, "2f 2f", "in_pos", "in_uv")])
        # 字符遮罩纹理（虚拟分辨率，带 mipmap 给辉光用）
        self.tex = self.ctx.texture((IW, IH), 1, dtype="f1")
        self.tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
        self.tex.repeat_x = False
        self.tex.repeat_y = False
        # CRT 输出落在离屏 FBO 上（虚拟分辨率），再整幅缩放到窗口
        self.fbo_tex = self.ctx.texture((IW, IH), 4, dtype="f1")
        self.fbo_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self.fbo_tex.repeat_x = False
        self.fbo_tex.repeat_y = False
        self.fbo = self.ctx.framebuffer(color_attachments=[self.fbo_tex])

    def _bind_screen(self, w, h):
        """绑回默认帧缓冲并设置等比居中的视口"""
        self.ctx.screen.use()
        s = min(w / float(IW), h / float(IH))
        ox = int(round((w - IW * s) / 2.0))
        oy = int(round((h - IH * s) / 2.0))
        self.ctx.viewport = (ox, oy, max(1, int(round(IW * s))),
                             max(1, int(round(IH * s))))

    def _crt_pass(self, buf, glow, scan, contrast, mono_rect, hot_rect=None,
                  hot_boost=0.0):
        self.tex.write(np.ascontiguousarray(buf).tobytes())
        self.tex.build_mipmaps()
        self.fbo.use()
        self.fbo.clear(0.0, 0.0, 0.0, 1.0)
        self.tex.use(0)
        self.prog["tex"] = 0
        self.prog["glow_amt"] = float(glow)
        self.prog["scan_amt"] = float(scan)
        self.prog["contrast"] = float(contrast)
        self.prog["mono_rect"] = mono_rect or (0.0, 0.0, 0.0, 0.0)
        self.prog["hot_rect"] = hot_rect or (0.0, 0.0, 0.0, 0.0)
        self.prog["hot_boost"] = float(hot_boost)
        self.vao.render(self.gl.TRIANGLE_STRIP)

    def present(self, buf, glow=0.45, scan=0.38, contrast=0.92, mono_rect=None,
                hot_rect=None, hot_boost=0.0):
        self._crt_pass(buf, glow, scan, contrast, mono_rect, hot_rect, hot_boost)
        # 第二趟：把离屏画面等比缩放进窗口
        self._bind_screen(self.win_w, self.win_h)
        self.ctx.clear(0, 0, 0, 1)
        self.fbo_tex.use(0)
        self.blit["tex"] = 0
        self.blit_vao.render(self.gl.TRIANGLE_STRIP)
        pygame.display.flip()

    # ---------------- 交互换算 ----------------
    def to_virtual(self, pos):
        """窗口坐标 → 虚拟画布坐标"""
        x = (pos[0] - self.off_x) / max(1e-6, self.scale)
        y = (pos[1] - self.off_y) / max(1e-6, self.scale)
        return int(x), int(y)

    def focus(self):
        try:
            import ctypes
            u = ctypes.windll.user32
            k = ctypes.windll.kernel32
            hwnd = pygame.display.get_wm_info().get("window")
            if not hwnd:
                return
            fg = u.GetForegroundWindow()
            if fg == hwnd:
                return
            cur = k.GetCurrentThreadId()
            tid = u.GetWindowThreadProcessId(fg, None) if fg else 0
            attached = False
            if tid and tid != cur:
                attached = bool(u.AttachThreadInput(tid, cur, True))
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
            u.SetFocus(hwnd)
            if attached:
                u.AttachThreadInput(tid, cur, False)
        except Exception:
            pass

    # ---------------- 截图 ----------------
    def shot(self, path, buf=None, glow=0.45, scan=0.38, contrast=0.92,
             mono_rect=None, hot_rect=None, hot_boost=0.0):
        """把一帧存成 PNG（虚拟分辨率，导出后仍与原设计一致）"""
        try:
            from PIL import Image
            if buf is not None:
                self.tex.write(np.ascontiguousarray(buf).tobytes())
                self.tex.build_mipmaps()
            self.fbo.use()
            self.fbo.clear(0.0, 0.0, 0.0, 1.0)
            self.tex.use(0)
            self.prog["tex"] = 0
            self.prog["glow_amt"] = float(glow)
            self.prog["scan_amt"] = float(scan)
            self.prog["contrast"] = float(contrast)
            self.prog["mono_rect"] = mono_rect or (0.0, 0.0, 0.0, 0.0)
            self.prog["hot_rect"] = hot_rect or (0.0, 0.0, 0.0, 0.0)
            self.prog["hot_boost"] = float(hot_boost)
            self.vao.render(self.gl.TRIANGLE_STRIP)
            data = self.fbo.read(components=3, alignment=1)
            img = Image.frombytes("RGB", (IW, IH), data)
            img = img.transpose(Image.FLIP_TOP_BOTTOM)
            img.save(path)
            self._bind_screen(self.win_w, self.win_h)   # 渲染目标还回去
            return True
        except Exception:
            return False

    def close(self):
        pygame.quit()


def events():
    return pygame.event.get()
