# Changelog

## 4.0.0 (2026-12-25)

- **Smoother controls:** new switches and dropdowns, and no scrollbar when there's nothing to scroll.
- **Browser extension (Chrome, Edge):** a button on videos, a right-click menu, and browser downloads handed to Clipcub.
- **Faster downloads:** files and streamed videos use several connections (8 by default, up to 16).
- **Download later:** pick a time and the download starts then (while Clipcub is open).
- **Watching:** follow a playlist or channel; new videos download by themselves. Pause one or all.
- **Batch convert:** turn files on your PC into MP4, MKV, MP3, M4A or WAV, or make them smaller.
- **Speed limit:** now one total for all downloads, changeable from the Queue while they run.
- **One-file setup:** `installer/Clipcub-Setup.bat` downloads and installs Clipcub.

- **New name: Clipcub.** The app does far more than YouTube downloads, so it has a name of its own.
  Installing it replaces YT Downloader and moves your settings, history and unfinished downloads across
- **New icon:** a bear cub hugging a glowing film strip, drawn separately for every size so it stays crisp
  on the taskbar and Desktop
- On a new install, downloads go to *Downloads\Clipcub*. If you already use the app, your download folder
  stays as it is

## 3.0.0 (2026-12-24)

**New look: Aurora**
- A complete redesign: a deep-space dark theme lit by cyan and violet, and a matching soft light theme
- Navigation moved from the sidebar to a floating bar at the top, giving every page the full width
- Download page: a large centred link bar with a glowing Fetch button; the preview and options appear once a
  link is fetched
