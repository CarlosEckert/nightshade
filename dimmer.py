"""
Dimmer - makes the screen darker than the hardware minimum and warmer (Windows).

How it works
    Brightness: a borderless, click-through, always-on-top black window covers every
        monitor. Its opacity decides how dark the screen gets.
    Warmth: Windows' fullscreen color filter (Magnification API) multiplies the blue
        and green channels down, like Night Light. Blacks stay black.
    Nothing is changed in the hardware, the graphics driver or the registry. When this
    program ends - for whatever reason, even a crash or a kill - Windows removes both
    effects and the screen is normal again.

Controls
    * Tray icon (right side of the taskbar): left-click opens the sliders,
      right-click opens a menu (Reset / Exit).
      Color temperature: far right = standard colors, further left = warmer.
      Brightness: 100 % = your current hardware brightness, 0 % = nearly nothing visible.
    * Ctrl+Esc (anywhere, also in VS Code): exit. While Dimmer runs, this shortcut
      no longer opens the Start menu. Set EXIT_ON_CTRL_ESC = False to turn it off.
    * Ctrl+C in the terminal or the stop button in VS Code: exit.

Fail-safes
    1. 0 % is never completely black (MIN_LIGHT), and the overlay never takes
       mouse or keyboard input, so you can always see and click things.
    2. Ctrl+Esc removes the dimming instantly from a separate thread (even if the UI is
       frozen) and force-quits if a clean exit has not finished after a few seconds.
    3. A watchdog removes the dimming and quits if the UI stops responding.
    4. Any unexpected error removes all effects and exits.
    5. The slider window is always kept above the dark layer, so it stays readable.
    6. Only one copy can run at a time (two overlays would stack and get darker).
"""

from __future__ import annotations

import ctypes
import math
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from ctypes import wintypes as wt
from tkinter import ttk

if sys.platform != "win32":
    sys.exit("Dimmer only runs on Windows.")

# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
EXIT_ON_CTRL_ESC = True    # Ctrl+Esc anywhere quits the dimmer
MIN_LIGHT = 0.1            # light still let through at 0 % (0.05 = 5 %). Never 0.
START_LEVEL = 100          # brightness slider at start (100 = no dimming)
STANDARD_K = 6500          # color temperature at the far right (normal screen colors)
WARMEST_K = 2000           # color temperature at the far left (very warm, candle-like)
START_WARMTH = 100         # warmth slider at start (100 = standard colors)
WATCHDOG_TIMEOUT_S = 5.0   # UI frozen this long -> remove dimming and quit
FORCE_QUIT_AFTER_S = 3.0   # after Ctrl+Esc: hard exit if the clean exit has not finished
POLL_MS = 50               # how often the UI thread handles events from other threads
TOPMOST_MS = 500           # how often the overlay re-claims the top of the z-order


# --------------------------------------------------------------------------- #
# Third-party packages (installed automatically on first run if missing)
# --------------------------------------------------------------------------- #
def _import_tray_libs():
    try:
        import pystray
        from PIL import Image, ImageDraw
    except ImportError:
        print("Installing missing packages (pystray, pillow) ...", flush=True)
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "--quiet", "pystray", "pillow"]
        )
        import pystray
        from PIL import Image, ImageDraw
    return pystray, Image, ImageDraw


pystray, Image, ImageDraw = _import_tray_libs()


# --------------------------------------------------------------------------- #
# Win32 API
# --------------------------------------------------------------------------- #
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


def _sig(func, restype, *argtypes):
    func.restype = restype
    func.argtypes = argtypes


