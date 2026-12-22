<p align="center"><img src="assets/icon.png" width="96" alt=""></p>

# YT Downloader

**Version 1.0.0.** See [CHANGELOG.md](CHANGELOG.md) for what's in each version.

A modern desktop app for Windows that downloads YouTube videos, Shorts, music and playlists, plus videos from about 1,600 other websites.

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
- A plain-language Privacy summary
- Default folder, how files are named, how many downloads run at once, speed limit
- Optional sign-in through your browser, for age-restricted or members-only videos
- One-click update of the download engine, for when websites change

## Supported websites

The app works with **about 1,600 websites**. In the app, click **Supported sites** under the link
box to see this list, check whether a particular link works, or open the full list online.

**YouTube (fully supported)**
- Videos and Shorts, in any available quality up to 4K/8K
- YouTube Music: save songs as MP3, M4A, OPUS, FLAC or WAV
- Playlists and channels: pick which videos to download
- Live streams once they've ended, plus subtitles, chapters and thumbnails

**Popular other sites**
Vimeo · Dailymotion · X (Twitter) · Facebook · Instagram · TikTok · Reddit · Twitch (videos & clips) ·
SoundCloud · Bandcamp · Mixcloud · Bilibili · Rumble · TED · Streamable · Pinterest · Archive.org,
and many news, sports and education sites.

**Good to know**
- Some sites (Instagram, Facebook, private or age-restricted videos) need you to be signed in. Sign in on that site in your browser, then choose it under **Settings → Use cookies from**.
- **Copy-protected (DRM) services can't be downloaded:** Netflix, Prime Video, Disney+, Hulu, Spotify, Apple Music and similar.
- Websites change often. If a site stops working, click **Update** in **Settings → Download engine**.
- The clipboard pickup only watches for YouTube links. For other sites, paste the link yourself.
- For a site with no dedicated support, the app still tries to find a video on the page, but it may not work.

## Privacy

YT Downloader runs entirely on your PC. **There's no account, no ads, no analytics and no tracking.**
The app never sends anything about you, or what you download, to the developer or anyone else.

**What it connects to**
| When | Connects to | What it sends |
|---|---|---|
| Fetching and downloading | The website the link is from, and its thumbnail images | The same requests your browser would make. That site sees your IP address, as when you visit it |
| *Skip sponsor segments* (off by default) | [SponsorBlock](https://sponsor.ajay.app) | The first 4 characters of a scrambled (hashed) video ID, so it can't tell which video you're watching |
| *Use cookies from* a browser (off by default, see below) | Only the website being downloaded from | Your sign-in for that site, so it treats the download as coming from you |
| **Update** in Settings → Download engine | The official package server | A normal download of the latest version |
| `Install.bat` | The official package server and, if a component is missing, Microsoft's winget catalogue | Normal downloads of the app's components |
| **Full list online** in Supported sites | GitHub, in your browser | Only when you click it |

**Why the app can read your browser's cookies (only if you turn it on)**

Some videos are only shown to signed-in people: age-restricted videos, members-only or
paid videos, private videos someone shared with you, and most Instagram and Facebook videos.
A website remembers that you're signed in through small files called *cookies*, which your
browser keeps. The app **never asks for your password**. Instead, you can let it borrow your
browser's sign-in, so the site lets it download the video just as it would let you watch it.

- **Off by default.** Nothing is read unless you choose a browser.
- **Turn it on or off any time** in the app: **Settings → Sign-in → Use cookies from**. Pick your
  browser (Chrome, Edge, Firefox, Brave, Opera or Vivaldi) to turn it on, or **None** to turn it off.
  The change applies straight away.
- **Only read when needed:** while fetching a link or downloading, and only on this PC.
- **Sent only where they belong:** each cookie goes only to the website it came from, as your
  browser does. Nothing is sent to the developer or anyone else.
- **Never saved:** the app keeps the cookies in memory only while it works, and doesn't copy them to a file.

Only turn it on when a video needs it. For most YouTube videos it's not needed.

**What it stores, only on your PC**
- **History:** title, link, file location, date, size and format of each finished download. You can clear it any time on the History page.
- **Settings and unfinished downloads**, in `%LOCALAPPDATA%\YT Downloader`.
- **Your downloaded files**, in the folder you choose.

**Clipboard watching** (on by default) checks copied text on this PC for YouTube links and fills in the
link box. Nothing you copy is saved or sent anywhere. Turn it off under **Settings → Behaviour**.

Uninstalling asks whether to delete your settings and history as well. The same summary is in the
app under **Settings → Privacy**.

## Requirements

**Windows 10 or 11** and an internet connection. That's all: setup installs everything else the app
needs. If a component is missing, it asks first, then installs it with **winget**, Windows' built-in
app installer. No administrator rights are needed.

winget is built into Windows 11 and up-to-date Windows 10. On a PC without it, setup tells you
what to install yourself.

## Installation

1. Get the files: click **Code → Download ZIP** on GitHub and unzip it, or:
   ```powershell
   git clone https://github.com/vipinkmz1997/youtube_downloader.git
   ```
2. Double-click **`Install.bat`**.
   - If Windows shows **"Windows protected your PC"**, click **More info → Run anyway**. Windows
     shows this the first time you run any file from the internet that isn't digitally signed.
   - If setup asks to install a missing component, answer **Y**.

Setup copies the app to `%LOCALAPPDATA%\Programs\YT Downloader` and adds:
- a **YT Downloader** shortcut, with the app's icon, on your Desktop and in the Start menu;
- an entry in **Settings → Apps → Installed apps**, where you can uninstall it.

It's installed for your Windows account only. After it finishes, you can delete the downloaded
folder if you like. To install a newer version, download it again and run `Install.bat` again.
Your settings and history are kept.

`Install.bat /y` answers Yes to every question, for unattended setup.

**Uninstall:** go to Settings → Apps → Installed apps → YT Downloader → **Uninstall**. Your
downloaded videos are never deleted, and it asks before removing your settings and history.
Components that setup installed stay on your PC; you can remove them separately in Settings → Apps.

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
| Downloads suddenly fail ("Sign in to confirm…", "HTTP Error 403", "unable to extract") | The website changed something. Click **Update** in **Settings → Download engine**, then restart the app |
| Something shows **MISSING** in Settings → Download engine, quality stuck at 720p, no MP3 | Run `Install.bat` again. It offers to install what's missing. Then restart the app |
| Age-restricted or members-only video won't download | Settings → **Use cookies from** your browser (sign in to the site there first, then close that browser) |
| Setup says winget isn't available | Update Windows, or install **App Installer** from the Microsoft Store, then run `Install.bat` again |
| Setup says a component could not be installed | Check your internet connection and run setup again. Details are in `%TEMP%\ytd-*.log` |
| The shortcut does nothing, or a "Missing packages" message | Run `Install.bat` again |

## Project files

| Path | Purpose |
|---|---|
| `Install.bat` | One-click setup |
| `src/` | The app |
| `assets/` | The app icon |
| `scripts/` | Helpers used by setup and the uninstaller |
| `CHANGELOG.md` | What changed in each version |
