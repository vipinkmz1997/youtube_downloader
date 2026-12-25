@echo off
setlocal
title Clipcub - Setup
rem  One file to send to anyone: it downloads Clipcub from its project page and runs the installer.
set "URL=https://github.com/vipinkmz1997/youtube_downloader/archive/refs/heads/main.zip"
set "WORK=%TEMP%\clipcub-setup-%RANDOM%%RANDOM%"

echo.
echo   Clipcub setup
echo   -------------
echo   This downloads Clipcub from
echo   github.com/vipinkmz1997/youtube_downloader
echo   and installs it for your Windows account.
echo.
choice /c YN /m "  Continue"
if errorlevel 2 exit /b 1

mkdir "%WORK%" || goto :fail
echo   Downloading...
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest -UseBasicParsing -Uri $env:URL -OutFile (Join-Path $env:WORK 'clipcub.zip'); Expand-Archive -LiteralPath (Join-Path $env:WORK 'clipcub.zip') -DestinationPath (Join-Path $env:WORK 'files')" || goto :fail

set "APP="
for /d %%D in ("%WORK%\files\*") do if exist "%%D\Install.bat" set "APP=%%D"
if not defined APP goto :fail
call "%APP%\Install.bat"
set "RESULT=%ERRORLEVEL%"
cd /d "%TEMP%"
rd /s /q "%WORK%" 2>nul
exit /b %RESULT%

:fail
echo.
echo   Setup could not download Clipcub. Check your internet connection and try again.
if exist "%WORK%" rd /s /q "%WORK%" 2>nul
pause
exit /b 1