- Queue and History as cards with large thumbnails and glowing progress bars
- Editor: a cinematic preview, a refreshed timeline, and the tools on the right as collapsible sections (one open
  at a time, each showing a short summary of what's set)
- Thin dropdown arrows, clearly highlighted choices and easier-to-read switches in the light theme
- A new logo and app icon
- Drag the handle between the preview and the timeline to give either one more room (double-click it to reset;
  the app remembers your choice). With many tracks, the timeline scrolls up and down with the mouse wheel
  instead of squeezing the preview (Shift+wheel still moves through time)

## 2.0.0 (2026-12-23)

**New: Editor**
- A new Editor page: open any video or song on your PC, or click **Edit** on a download in History or the Queue
- Preview with a filmstrip timeline, frame-by-frame stepping and a playhead
- A timeline with **video tracks** and **audio tracks** (up to 6 of each with **Add video track** and **Add audio
  track**; the × on a track removes it). Higher video tracks play on top of lower ones, and the + on a video track
  adds another video file. Clips stay where you put them: trimming, deleting
  or moving a clip leaves a gap, which exports as black (added audio keeps playing). **Close gaps** slides
  the clips back together
- **Split** (or S) cuts the clip at the playhead in two. Click a clip to select it, **Delete** or **Backspace**
  removes it, drag it to move it, and drop it on another clip to reorder (left half: before it, right half:
  after it). Drag a selected clip's edges to trim it
- **Add audio** (the + on the audio track): music or any sound file, with its waveform. Move, trim, split and
  delete it like a video clip, with its own volume
- **Faster:** the window opens about twice as fast (the download engine loads in the background and the
  Editor, History and Settings pages are built just after the window appears), and the editor redraws about
  ten times faster, so scrubbing, dragging and trimming stay smooth with many clips
- **Picture in picture:** right-click a clip on Video 2 or higher and choose Picture in picture; pick a size and
  corner, or drag it on the preview and scroll on it to resize
- **Clip volume and fades:** select a clip with sound to set its own volume, fade in and fade out in the new
  Selected clip card; fades show on the timeline
- **Lower music when people talk:** added music dips automatically while the video's own sound plays
- **Fit under a size:** MP4 and WEBM exports can aim for under 10, 25, 50 or 100 MB, picking a sensible
  picture size for the length
- **Presets** in the Export card: Shorts / Reels / TikTok (9:16), Square post, Widescreen, Small file, Tiny
  file and Sound only
- **Transitions:** every cut between touching clips on Video 1 shows a small badge; click it (or right-click the
  clip after the cut) to pick Crossfade, Fade to black, Fade to white, Slide, Wipe, Zoom or Circle, a length of
  0.5, 1 or 2 seconds, or use it on every cut. The sound crossfades too, and the video keeps its length
- **Text and titles:** Add text (or press T) puts text on the picture at the playhead, on its own Text lane at the
  top of the timeline. Type it in the Text card, pick a size, style (Outline, Box, Shadow, Plain), colour and
  position, or drag it on the preview. Move, trim, split, duplicate or delete it on the timeline like a clip; it
  fades in and out unless you turn that off. Hindi and other Indian scripts work too
- **Save and reopen projects:** Save project (Ctrl+S) writes your edit to a small `.ytedit` file next to the video;
  open it later (Open, Ctrl+O, or drag it in) to carry on exactly where you left off. The app asks before closing
  or opening another file when the edit has unsaved changes
- **Timeline zoom:** zoom buttons, the + and − keys, or Ctrl + mouse wheel at the pointer; the wheel or the
  scrollbar moves along, and the view follows the playhead while playing
- **Snapping:** dragged clips and trimmed edges click to the start, the playhead and other clips' ends, with a
  guide line; hold Alt to place freely
- **Redo** (Ctrl+Y or Ctrl+Shift+Z) next to Undo
- **Save frame:** saves the picture at the playhead as a full-size PNG next to the original, exactly as the
  export would show it (crop, look, video tracks on top, burned-in subtitles)
- **Instant exports with a subtitle track:** when nothing else changes the picture, the video and sound are
  copied as they are and only the subtitle track is added, so even a 2 GB file saves in seconds at full quality.
  The panel says when burning in will be slow and when Subtitle track would be instant
- Files that don't store their length (some recordings and cut-off downloads) now open in the editor, and the
  instant save is only used when the original's formats fit the chosen file type
- **Drag and drop files** from File Explorer: drop a video or song anywhere to open it, drop it on a track to
  add it there (a video dropped on an audio track adds its sound), or drop a subtitle file to attach it. While
  editing, dropping elsewhere asks whether to open the file or add it to your edit. A hint shows what will happen
- **Subtitles:** attach an .srt, .vtt or .ass file, or use the subtitles already inside the video (kept
  automatically, so edits no longer drop them). **Burn into picture** (always shown, in Small, Medium or Large) or
  **Subtitle track** (viewers can turn it on or off). Every line follows your cuts, moves and speed changes, a
  **Timing** slider fixes subtitles that are early or late, the preview shows the line at the playhead, and a
  Subtitles lane on the timeline shows where each line appears
- **Mute the video's own sound** with the speaker button on the video track, and mute any audio track the
  same way
- **Right-click a clip** for Separate audio, Split at playhead, Copy to a new track and Delete clip, in a menu
  drawn in the app's own style (the right-click menu on text boxes now matches it too).
  **Separate audio** puts that clip's sound on an audio track, so it can be moved, trimmed or deleted apart
  from the picture (the Separate audio button in the panel does every clip). Clips can be dragged between
  tracks of the same kind
- Crop to 16:9, 9:16, 1:1 or 4:5 (drag the box to choose what's kept), rotate and flip
- Speed from 0.25× to 2× (sound keeps its pitch), volume up to 200%, mute, fade in and fade out
- Brightness, contrast and colour
- **Play / Pause** (Space) plays the timeline right in the editor, with gaps, added audio and every edit. The
  playhead follows along; click or drag the timeline to jump to any part, even while it plays
- Export as MP4, WEBM, GIF or MP3 with an estimated size. Exports run in the Queue with progress and Cancel
- Trim-only exports that start on a keyframe save in seconds at full quality
- Undo (Ctrl+Z) for every change. The original file is never changed: edits are saved as a new file next to it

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
- Settings → Download engine shows whether everything is ready, with a one-click update
- Settings grouped into sections, including a plain-language Privacy summary

**Installation**
- One-click `Install.bat` that installs any missing components for you (asks first)
- Desktop and Start menu shortcuts, an entry in Settings → Apps and an uninstaller
- Sharp app icon in the title bar and on the taskbar, with taskbar pinning
- Works with Windows' strictest app-security setting turned on
- Settings and history kept in `%LOCALAPPDATA%\YT Downloader`
