"""
Recording Backup
-----------------
Watches your OBS recording output folder(s) and keeps a rolling safety-net
copy of whatever is currently recording, so a crash, forced restart, or an
overheat-triggered shutdown doesn't wipe out the whole session.

This is a SAFETY NET, not a replacement for OBS's own "Automatic File
Splitting" (Settings > Output > Recording > Automatic File Splitting).
Turning that on too is the single best thing you can do to limit lost
footage, since it caps how much any one crash can cost you.
"""

import configparser
import logging
import os
import shutil
import time
from pathlib import Path


def _appdata_obs_profiles_dir() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "obs-studio" / "basic" / "profiles"


def find_obs_recording_folders() -> list:
    """Best-effort scan of all OBS profiles for configured recording output folders."""
    folders = []
    base = _appdata_obs_profiles_dir()
    if not base.exists():
        return folders
    try:
        profile_dirs = list(base.iterdir())
    except Exception:
        return folders
    for profile_dir in profile_dirs:
        ini_path = profile_dir / "basic.ini"
        if not ini_path.exists():
            continue
        cp = configparser.ConfigParser()
        try:
            cp.read(ini_path, encoding="utf-8")
        except Exception:
            continue
        for section in ("AdvOut", "SimpleOutput"):
            if not cp.has_section(section):
                continue
            for key in ("RecFilePath", "FilePath"):
                if cp.has_option(section, key):
                    val = cp.get(section, key).strip()
                    if val:
                        folders.append(val)
    # de-dupe, preserve order
    seen = set()
    unique = []
    for f in folders:
        if f not in seen:
            seen.add(f)
            unique.append(f)
    return unique


class RecordingBackup:
    VIDEO_EXTS = (".mp4", ".mkv", ".flv", ".mov", ".ts")

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.backup_dir.mkdir(parents=True, exist_ok=True)  # uses the property below
        self._last_backup_time = {}   # filepath -> last backup timestamp
        self._known_sizes = {}        # filepath -> last seen size

    @property
    def backup_dir(self) -> Path:
        """Recomputed from cfg every time, so a change made in the Dashboard GUI
        takes effect immediately without restarting the app."""
        d = Path(os.path.expandvars(self.cfg["recording_backup_dir"]))
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logging.error("Could not create recording backup folder %s: %s", d, e)
        return d

    def _extra_folders(self):
        return [Path(os.path.expandvars(p)) for p in self.cfg.get("extra_recording_folders", [])]

    def _watch_folders(self):
        folders = [Path(p) for p in find_obs_recording_folders()] + self._extra_folders()
        seen = set()
        result = []
        for f in folders:
            key = str(f)
            if key not in seen and f.exists():
                seen.add(key)
                result.append(f)
        return result

    def _active_recording_files(self):
        """Files modified within the last `recording_active_window_sec` seconds - likely being written to."""
        active = []
        window = self.cfg.get("recording_active_window_sec", 30)
        now = time.time()
        for folder in self._watch_folders():
            try:
                for entry in folder.iterdir():
                    if not entry.is_file() or entry.suffix.lower() not in self.VIDEO_EXTS:
                        continue
                    try:
                        mtime = entry.stat().st_mtime
                    except OSError:
                        continue
                    if now - mtime <= window:
                        active.append(entry)
            except Exception as e:
                logging.debug("Could not scan folder %s: %s", folder, e)
        return active

    def tick(self):
        """Call periodically from the main loop. Copies growing recordings to the backup folder."""
        if not self.cfg.get("enable_recording_backup", True):
            return
        interval = self.cfg.get("recording_backup_interval_sec", 60)
        now = time.time()
        for filepath in self._active_recording_files():
            key = str(filepath)
            last = self._last_backup_time.get(key, 0)
            if now - last < interval:
                continue
            try:
                size = filepath.stat().st_size
            except OSError:
                continue
            if size == self._known_sizes.get(key, -1):
                continue  # hasn't grown since last check, skip
            self._known_sizes[key] = size
            self._copy_backup(filepath)
            self._last_backup_time[key] = now

    def _copy_backup(self, filepath: Path, tag: str = None):
        dest_name = filepath.name if tag is None else f"{filepath.stem}_{tag}{filepath.suffix}"
        dest = self.backup_dir / dest_name
        try:
            shutil.copy2(filepath, dest)
            mb = dest.stat().st_size / 1_000_000
            logging.info("Backed up recording: %s -> %s (%.1f MB)", filepath.name, dest, mb)
        except Exception as e:
            logging.warning("Recording backup failed for %s: %s", filepath, e)

    def emergency_backup(self):
        """Call immediately when a critical temperature alarm fires, tagged so it's easy to find."""
        if not self.cfg.get("enable_recording_backup", True):
            return
        files = self._active_recording_files()
        if not files:
            return
        tag = time.strftime("CRITICAL_%Y%m%d_%H%M%S")
        for f in files:
            self._copy_backup(f, tag=tag)
        logging.warning("Emergency recording backup triggered (%d file(s)) due to critical temperature.", len(files))
