"""
Thermal Guardian
-----------------
A Windows system-tray app that watches CPU/GPU temperatures and sounds an
alarm before things get dangerous. It is "load aware": when it detects OBS
(or another heavy app) running, or sees sustained high CPU/GPU utilization
(gaming, rendering, encoding), it tightens its thresholds and polls faster,
because those are exactly the conditions under which a thermal problem can
escalate quickly.

Build to a standalone .exe with PyInstaller (see build_exe.bat / README.md).
This must be built ON WINDOWS - PyInstaller does not cross-compile.
"""

import json
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

# ---- Optional / platform-specific imports -------------------------------
try:
    import psutil
except ImportError:
    psutil = None

try:
    import winsound
    IS_WINDOWS = True
except ImportError:
    winsound = None
    IS_WINDOWS = False

# Suppresses the console window Windows would otherwise flash open each time
# we shell out to a command-line tool like nvidia-smi (this runs every poll
# cycle, so without this flag it flickers repeatedly).
NO_WINDOW_FLAG = getattr(subprocess, "CREATE_NO_WINDOW", 0)

try:
    import wmi  # pip install WMI  (Windows only)
except ImportError:
    wmi = None

try:
    import pystray
    from PIL import Image, ImageDraw
except ImportError:
    pystray = None
    Image = None
    ImageDraw = None

from recording_backup import RecordingBackup
from emergency_save import emergency_save_apps
from shutdown_watcher import initiate_shutdown, cancel_shutdown

# ---- Paths ----------------------------------------------------------------
APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
CONFIG_PATH = APP_DIR / "config.json"
LOG_PATH = APP_DIR / "thermal_guardian.log"

DEFAULT_CONFIG = {
    # Base thresholds (Celsius) used under normal/light load
    "cpu_warn_c": 85,
    "cpu_critical_c": 95,
    "gpu_warn_c": 83,
    "gpu_critical_c": 90,

    # When "heavy mode" is active (OBS / game / high utilization detected),
    # thresholds are lowered by this many degrees so the alarm fires earlier -
    # heavy sustained load is exactly when a small overheat becomes a big one.
    "heavy_load_offset_c": 5,

    # Polling frequency
    "poll_interval_normal_sec": 5,
    "poll_interval_heavy_sec": 2,

    # Any of these process names running (case-insensitive) puts the app
    # into heavy mode regardless of measured utilization. Add your own
    # game launchers/executables here.
    "heavy_apps": [
        "obs64.exe", "obs32.exe", "obs.exe",
        "streamlabs obs.exe", "slobs-client.exe",
        "xsplit.core.exe",
        "starcitizen.exe", "rsilauncher.exe",
        "javaw.exe",  # Minecraft
    ],

    # Utilization-based heavy-mode detection (catches games not in the list above)
    "heavy_cpu_util_pct": 80,
    "heavy_gpu_util_pct": 80,
    "heavy_util_sustained_sec": 20,

    # Alarm behavior
    "alarm_repeat_sec": 6,
    "beep_pattern": [[1000, 300], [1400, 300]],   # [frequency_hz, duration_ms] pairs
    "critical_beep_pattern": [[1600, 200], [1600, 200], [1600, 200]],

    # How long a manual "Silence" from the tray menu lasts, in minutes
    "silence_minutes": 10,

    # --- Recording safety-net backup ---
    # Automatically detects your OBS recording output folder(s) and keeps a
    # rolling copy of whatever is currently recording, so a crash or an
    # overheat-triggered shutdown doesn't lose the whole session.
    "enable_recording_backup": True,
    "recording_backup_dir": "%USERPROFILE%\\Documents\\Thermal Guardian Backups",
    "recording_backup_interval_sec": 60,
    "recording_active_window_sec": 30,
    # Add folder paths here if you record with something other than OBS,
    # or OBS auto-detection doesn't find your setup, e.g.:
    # "extra_recording_folders": ["D:\\Recordings"]
    "extra_recording_folders": [],

    # --- Emergency app save (Ctrl+S) ---
    # When a critical temperature is hit, or Windows starts shutting down,
    # send Ctrl+S to any running app in this list - protects unsaved project
    # work (e.g. a Filmora timeline) the same way a manual save would. Add
    # any app's exe name here (check Task Manager > Details tab for the
    # exact name). Deliberately excludes OBS - see emergency_save.py.
    "enable_emergency_app_save": True,
    "emergency_save_apps": ["filmora.exe"],

    # --- Emergency shutdown (OFF by default - this is a significant power) ---
    # If temperature keeps climbing past "critical" by this many more
    # degrees, Thermal Guardian will trigger a backup + app save (same as
    # critical does) and then tell Windows to shut down itself, rather than
    # waiting on Windows' own thermal protection to eventually kick in.
    # Windows shows its normal shutdown countdown/notification during the
    # delay below, which can be cancelled (tray menu > Cancel shutdown, or
    # running "shutdown /a" yourself).
    "enable_emergency_shutdown": False,
    "emergency_shutdown_offset_c": 5,
    "shutdown_delay_sec": 30,
}


