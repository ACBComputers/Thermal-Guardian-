"""
Thermal Guardian - Dashboard
------------------------------
A window opened from the tray icon (or by double/left-clicking it) showing
live CPU/GPU temperatures and letting you tune settings without hand-editing
config.json. Closing the window (the X button) just hides it back to the
tray - use "Quit Thermal Guardian" inside the window, or "Quit" from the
tray menu, to actually exit.
"""

import json
import logging
import os
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from shutdown_watcher import cancel_shutdown

STATE_COLORS = {"ok": "#1e9e3c", "warn": "#e6aa14", "critical": "#c81e1e"}

NUMERIC_SETTINGS = [
    ("cpu_warn_c", "CPU warning temp (\u00b0C)"),
    ("cpu_critical_c", "CPU critical temp (\u00b0C)"),
    ("gpu_warn_c", "GPU warning temp (\u00b0C)"),
    ("gpu_critical_c", "GPU critical temp (\u00b0C)"),
    ("heavy_load_offset_c", "Heavy-mode threshold drop (\u00b0C)"),
    ("silence_minutes", "Silence duration (min)"),
]

SHUTDOWN_NUMERIC_SETTINGS = [
    ("emergency_shutdown_offset_c", "Degrees above critical to trigger"),
    ("shutdown_delay_sec", "Shutdown delay (sec)"),
]


