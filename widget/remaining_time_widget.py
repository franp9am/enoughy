"""
Small overlay showing remaining screen time.
Displays the remaining time information content from a text file.
"""

import ctypes
import math
import sys
import time
import tkinter as tk
from pathlib import Path

import enter_code

# The installer passes the child's file, <shared>/<child>/remaining_time.txt;
# started by hand without one, the widget looks next to itself.
DEFAULT_REMAINING_TIME_FILE = Path(__file__).parent / "remaining_time.txt"
REMAINING_TIME_FILE_PATH = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_REMAINING_TIME_FILE

# The monitor rewrites the file every 30 s, except through the ~190 s shutdown it
# starts when the time is up; past that it has died and the number means nothing.
STALE_AFTER_SECONDS = 300

# Display settings -- used by nothing but this widget.
POLL_INTERVAL_MS = 5000
# "Topmost" is a band, not a guarantee: among topmost windows the one raised
# last is on top, and a fullscreen game makes itself topmost when it starts.
# So the widget puts itself back on top this often. It cannot help against a
# game that takes the screen exclusively, where no other window is drawn at all.
RERAISE_INTERVAL_MS = 1000
SIDE_MARGIN_PX = 20
# Below the caption buttons of a maximised window. Clicks fall through the box
# anyway, but sitting on top of them hides which one is which.
TOP_MARGIN_PX = 38
# Which top corner to sit in, "right" or "left". Right is the real spot; left is
# for trying a copy out next to the one already running.
CORNER = "right"
OPACITY = 0.6
ALERT_OPACITY = 1.0  # the moon and "0 min" are to be seen, not glanced at
FONT_FAMILY = "Segoe UI" if sys.platform == "win32" else "sans-serif"
FONT_SIZE = 14
MOON_FONT_SIZE = 20  # the moon alone, a little bigger than a number
WARNING_SECONDS = 15 * 60  # orange below this
CRITICAL_SECONDS = 5 * 60  # red below this
COLOR_NORMAL = "#2ecc71"
COLOR_WARNING = "#f39c12"
COLOR_CRITICAL = "#e74c3c"
MOON_COLOR = "#fff3b0"  # pale moonlight, which shows up where the red does not

# Tk can make the window borderless, topmost and translucent by itself. What
# it has no attribute for is each system's own, below: clicks falling through
# to whatever is underneath (so the box never blocks the close button of a
# maximised window), staying above a window raised later, and the hide key.
HOTKEY_POLL_MS = 100
if sys.platform == "win32":
    # Ctrl+Alt+H hides the widget, the same combination brings it back. The keyboard
    # state is read directly rather than claiming the combination from Windows, so
    # it works whatever app has focus and cannot clash with another program's
    # shortcut. The keys still reach that app as well.
    _VK_CONTROL = 0x11
    _VK_ALT = 0x12
    _VK_H = 0x48
    HOTKEY_KEYS = (_VK_CONTROL, _VK_ALT, _VK_H)
    _KEY_IS_DOWN = 0x8000

    # Tk can make the window borderless, topmost, translucent and taskbar-free by
    # itself. These are the two things it has no attribute for: clicks falling
    # through to whatever is underneath (so the box never blocks the close button of
    # a maximised window) and never taking focus from the app in use.
    _GWL_EXSTYLE = -20
    # Clicks only fall through a layered window. Tk layers the window as a side
    # effect of an opacity below 1.0, but that is not relied on here.
    _WS_EX_LAYERED = 0x00080000
    _WS_EX_TRANSPARENT = 0x00000020
    _WS_EX_NOACTIVATE = 0x08000000
    _LWA_ALPHA = 0x00000002
    _GA_ROOT = 2  # winfo_id() names an inner window; this walks up to the real one
    _HWND_TOPMOST = -1
    _SWP_NOSIZE = 0x0001
    _SWP_NOMOVE = 0x0002
    _SWP_NOACTIVATE = 0x0010

    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    # Spelled out because the defaults would truncate window handles to 32 bits on
    # 64-bit Windows.
    _user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    _user32.GetAncestor.restype = wintypes.HWND
    _user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
    _user32.GetWindowLongW.restype = ctypes.c_long
    _user32.SetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_long)
    _user32.SetLayeredWindowAttributes.argtypes = (
        wintypes.HWND,
        wintypes.COLORREF,
        ctypes.c_ubyte,
        wintypes.DWORD,
    )
    _user32.SetWindowPos.argtypes = (
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    )
    _user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    _user32.GetAsyncKeyState.restype = ctypes.c_short


    def _hwnd(root):
        return _user32.GetAncestor(root.winfo_id(), _GA_ROOT)


    def hide_from_taskbar(root):
        root.attributes("-toolwindow", True)  # no taskbar button, no Alt+Tab entry


    def make_click_through(root):
        hwnd = _hwnd(root)
        style = _user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        _user32.SetWindowLongW(
            hwnd, _GWL_EXSTYLE, style | _WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_NOACTIVATE
        )


    def set_opacity(root, opacity):
        _user32.SetLayeredWindowAttributes(_hwnd(root), 0, int(opacity * 255), _LWA_ALPHA)


    def raise_above_all(root):
        """Back above any topmost window raised since, without taking focus."""
        _user32.SetWindowPos(
            _hwnd(root), _HWND_TOPMOST, 0, 0, 0, 0, _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOACTIVATE
        )


    def hotkey_is_down():
        """True while every key of the toggle shortcut is held at once."""
        return all(_user32.GetAsyncKeyState(key) & _KEY_IS_DOWN for key in HOTKEY_KEYS)

