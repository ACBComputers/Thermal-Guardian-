"""
Shutdown Watcher / Emergency Shutdown
----------------------------------------
Two related things live here:

1. ShutdownWatcher - hooks Windows' shutdown notification so Thermal
   Guardian gets a brief window to save an emergency backup before the
   process is terminated by a shutdown that's already happening for some
   other reason (you closing Windows, a Windows Update restart, or Windows'
   own thermal protection).

2. initiate_shutdown() / cancel_shutdown() - lets Thermal Guardian ITSELF
   trigger a shutdown when temperature keeps climbing past "critical" by a
   margin you set (opt-in, off by default - see enable_emergency_shutdown
   in config.json). This is the difference between reacting to a shutdown
   and causing one.

Honest limitation on both: neither can catch a true hardware-level thermal
cutoff where power is removed with no OS involvement at all - nothing
running in software can. Windows also only gives running programs a short
window (often just a few seconds) before killing them during shutdown, so
watcher-triggered backups are best-effort, not a guarantee.
"""

import logging
import subprocess

try:
    import win32gui
    import win32con
    PYWIN32_AVAILABLE = True
except ImportError:
    PYWIN32_AVAILABLE = False

NO_WINDOW_FLAG = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ShutdownWatcher:
    def __init__(self, root, on_shutdown):
        self.root = root
        self.on_shutdown = on_shutdown
        self._old_wndproc = None
        self._hwnd = None
        if PYWIN32_AVAILABLE:
            self._install()
        else:
            logging.warning(
                "pywin32 not available - shutdown-triggered backup disabled "
                "(temperature-triggered and periodic backups still work)."
            )

    def _install(self):
        try:
            self.root.update_idletasks()  # make sure the window actually exists yet
            self._hwnd = self.root.winfo_id()

            def wndproc(hwnd, msg, wparam, lparam):
                if msg == win32con.WM_QUERYENDSESSION:
                    try:
                        logging.warning("Windows shutdown/restart/logoff signal received.")
                        self.on_shutdown()
                    except Exception as e:
                        logging.error("Emergency shutdown backup failed: %s", e)
                return win32gui.CallWindowProc(self._old_wndproc, hwnd, msg, wparam, lparam)

            self._old_wndproc = win32gui.SetWindowLong(self._hwnd, win32con.GWL_WNDPROC, wndproc)
            logging.info("Shutdown watcher installed - will save an emergency backup if Windows starts shutting down.")
        except Exception as e:
            logging.warning("Could not install shutdown watcher: %s", e)


def initiate_shutdown(delay_sec=30, message=None):
    """Tells Windows to shut down after `delay_sec` seconds. Windows shows its
    own countdown notification during that window, which the user (or
    cancel_shutdown() below) can cancel - this is deliberately not instant,
    so there's a chance to abort it if it was a false alarm."""
    if message is None:
        message = "Thermal Guardian: temperature is critically high - shutting down to protect your hardware."
    try:
        subprocess.Popen(
            ["shutdown", "/s", "/t", str(int(delay_sec)), "/c", message],
            creationflags=NO_WINDOW_FLAG,
        )
        logging.critical("EMERGENCY: shutdown scheduled in %s seconds due to temperature.", delay_sec)
    except Exception as e:
        logging.error("Could not initiate emergency shutdown: %s", e)


def cancel_shutdown():
    """Cancels a pending shutdown, same as running `shutdown /a` yourself.
    Harmless (just returns an error Windows-side, which we ignore) if no
    shutdown is currently pending."""
    try:
        subprocess.Popen(["shutdown", "/a"], creationflags=NO_WINDOW_FLAG)
        logging.info("Emergency shutdown cancelled (if one was pending).")
    except Exception as e:
        logging.debug("Cancel shutdown call failed: %s", e)