class Dashboard:
    def __init__(self, root: tk.Tk, monitor, cfg: dict, config_path, log_path, on_quit):
        self.root = root
        self.monitor = monitor
        self.cfg = cfg
        self.config_path = config_path
        self.log_path = log_path
        self.on_quit = on_quit
        self.entries = {}

        root.title("Thermal Guardian")
        root.geometry("460x920")
        root.resizable(True, True)
        root.minsize(420, 640)
        root.protocol("WM_DELETE_WINDOW", self.hide)

        self._build_ui()
        self._refresh_live()

    # ---- show / hide (never fully destroyed until Quit) -------------------
    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self):
        self.root.withdraw()

    # ---- UI ----------------------------------------------------------------
    def _build_ui(self):
        pad = {"padx": 14, "pady": 6}

        header = ttk.Frame(self.root)
        header.pack(fill="x", padx=14, pady=(14, 6))
        self.status_dot = tk.Canvas(header, width=16, height=16, highlightthickness=0)
        self.status_dot.pack(side="left", padx=(0, 8))
        self._dot_id = self.status_dot.create_oval(2, 2, 14, 14, fill=STATE_COLORS["ok"], outline="")
        self.status_label = ttk.Label(header, text="Starting...", font=("Segoe UI", 11, "bold"))
        self.status_label.pack(side="left")

        live = ttk.LabelFrame(self.root, text="Live readings")
        live.pack(fill="x", **pad)
        self.cpu_var = tk.StringVar(value="CPU: -- \u00b0C")
        self.gpu_var = tk.StringVar(value="GPU: -- \u00b0C")
        self.mode_var = tk.StringVar(value="Mode: Normal")
        for var in (self.cpu_var, self.gpu_var, self.mode_var):
            ttk.Label(live, textvariable=var, font=("Segoe UI", 10)).pack(anchor="w", padx=10, pady=2)

        actions = ttk.Frame(self.root)
        actions.pack(fill="x", **pad)
        ttk.Button(actions, text="Silence alarm", command=self._silence).pack(side="left")
        ttk.Button(actions, text="Cancel shutdown", command=self._cancel_shutdown).pack(side="left", padx=6)
        ttk.Button(actions, text="Backup folder", command=self._open_backups).pack(side="left", padx=6)
        ttk.Button(actions, text="Open log", command=self._open_log).pack(side="left")

        settings = ttk.LabelFrame(self.root, text="Settings")
        settings.pack(fill="both", expand=True, **pad)

        for key, label in NUMERIC_SETTINGS:
            self._add_entry_row(settings, label, key)

        self.backup_enabled_var = tk.BooleanVar(value=bool(self.cfg.get("enable_recording_backup", True)))
        ttk.Checkbutton(
            settings, text="Automatically back up active recordings",
            variable=self.backup_enabled_var,
        ).pack(anchor="w", padx=10, pady=(10, 2))

        dir_row = ttk.Frame(settings)
        dir_row.pack(fill="x", padx=10, pady=3)
        ttk.Label(dir_row, text="Backup folder", width=26).pack(side="left")
        self.backup_dir_var = tk.StringVar(value=str(self.cfg.get("recording_backup_dir", "")))
        ttk.Entry(dir_row, textvariable=self.backup_dir_var, width=20).pack(side="left", fill="x", expand=True)
        ttk.Button(dir_row, text="Browse...", command=self._browse_backup_dir).pack(side="left", padx=(6, 0))

        ttk.Label(settings, text="Programs that trigger heavy mode (one per line):").pack(
            anchor="w", padx=10, pady=(12, 2))
        self.heavy_apps_text = tk.Text(settings, height=6, width=40)
        self.heavy_apps_text.pack(padx=10, pady=(0, 8), fill="x")
        self.heavy_apps_text.insert("1.0", "\n".join(self.cfg.get("heavy_apps", [])))

        self.emergency_save_enabled_var = tk.BooleanVar(
            value=bool(self.cfg.get("enable_emergency_app_save", True)))
        ttk.Checkbutton(
            settings, text="Auto-save unsaved work (sends Ctrl+S) when critical",
            variable=self.emergency_save_enabled_var,
        ).pack(anchor="w", padx=10, pady=(6, 2))

        ttk.Label(
            settings, text="Apps to auto-save, one .exe name per line "
                           "(check Task Manager > Details tab for exact names):"
        ).pack(anchor="w", padx=10, pady=(6, 2))
        self.emergency_save_text = tk.Text(settings, height=3, width=40)
        self.emergency_save_text.pack(padx=10, pady=(0, 8), fill="x")
        self.emergency_save_text.insert("1.0", "\n".join(self.cfg.get("emergency_save_apps", [])))

        shutdown_frame = ttk.LabelFrame(self.root, text="Emergency shutdown (off by default)")
        shutdown_frame.pack(fill="x", **pad)

        ttk.Label(
            shutdown_frame,
            text="If temperature keeps climbing past critical, shut the PC down\n"
                 "itself rather than waiting on Windows. Off by default - this\n"
                 "is a significant action, turn on only if you want it.",
            foreground=STATE_COLORS["critical"], justify="left",
        ).pack(anchor="w", padx=10, pady=(8, 4))

        self.shutdown_enabled_var = tk.BooleanVar(
            value=bool(self.cfg.get("enable_emergency_shutdown", False)))
        ttk.Checkbutton(
            shutdown_frame, text="Enable emergency shutdown",
            variable=self.shutdown_enabled_var,
        ).pack(anchor="w", padx=10, pady=(0, 4))

        self.shutdown_entries = {}
        for key, label in SHUTDOWN_NUMERIC_SETTINGS:
            self._add_entry_row(shutdown_frame, label, key, store=self.shutdown_entries)

        ttk.Label(
            shutdown_frame,
            text="Windows shows its own countdown notification during the delay\n"
                 "above - use \"Cancel shutdown\" (or run \"shutdown /a\" yourself)\n"
                 "to abort it.",
            foreground="#666666", justify="left",
        ).pack(anchor="w", padx=10, pady=(4, 8))

        footer = ttk.Frame(self.root)
        footer.pack(fill="x", padx=14, pady=(4, 14))
        ttk.Button(footer, text="Save settings", command=self._save).pack(side="left")
        self.save_status_var = tk.StringVar(value="")
        ttk.Label(footer, textvariable=self.save_status_var, foreground=STATE_COLORS["ok"]).pack(
            side="left", padx=10)
        ttk.Button(footer, text="Quit Thermal Guardian", command=self.on_quit).pack(side="right")

    def _add_entry_row(self, parent, label, key, store=None):
        if store is None:
            store = self.entries
        row = ttk.Frame(parent)
        row.pack(fill="x", padx=10, pady=3)
        ttk.Label(row, text=label, width=26).pack(side="left")
        var = tk.StringVar(value=str(self.cfg.get(key, "")))
        ttk.Entry(row, textvariable=var, width=8).pack(side="left")
        store[key] = var

    # ---- live refresh --------------------------------------------------
    def _refresh_live(self):
        latest = self.monitor.latest
        cpu, gpu = latest.get("cpu_temp"), latest.get("gpu_temp")
        self.cpu_var.set(f"CPU: {cpu:.0f} \u00b0C" if cpu is not None else "CPU: n/a")
        self.gpu_var.set(f"GPU: {gpu:.0f} \u00b0C" if gpu is not None else "GPU: n/a")

        if latest.get("heavy"):
            self.mode_var.set(f"Mode: Heavy ({latest.get('reason', '')})")
        else:
            self.mode_var.set("Mode: Normal")

        self.status_label.config(text=latest.get("status_text", ""))
        self.status_dot.itemconfig(self._dot_id, fill=STATE_COLORS.get(latest.get("state", "ok"), STATE_COLORS["ok"]))

        self.root.after(2000, self._refresh_live)

    # ---- actions ---------------------------------------------------------
    def _silence(self):
        self.monitor.alarm.silence()

    def _cancel_shutdown(self):
        cancel_shutdown()

    def _open_backups(self):
        rb = self.monitor.recording_backup
        if rb is None:
            return
        try:
            os.startfile(str(rb.backup_dir))
        except Exception as e:
            logging.error("Could not open backup folder: %s", e)

    def _open_log(self):
        try:
            subprocess.Popen(["notepad.exe", str(self.log_path)])
        except Exception as e:
            logging.error("Could not open log: %s", e)

    def _browse_backup_dir(self):
        chosen = filedialog.askdirectory()
        if chosen:
            self.backup_dir_var.set(chosen)

    def _save(self):
        try:
            new_values = {key: float(var.get()) for key, _ in NUMERIC_SETTINGS for var in [self.entries[key]]}
            for key, _ in SHUTDOWN_NUMERIC_SETTINGS:
                new_values[key] = float(self.shutdown_entries[key].get())
        except ValueError:
            messagebox.showerror("Thermal Guardian", "Temperature and time fields must be numbers.")
            return

        backup_dir = self.backup_dir_var.get().strip()
        if not backup_dir:
            messagebox.showerror("Thermal Guardian", "Backup folder can't be empty.")
            return

        new_values["enable_recording_backup"] = self.backup_enabled_var.get()
        new_values["recording_backup_dir"] = backup_dir
        new_values["heavy_apps"] = [
            line.strip() for line in self.heavy_apps_text.get("1.0", "end").splitlines() if line.strip()
        ]
        new_values["enable_emergency_app_save"] = self.emergency_save_enabled_var.get()
        new_values["emergency_save_apps"] = [
            line.strip() for line in self.emergency_save_text.get("1.0", "end").splitlines() if line.strip()
        ]
        new_values["enable_emergency_shutdown"] = self.shutdown_enabled_var.get()

        # cfg is the same dict object shared with Monitor/Alarm/RecordingBackup,
        # so this takes effect immediately - no restart needed.
        self.cfg.update(new_values)
        try:
            with open(self.config_path, "w") as f:
                json.dump(self.cfg, f, indent=2)
        except Exception as e:
            messagebox.showerror("Thermal Guardian", f"Could not save settings: {e}")
            return

        self.save_status_var.set("Saved")
        self.root.after(2000, lambda: self.save_status_var.set(""))