def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r") as f:
                user_cfg = json.load(f)
            cfg = dict(DEFAULT_CONFIG)
            cfg.update(user_cfg)
            return cfg
        except Exception as e:
            logging.error("Failed to read config.json (%s), using defaults", e)
    else:
        with open(CONFIG_PATH, "w") as f:
            json.dump(DEFAULT_CONFIG, f, indent=2)
    return dict(DEFAULT_CONFIG)


def setup_logging():
    handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=1_000_000, backupCount=2
    )
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[handler, logging.StreamHandler(sys.stdout)],
    )


# ---- Sensor reading ---------------------------------------------------

class Sensors:
    """Reads CPU/GPU temperature and utilization across a few fallback methods."""

    def __init__(self):
        self._wmi_conn = None
        self._wmi_namespace = None
        if wmi is not None:
            for ns in (r"root\LibreHardwareMonitor", r"root\OpenHardwareMonitor"):
                try:
                    conn = wmi.WMI(namespace=ns)
                    conn.Sensor()  # test query
                    self._wmi_conn = conn
                    self._wmi_namespace = ns
                    logging.info("Connected to hardware sensor WMI namespace: %s", ns)
                    break
                except Exception:
                    continue
        if self._wmi_conn is None:
            logging.warning(
                "No LibreHardwareMonitor/OpenHardwareMonitor WMI sensor data found. "
                "Will try Windows' built-in ACPI thermal sensor as a fallback for CPU temp."
            )

        # Windows' own built-in ACPI thermal zone - no extra software required,
        # but far from universal: common on laptops, rarely exposed accurately
        # (or at all) by desktop motherboards. Tried only if the above found
        # nothing, and used as a fallback each read if it's available.
        self._acpi_conn = None
        if wmi is not None:
            try:
                conn = wmi.WMI(namespace=r"root\WMI")
                conn.MSAcpi_ThermalZoneTemperature()  # test query
                self._acpi_conn = conn
                logging.info("ACPI thermal zone sensor available as a CPU temp fallback.")
            except Exception:
                pass

    def _acpi_cpu_temp(self):
        """Reads CPU temp from Windows' built-in ACPI thermal zone, if the
        motherboard/firmware exposes one. Values come back in tenths of a
        Kelvin degree."""
        if self._acpi_conn is None:
            return None
        try:
            temps = []
            for zone in self._acpi_conn.MSAcpi_ThermalZoneTemperature():
                raw = zone.CurrentTemperature
                if not raw:
                    continue
                celsius = (raw / 10.0) - 273.15
                if -50 < celsius < 150:  # sanity check against garbage readings
                    temps.append(celsius)
            return max(temps) if temps else None
        except Exception as e:
            logging.debug("ACPI thermal zone read failed: %s", e)
            return None

    def _wmi_temps(self):
        """Returns dict of {'cpu': maxTempOrNone, 'gpu': maxTempOrNone} from WMI."""
        cpu_temp, gpu_temp = None, None
        if self._wmi_conn is None:
            return cpu_temp, gpu_temp
        try:
            for sensor in self._wmi_conn.Sensor():
                if sensor.SensorType != "Temperature":
                    continue
                name = (sensor.Name or "").lower()
                parent = (sensor.Identifier or "").lower()
                value = sensor.Value
                if value is None:
                    continue
                if "cpu" in parent or "cpu" in name:
                    cpu_temp = value if cpu_temp is None else max(cpu_temp, value)
                elif "gpu" in parent or "gpu" in name:
                    gpu_temp = value if gpu_temp is None else max(gpu_temp, value)
        except Exception as e:
            logging.debug("WMI sensor read failed: %s", e)
        return cpu_temp, gpu_temp

    def _nvidia_smi(self):
        """Returns (gpu_temp, gpu_util) via nvidia-smi, or (None, None) if unavailable."""
        try:
            out = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=temperature.gpu,utilization.gpu",
                    "--format=csv,noheader,nounits",
                ],
                stderr=subprocess.DEVNULL,
                timeout=3,
                creationflags=NO_WINDOW_FLAG,
            ).decode().strip()
            first_line = out.splitlines()[0]
            temp_str, util_str = [x.strip() for x in first_line.split(",")]
            return float(temp_str), float(util_str)
        except Exception:
            return None, None

    def read(self) -> dict:
        cpu_temp, gpu_temp_wmi = self._wmi_temps()
        if cpu_temp is None:
            cpu_temp = self._acpi_cpu_temp()
        gpu_temp_nv, gpu_util_nv = self._nvidia_smi()

        gpu_temp = gpu_temp_nv if gpu_temp_nv is not None else gpu_temp_wmi

        cpu_util = psutil.cpu_percent(interval=None) if psutil else None
        gpu_util = gpu_util_nv  # only reliably available via nvidia-smi

        return {
            "cpu_temp": cpu_temp,
            "gpu_temp": gpu_temp,
            "cpu_util": cpu_util,
            "gpu_util": gpu_util,
        }