else:
    # Linux: the same box as a window of X, which a Wayland desktop still shows
    # through Xwayland. One that the window manager is told to leave alone
    # (`overrideredirect`) stays where it is put, above the others and out of
    # the taskbar, which no Wayland window of an app's own can ask for. There
    # is no hide key: under Wayland an app does not see keys pressed elsewhere.
    _SHAPE_INPUT = 2  # the part of a window that takes clicks, as against the part that is drawn
    _x_display = None  # a connection of the widget's own; Tk does not lend its one


    def hide_from_taskbar(root):
        pass  # a window the window manager leaves alone has no button there


    def make_click_through(root):
        """An empty region for clicks, so every one falls to what is underneath;
        Tk has no word for it. A box in the way of clicks is still better than
        none, so a desktop without the libraries just keeps it."""
        global _x_display
        try:
            x11, xfixes = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXfixes.so.3")
            # Spelled out because the defaults would truncate pointers and ids to 32 bits.
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XFlush.argtypes = (ctypes.c_void_p,)
            xfixes.XFixesCreateRegion.restype = ctypes.c_ulong
            xfixes.XFixesCreateRegion.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)
            xfixes.XFixesSetWindowShapeRegion.argtypes = (
                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong,
            )
            xfixes.XFixesDestroyRegion.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
            if _x_display is None:
                _x_display = x11.XOpenDisplay(None)
            nowhere = xfixes.XFixesCreateRegion(_x_display, None, 0)
            # the window Tk draws in and the one it wraps around it
            for window in {root.winfo_id(), int(root.wm_frame(), 16)}:
                xfixes.XFixesSetWindowShapeRegion(_x_display, window, _SHAPE_INPUT, 0, 0, nowhere)
            xfixes.XFixesDestroyRegion(_x_display, nowhere)
            x11.XFlush(_x_display)
        except Exception:
            pass


    def set_opacity(root, opacity):
        root.attributes("-alpha", opacity)


    def raise_above_all(root):
        root.lift()


    def hotkey_is_down():
        return False


def format_remaining(seconds):
    """Hours and minutes, short enough to sit in the corner ("2h 58m", "45 min"),
    rounded up so anything under a minute still reads as "1 min", not "0 min"."""
    seconds = max(0, seconds)
    total_minutes = math.ceil(seconds / 60)
    hours, minutes = divmod(total_minutes, 60)

    if not hours:
        return f"{minutes} min"
    # Skip minutes only for an exact number of hours (e.g. "2h").
    return f"{hours}h {minutes}m" if minutes else f"{hours}h"


def color_for(seconds):
    if seconds <= CRITICAL_SECONDS:
        return COLOR_CRITICAL
    if seconds <= WARNING_SECONDS:
        return COLOR_WARNING
    return COLOR_NORMAL


