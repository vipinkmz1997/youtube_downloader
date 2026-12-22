# Changelog

## 1.0.0 (2026-12-22)

First release.

**Downloading**
- Link preview with thumbnail, title, channel, length, views, likes, upload date and description
- Real quality list for each video (Best down to 144p) with estimated file sizes
- Video as MP4, MKV or WEBM. Audio only as MP3, M4A, OPUS, FLAC or WAV, with a choice of bitrate
- Playlists and channels: pick exactly which videos to download, saved into their own folder
- Subtitles, embedded cover art, details and chapters, and SponsorBlock sponsor skipping
- Trim to save only part of a video
- Batch links, clipboard pickup of YouTube links, and right-click Cut / Copy / Paste / Select all in text boxes
- About 1,620 supported websites, with a built-in link checker. Copy-protected (DRM) services are flagged

**Queue and history**
- Several downloads at once, with speed, size and time left
- Pause and resume that continue where they stopped, even after closing the app
- Retry, cancel (removes half-finished files), open file and show in folder
- Searchable history with play, show in folder, open the original page and download again

**Look and feel**
- Modern dark and light themes with an indigo accent, Windows 11 fonts and drawn icons
- Sidebar navigation with a queue counter
- Settings → Download engine shows the yt-dlp version (with one-click update) and whether ffmpeg is ready
- Settings grouped into sections, including a plain-language Privacy summary

**Installation**
- One-click `Install.bat`: installs Python and ffmpeg with winget if they're missing (asks first),
  plus the Python packages
- Desktop and Start menu shortcuts, an entry in Settings → Apps and an uninstaller
- Sharp app icon in the title bar and on the taskbar, with taskbar pinning
- Runs on PCs with Smart App Control turned on
- Settings and history kept in `%LOCALAPPDATA%\YT Downloader`
