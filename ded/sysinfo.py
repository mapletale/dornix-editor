"""System information for the About box."""

import curses
import locale
import os
import platform
import sys

from . import crypt
from .i18n import N_, _


def _win_mem():
    """(total, free) bytes of memory on Windows."""
    import ctypes

    class MS(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong),
                    ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                    ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                    ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong),
                    ("ext", ctypes.c_ulonglong)]
    m = MS()
    m.len = ctypes.sizeof(MS)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return m.total, m.avail
    return None, None


def _mem_total():
    if sys.platform == "win32":
        try:
            return _win_mem()[0]
        except Exception:
            return None
    if sys.platform == "darwin":
        try:
            import subprocess
            return int(subprocess.run(["sysctl", "-n", "hw.memsize"], stdout=subprocess.PIPE,
                                      timeout=1).stdout)
        except Exception:
            return None
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return None


def _mem_avail():
    if sys.platform == "win32":
        try:
            return _win_mem()[1]
        except Exception:
            return None
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


def _os_name():
    try:
        with open("/etc/os-release") as f:
            for line in f:
                if line.startswith("PRETTY_NAME="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    if sys.platform == "darwin":
        return "macOS " + platform.mac_ver()[0]
    if sys.platform == "win32":
        return "Windows " + platform.release() + " (" + platform.version() + ")"
    return platform.system() + " " + platform.release()


def _uptime():
    try:
        with open("/proc/uptime") as f:
            sec = int(float(f.read().split()[0]))
    except (OSError, ValueError, IndexError):
        return None
    d, sec = divmod(sec, 86400)
    h, sec = divmod(sec, 3600)
    m = sec // 60
    return ("%dd " % d if d else "") + "%02d:%02d" % (h, m)


def _gb(n):
    return "%.1f GB" % (n / 1024.0 ** 3)


def collect(scr=None):
    """List of (name, value) pairs. Names are in English and translated when shown."""
    rows = [(N_("OS"), _os_name())]
    rows.append((N_("Kernel"), "%s %s" % (platform.system(), platform.release())))
    rows.append((N_("Architecture"), platform.machine() or "?"))
    cpu = platform.processor() or ""
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    rows.append((N_("CPU"), ("%s, " % cpu if cpu else "") + "%d cores" % (os.cpu_count() or 1)))
    tot = _mem_total()
    if tot:
        av = _mem_avail()
        rows.append((N_("Memory"), _gb(tot) + ((" (%s free)" % _gb(av)) if av else "")))
    up = _uptime()
    if up:
        rows.append((N_("Uptime"), up))
    user = os.environ.get("USER") or os.environ.get("USERNAME")
    if not user:
        try:
            import pwd
            user = pwd.getpwuid(os.getuid()).pw_name
        except (ImportError, KeyError, AttributeError):
            user = "?"
    rows.append((N_("User"), "%s@%s" % (user, platform.node())))
    rows.append((N_("Python"), "%s (%s)" % (platform.python_version(), platform.python_implementation())))
    rows.append((N_("Encryption"), "age v1, cryptography %s" % crypt.VERSION if crypt.available()
                 else _("not available")))
    if hasattr(curses, "ncurses_version"):
        rows.append((N_("ncurses"), ".".join(map(str, curses.ncurses_version))))
    term = os.environ.get("TERM", "?")
    prog = os.environ.get("TERM_PROGRAM") or os.environ.get("TERMINAL_EMULATOR") or ""
    if os.environ.get("TMUX"):
        prog = (prog + " tmux").strip()
    rows.append((N_("Terminal"), term + (" / " + prog if prog else "")))
    if scr is not None:
        h, w = scr.getmaxyx()
        colors = curses.COLORS if curses.has_colors() else 0
        rows.append((N_("Screen"), "%dx%d, %d colors" % (w, h, colors)))
    loc = locale.setlocale(locale.LC_CTYPE)
    rows.append((N_("Locale"), "%s (%s)" % (loc, locale.getpreferredencoding(False))))
    return rows
