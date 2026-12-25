@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title Clipcub - Setup
set "DEST=%LOCALAPPDATA%\Programs\Clipcub"
set "OLDDEST=%LOCALAPPDATA%\Programs\YT Downloader"
set "DATA=%LOCALAPPDATA%\Clipcub"
set "OLDDATA=%LOCALAPPDATA%\YT Downloader"
set "PYDIR=%LOCALAPPDATA%\Programs\Python\Python312"
rem  Install.bat /y  answers Yes to every question (for unattended setup)
set "AUTO="
if /i "%~1"=="/y" set "AUTO=1"

echo.
echo   Clipcub setup
echo   -------------
echo   Installs the app for your Windows account, with a Desktop shortcut,
echo   a Start menu entry and an entry in Settings ^> Apps.
echo   Anything missing (Python, ffmpeg) can be installed for you.
echo.

rem ---------------------------------------------------------------- Python
call :find_python
if not defined PY (
    echo   Python 3.10 or newer is needed and was not found.
    call :have_winget || (
        echo   Install it from https://www.python.org ^(tick "Add python.exe to PATH"^),
        echo   then run this setup again.
        goto :fail
    )
    call :ask "Download and install Python 3.12 now (from Microsoft's winget catalogue)" || goto :fail
    echo   Installing Python 3.12 for your account. This takes a minute or two...
    winget install --exact --id Python.Python.3.12 --source winget --scope user --silent ^
        --accept-package-agreements --accept-source-agreements ^
        --override "/quiet InstallAllUsers=0 PrependPath=1 Include_test=0" >"%TEMP%\clipcub-python.log" 2>&1
    call :find_python
    if not defined PY (
        echo   Python could not be installed. Details: %TEMP%\clipcub-python.log
        goto :fail
    )
)
echo   Using Python: !PY!

rem ---------------------------------------------------------------- ffmpeg
call :find_ffmpeg
if defined FFMPEG (
    echo   Using ffmpeg: !FFMPEG!
) else (
    echo.
    echo   ffmpeg was not found. Without it, videos are limited to about 720p and
    echo   audio cannot be converted to MP3. It's free and recommended.
    call :have_winget && (
        call :ask "Download and install ffmpeg now (from Microsoft's winget catalogue)" && (
            echo   Installing ffmpeg...
            winget install --exact --id Gyan.FFmpeg --source winget --silent ^
                --accept-package-agreements --accept-source-agreements >"%TEMP%\clipcub-ffmpeg.log" 2>&1
            call :find_ffmpeg
            if defined FFMPEG (echo   ffmpeg installed.) else (echo   ffmpeg could not be installed. The app works without it, at lower quality.)
        )
    ) || echo   You can install it later with:  winget install Gyan.FFmpeg
)

rem ------------------------------------------------------------------ app
echo.
echo   [1/3] Installing the packages it needs...
"!PY!" -m pip install -q --disable-pip-version-check -U -r requirements.txt || goto :fail

echo   [2/3] Copying the app to %DEST%
robocopy "src" "%DEST%\src" *.py /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto :fail
robocopy "assets" "%DEST%\assets" /MIR /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto :fail
robocopy "extension" "%DEST%\extension" /MIR /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto :fail
copy /y "scripts\uninstall.bat" "%DEST%\Uninstall.bat" >nul || goto :fail

rem The app used to be called "YT Downloader": move its settings, history and queue, and remove the old copy.
if exist "%OLDDATA%\settings.json" if not exist "%DATA%\settings.json" (
    if exist "%DATA%" rd "%DATA%" 2>nul
    move "%OLDDATA%" "%DATA%" >nul 2>nul || robocopy "%OLDDATA%" "%DATA%" /E /NFL /NDL /NJH /NJS /NP >nul
)
if exist "%OLDDEST%\src" rd /s /q "%OLDDEST%" 2>nul

rem Settings and history used to live in a "data" folder here; move them to the profile folder.
if exist "data\settings.json" if not exist "%DATA%\settings.json" (
    mkdir "%DATA%" 2>nul
    copy /y "data\*.json" "%DATA%\" >nul && rd /s /q "data"
)

echo   [3/3] Creating shortcuts...
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\register.ps1" -InstallDir "%DEST%" -Python "!PY!" || goto :fail

echo.
echo   Done^^! Open "Clipcub" from your Desktop or the Start menu.
echo   Run this again any time to install an updated version.
echo.
start "" "%DEST%\Clipcub.lnk"
if not defined AUTO pause
exit /b 0

:fail
echo.
echo   Setup did not finish.
if not defined AUTO pause
exit /b 1

rem ============================================================= helpers
:find_python
rem Sets PY to a working python.exe (3.10+). Skips the Microsoft Store stub, which only opens the Store.
set "PY="
call :try_python python
if not defined PY call :try_python py -3
if not defined PY if exist "%PYDIR%\python.exe" call :try_python "%PYDIR%\python.exe"
exit /b 0

:try_python
for /f "delims=" %%P in ('%* scripts\python_check.py 2^>nul') do if exist "%%P" set "PY=%%P"
exit /b 0

:find_ffmpeg
rem Sets FFMPEG if ffmpeg is on PATH, or where winget puts it (PATH changes reach new windows only).
set "FFMPEG="
for /f "delims=" %%F in ('where ffmpeg 2^>nul') do if not defined FFMPEG set "FFMPEG=%%F"
if not defined FFMPEG if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe" set "FFMPEG=%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe"
if not defined FFMPEG for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*") do (
    for /d %%E in ("%%D\*") do if exist "%%E\bin\ffmpeg.exe" set "FFMPEG=%%E\bin\ffmpeg.exe"
)
exit /b 0

:have_winget
where winget >nul 2>nul && exit /b 0
echo   ^(winget, Windows' app installer, isn't available on this PC.^)
exit /b 1

:ask
rem Yes/No question; exit code 0 means Yes.
if defined AUTO exit /b 0
choice /c YN /m "  %~1"
if errorlevel 2 exit /b 1
exit /b 0
