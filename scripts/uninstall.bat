@echo off
rem Copied into the install folder as Uninstall.bat. Removes the app, its shortcuts and its
rem Settings > Apps entry. Your downloaded videos are never touched.
title Uninstall YT Downloader
echo Close YT Downloader before continuing. Your downloaded files are kept.
choice /m "Uninstall YT Downloader now"
if errorlevel 2 exit /b 0

powershell -NoProfile -Command "foreach ($f in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) { Remove-Item -LiteralPath (Join-Path $f 'YT Downloader.lnk') -ErrorAction SilentlyContinue }; Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\YTDownloader' -Recurse -ErrorAction SilentlyContinue"

choice /m "Also delete your settings, history and saved unfinished downloads"
if not errorlevel 2 rd /s /q "%LOCALAPPDATA%\YT Downloader" 2>nul

echo YT Downloader has been removed.
timeout /t 3 >nul
cd /d "%TEMP%"
(goto) 2>nul & rd /s /q "%~dp0"
