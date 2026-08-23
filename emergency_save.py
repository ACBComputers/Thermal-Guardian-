"""
Emergency App Save
--------------------
When a critical temperature or a Windows shutdown signal fires, this sends
a real Ctrl+S keystroke to any running app on a configurable list, so
unsaved project work (a Filmora timeline, a document, etc.) gets saved
before things get worse.

How it works: for each target app that's currently running, Thermal
Guardian briefly brings its window to the foreground and sends Ctrl+S -
the same as if you'd switched to it and pressed the shortcut yourself -
then restores whatever window you were using.

Please read these caveats:
- This only helps apps that use the standard Ctrl+S shortcut for "save."
  It is NOT a true universal auto-save - there's no Windows API for that,
  since every application manages its own save state. Ctrl+S is simply the
  closest thing to a universal convention.
- If a project/document has never been saved before, Ctrl+S may open a
  "Save As" dialog instead of completing a save - Thermal Guardian can't
  fill that out for you, so give new projects an initial manual save early.
- Briefly switching windows is visually jarring, so by design this only
  runs on critical-temperature and shutdown events (not continuously), and
  only for apps you've explicitly listed - never for every open window,
  since blindly Ctrl+S-ing browsers, games, or random utilities can trigger
  unwanted dialogs.
- OBS Studio is deliberately NOT included by default: a recording isn't a
  "document" you save with Ctrl+S, and switching away from OBS mid-record
  is disruptive for no benefit. OBS recordings are protected separately by
  recording_backup.py, which copies the actual video file.
"""

import logging
import time

try:
    import psutil
except ImportError:
    psutil = None

try:
    import win32gui
    import win32con
    import win32process
    import win32api
    PYWIN32_AVAILABLE = True
except ImportError:
    PYWIN32_AVAILABLE = False

VK_CONTROL = 0x11
VK_S = 0x53


def _windows_for_process_names(names):
    """Returns [(hwnd, process_name), ...] for visible top-level windows
    belonging to any running process whose name is in `names` (case-insensitive)."""
    if not PYWIN32_AVAILABLE or psutil is None:
        return []
    wanted = {n.strip().lower() for n in names if n.strip()}
    if not wanted:
        return []

    pid_to_name = {}
    try:
        for proc in psutil.process_iter(attrs=["pid", "name"]):
            name = (proc.info.get("name") or "").lower()
            if name in wanted:
                pid_to_name[proc.info["pid"]] = name
    except Exception:
        return []
    if not pid_to_name:
        return []

    found = []

    def _enum_handler(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetWindowText(hwnd):
            return
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if pid in pid_to_name:
            found.append((hwnd, pid, pid_to_name[pid]))

    try:
        win32gui.EnumWindows(_enum_handler, None)
    except Exception as e:
        logging.debug("EnumWindows failed: %s", e)
    return found


def _send_ctrl_s(hwnd):
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
        time.sleep(0.15)  # give the window a moment to actually gain focus
        win32api.keybd_event(VK_CONTROL, 0, 0, 0)
        win32api.keybd_event(VK_S, 0, 0, 0)
        time.sleep(0.05)
        win32api.keybd_event(VK_S, 0, win32con.KEYEVENTF_KEYUP, 0)
        win32api.keybd_event(VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0)
        return True
    except Exception as e:
        logging.warning("Could not send Ctrl+S to window: %s", e)
        return False


def emergency_save_apps(app_names):
    """Sends Ctrl+S to one window per running process matching `app_names`.
    Restores whatever window was originally focused afterward."""
    if not PYWIN32_AVAILABLE:
        logging.warning("pywin32 not available - emergency app save skipped.")
        return
    if not app_names:
        return

    windows = _windows_for_process_names(app_names)
    if not windows:
        return

    try:
        original_hwnd = win32gui.GetForegroundWindow()
    except Exception:
        original_hwnd = None

    seen_pids = set()
    for hwnd, pid, name in windows:
        if pid in seen_pids:
            continue  # one save per process is enough
        seen_pids.add(pid)
        logging.warning("Emergency save: sending Ctrl+S to %s", name)
        _send_ctrl_s(hwnd)
        time.sleep(0.3)  # let it finish writing before moving to the next app

    if original_hwnd:
        try:
            win32gui.SetForegroundWindow(original_hwnd)
        except Exception:
            pass
