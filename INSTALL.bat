@echo off
setlocal enabledelayedexpansion
title Thermal Guardian - Installer
color 0B

echo ================================================
echo    Thermal Guardian - Easy Install
echo ================================================
echo.
echo This will set everything up for you:
echo   1. Check for / install Python (needed to build the app)
echo   2. Build Thermal Guardian
echo   3. Add a Desktop shortcut
echo   4. Make it start automatically when you log in
echo.
pause

REM --- Step 1: Find a REAL Python (not the Microsoft Store stub) ---------
set PY_CMD=

REM The "py" launcher is the most reliable check - the Store's fake python.exe
REM does not provide it, only a genuine python.org (or winget) install does.
py -3 --version >nul 2>nul
if not errorlevel 1 (
    set PY_CMD=py -3
    goto :found_python
)

REM Fall back to checking "python" directly, but inspect what it actually says -
REM the Store stub prints a specific message instead of a version number.
set PY_VER_OUT=
for /f "delims=" %%v in ('python --version 2^>^&1') do set PY_VER_OUT=%%v
echo !PY_VER_OUT! | findstr /C:"Microsoft Store" >nul
if not errorlevel 1 (
    echo.
    echo ================================================
    echo   Windows has a placeholder "python" shortcut that
    echo   opens the Microsoft Store instead of running Python.
    echo   Let's turn that off - it only takes a moment:
    echo.
    echo   1. Press the Windows key and type: App execution aliases
    echo      ^(then press Enter to open that Settings page^)
    echo   2. Find "python.exe" and "python3.exe" in the list
    echo   3. Turn BOTH of those switches OFF
    echo   4. Come back here and double-click INSTALL.bat again
    echo.
    echo   If Python isn't actually installed yet, also grab it from:
    echo     https://python.org/downloads
    echo   ^(check the box "Add python.exe to PATH" during install^)
    echo ================================================
    pause
    exit /b 1
)

echo !PY_VER_OUT! | findstr /C:"Python" >nul
if not errorlevel 1 (
    set PY_CMD=python
    goto :found_python
)

REM --- Neither worked: try to install Python via winget -------------------
echo.
echo Python isn't installed yet. Installing it now via Windows...
echo ^(A Windows installer window may pop up - just let it finish.^)
winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
if errorlevel 1 (
    echo.
    echo ================================================
    echo   Could not install Python automatically.
    echo   Please install it yourself from:
    echo     https://python.org/downloads
    echo   IMPORTANT: check the box "Add python.exe to PATH"
    echo   during install, then double-click INSTALL.bat again.
    echo ================================================
    pause
    exit /b 1
)
echo.
echo Python is installed. Please close this window and
echo double-click INSTALL.bat one more time to finish setup
echo ^(Windows needs a moment to recognize the new install^).
pause
exit /b 0

:found_python
echo.
echo Found Python ^(using: %PY_CMD%^). Setting things up, this takes a minute or two...
%PY_CMD% -m pip install --upgrade pip --quiet
%PY_CMD% -m pip install -r requirements.txt --quiet
if errorlevel 1 (
    echo.
    echo Something went wrong installing dependencies. See the messages
    echo above for details, then try running INSTALL.bat again.
    pause
    exit /b 1
)

echo Building Thermal Guardian...
%PY_CMD% -m PyInstaller --onefile --noconsole --name ThermalGuardian app.py --distpath dist --workpath build --specpath build -y >nul 2>nul
if not exist "dist\ThermalGuardian.exe" (
    echo.
    echo The build did not produce ThermalGuardian.exe. Scroll up for
    echo any error messages, or ask for help with the message above.
    pause
    exit /b 1
)

REM --- Close any running copy first, so an update doesn't fail to copy ----
taskkill /IM ThermalGuardian.exe /F >nul 2>nul
timeout /t 1 >nul

REM --- Step 2: Install to a clean folder --------------------------------
set INSTALL_DIR=%LOCALAPPDATA%\ThermalGuardian
if not exist "%INSTALL_DIR%" mkdir "%INSTALL_DIR%"
copy /Y "dist\ThermalGuardian.exe" "%INSTALL_DIR%\ThermalGuardian.exe" >nul
if not exist "%INSTALL_DIR%\config.json" copy /Y "config.json" "%INSTALL_DIR%\config.json" >nul

REM --- Step 3: Desktop shortcut ------------------------------------------
powershell -NoProfile -Command "$s=(New-Object -COM WScript.Shell).CreateShortcut('%USERPROFILE%\Desktop\Thermal Guardian.lnk'); $s.TargetPath='%INSTALL_DIR%\ThermalGuardian.exe'; $s.WorkingDirectory='%INSTALL_DIR%'; $s.IconLocation='%INSTALL_DIR%\ThermalGuardian.exe'; $s.Save()" >nul 2>nul

REM --- Step 4: Start automatically at login -------------------------------
powershell -NoProfile -Command "$s=(New-Object -COM WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup') + '\Thermal Guardian.lnk'); $s.TargetPath='%INSTALL_DIR%\ThermalGuardian.exe'; $s.WorkingDirectory='%INSTALL_DIR%'; $s.IconLocation='%INSTALL_DIR%\ThermalGuardian.exe'; $s.Save()" >nul 2>nul

REM --- Cleanup -------------------------------------------------------------
rmdir /S /Q build >nul 2>nul
rmdir /S /Q dist >nul 2>nul
rmdir /S /Q __pycache__ >nul 2>nul

echo.
echo ================================================
echo   All done!
echo.
echo   - Thermal Guardian is installed and running
echo   - A shortcut is on your Desktop
echo   - It will start automatically every time you log in
echo   - Look for its icon in the system tray (bottom-right,
echo     near the clock - click the little up-arrow if you
echo     don't see it)
echo.
echo   One more thing worth doing (one time only):
echo   Install LibreHardwareMonitor so it can read your CPU
echo   temperature - see README.md for the 2-minute steps.
echo ================================================
echo.
start "" "%INSTALL_DIR%\ThermalGuardian.exe"
timeout /t 8 >nul
