@echo off
rem Runs the app straight from the Python source (for development). Most people should use Install.bat.
cd /d "%~dp0.."
python -c "import customtkinter, PIL, yt_dlp" 2>nul || python -m pip install -U -r requirements.txt
start "" pythonw src\yt_downloader.py
