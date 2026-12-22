@echo off
cd /d "%~dp0"
python -c "import customtkinter, PIL, yt_dlp" 2>nul || python -m pip install -U -r requirements.txt
start "" pythonw yt_downloader.py