# ---- Heavy-load / context detection ------------------------------------

class LoadContext:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._util_high_since = None

    def running_heavy_apps(self) -> list:
        if psutil is None:
            return []
        wanted = {name.lower() for name in self.cfg["heavy_apps"]}
        found = []
        try:
            for proc in psutil.process_iter(attrs=["name"]):
                name = (proc.info.get("name") or "").lower()
                if name in wanted:
                    found.append(name)
        except Exception:
            pass
        return found

    def is_heavy(self, cpu_util, gpu_util) -> tuple:
        """Returns (heavy: bool, reason: str)."""
        apps = self.running_heavy_apps()
        if apps:
            return True, "app: " + ", ".join(sorted(set(apps)))

        util_high = (
            (cpu_util is not None and cpu_util >= self.cfg["heavy_cpu_util_pct"])
            or (gpu_util is not None and gpu_util >= self.cfg["heavy_gpu_util_pct"])
        )
        now = time.time()
        if util_high:
            if self._util_high_since is None:
                self._util_high_since = now
            elif now - self._util_high_since >= self.cfg["heavy_util_sustained_sec"]:
                return True, "sustained high CPU/GPU utilization"
        else:
            self._util_high_since = None

        return False, ""


# ---- Alarm ---------------------------------------------------------------

class Alarm:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._stop_event = threading.Event()
        self._thread = None
        self._silenced_until = 0.0

    def silence(self):
        self._silenced_until = time.time() + self.cfg["silence_minutes"] * 60
        logging.info("Alarm silenced for %s minutes", self.cfg["silence_minutes"])

    def is_silenced(self) -> bool:
        return time.time() < self._silenced_until

    def _beep_loop(self, pattern):
        while not self._stop_event.is_set():
            if not self.is_silenced():
                if IS_WINDOWS and winsound is not None:
                    for freq, dur in pattern:
                        if self._stop_event.is_set():
                            break
                        winsound.Beep(int(freq), int(dur))
                else:
                    print("\a", end="", flush=True)  # fallback terminal bell
            self._stop_event.wait(self.cfg["alarm_repeat_sec"])

    def start(self, critical: bool):
        if self._thread and self._thread.is_alive():
            return
        pattern = self.cfg["critical_beep_pattern"] if critical else self.cfg["beep_pattern"]
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._beep_loop, args=(pattern,), daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()


# ---- Tray icon -------------------------------------------------------

def make_icon_image(color):
    if Image is None:
        return None
    img = Image.new("RGB", (64, 64), color)
    d = ImageDraw.Draw(img)
    d.ellipse((12, 12, 52, 52), outline="white", width=4)
    return img


