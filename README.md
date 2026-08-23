# Thermal Guardian

A system tray app for Windows that watches your CPU/GPU temperature and
sounds an alarm before things get dangerous - and automatically backs up
your OBS recording in progress so an overheat, crash, or forced restart
doesn't cost you the whole session.

## Install (one time, ~5 minutes)

You do **not** need to know anything about programming. Just:

1. **Unzip** this folder anywhere (Desktop is fine).
2. **Double-click `INSTALL.bat`.**
3. Follow the on-screen messages. It will:
   - Install Python if you don't already have it (you may see a Windows
     installer window pop up briefly - just let it run)
   - Set everything up and build the app
   - Put a shortcut on your Desktop
   - Make it start automatically every time you log in to Windows
   - Start it right away

That's it - Thermal Guardian is now running quietly in your system tray
(bottom-right of the screen, near the clock).

> **If Python had to be installed:** the installer will ask you to close
> the window and double-click `INSTALL.bat` one more time. This is normal -
> Windows just needs a moment to recognize the new install.

### One more one-time step: CPU temperature

Thermal Guardian tries two ways to read CPU temperature:

1. **Windows' own built-in ACPI thermal sensor** - tried automatically, no
   setup needed. Works out of the box on some laptops; most desktop
   motherboards don't expose it accurately (or at all), so don't count on
   this alone.
2. **LibreHardwareMonitor** - a small free helper app that reads it
   reliably on almost any hardware. Recommended for accurate readings:
   1. Download it: https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases
      (grab the `.zip`, no install needed - just unzip it)
   2. Run `LibreHardwareMonitor.exe`, and when Windows asks, choose
      **"Yes"/Run as administrator** (required for it to read sensors).
   3. Leave it running. To have it start automatically too, right-click it
      in File Explorer > Show more options > Create shortcut, then drag
      that shortcut into your Startup folder (press `Win+R`, type
      `shell:startup`, press Enter, drop it there).

If both are unavailable, the tray tooltip and Dashboard will just show
"CPU: n/a" until one of them is working - Thermal Guardian will still
watch GPU temperature in the meantime.

GPU temperature works without any of this if you have an **NVIDIA** card -
Thermal Guardian reads it directly. AMD/Intel GPU temps come through
LibreHardwareMonitor once it's set up.

## What it does

- **Watches CPU and GPU temperature** every few seconds and sounds a
  repeating alarm through your speakers - a two-tone beep (1000Hz then
  1400Hz) for "warning," a sharper triple-beep (1600Hz x3) for "critical" -
  repeating every 6 seconds until it cools down or you silence it.
- **Gets stricter during OBS/gaming.** It recognizes OBS, Streamlabs,
  XSplit, Star Citizen, and Minecraft by name, and also watches for
  sustained high CPU/GPU usage (catches any other game automatically).
  When "heavy mode" kicks in, temperature thresholds tighten by 5°C and it
  checks twice as often, since that's exactly when a small overheat can
  turn into a big one.
- **Backs up your recording automatically, including right before shutdown.**
  It finds your OBS recording output folder on its own and saves a copy of
  whatever's currently recording to `Documents\Thermal Guardian Backups` in
  three situations:
  1. Every 60 seconds while actively recording (rolling safety net)
  2. Immediately when a critical temperature alarm fires
  3. **The instant Windows starts shutting down or restarting** - it hooks
     Windows' own shutdown signal, so a forced restart (including one
     Windows itself triggers for thermal protection) gets caught, not just
     a timer tick.

  Honest limits: this can't save you from a true hardware power-cut with no
  OS involvement - nothing running in software can react to that. And
  Windows only gives programs a few seconds during shutdown before killing
  them, so on a very large file the last few seconds of footage may not
  make it into the copy. It's also not a replacement for OBS's own
  **Automatic File Splitting** (Settings > Output > Recording tab) - turn
  that on too, since it caps how much any single crash can cost by having
  OBS start fresh file segments on its own.

- **Saves unsaved work in other apps too (Filmora, editors, etc.).** OBS
  recordings don't need "saving" in the usual sense - they're continuously
  written to disk, which is what the backup above protects. But something
  like a Filmora project has unsaved edits sitting in memory until you
  press Ctrl+S. When a critical alarm fires (or Windows starts shutting
  down), Thermal Guardian sends a real Ctrl+S to any app on a list you
  configure - Filmora is in there by default.

  Important to understand: there's no Windows feature for "save every open
  app" - each program manages its own save state, so Ctrl+S is the closest
  thing to a universal convention, and this only helps apps that use it.
  If a project has never been saved before, Ctrl+S may pop a "Save As"
  dialog instead of completing - give new projects one manual save early on
  so this can find a destination to save to. It briefly switches to each
  app's window to send the keystroke (like alt-tabbing to it and pressing
  Ctrl+S yourself), then switches back to what you were doing - by design
  this only happens on a real critical/shutdown event, not routinely.

  Add more apps from the Dashboard: open Task Manager > Details tab, find
  the exe name for whatever you're using (e.g. a video/photo editor,
  office app), and add it to the list.

