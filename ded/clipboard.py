"""Системный буфер обмена (wl-copy, xclip, xsel, pbcopy, clip.exe, OSC 52)."""

import base64
import os
import shutil
import subprocess
import sys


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


def copy(text):
    """Скопировать в системный буфер. Вернуть True при успехе."""
    data = text.encode("utf-8")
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
    for cmd in _paste_cmds():
        try:
            out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 timeout=1.0, stdin=subprocess.DEVNULL)
            if out.returncode == 0:
                return out.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
        except (OSError, subprocess.SubprocessError):
            continue
    return None