class TrayApp:
    STATE_COLORS = {"ok": (30, 160, 60), "warn": (230, 170, 20), "critical": (200, 30, 30)}

    def __init__(self, monitor, on_open_dashboard=None, on_quit_override=None):
        self.monitor = monitor
        self.icon = None
        self.state = "ok"
        self.status_text = "Starting..."
        self.on_open_dashboard = on_open_dashboard
        self.on_quit_override = on_quit_override

    def _menu(self):
        items = [pystray.MenuItem(lambda item: self.status_text, None, enabled=False)]
        if self.on_open_dashboard:
            items.append(pystray.MenuItem("Open Dashboard", self._on_open_dashboard, default=True))
        items += [
            pystray.MenuItem("Silence alarm (10 min)", self._on_silence),
            pystray.MenuItem("Cancel pending shutdown", self._on_cancel_shutdown),
            pystray.MenuItem("Open backup folder", self._on_open_backups),
            pystray.MenuItem("Open log file", self._on_open_log),
            pystray.MenuItem("Quit", self._on_quit),
        ]
        return pystray.Menu(*items)

    def _on_open_dashboard(self, icon, item):
        if self.on_open_dashboard:
            self.on_open_dashboard()

    def _on_silence(self, icon, item):
        self.monitor.alarm.silence()

    def _on_cancel_shutdown(self, icon, item):
        cancel_shutdown()

    def _on_open_backups(self, icon, item):
        rb = self.monitor.recording_backup
        if rb is None:
            return
        try:
            os.startfile(str(rb.backup_dir))
        except Exception as e:
            logging.error("Could not open backup folder: %s", e)

    def _on_open_log(self, icon, item):
        try:
            subprocess.Popen(["notepad.exe", str(LOG_PATH)])
        except Exception as e:
            logging.error("Could not open log: %s", e)

    def _on_quit(self, icon, item):
        if self.on_quit_override:
            self.on_quit_override()
        else:
            self.monitor.stop()
        icon.stop()

    def update_state(self, state, status_text):
        self.state = state
        self.status_text = status_text
        if self.icon is not None:
            self.icon.icon = make_icon_image(self.STATE_COLORS[state])
            self.icon.title = status_text

    def build_icon(self):
        self.icon = pystray.Icon(
            "thermal_guardian",
            make_icon_image(self.STATE_COLORS["ok"]),
            "Thermal Guardian - starting...",
            menu=self._menu(),
        )
        return self.icon

    def run_icon_only(self):
        """Blocking - runs just the tray icon loop. Call from a background thread
        when a Tkinter GUI owns the main thread (the usual case)."""
        if self.icon is None:
            self.build_icon()
        self.icon.run()

    def run(self):
        """Standalone mode with no GUI: builds the icon, starts the monitor loop in
        a background thread, and blocks running the tray icon on this thread."""
        if pystray is None:
            logging.warning("pystray/Pillow not installed - running headless (no tray icon).")
            self.monitor.run_headless()
            return
        self.build_icon()
        threading.Thread(target=self.monitor.run, args=(self,), daemon=True).start()
        self.icon.run()


# ---- Monitor loop ------------------------------------------------------

class Monitor:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.sensors = Sensors()
        self.load_ctx = LoadContext(cfg)
        self.alarm = Alarm(cfg)
        self.recording_backup = RecordingBackup(cfg)
        self._running = True
        self._last_state = "ok"
        self._shutdown_triggered = False
        # Snapshot the GUI polls for live readings - each loop iteration replaces
        # this dict wholesale, which is an atomic, thread-safe swap in CPython.
        self.latest = {
            "cpu_temp": None, "gpu_temp": None, "cpu_util": None, "gpu_util": None,
            "heavy": False, "reason": "", "state": "ok", "status_text": "Starting...",
            "emergency": False,
        }

    def stop(self):
        self._running = False
        self.alarm.stop()

    def _evaluate(self, reading, heavy, reason):
        cfg = self.cfg
        offset = cfg["heavy_load_offset_c"] if heavy else 0
        cpu_warn = cfg["cpu_warn_c"] - offset
        cpu_crit = cfg["cpu_critical_c"] - offset
        gpu_warn = cfg["gpu_warn_c"] - offset
        gpu_crit = cfg["gpu_critical_c"] - offset
        shutdown_offset = cfg.get("emergency_shutdown_offset_c", 5)
        cpu_shutdown = cpu_crit + shutdown_offset
        gpu_shutdown = gpu_crit + shutdown_offset

        cpu_t, gpu_t = reading["cpu_temp"], reading["gpu_temp"]

        emergency = cfg.get("enable_emergency_shutdown", False) and (
            (cpu_t is not None and cpu_t >= cpu_shutdown) or (gpu_t is not None and gpu_t >= gpu_shutdown)
        )
        critical = (cpu_t is not None and cpu_t >= cpu_crit) or (gpu_t is not None and gpu_t >= gpu_crit)
        warn = (not critical) and (
            (cpu_t is not None and cpu_t >= cpu_warn) or (gpu_t is not None and gpu_t >= gpu_warn)
        )

        if critical:
            state = "critical"
        elif warn:
            state = "warn"
        else:
            state = "ok"

        parts = []
        parts.append(f"CPU {cpu_t:.0f}C" if cpu_t is not None else "CPU n/a")
        parts.append(f"GPU {gpu_t:.0f}C" if gpu_t is not None else "GPU n/a")
        if heavy:
            parts.append(f"[heavy: {reason}]")
        if emergency:
            parts.append("[EMERGENCY SHUTDOWN TRIGGERED]")
        status_text = "Thermal Guardian - " + " | ".join(parts)

        return state, status_text, emergency

    def run(self, tray: "TrayApp" = None):
        cfg = self.cfg
        logging.info("Monitor loop started")
        while self._running:
            reading = self.sensors.read()
            heavy, reason = self.load_ctx.is_heavy(reading["cpu_util"], reading["gpu_util"])
            state, status_text, emergency = self._evaluate(reading, heavy, reason)

            logging.info(
                "cpu=%s gpu=%s cpu_util=%s gpu_util=%s heavy=%s state=%s emergency=%s",
                reading["cpu_temp"], reading["gpu_temp"],
                reading["cpu_util"], reading["gpu_util"],
                heavy, state, emergency,
            )

            if tray is not None:
                tray.update_state(state, status_text)

            self.latest = {
                "cpu_temp": reading["cpu_temp"], "gpu_temp": reading["gpu_temp"],
                "cpu_util": reading["cpu_util"], "gpu_util": reading["gpu_util"],
                "heavy": heavy, "reason": reason,
                "state": state, "status_text": status_text, "emergency": emergency,
            }

            if state == "critical":
                self.alarm.start(critical=True)
                if self.recording_backup:
                    self.recording_backup.emergency_backup()
                if self._last_state != "critical" and cfg.get("enable_emergency_app_save", True):
                    # Edge-triggered: fire once per critical episode, not every
                    # poll tick, so we're not repeatedly stealing window focus.
                    emergency_save_apps(cfg.get("emergency_save_apps", []))
            elif state == "warn":
                self.alarm.start(critical=False)
            else:
                self.alarm.stop()

            self._last_state = state

            if emergency and not self._shutdown_triggered:
                self._shutdown_triggered = True
                logging.critical(
                    "Temperature exceeded the emergency shutdown threshold - saving and shutting down."
                )
                if self.recording_backup:
                    self.recording_backup.emergency_backup()
                if cfg.get("enable_emergency_app_save", True):
                    emergency_save_apps(cfg.get("emergency_save_apps", []))
                initiate_shutdown(cfg.get("shutdown_delay_sec", 30))
            elif not emergency:
                self._shutdown_triggered = False  # allow retriggering on a later spike

            if self.recording_backup:
                self.recording_backup.tick()

            interval = cfg["poll_interval_heavy_sec"] if heavy else cfg["poll_interval_normal_sec"]
            time.sleep(interval)

    def run_headless(self):
        self.run(tray=None)


