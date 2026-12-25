"""Speed limit, watched lists and batch conversion: the parts that need no window."""
import os
import threading
import time

import editor_engine


# ------------------------------------------------------------------- speed limit
class Throttle:
    """One speed limit shared by every running download. It can be changed while they run."""

    def __init__(self):
        self.rate = 0  # bytes per second; 0 = no limit
        self._lock = threading.Lock()
        self._next = 0.0  # when the bytes received so far are "paid for"
        self._seen = {}  # download key -> bytes counted so far

    def set_kb(self, kb):
        try:
            self.rate = max(int(kb), 0) * 1024
        except (TypeError, ValueError):
            self.rate = 0

    def feed(self, key, total, stop=lambda: False):
        """Call with the bytes downloaded so far; sleeps as long as needed to stay under the limit."""
        with self._lock:
            last = self._seen.get(key)
            self._seen[key] = total
            if not self.rate or last is None or total <= last:  # (first call of a resumed file costs nothing)
                return
            now = time.monotonic()
            self._next = max(self._next, now - 0.5) + (total - last) / self.rate
            until = self._next
        while not stop() and self.rate:
            left = until - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 0.2))


# ------------------------------------------------------------------- watched lists
def watch_url(url):
    """A YouTube channel's front page lists its tabs, not its videos: point at the Videos tab."""
    bare = url.split("?")[0].rstrip("/")
    low = bare.lower()
    if "youtube.com/" in low:
        parts = low.split("youtube.com/", 1)[1].split("/")
        if (len(parts) == 1 and parts[0].startswith("@")) or (len(parts) == 2 and parts[0] in ("channel", "c", "user")):
            return bare + "/videos"
    return url


def list_entries(yt_dlp, url, cookies="None"):
    """(title, [{id, url, title, thumb}]) of a playlist or channel, without downloading anything."""
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "skip_download": True}
    if cookies != "None":
        opts["cookiesfrombrowser"] = (cookies.lower(),)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(watch_url(url), download=False)
    if not info or info.get("_type") != "playlist":
        raise ValueError("That link isn't a playlist or a channel.")
    out = []
    for e in info.get("entries") or []:
        if not e:
            continue
        link = e.get("url") or e.get("webpage_url")
        ident = str(e.get("id") or link or "")
        if not ident or not link or e.get("title") in ("[Private video]", "[Deleted video]"):
            continue
        thumbs = e.get("thumbnails") or []
        out.append({"id": ident, "url": link, "title": e.get("title") or link,
                    "thumb": thumbs[-1].get("url") if thumbs else None})
    return info.get("title") or url, out


# ------------------------------------------------------------------- batch convert
CONVERT_FORMATS = ["MP4", "MKV", "MP3", "M4A", "WAV"]
CONVERT_SIZES = ["Keep quality", "Smaller file", "720p", "480p"]


def convert_output(path, fmt, folder=None, taken=()):
    folder = folder or os.path.dirname(path)
    stem = os.path.splitext(os.path.basename(path))[0]
    ext = fmt.lower()
    out = os.path.join(folder, f"{stem} (converted).{ext}")
    n = 2
    while os.path.exists(out) or out in taken:
        out = os.path.join(folder, f"{stem} (converted {n}).{ext}")
        n += 1
    return out


def convert_command(path, fmt, size, out):
    """(ffmpeg command, length in seconds). Raises ValueError when the file can't become that format."""
    info = editor_engine.probe(path)
    cmd = [editor_engine.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostats", "-y",
           "-progress", "pipe:1", "-i", path]
    if fmt in ("MP3", "M4A", "WAV"):
        if not info["has_audio"]:
            raise ValueError("This file has no sound.")
        cmd += ["-vn", "-map", "0:a:0"]
        small = size != "Keep quality"
        if fmt == "MP3":
            cmd += ["-c:a", "libmp3lame", "-b:a", "128k" if small else "192k"]
        elif fmt == "M4A":
            cmd += ["-c:a", "aac", "-b:a", "128k" if small else "192k"]
        else:
            cmd += ["-c:a", "pcm_s16le"]
    else:
        if not info["has_video"]:
            raise ValueError("This file has no picture. Choose MP3, M4A or WAV.")
        cmd += ["-map", "0:V:0", "-map", "0:a?"]
        # "Keep quality" copies the streams when the new container can hold them: instant and lossless
        copy_ok = size == "Keep quality" and (
            fmt == "MKV" or (info["vcodec"] in ("h264", "hevc", "av1") and info["acodec"] in (None, "aac", "mp3")))
        if copy_ok:
            cmd += ["-c", "copy"]
        else:
            height = {"720p": 720, "480p": 480}.get(size)
            vf = (f"scale='if(gt(iw,ih),-2,min({height},iw))':'if(gt(iw,ih),min({height},ih),-2)'"
                  if height else "scale=trunc(iw/2)*2:trunc(ih/2)*2")
            cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "medium" if size == "Smaller file" else "veryfast",
                    "-crf", {"Keep quality": "20", "Smaller file": "28"}.get(size, "23"),
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k" if size == "Keep quality" else "128k"]
        if fmt == "MP4":
            cmd += ["-movflags", "+faststart"]
    cmd.append(out)
    return cmd, info["duration"]