- **Can shut the PC down itself if temperature keeps climbing (off by
  default).** Everything above reacts to shutdowns that are already
  happening for some other reason. This is different: if you turn it on in
  the Dashboard, Thermal Guardian will trigger the backup + app save above
  and then tell Windows to shut down on its own, once temperature goes a
  configurable number of degrees past "critical" (5°C by default) - rather
  than waiting on Windows' own thermal protection to eventually step in.

  Windows shows its normal shutdown countdown notification during a delay
  you set (30 seconds by default), which you can cancel - **Cancel
  shutdown** is in the tray menu and the Dashboard. This is a genuinely
  significant capability, which is why it's off by default: turn it on
  from the Dashboard only if you actually want your PC to shut itself down
  under extreme heat.

- Lives quietly in the system tray with a color-coded icon (green = fine,
  yellow = warning, red = critical) - hover over it to see live temps.
- **Has a Dashboard window** for checking status and changing settings
  without touching any text files - see below.
- Right-click the tray icon for: **Open Dashboard**, **Silence alarm (10
  min)**, **Open backup folder**, **Open log file**, **Quit**. Left-click
  the tray icon also opens the Dashboard.

## The Dashboard

Click the tray icon (or right-click it > **Open Dashboard**) to open a
window showing:

- Live CPU/GPU temperature and whether "heavy mode" is currently active
- Buttons to silence the alarm, open the backup folder, or open the log
- All the settings below, editable as plain fields - no text file editing

Click **Save settings** and changes apply immediately, no restart needed.
Closing the window with the X just hides it back to the tray - the app
keeps running. Use **Quit Thermal Guardian** inside the window, or **Quit**
from the tray menu, to actually exit.

## Tuning it (optional)

The easiest way is the Dashboard (above). If you'd rather edit the settings
file directly, it's plain text at:

`%LOCALAPPDATA%\ThermalGuardian\config.json`

Open it with Notepad, change a number, save, then quit and reopen Thermal
Guardian from your Desktop shortcut for it to take effect.

| Setting | What it controls |
|---|---|
| `cpu_warn_c` / `cpu_critical_c` | CPU warning/critical temps under normal load |
| `gpu_warn_c` / `gpu_critical_c` | GPU warning/critical temps under normal load |
| `heavy_load_offset_c` | Degrees subtracted from those thresholds during OBS/gaming |
| `heavy_apps` | Program names that trigger "heavy mode" by name |
| `recording_backup_dir` | Where backup copies of your recording are saved |
| `recording_backup_interval_sec` | How often it refreshes the backup copy |
| `extra_recording_folders` | Add folder paths here if you don't use OBS, or auto-detect misses your setup |
| `silence_minutes` | How long "Silence alarm" mutes it for |

If your PC just runs a bit warm normally, raise the temps a little; if you
want an earlier heads-up, lower them.

## Uninstalling

1. Delete the shortcut from your Desktop.
2. Delete the shortcut named "Thermal Guardian" from your Startup folder
   (`Win+R` > `shell:startup`).
3. Delete the `%LOCALAPPDATA%\ThermalGuardian` folder.

Your backed-up recordings in `Documents\Thermal Guardian Backups` are left
alone - delete that folder too if you don't want to keep them.

## If something goes wrong

- **"Python was not found... Microsoft Store"** - Windows ships a fake
  `python` shortcut that opens the Store instead of running Python, and it
  can get in the way even when real Python is installed. `INSTALL.bat` now
  detects this and prints steps to turn it off (Start menu > search "App
  execution aliases" > turn off the switches for `python.exe` and
  `python3.exe`), then just run `INSTALL.bat` again.
- Right-click the tray icon > **Open log file** to see what's happening.
- "CPU n/a" in the tray tooltip means LibreHardwareMonitor isn't running
  (or wasn't run as administrator) - see the setup step above.
- If `INSTALL.bat` reports an error installing dependencies, it's usually
  a one-line message above the error explaining what's missing - most
  commonly it just means re-running `INSTALL.bat` after Python finishes
  installing itself.