_sig(user32.SetWindowsHookExW, wt.HHOOK, ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD)
_sig(user32.CallNextHookEx, LRESULT, wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM)
_sig(user32.UnhookWindowsHookEx, wt.BOOL, wt.HHOOK)
_sig(user32.GetMessageW, wt.BOOL, ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
_sig(user32.PostThreadMessageW, wt.BOOL, wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM)
_sig(user32.GetParent, wt.HWND, wt.HWND)
_sig(user32.GetWindowLongW, wt.LONG, wt.HWND, ctypes.c_int)
_sig(user32.SetWindowLongW, wt.LONG, wt.HWND, ctypes.c_int, wt.LONG)
_sig(user32.SetLayeredWindowAttributes, wt.BOOL, wt.HWND, wt.COLORREF, wt.BYTE, wt.DWORD)
_sig(user32.SetWindowPos, wt.BOOL, wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
     ctypes.c_int, ctypes.c_int, wt.UINT)
_sig(user32.ShowWindow, wt.BOOL, wt.HWND, ctypes.c_int)
_sig(user32.ShowWindowAsync, wt.BOOL, wt.HWND, ctypes.c_int)
_sig(user32.SetWindowDisplayAffinity, wt.BOOL, wt.HWND, wt.DWORD)
_sig(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
_sig(user32.GetCursorPos, wt.BOOL, ctypes.POINTER(wt.POINT))
_sig(user32.MonitorFromPoint, wt.HMONITOR, wt.POINT, wt.DWORD)
_sig(user32.GetMonitorInfoW, wt.BOOL, wt.HMONITOR, ctypes.POINTER(MONITORINFO))
_sig(kernel32.GetModuleHandleW, wt.HMODULE, wt.LPCWSTR)
_sig(kernel32.GetCurrentThreadId, wt.DWORD)
_sig(kernel32.CreateMutexW, wt.HANDLE, ctypes.c_void_p, wt.BOOL, wt.LPCWSTR)

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020    # mouse clicks go through the window
WS_EX_TOOLWINDOW = 0x00000080     # no taskbar button, not in Alt+Tab
WS_EX_LAYERED = 0x00080000        # allows whole-window transparency
WS_EX_NOACTIVATE = 0x08000000     # never takes keyboard focus
LWA_ALPHA = 0x2
HWND_TOPMOST = wt.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
WDA_EXCLUDEFROMCAPTURE = 0x11     # screenshots / screen sharing see the undimmed screen
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79
MONITOR_DEFAULTTONEAREST = 2
WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_SYSKEYDOWN, WM_QUIT = 0x0100, 0x0104, 0x0012
WM_KEYUP, WM_SYSKEYUP = 0x0101, 0x0105
VK_ESCAPE, VK_CONTROL = 0x1B, 0x11
_sig(user32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
ERROR_ALREADY_EXISTS = 183


def virtual_screen() -> tuple[int, int, int, int]:
    """Bounding box of all monitors: x, y, width, height (physical pixels)."""
    return (
        user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def cursor_pos() -> tuple[int, int]:
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def work_area_at(x: int, y: int) -> tuple[int, int, int, int]:
    """Usable area (without taskbar) of the monitor containing x, y."""
    mon = user32.MonitorFromPoint(wt.POINT(x, y), MONITOR_DEFAULTTONEAREST)
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(mon, ctypes.byref(info))
    r = info.rcWork
    return r.left, r.top, r.right, r.bottom


def enable_dpi_awareness() -> None:
    """Use real pixels so the overlay covers high-DPI / mixed-DPI monitors exactly."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def toplevel_hwnd(win: tk.Toplevel) -> int:
    """Tk draws into a child window; the real top-level window is its parent."""
    return user32.GetParent(win.winfo_id())


# --------------------------------------------------------------------------- #
# The dark layer (brightness)
# --------------------------------------------------------------------------- #
class Overlay:
    def __init__(self, root: tk.Tk):
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.configure(bg="black")
        self.win.geometry("1x1+-32000+-32000")  # off-screen until it is set up
        self.win.update()
        self.hwnd = toplevel_hwnd(self.win)

        ex = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(
            self.hwnd, GWL_EXSTYLE,
            ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        )
        user32.SetLayeredWindowAttributes(self.hwnd, 0, 0, LWA_ALPHA)
        user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)  # ok if it fails
        user32.ShowWindow(self.hwnd, SW_HIDE)
        self.visible = False
        self._rect = None
        self.sync_geometry()

    def sync_geometry(self) -> None:
        """Cover all monitors; re-checked regularly so plugging in a screen works."""
        rect = virtual_screen()
        if rect != self._rect:
            x, y, w, h = rect
            self.win.geometry(f"{w}x{h}+{x}+{y}")
            self.win.update_idletasks()
            self._rect = rect

    def set_light(self, light: float) -> None:
        """light = fraction of the normal image that stays visible (1.0 = no dimming)."""
        alpha = round((1.0 - light) * 255)
        if alpha <= 0:
            self.hide()
            return
        user32.SetLayeredWindowAttributes(self.hwnd, 0, alpha, LWA_ALPHA)
        if not self.visible:
            self.raise_above_all()
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self.visible = True

    def raise_above_all(self, insert_after=None) -> None:
        user32.SetWindowPos(self.hwnd, insert_after or HWND_TOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    def hide(self) -> None:
        user32.ShowWindow(self.hwnd, SW_HIDE)
        self.visible = False

    def hide_async(self) -> None:
        """Safe to call from any thread, never blocks (used by the fail-safes)."""
        user32.ShowWindowAsync(self.hwnd, SW_HIDE)


# --------------------------------------------------------------------------- #
# Color temperature (warmth)
# --------------------------------------------------------------------------- #
def _kelvin_rgb_raw(kelvin: float) -> tuple[float, float, float]:
    """Approximate color of a light source at this temperature (Tanner Helland)."""
    t = kelvin / 100.0
    if t <= 66:
        r = 255.0
        g = 99.4708025861 * math.log(t) - 161.1195681661
        b = 0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307
    else:
        r = 329.698727446 * (t - 60) ** -0.1332047592
        g = 288.1221695283 * (t - 60) ** -0.0755148492
        b = 255.0
    return r, g, b


_STANDARD_RGB = _kelvin_rgb_raw(STANDARD_K)


def kelvin_to_rgb(kelvin: float) -> tuple[float, float, float]:
    """Channel multipliers relative to standard white (1, 1, 1 = unchanged)."""
    if kelvin >= STANDARD_K:
        return 1.0, 1.0, 1.0
    return tuple(max(0.0, min(1.0, c / ref))
                 for c, ref in zip(_kelvin_rgb_raw(kelvin), _STANDARD_RGB))


def warmth_to_kelvin(position: float) -> float:
    """Slider position (100 = standard, 0 = warmest) -> Kelvin.
    Interpolated in 'mireds' (1e6 / K) so every slider step looks similarly large."""
    m_std, m_warm = 1e6 / STANDARD_K, 1e6 / WARMEST_K
    return 1e6 / (m_std + (m_warm - m_std) * (1.0 - position / 100.0))


class ColorFilter:
    """Fullscreen color matrix (the same mechanism Windows' own color filters use).
    Windows removes it automatically when this process exits or crashes."""

    MATRIX = ctypes.c_float * 25  # 5x5 color matrix (R, G, B, A, offset)

    def __init__(self):
        self.available = False
        try:
            self._mag = ctypes.WinDLL("Magnification")
            _sig(self._mag.MagInitialize, wt.BOOL)
            _sig(self._mag.MagUninitialize, wt.BOOL)
            _sig(self._mag.MagSetFullscreenColorEffect, wt.BOOL,
                 ctypes.POINTER(self.MATRIX))
            self.available = bool(self._mag.MagInitialize()) and self.set_rgb(1, 1, 1)
        except (OSError, AttributeError):
            self.available = False
        if not self.available:
            print("Note: color temperature is unavailable on this system "
                  "(is a Windows color filter switched on?).", flush=True)

    def set_rgb(self, r: float, g: float, b: float) -> bool:
        m = self.MATRIX(*([0.0] * 25))
        m[0], m[6], m[12], m[18], m[24] = r, g, b, 1.0, 1.0
        return bool(self._mag.MagSetFullscreenColorEffect(ctypes.byref(m)))

    def close(self) -> None:
        if self.available:
            self.set_rgb(1, 1, 1)
            self._mag.MagUninitialize()
            self.available = False


# --------------------------------------------------------------------------- #
# Global Ctrl+Esc exit key
# --------------------------------------------------------------------------- #
class ExitHotkeyWatcher(threading.Thread):
    """Watches the keyboard system-wide for Ctrl+Esc. Every other key passes through
    untouched; Ctrl+Esc itself is swallowed so Windows doesn't also open Start."""

    def __init__(self, on_hotkey):
        super().__init__(daemon=True, name="exit-hotkey")
        self._on_hotkey = on_hotkey
        self._proc = HOOKPROC(self._hook)  # must stay referenced while the hook is active
        self._thread_id = 0
        self._swallow_esc_up = False
        self.installed = threading.Event()

    def _hook(self, n_code, w_param, l_param):
        try:
            if n_code == 0:
                kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if kb.vkCode == VK_ESCAPE:
                    ctrl_down = user32.GetAsyncKeyState(VK_CONTROL) & 0x8000
                    if w_param in (WM_KEYDOWN, WM_SYSKEYDOWN) and ctrl_down:
                        self._swallow_esc_up = True
                        self._on_hotkey()
                        return 1
                    if w_param in (WM_KEYUP, WM_SYSKEYUP) and self._swallow_esc_up:
                        self._swallow_esc_up = False
                        return 1
        except Exception:
            traceback.print_exc()
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def run(self):
        self._thread_id = kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0
        )
        if not hook:
            print("Warning: could not install the Ctrl+Esc key hook.", flush=True)
            return
        self.installed.set()
        msg = wt.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            user32.UnhookWindowsHookEx(hook)

    def stop(self):
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)


# --------------------------------------------------------------------------- #
# Slider window
# --------------------------------------------------------------------------- #
BG, BORDER, FG, MUTED = "#202124", "#5f6368", "#e8eaed", "#9aa0a6"
ACCENT, WARM, TRACK = "#8ab4f8", "#f6ad55", "#3c4043"
BTN, BTN_HOVER = "#3c4043", "#5f6368"


def warmth_text(position: int) -> str:
    if position >= 100:
        return "Standard"
    return f"{int(round(warmth_to_kelvin(position) / 100.0)) * 100} K"


class SliderPopup:
    def __init__(self, root: tk.Tk, on_brightness, on_warmth, on_reset, on_exit,
                 warmth_available: bool):
        self._on_brightness = on_brightness
        self._on_warmth = on_warmth
        self.warmth_available = warmth_available
        self.ui = root.winfo_fpixels("1i") / 96.0  # Windows display scale factor
        self.visible = False
        self.hwnd = None
        self._hidden_at = 0.0
        self._dragging = None  # the slider currently being dragged with the mouse

        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=BORDER)  # 1 px border

        style = ttk.Style(self.win)
        style.theme_use("clam")
        for name, color in (("Warm", WARM), ("Dim", ACCENT)):
            style.configure(f"{name}.Horizontal.TScale", background=color,
                            troughcolor=TRACK, bordercolor=BG,
                            lightcolor=color, darkcolor=color)

        body = tk.Frame(self.win, bg=BG, padx=self.px(16), pady=self.px(12))
        body.pack(padx=1, pady=1, fill="both", expand=True)

        # Color temperature (top): right = standard, left = warmer
        self.warm_row, self.warm_var, self.warm_scale, self.warm_value = self._slider_row(
            body, "Color temperature", START_WARMTH, self._on_warm_slide, "Warm")
        if warmth_available:
            self.warm_value.configure(text=warmth_text(START_WARMTH))
        else:
            self.warm_scale.state(["disabled"])
            self.warm_value.configure(text="Unavailable", fg=MUTED)

        # Brightness (bottom): 100 % = hardware brightness, 0 % = nearly black
        self.bright_row, self.bright_var, self.bright_scale, self.bright_value = \
            self._slider_row(body, "Brightness", START_LEVEL, self._on_bright_slide, "Dim")
        self.bright_value.configure(text=f"{START_LEVEL} %")

        foot = tk.Frame(body, bg=BG)
        foot.pack(fill="x", pady=(self.px(2), 0))
        hint = "Ctrl+Esc anywhere = exit" if EXIT_ON_CTRL_ESC else "Scroll or arrow keys to adjust"
        tk.Label(foot, text=hint, bg=BG, fg=MUTED, font=("Segoe UI", 8)).pack(side="left")
        self._button(foot, "Exit", on_exit).pack(side="right")
        self._button(foot, "Reset", on_reset).pack(side="right", padx=(0, self.px(6)))

        self.win.bind_all("<MouseWheel>", self._on_wheel)
        for which, scale in (("warm", self.warm_scale), ("bright", self.bright_scale)):
            scale.bind("<Button-1>", lambda e, w=which, s=scale: self._press(w, s, e))
            scale.bind("<B1-Motion>", lambda e, w=which, s=scale: self._drag(w, s, e))
            scale.bind("<ButtonRelease-1>", lambda e: self._release())
            for key, step in (("<Left>", -1), ("<Down>", -1), ("<Right>", 1),
                              ("<Up>", 1), ("<Prior>", 10), ("<Next>", -10)):
                scale.bind(key, lambda e, w=which, s=step: self._step(w, s))
        self.win.bind("<FocusOut>", lambda e: self.win.after(120, self._hide_if_unfocused))

    def px(self, value: float) -> int:
        return int(round(value * self.ui))

    def _slider_row(self, parent, title, start, command, style_name):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=(0, self.px(10)))
        head = tk.Frame(row, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text=title, bg=BG, fg=FG, font=("Segoe UI", 10)).pack(side="left")
        value = tk.Label(head, bg=BG, fg=FG, font=("Segoe UI Semibold", 10))
        value.pack(side="right")
        var = tk.DoubleVar(value=start)
        scale = ttk.Scale(row, from_=0, to=100, orient="horizontal", length=self.px(270),
                          variable=var, command=command,
                          style=f"{style_name}.Horizontal.TScale")
        scale.pack(fill="x", pady=(self.px(6), 0))
        return row, var, scale, value

    def _button(self, parent, text, command):
        b = tk.Label(parent, text=text, bg=BTN, fg=FG, font=("Segoe UI", 9),
                     padx=self.px(10), pady=self.px(3), cursor="hand2")
        b.bind("<Button-1>", lambda e: command())
        b.bind("<Enter>", lambda e: b.configure(bg=BTN_HOVER))
        b.bind("<Leave>", lambda e: b.configure(bg=BTN))
        return b

    # -- values --
    def _on_bright_slide(self, value) -> None:
        self.set_brightness(round(float(value)), notify=True)

    def _on_warm_slide(self, value) -> None:
        self.set_warmth(round(float(value)), notify=True)

    def set_brightness(self, level: int, notify: bool = False) -> None:
        level = max(0, min(100, int(level)))
        self.bright_var.set(level)
        self.bright_value.configure(text=f"{level} %")
        if notify:
            self._on_brightness(level)

    def set_warmth(self, position: int, notify: bool = False) -> None:
        if not self.warmth_available:
            return
        position = max(0, min(100, int(position)))
        self.warm_var.set(position)
        self.warm_value.configure(text=warmth_text(position))
        if notify:
            self._on_warmth(position)

    def _step(self, which: str, delta: int):
        if which == "warm" and self.warmth_available:
            self.set_warmth(round(self.warm_var.get()) + delta, notify=True)
        else:
            self.set_brightness(round(self.bright_var.get()) + delta, notify=True)
        return "break"

    # Mouse handling: pressing anywhere on a slider jumps the handle to the mouse, and
    # it then follows the mouse until the button is released. Tk's built-in handling
    # is skipped ("break"), because it keeps creeping towards the mouse for as long as
    # the button is held down on the bar.
    def _press(self, which: str, scale: ttk.Scale, event):
        if not scale.instate(["disabled"]):
            self._dragging = scale
            scale.focus_set()
            self._move_to_mouse(which, scale, event)
        return "break"

    def _drag(self, which: str, scale: ttk.Scale, event):
        if self._dragging is scale:
            self._move_to_mouse(which, scale, event)
        return "break"

    def _release(self) -> None:
        self._dragging = None

    def _move_to_mouse(self, which: str, scale: ttk.Scale, event) -> None:
        value = round(float(scale.get(event.x, event.y)))
        if which == "warm":
            self.set_warmth(value, notify=True)
        else:
            self.set_brightness(value, notify=True)

    def _on_wheel(self, event):
        """Scrolling changes the slider the mouse is over (brightness elsewhere)."""
        if not self.visible:
            return
        widget = self.win.winfo_containing(event.x_root, event.y_root)
        over_warm = widget is not None and str(widget).startswith(str(self.warm_row))
        self._step("warm" if over_warm else "bright", 5 if event.delta > 0 else -5)

    # -- showing / hiding --
    def toggle(self) -> None:
        if self.visible:
            self.hide()
        elif time.monotonic() - self._hidden_at > 0.35:
            # (a click on the tray icon first closes the popup via focus loss;
            #  don't immediately reopen it on that same click)
            self.show()

    def show(self) -> None:
        cx, cy = cursor_pos()
        self.win.deiconify()
        self.win.update_idletasks()
        w, h = self.win.winfo_reqwidth(), self.win.winfo_reqheight()
        left, top, right, bottom = work_area_at(cx, cy)
        m = self.px(10)
        x = min(max(cx - w // 2, left + m), right - w - m)
        y = cy - h - m
        if y < top + m:  # taskbar at the top of the screen
            y = cy + m
        y = min(max(y, top + m), bottom - h - m)
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self.win.update_idletasks()
        self.hwnd = toplevel_hwnd(self.win)
        self.raise_above_all()
        self.win.focus_force()
        self.bright_scale.focus_set()
        self.visible = True

    def raise_above_all(self) -> None:
        if self.hwnd:
            user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    def _hide_if_unfocused(self) -> None:
        if not self.visible:
            return
        try:
            focused = self.win.focus_get()
        except (KeyError, tk.TclError):
            focused = None
        if focused is None:  # focus went to another program
            self.hide()

    def hide(self) -> None:
        self.win.withdraw()
        self.visible = False
        self._hidden_at = time.monotonic()


# --------------------------------------------------------------------------- #
# Tray icon
# --------------------------------------------------------------------------- #
def make_icon_image():
    """Returns the tray icon image: a half-filled circle, the usual
    'brightness / contrast' symbol."""
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    box = (6, 6, size - 6, size - 6)
    d.ellipse(box, fill=(255, 255, 255, 255))
    d.pieslice(box, 90, 270, fill=(45, 45, 45, 255))
    d.ellipse(box, outline=(255, 255, 255, 255), width=5)
    return img


# --------------------------------------------------------------------------- #
# Application
# --------------------------------------------------------------------------- #
class App:
    def __init__(self):
        self.q: queue.Queue = queue.Queue()  # messages from other threads -> UI thread
        self.level = START_LEVEL
        self.warmth = START_WARMTH
        self._closing = threading.Event()
        self._last_tick = time.monotonic()
        self._force_timer: threading.Timer | None = None

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Dimmer")
        self.root.report_callback_exception = self._on_ui_error
        threading.excepthook = self._on_thread_error

        self.overlay = Overlay(self.root)
        self.color = ColorFilter()
        self.popup = SliderPopup(self.root, on_brightness=self.set_level,
                                 on_warmth=self.set_warmth, on_reset=self.reset_all,
                                 on_exit=lambda: self.q.put(("exit",)),
                                 warmth_available=self.color.available)

        menu = pystray.Menu(
            pystray.MenuItem("Sliders", lambda icon, item: self.q.put(("toggle",)),
                             default=True),
            pystray.MenuItem("Reset brightness and color",
                             lambda icon, item: self.q.put(("reset",))),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit", lambda icon, item: self.q.put(("exit",))),
        )
        self.icon = pystray.Icon("Dimmer", make_icon_image(), self._title(), menu)
        self._tray_thread = threading.Thread(target=self._run_tray, daemon=True, name="tray")
        self._tray_thread.start()

        self.esc = ExitHotkeyWatcher(self._on_escape) if EXIT_ON_CTRL_ESC else None
        if self.esc:
            self.esc.start()

        threading.Thread(target=self._watchdog, daemon=True, name="watchdog").start()
        signal.signal(signal.SIGINT, lambda *_: self.q.put(("exit",)))

        self.set_level(self.level)
        self.set_warmth(self.warmth)
        self.root.after(POLL_MS, self._poll)
        self.root.after(TOPMOST_MS, self._keep_on_top)

    # -- main loop --
    def run(self) -> None:
        print("Dimmer is running.\n"
              "  * Click the tray icon (right side of the taskbar; maybe behind the ^ arrow)\n"
              f"  * {'Press Ctrl+Esc anywhere' if EXIT_ON_CTRL_ESC else 'Use the tray menu'}"
              " to exit",
              flush=True)
        try:
            self.root.mainloop()
        finally:
            self.shutdown()
            try:
                self.root.destroy()
            except tk.TclError:
                pass
            print("Dimmer stopped, screen restored.", flush=True)

    def _poll(self) -> None:
        self._last_tick = time.monotonic()
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "exit":
                    self.shutdown()
                    return
                if msg[0] == "toggle":
                    self.popup.toggle()
                elif msg[0] == "reset":
                    self.reset_all()
        except queue.Empty:
            pass
        if not self._closing.is_set():
            self.root.after(POLL_MS, self._poll)

    def _keep_on_top(self) -> None:
        """Other always-on-top windows (e.g. the taskbar) can cover the overlay; take
        the top spot back, but always stay *below* the slider window."""
        if self._closing.is_set():
            return
        self.overlay.sync_geometry()
        if self.popup.visible:
            self.popup.raise_above_all()
        if self.overlay.visible:
            self.overlay.raise_above_all(self.popup.hwnd if self.popup.visible else None)
        self.root.after(TOPMOST_MS, self._keep_on_top)

    # -- brightness & color --
    def set_level(self, level: int) -> None:
        self.level = max(0, min(100, int(level)))
        light = MIN_LIGHT + (1.0 - MIN_LIGHT) * self.level / 100.0
        self.overlay.set_light(light)
        if self.overlay.visible and self.popup.visible:
            self.overlay.raise_above_all(self.popup.hwnd)
        self._update_title()

    def set_warmth(self, position: int) -> None:
        self.warmth = max(0, min(100, int(position)))
        if self.color.available:
            self.color.set_rgb(*kelvin_to_rgb(warmth_to_kelvin(self.warmth)))
        self._update_title()

    def reset_all(self) -> None:
        self.popup.set_brightness(100)
        self.popup.set_warmth(100)
        self.set_level(100)
        self.set_warmth(100)

    def _title(self) -> str:
        title = f"Dimmer - {self.level} %"
        if self.warmth < 100 and self.color.available:
            title += f", {warmth_text(self.warmth)}"
        return title

    def _update_title(self) -> None:
        try:
            self.icon.title = self._title()
        except Exception:  # icon not created yet
            pass

    # -- tray --
    def _run_tray(self) -> None:
        try:
            self.icon.run()
        except Exception:
            traceback.print_exc()
            self.q.put(("exit",))

    # -- exit & fail-safes --
    def _on_escape(self) -> None:
        """Runs in the keyboard-hook thread."""
        self.overlay.hide_async()  # undim right now, even if the UI thread is busy
        self.q.put(("exit",))
        if self._force_timer is None:
            self._force_timer = threading.Timer(
                FORCE_QUIT_AFTER_S, self._emergency_exit, args=("clean exit took too long",))
            self._force_timer.daemon = True
            self._force_timer.start()

    def _watchdog(self) -> None:
        last_check = time.monotonic()
        while not self._closing.wait(1.0):
            now = time.monotonic()
            if now - last_check > 3.0:  # PC was asleep: give the UI a fresh start
                self._last_tick = now
            last_check = now
            if now - self._last_tick > WATCHDOG_TIMEOUT_S:
                self._emergency_exit("the window stopped responding")

    def _emergency_exit(self, reason: str) -> None:
        # The color filter needs no handling here: Windows drops it when the process ends.
        print(f"Fail-safe: {reason}. Removing dimming and quitting.", flush=True)
        self.overlay.hide_async()
        try:
            self.icon.stop()
            time.sleep(0.3)
        except Exception:
            pass
        os._exit(1)

    def _on_ui_error(self, exc, val, tb) -> None:
        traceback.print_exception(exc, val, tb)
        print("Fail-safe: unexpected error, exiting.", flush=True)
        self.shutdown()

    def _on_thread_error(self, args) -> None:
        traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback)
        self.overlay.hide_async()
        self.q.put(("exit",))

    def shutdown(self) -> None:
        if self._closing.is_set():
            return
        self._closing.set()
        for step in (self.overlay.hide, self.color.close, self.icon.stop,
                     self.esc.stop if self.esc else None):
            if step:
                try:
                    step()
                except Exception:
                    traceback.print_exc()
        self._tray_thread.join(timeout=2.0)  # lets the tray icon disappear cleanly
        try:
            self.root.quit()
        except tk.TclError:
            pass


# --------------------------------------------------------------------------- #
def main() -> None:
    global _instance_mutex
    _instance_mutex = kernel32.CreateMutexW(None, False, "Local\\Dimmer_single_instance")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        print("Dimmer is already running - look for its icon in the taskbar tray.")
        return
    enable_dpi_awareness()
    App().run()


if __name__ == "__main__":
    main()
