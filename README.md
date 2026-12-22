<p align="center"><img src="assets/icon.png" width="96" alt=""></p>

# YT Downloader

A modern desktop app for Windows that downloads YouTube videos, Shorts, music and playlists, plus videos from about 1,600 other websites.
It's built with Python, [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter) for the
interface and [yt-dlp](https://github.com/yt-dlp/yt-dlp) for downloading.

> Please only download videos you own or have permission to download. YouTube's Terms of Service
> do not allow downloading other content.

## Features

**Download page**
- Paste a link to see a preview: thumbnail, title, channel, length, views, likes, upload date and description
- The quality menu lists the resolutions the video really has, each with an estimated file size
- **Video:** MP4, MKV or WEBM, from Best down to 144p
- **Audio only:** MP3, M4A, OPUS, FLAC or WAV, with a choice of bitrate
- **Playlists:** tick the videos you want. They're numbered and saved into their own folder
- **Extras:** subtitles in any language, embedded cover art, video details and chapters, and sponsor segments skipped (SponsorBlock)
- **Trim:** save only part of a video (for example 1:30 to 2:45)
- **Batch:** paste many links at once
- **Clipboard pickup:** copy a YouTube link anywhere and the app fills it in (and can load it) automatically

**Queue**
- Several downloads at once (you choose how many)
- A progress bar for each download, with speed and time left
- **Pause / Resume** for each download, plus Pause all and Resume all. Resume continues from where it stopped
- Cancel (deletes the half-finished files), Retry, Open file, Show in folder
- Unfinished downloads are kept when you close the app, and come back paused next time

**History**
- Every finished download, with size and settings. You can search it
- Play, show in folder, open the YouTube link, or download it again

**Settings**
- Dark, light or system theme
- Default folder, how files are named, how many downloads run at once, speed limit
- Optional sign-in through your browser, for age-restricted or members-only videos
- One-click **Update yt-dlp** button

## Supported websites

The app downloads with yt-dlp, which works with **about 1,600 websites**. In the app, click
**Supported sites** under the link box to see this list and to check whether a particular link works.

**YouTube (fully supported)**
- Videos and Shorts, in any available quality up to 4K/8K
- YouTube Music: save songs as MP3, M4A, OPUS, FLAC or WAV
- Playlists and channels: pick which videos to download
- Live streams once they've ended, plus subtitles, chapters and thumbnails

**Popular other sites**
Vimeo · Dailymotion · X (Twitter) · Facebook · Instagram · TikTok · Reddit · Twitch (videos & clips) ·
SoundCloud · Bandcamp · Mixcloud · Bilibili · Rumble · TED · Streamable · Pinterest · Archive.org,
and many news, sports and education sites. Full list:
[yt-dlp supported sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md).

**Good to know**
- Some sites (Instagram, Facebook, private or age-restricted videos) need you to be signed in. Sign in on that site in your browser, then choose it under **Settings → Use cookies from**.
- **Copy-protected (DRM) services can't be downloaded:** Netflix, Prime Video, Disney+, Hulu, Spotify, Apple Music and similar.
- Websites change often. If a site stops working, use **Settings → Update yt-dlp**.
- The clipboard pickup only watches for YouTube links. For other sites, paste the link yourself.
- For a site with no dedicated support, the app still tries to find a video on the page, but it may not work.

## Requirements

- **Windows 10 or 11**
- **Python 3.10 or newer**: <https://www.python.org/downloads/>. When installing, tick **"Add python.exe to PATH"**.
- **ffmpeg** (strongly recommended). It joins the separate video and sound tracks for HD quality, converts audio, and embeds cover art and subtitles. Without it, quality is limited (often 720p at most) and audio conversion is turned off.
  Install it with:
  ```powershell
  winget install Gyan.FFmpeg
  ```
  Then close and reopen your terminal (or restart the app) so it can be found.

## Installation

1. Get the files: click **Code → Download ZIP** on GitHub and unzip it, or:
   ```powershell
   git clone https://github.com/vipinkmz1997/youtube_downloader.git
   ```
2. Double-click **`Install.bat`**.

That's it. Setup installs the Python packages the app needs and copies the app to
`%LOCALAPPDATA%\Programs\YT Downloader`. It also adds:
- a **YT Downloader** shortcut, with the app's icon, on your Desktop and in the Start menu;
- an entry in **Settings → Apps → Installed apps**, where you can uninstall it.

It's installed for your Windows account only, so it needs no administrator rights. After it finishes,
you can delete the downloaded folder if you like. To install a newer version, download it again and
run `Install.bat` again. Your settings and history are kept.

**Uninstall:** go to Settings → Apps → Installed apps → YT Downloader → **Uninstall**. Your
downloaded videos are never deleted, and it asks before removing your settings and history.

### Why a shortcut and not an .exe?

Windows 11's **Smart App Control** blocks any unsigned `.exe` it doesn't recognise, and there's no
way to make an exception for one app. A home-made `.exe` would only run with a paid code-signing
certificate, or with that protection turned off. Instead, the shortcut starts the app with Python's
own `pythonw.exe`, which is signed and allowed to run, and opens no console window. The app
still gets its own icon in the title bar and on the taskbar.

**For developers:** `scripts\run_from_source.bat` runs the app straight from `src\` without
installing it, or run `python src\yt_downloader.py`.

## How to use it

1. **Paste a link** into the box at the top, then press **Enter** or click **Fetch**.
   Or just copy a YouTube link anywhere. The app picks it up automatically.
2. **Check the preview.** For a playlist, tick the videos you want (use **All** / **None**).
3. **Choose a format** on the right:
   - **Video:** pick a quality and a container (MP4 plays everywhere).
   - **Audio:** pick MP3/M4A/OPUS/FLAC/WAV and a bitrate.
4. Optionally turn on **extras** (subtitles, cover art, details and chapters, skip sponsors) or fill in **Trim** start and end times.
5. Choose **where to save**. The default is `Downloads\YouTube`.
6. Click **Download** (or press **Ctrl+Enter**). The app switches to the **Queue**, where you can watch, pause, resume or cancel each download.
7. Finished downloads appear in **History**, where you can play them or open their folder.

### Keyboard shortcuts

| Keys | Action |
|---|---|
| Enter (in the link box) | Fetch the link |
| Ctrl+Enter | Add to the queue |
| Ctrl+L | Jump to the link box |

### How pause and resume work

Pausing stops the download and keeps the half-finished file (`.part`). **Resume** asks YouTube for only the missing part, so nothing already downloaded is downloaded again. This also works after you close and reopen the app: unfinished downloads are saved and come back as *Paused*.

Limits:
- The short **Processing** step at the end (joining or converting) can't be paused, only cancelled.
- **Trimmed clips** can't continue part-way. A paused clip starts again from the beginning of the clip.
- HD videos come as separate picture and sound files that download one after the other. A finished part is kept, and only the rest is downloaded when you resume.

## Where things are stored

| What | Where |
|---|---|
| Downloads | The folder you choose (default `%USERPROFILE%\Downloads\YouTube`). Playlists go in their own subfolder |
| Settings, history, unfinished downloads | `%LOCALAPPDATA%\YT Downloader\` (`settings.json`, `history.json`, `unfinished.json`) |
| The app itself | `%LOCALAPPDATA%\Programs\YT Downloader\` |

## Troubleshooting

| Problem | Fix |
|---|---|
| Downloads suddenly fail ("Sign in to confirm…", "HTTP Error 403", "unable to extract") | YouTube changed something. Click **Settings → Update yt-dlp**, or run `python -m pip install -U yt-dlp`, then restart the app |
| "ffmpeg missing" in the sidebar, quality stuck at 720p, no MP3 | Install ffmpeg (see Requirements) and restart the app |
| Age-restricted or members-only video won't download | Settings → **Use cookies from** your browser (sign in to YouTube there first, then close that browser) |
| `Install.bat` says Python was not found | Install Python from python.org and tick **"Add python.exe to PATH"**, then run `Install.bat` again |
| The shortcut does nothing | Run `python "%LOCALAPPDATA%\Programs\YT Downloader\src\yt_downloader.py"` in a terminal to see the error |
| "Missing packages" message | Run `python -m pip install -U -r requirements.txt` |

## Project files

| Path | Purpose |
|---|---|
| `Install.bat` | One-click setup: packages, app files, shortcuts and the Settings → Apps entry |
| `src/yt_downloader.py` | The whole app (interface, queue, downloads) |
| `assets/` | The app icon (`icon.ico` for Windows, `icon.png`) |
| `scripts/register.ps1` | Creates the shortcuts and the Settings → Apps entry (used by `Install.bat`) |
| `scripts/uninstall.bat` | Copied into the install folder as `Uninstall.bat` |
| `scripts/run_from_source.bat` | Runs the app from `src/` without installing (for development) |
| `requirements.txt` | Python packages: yt-dlp, customtkinter, pillow |
