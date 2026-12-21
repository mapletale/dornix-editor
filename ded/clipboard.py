"""Системный буфер обмена (Windows API, wl-copy, xclip, xsel, pbcopy, OSC 52)."""

import base64
import os
import shutil
import subprocess
import sys
import time


def _copy_cmds():
    cmds = []
    if sys.platform == "darwin":
        cmds.append(["pbcopy"])
    if os.environ.get("WAYLAND_DISPLAY"):
        cmds.append(["wl-copy"])
    if os.environ.get("DISPLAY"):
        cmds.append(["xclip", "-selection", "clipboard", "-in"])
        cmds.append(["xsel", "--clipboard", "--input"])
    return [c for c in cmds if shutil.which(c[0])]


def _paste_cmds():
    cmds = []
    if sys.platform == "darwin":
        cmds.append(["pbpaste"])
    if os.environ.get("WAYLAND_DISPLAY"):
        cmds.append(["wl-paste", "--no-newline"])
    if os.environ.get("DISPLAY"):
        cmds.append(["xclip", "-selection", "clipboard", "-out"])
        cmds.append(["xsel", "--clipboard", "--output"])
    return [c for c in cmds if shutil.which(c[0])]


# ---------------------------------------------------------------- Windows
def _win_copy(text):
    import ctypes
    from ctypes import wintypes
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    k32.GlobalAlloc.restype = wintypes.HGLOBAL
    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    u32.SetClipboardData.restype = wintypes.HANDLE
    data = text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le", "replace") + b"\0\0"
    for _i in range(5):
        if u32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return False
    try:
        u32.EmptyClipboard()
        h = k32.GlobalAlloc(0x0002, len(data))          # GMEM_MOVEABLE
        p = k32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        return bool(u32.SetClipboardData(13, h))        # CF_UNICODETEXT
    finally:
        u32.CloseClipboard()


def _win_paste():
    import ctypes
    from ctypes import wintypes
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    u32.GetClipboardData.restype = wintypes.HANDLE
    u32.GetClipboardData.argtypes = [wintypes.UINT]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    if not u32.IsClipboardFormatAvailable(13) or not u32.OpenClipboard(None):
        return None
    try:
        h = u32.GetClipboardData(13)
        if not h:
            return None
        p = k32.GlobalLock(h)
        if not p:
            return None
        try:
            return ctypes.wstring_at(p).replace("\r\n", "\n")
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


def copy(text):
    """Скопировать в системный буфер. Вернуть True при успехе."""
    if sys.platform == "win32":
        try:
            return _win_copy(text)
        except Exception:
            return False
    data = text.encode("utf-8", "replace")
    for cmd in _copy_cmds():
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            p.communicate(data, timeout=1.0)
            if p.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    # OSC 52 - работает во многих терминалах, в том числе по ssh
    if len(data) < 100000 and sys.stdout.isatty():
        try:
            seq = "\x1b]52;c;" + base64.b64encode(data).decode("ascii") + "\x07"
            if os.environ.get("TMUX"):
                seq = "\x1bPtmux;\x1b" + seq + "\x1b\\"
            os.write(sys.stdout.fileno(), seq.encode("ascii"))
        except OSError:
            pass
    return False


def paste():
    """Прочитать системный буфер или вернуть None."""
    if sys.platform == "win32":
        try:
            return _win_paste()
        except Exception:
            return None
    for cmd in _paste_cmds():
        try:
            out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 timeout=1.0, stdin=subprocess.DEVNULL)
            if out.returncode == 0:
                return out.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
        except (OSError, subprocess.SubprocessError):
            continue
    return None