class RemainingTimeWidget:
    def __init__(self):
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-alpha", OPACITY)
        self.root.attributes("-topmost", True)
        hide_from_taskbar(self.root)
        self.root.configure(bg="black")

        self.label = tk.Label(
            self.root,
            text="",
            font=(FONT_FAMILY, FONT_SIZE, "bold"),
            fg=COLOR_NORMAL,
            bg="black",
            padx=12,
            pady=6,
        )
        self.label.pack()

        self.hidden = False
        self.hotkey_was_down = False

        self.root.update_idletasks()
        self._apply_click_through()

        self.root.after(HOTKEY_POLL_MS, self.check_hotkey)
        self.root.after(RERAISE_INTERVAL_MS, self.keep_on_top)
        self.update_label()

    def _apply_click_through(self):
        make_click_through(self.root)
        # On Windows a layered window does not render until its alpha is set,
        # and Tk only sets it for an opacity below 1.0.
        set_opacity(self.root, OPACITY)

    def _position_in_corner(self):
        # Let Tk lay the new text out first, or the width is the previous one
        # and the box lands partly off the edge of the screen.
        self.root.update_idletasks()
        width = self.root.winfo_reqwidth()
        screen_width = self.root.winfo_screenwidth()
        x = SIDE_MARGIN_PX if CORNER == "left" else screen_width - width - SIDE_MARGIN_PX
        y = TOP_MARGIN_PX
        self.root.geometry(f"+{x}+{y}")

    def keep_on_top(self):
        """Move the box back above any topmost window raised since, without
        taking focus and without showing it while hidden."""
        if not self.hidden:
            raise_above_all(self.root)
        self.root.after(RERAISE_INTERVAL_MS, self.keep_on_top)

    def check_hotkey(self):
        """Toggle once per press, rather than on every poll while it is held."""
        down = hotkey_is_down()
        if down and not self.hotkey_was_down:
            self.toggle_visibility()
        self.hotkey_was_down = down
        self.root.after(HOTKEY_POLL_MS, self.check_hotkey)

    def toggle_visibility(self):
        self.hidden = not self.hidden
        if self.hidden:
            self.root.withdraw()
        else:
            self.root.deiconify()
            # Showing the window again can drop everything set on it once, so
            # put the whole lot back.
            self.root.overrideredirect(True)
            self.root.attributes("-topmost", True)
            self._apply_click_through()
            self._position_in_corner()

    def read_remaining(self):
        """Seconds left, "night" once the night has begun, or None while the
        monitor isn't publishing."""
        try:
            age = time.time() - REMAINING_TIME_FILE_PATH.stat().st_mtime
            text = REMAINING_TIME_FILE_PATH.read_text(encoding="utf-8").strip()
            remaining = text if text == "night" else int(text)
        except Exception:
            return None
        # A reboot can bring granted time or a new day, so an old number may be
        # wrong and not just late; say nothing until the monitor publishes again.
        if age > STALE_AFTER_SECONDS:
            return None
        return remaining

    def update_label(self):
        remaining = self.read_remaining()
        opacity = OPACITY
        size = FONT_SIZE
        if remaining is None:
            text = "-- ⏳"
            color = COLOR_NORMAL
        elif remaining == "night":
            text = "⏾"  # a moon, readable in any language
            opacity = ALERT_OPACITY
            size = MOON_FONT_SIZE
            color = MOON_COLOR
        elif remaining <= 0:
            text = "0 min ⏳"
            opacity = ALERT_OPACITY
            color = COLOR_CRITICAL
        else:
            text = format_remaining(remaining)
            color = color_for(remaining)

        self.label.config(text=text, fg=color, font=(FONT_FAMILY, size, "bold"))
        set_opacity(self.root, opacity)
        if not self.hidden:
            self._position_in_corner()
        self.root.after(POLL_INTERVAL_MS, self.update_label)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if sys.platform == "win32":
        enter_code.make_shortcut(enter_code.START_MENU_SHORTCUT)  # the widget runs for children only
    RemainingTimeWidget().run()
