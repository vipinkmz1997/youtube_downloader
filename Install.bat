@echo off
setlocal
cd /d "%~dp0"
title YT Downloader - Setup
set "DEST=%LOCALAPPDATA%\Programs\YT Downloader"
set "DATA=%LOCALAPPDATA%\YT Downloader"

echo.
echo   YT Downloader setup
echo   -------------------
echo   Installs the app for your Windows account, with a Desktop shortcut,
echo   a Start menu entry and an entry in Settings ^> Apps.
echo.

where python >nul 2>nul || (
    echo   Python was not found. Install Python 3.10 or newer from https://www.python.org
    echo   and tick "Add python.exe to PATH" during setup, then run this again.
    goto :fail
)

echo   [1/3] Installing the packages it needs...
python -m pip install -q -U -r requirements.txt || goto :fail

echo   [2/3] Copying the app to %DEST%
robocopy "src" "%DEST%\src" yt_downloader.py /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto :fail
robocopy "assets" "%DEST%\assets" /MIR /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto :fail
copy /y "scripts\uninstall.bat" "%DEST%\Uninstall.bat" >nul || goto :fail

rem Settings and history used to live in a "data" folder here; move them to the profile folder.
if exist "data\settings.json" if not exist "%DATA%\settings.json" (
    mkdir "%DATA%" 2>nul
    copy /y "data\*.json" "%DATA%\" >nul && rd /s /q "data"
)

echo   [3/3] Creating shortcuts...
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\register.ps1" -InstallDir "%DEST%" || goto :fail

echo.
echo   Done! Open "YT Downloader" from your Desktop or the Start menu.
echo   Run this again any time to install an updated version.
echo.
start "" "%DEST%\YT Downloader.lnk"
pause
exit /b 0

:fail
echo.
echo   Setup did not finish.
pause
exit /b 1