def main():
    setup_logging()
    cfg = load_config()
    logging.info("Thermal Guardian starting. Config: %s", cfg)

    if psutil is None:
        logging.error("psutil is not installed - utilization-based heavy-mode detection disabled.")

    monitor = Monitor(cfg)

    try:
        import tkinter as tk
    except ImportError:
        tk = None

    if tk is None or pystray is None:
        # Fallback: no GUI toolkit available, run tray-only (or headless) as before.
        logging.warning("Tkinter or pystray unavailable - running without a Dashboard window.")
        tray = TrayApp(monitor)
        try:
            tray.run()
        except KeyboardInterrupt:
            monitor.stop()
        return

    from gui import Dashboard

    root = tk.Tk()
    root.withdraw()

    tray_holder = {}

    def quit_app():
        monitor.stop()
        tray_obj = tray_holder.get("tray")
        if tray_obj and tray_obj.icon:
            try:
                tray_obj.icon.stop()
            except Exception:
                pass
        root.after(100, root.destroy)

    dashboard = Dashboard(root, monitor, cfg, CONFIG_PATH, LOG_PATH, on_quit=quit_app)
    tray = TrayApp(monitor, on_open_dashboard=dashboard.show, on_quit_override=quit_app)
    tray_holder["tray"] = tray

    # Catches Windows shutdown/restart/logoff so we can save an emergency
    # backup right then, rather than relying only on the periodic timer.
    if sys.platform == "win32":
        try:
            from shutdown_watcher import ShutdownWatcher

            def _on_shutdown_signal():
                if monitor.recording_backup:
                    monitor.recording_backup.emergency_backup()
                if cfg.get("enable_emergency_app_save", True):
                    emergency_save_apps(cfg.get("emergency_save_apps", []))

            ShutdownWatcher(root, _on_shutdown_signal)
        except Exception as e:
            logging.warning("Shutdown watcher unavailable: %s", e)

    threading.Thread(target=monitor.run, args=(tray,), daemon=True).start()
    threading.Thread(target=tray.run_icon_only, daemon=True).start()

    try:
        root.mainloop()
    except KeyboardInterrupt:
        quit_app()


if __name__ == "__main__":
    main()
