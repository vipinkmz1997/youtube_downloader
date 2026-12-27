"""
Clipcub — save videos and music from about 1,600 websites, and edit them.

Features: link preview with thumbnail, real quality list with size estimates,
playlist picker, audio extraction (MP3/M4A/OPUS/FLAC/WAV), subtitles,
a video editor (trim, cut, crop, rotate, speed, sound, look, export),
thumbnail + metadata embedding, SponsorBlock, trimming, a download queue with
parallel downloads, history, clipboard detection, batch links, themes and more.

Only download videos you own or have permission to download.
"""

__version__ = "4.0.0"

import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from concurrent.futures import ThreadPoolExecutor
import urllib.request
import webbrowser
from datetime import datetime
from tkinter import filedialog, messagebox

# ------------------------------------------------------------------- paths
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # folder holding src/ and assets/
ICON_FILE = os.path.join(PROJECT_DIR, "assets", "icon.ico")
# settings, history and unfinished downloads live in the user's profile, not next to the app
_LOCAL = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
DATA_DIR = os.path.join(_LOCAL, "Clipcub")
# The app used to be called "YT Downloader": carry its settings, history and queue over once.
_OLD_DATA = os.path.join(_LOCAL, "YT Downloader")
if not os.path.exists(DATA_DIR) and os.path.isdir(_OLD_DATA):
    try:
        os.replace(_OLD_DATA, DATA_DIR)
    except OSError:
        pass

try:
    import customtkinter as ctk
    from PIL import Image, ImageDraw, ImageFilter, ImageTk
    import importlib.util
    if importlib.util.find_spec("yt_dlp") is None:
        raise ImportError("No module named 'yt_dlp'")
except ImportError as exc:  # friendly message when launched by double-click
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror("Missing packages",
                         f"{exc}\n\nOpen a terminal in the app folder and run:\n"
                         "python -m pip install -U -r requirements.txt")
    sys.exit(1)

# The default "font_shapes" corners leave a jagged notch on the right edge of buttons at
# fractional display scaling (125%, 150%). Circle-based corners draw cleanly at every scale.
try:
    from customtkinter.windows.widgets.core_rendering import DrawEngine
    DrawEngine.preferred_drawing_method = "circle_shapes"
except ImportError:
    pass

try:  # drag and drop of files from Explorer (optional: the app works without it)
    from tkinterdnd2 import DND_FILES, TkinterDnD
    _DND_BASE = (TkinterDnD.DnDWrapper,)
except ImportError:
    DND_FILES, TkinterDnD, _DND_BASE = None, None, ()

VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".wmv", ".flv", ".ts", ".mpg", ".mpeg", ".3gp"}
SOUND_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".opus", ".ogg", ".wma"}
SUB_EXTS = {".srt", ".vtt", ".ass", ".ssa"}


def file_kind(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == editor_engine.PROJECT_EXT:
        return "project"
    return "video" if ext in VIDEO_EXTS else "sound" if ext in SOUND_EXTS else "subs" if ext in SUB_EXTS else "other"


# ----------------------------------------------------------------- constants
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
QUEUE_FILE = os.path.join(DATA_DIR, "unfinished.json")
WATCH_FILE = os.path.join(DATA_DIR, "watching.json")


def _locate_ffmpeg():
    """Find ffmpeg even when this process started before it was installed (a new PATH only reaches
    programs started afterwards): look in the saved PATH and in winget's folders, and add its folder
    to our PATH so yt-dlp can use it."""
    if shutil.which("ffmpeg"):
        return True
    dirs = []
    if sys.platform == "win32":
        import glob
        import winreg
        for root, key in ((winreg.HKEY_CURRENT_USER, "Environment"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
            try:
                with winreg.OpenKey(root, key) as k:
                    dirs += os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]).split(os.pathsep)
            except OSError:
                pass
        winget = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet")
        dirs.append(os.path.join(winget, "Links"))
        dirs += glob.glob(os.path.join(winget, "Packages", "Gyan.FFmpeg*", "*", "bin"))
    for d in dirs:
        if d and os.path.isfile(os.path.join(d, "ffmpeg.exe")):
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            return True
    return False


HAS_FFMPEG = _locate_ffmpeg()
import bridge  # noqa: E402
import editor_engine  # noqa: E402  (needs ffmpeg on PATH, set just above)
import fastdl  # noqa: E402
import extras  # noqa: E402
import extras_ui  # noqa: E402


def _migrate_old_data():
    old = os.path.join(PROJECT_DIR, "data")
    if not os.path.isdir(old) or os.path.exists(SETTINGS_FILE):
        return
    os.makedirs(DATA_DIR, exist_ok=True)
    for name in ("settings.json", "history.json", "unfinished.json"):
        if os.path.isfile(os.path.join(old, name)):
            shutil.copy2(os.path.join(old, name), os.path.join(DATA_DIR, name))
# yt-dlp takes a moment to load, so it is loaded in the background after the window appears (or on first use)
yt_dlp = None
_YTDLP_LOCK = threading.Lock()


def _ytdlp():
    global yt_dlp
    if yt_dlp is None:
        with _YTDLP_LOCK:
            if yt_dlp is None:
                import importlib
                mod = importlib.import_module("yt_dlp")
                importlib.import_module("yt_dlp.utils")
                yt_dlp = mod
    return yt_dlp


def download_range_func(*a, **k):
    return _ytdlp().utils.download_range_func(*a, **k)


def parse_duration(*a, **k):
    return _ytdlp().utils.parse_duration(*a, **k)


def sanitize_filename(*a, **k):
    return _ytdlp().utils.sanitize_filename(*a, **k)


def count_sites():
    """Number of websites yt-dlp can download from (excluding the generic fallback)."""
    try:
        return sum(1 for ie in _ytdlp().extractor.gen_extractor_classes()
                   if ie.ie_key() != "Generic" and getattr(ie, "_WORKING", True))
    except Exception:  # noqa: BLE001
        return 0


SITE_COUNT = 1800  # replaced by the real number, remembered from the last run


def ytdlp_version():
    if yt_dlp is not None:
        return yt_dlp.version.__version__
    try:
        import importlib.metadata
        return importlib.metadata.version("yt-dlp")
    except Exception:  # noqa: BLE001
        return "?"
PROJECT_URL = "https://github.com/vipinkmz1997/youtube_downloader"
SUPPORTED_LIST_URL = "https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md"

DEFAULT_SETTINGS = {
    "folder": os.path.join(os.path.expanduser("~"), "Downloads", "Clipcub"),
    "appearance": "Dark",
    "max_concurrent": "2",
    "speed_limit_kb": "0",
    "watch_hours": "6",
    "connections": "8",
    "browser_link": False,
    "template": "Title",
    "cookies_browser": "None",
    "clipboard_watch": True,
    "auto_fetch": True,
    "sound": True,
    "open_when_done": False,
    # last-used download options
    "kind": "Video",
    "quality": "Best",
    "container": "MP4",
    "audio_format": "MP3",
    "audio_bitrate": "192",
    "subs": False,
    "sub_lang": "en",
    "embed_thumb": True,
    "metadata": True,
    "sponsorblock": False,
}

TEMPLATES = {
    "Title": "%(title)s.%(ext)s",
    "Title [id]": "%(title)s [%(id)s].%(ext)s",
    "Channel - Title": "%(uploader)s - %(title)s.%(ext)s",
    "Date - Title": "%(upload_date>%Y-%m-%d)s - %(title)s.%(ext)s",
}
STANDARD_P = [2160, 1440, 1080, 720, 480, 360, 240, 144]
AUDIO_FORMATS = ["MP3", "M4A", "OPUS", "FLAC", "WAV"]
BITRATES = ["128", "192", "256", "320"]
CONTAINERS = ["MP4", "MKV", "WEBM"]
BROWSERS = ["None", "Chrome", "Edge", "Firefox", "Brave", "Opera", "Vivaldi"]
SPONSOR_CATS = ["sponsor", "selfpromo", "interaction"]

PP_NAMES = {
    "Merger": "Merging video and audio",
    "ExtractAudio": "Converting audio",
    "EmbedSubtitle": "Embedding subtitles",
    "Metadata": "Writing metadata",
    "EmbedThumbnail": "Embedding thumbnail",
    "ThumbnailsConvertor": "Preparing thumbnail",
    "ModifyChapters": "Removing sponsor segments",
    "SponsorBlock": "Fetching SponsorBlock data",
    "MoveFiles": "Finishing up",
}

YT_RE = re.compile(r"(https?://)?(www\.|m\.|music\.)?(youtube\.com/(watch\?|shorts/|playlist\?|live/|embed/)"
                   r"|youtu\.be/)\S+", re.I)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

# design tokens: (light, dark)
# "Aurora": a calm deep-space canvas lit by two lights. Cyan marks where you are and what's selected (navigation,
# focus, selection, progress, the playhead); violet marks the one main action on each screen. Teal marks sound,
# amber marks subtitles, so each colour means one thing everywhere. The light theme is the same sky at dawn:
# a pale lavender-white canvas, white cards, deep indigo ink, the same two lights deepened for contrast.
BG = ("#F3F4FB", "#070A14")
CARD = ("#FFFFFF", "#0E1426")
RAISED = ("#FFFFFF", "#111729")
BORDER = ("#E4E6F3", "#19213B")
BORDER_STRONG = ("#CDD1E6", "#2A3560")
INPUT = ("#F1F2FA", "#131A30")
INPUT_BORDER = ("#DCDFEF", "#222B4A")
HOVER = ("#E9EBF8", "#1A2240")
TRACK = ("#E3E5F3", "#1C2442")
SWITCH_OFF = ("#E3E5F3", "#1C2442")
SEG_BG = ("#ECEDF8", "#131A30")
SEG_SEL = ("#D5F5FB", "#173A4C")
SEG_TEXT = ("#0E6A80", "#7EEBFA")
SCROLL = ("#D3D6EA", "#252E50")
TEXT = ("#12153A", "#EEF2FF")
TEXT2 = ("#2F3462", "#C3CAE6")
MUTED = ("#585E86", "#8A93B5")
FAINT = ("#767C9F", "#6E7899")
ACCENT = ("#06B6D4", "#22D3EE")  # cyan: selection, focus, progress, playhead
ACCENT_HOVER = ("#0EA5C4", "#4FE0F5")
ACCENT_SOFT = ("#DDF7FC", "#10293A")
ACCENT_SOFT_HOVER = ("#CBF1F9", "#15354A")
ACCENT_TEXT = ("#0E6A80", "#67E8F9")
ACCENT_LINE = ("#0891B2", "#22D3EE")  # cyan strokes drawn on light or dark surfaces
ON_ACCENT = ("#032B33", "#03222A")
VIOLET = ("#7C3AED", "#A78BFA")  # violet: the main action on each screen
VIOLET_HOVER = ("#6D28D9", "#B9A3FC")
VIOLET_SOFT = ("#F0EBFF", "#1E1A40")
VIOLET_SOFT_HOVER = ("#E6DEFF", "#28224F")
VIOLET_TEXT = ("#6232D0", "#C4B5FD")
ON_VIOLET = ("#FFFFFF", "#1A0F3D")
GREEN = ("#047857", "#34D399")
GREEN_SOFT = ("#E2F6EE", "#0D2A26")
RED = ("#D61F45", "#FB7185")
RED_SOFT = ("#FDE8EE", "#2E1424")
AMBER = ("#A84E06", "#FBBF24")
AMBER_SOFT = ("#FDF1DF", "#2B2216")
AUDIO = ("#0D9488", "#2DD4BF")
AUDIO_SOFT = ("#DDF4F1", "#0C2A2E")
AUDIO_TEXT = ("#0F6B64", "#5EEAD4")
POPUP = ("#FFFFFF", "#111830")
CAPSULE = ("#FFFFFF", "#0F1529")
OPEN_EDGE = ("#A5E8F3", "#1E5A6B")  # the rim of an open tool section: a quiet line of cyan light
TOAST_BG = ("#141838", "#EEF2FF")
TOAST_FG = ("#FFFFFF", "#0E1230")
TIP_BG = ("#141838", "#1B2340")
STAGE = ("#0B0F1E", "#04060D")
STAGE_BORDER = ("#0B0F1E", "#151C33")
PLAYHEAD = ("#0891B2", "#22D3EE")
PREVIEW_BG = "#04060D"
# the two aurora lights as RGB, per theme (light, dark)
GLOW_CYAN = ((34, 211, 238), (34, 211, 238))
GLOW_VIOLET = ((167, 139, 250), (139, 92, 246))
_ARROW_FONTS = {}
ICON_FONT = None  # "Segoe Fluent Icons" (Windows 11) or "Segoe MDL2 Assets" (Windows 10), when present


def _style_widgets():
    """Small changes to CustomTkinter's drawing so its controls match the app:
    a thin, tinted chevron on dropdowns, and the chosen segment of a segmented control in the selection colour."""
    try:
        from customtkinter.windows.widgets.core_rendering import DrawEngine as DE
        from customtkinter import CTkOptionMenu, CTkSegmentedButton
    except ImportError:
        return

    def draw_dropdown_arrow(self, x, y, size):
        x, y = round(x), round(y)
        new = not self._canvas.find_withtag("dropdown_arrow")
        if ICON_FONT:
            px = -max(10, round(size * 0.95))
            font = _ARROW_FONTS.get(px)
            if font is None:  # one font object per size, shared by every dropdown
                font = _ARROW_FONTS[px] = tkfont.Font(family=ICON_FONT, size=px)
            if new:  # (created with its font, so Windows never hunts other fonts for the glyph)
                self._canvas.create_text(0, 0, text="\ue70d", tags="dropdown_arrow", anchor="center", font=font)
                self._canvas.tag_raise("dropdown_arrow")
            else:
                self._canvas.itemconfigure("dropdown_arrow", font=font)
            self._canvas.coords("dropdown_arrow", x, y + 1)
        else:
            if new:
                self._canvas.create_line(0, 0, 0, 0, tags="dropdown_arrow", joinstyle="round", capstyle="round")
                self._canvas.tag_raise("dropdown_arrow")
            s = size * 0.36
            self._canvas.itemconfigure("dropdown_arrow", width=max(1.5, size / 7))
            self._canvas.coords("dropdown_arrow", x - s, y - s / 2, x, y + s / 2, x + s, y - s / 2)
        return new

    DE.draw_dropdown_arrow = draw_dropdown_arrow
    base_draw = CTkOptionMenu._draw

    def option_draw(self, no_color_updates=False):
        base_draw(self, no_color_updates)
        col = FAINT if self._state == "disabled" else MUTED
        self._canvas.itemconfig("dropdown_arrow", fill=self._apply_appearance_mode(col))
        smooth_face(self)

    def smooth_face(self, hot=False):
        """CustomTkinter builds the box from two halves that don't quite line up, with stepped corners.
        Cover both with one smooth shape, with a quiet cyan rim under the mouse."""
        W, H = (round(self._apply_widget_scaling(v)) for v in (self._current_width, self._current_height))
        if W < 4 or H < 4:
            return

        def rgb(colour):
            return tuple(v // 257 for v in self.winfo_rgb(self._apply_appearance_mode(colour)))

        outer, fill = rgb(self._bg_color), rgb(self._fg_color)
        radius = round(self._apply_widget_scaling(self._corner_radius))
        rim = _rgb(ACCENT_LINE[_dark()]) if hot else None

        def make():
            img = Image.new("RGB", (W * 4, H * 4), outer)
            ImageDraw.Draw(img).rounded_rectangle(
                (0, 0, W * 4 - 1, H * 4 - 1), radius * 4, fill=fill,
                outline=_mix(fill, rim, 0.6) if rim else None, width=5)
            return ImageTk.PhotoImage(img.resize((W, H), Image.LANCZOS))

        self._face_image = _cached(("dropdown", W, H, radius, outer, fill, rim), make)
        self._canvas.delete("smooth_face")
        self._canvas.create_image(0, 0, image=self._face_image, anchor="nw", tags="smooth_face")
        if self._canvas.find_withtag("dropdown_arrow"):
            self._canvas.tag_raise("dropdown_arrow")

    CTkOptionMenu._draw = option_draw
    CTkOptionMenu._on_enter = lambda self, event=0: self._state != "disabled" and smooth_face(self, True)
    CTkOptionMenu._on_leave = lambda self, event=0: smooth_face(self)

    from customtkinter import CTkScrollbar
    base_set, base_bar_draw = CTkScrollbar.set, CTkScrollbar._draw

    def show_thumb(self):
        """No handle when there is nothing to scroll."""
        needed = self._start_value > 0.001 or self._end_value < 0.999
        self._canvas.itemconfigure("scrollbar_parts", state="normal" if needed else "hidden")

    def bar_set(self, start_value, end_value):
        base_set(self, start_value, end_value)
        show_thumb(self)

    def bar_draw(self, no_color_updates=False):
        base_bar_draw(self, no_color_updates)
        show_thumb(self)

    CTkScrollbar.set, CTkScrollbar._draw = bar_set, bar_draw

    def unselect(self, value):
        if value in self._buttons_dict:
            self._buttons_dict[value].configure(fg_color=self._sb_unselected_color,
                                                hover_color=self._sb_unselected_hover_color, text_color=MUTED)

    def select(self, value):
        if self._current_value is not None and self._current_value != "":
            unselect(self, self._current_value)
        self._current_value = value
        self._buttons_dict[value].configure(fg_color=self._sb_selected_color,
                                            hover_color=self._sb_selected_hover_color, text_color=SEG_TEXT)

    CTkSegmentedButton._unselect_button_by_value = unselect
    CTkSegmentedButton._select_button_by_value = select
    base_create = CTkSegmentedButton._create_button

    def create(self, index, value):
        b = base_create(self, index, value)
        # glyph-based corners: the ends of the control round off cleanly at 125% and 150% scaling
        for w in (self, b):
            if w._draw_engine.preferred_drawing_method != "font_shapes":
                w._draw_engine.preferred_drawing_method = "font_shapes"
                w._draw()
        b.configure(text_color=MUTED)
        return b

    CTkSegmentedButton._create_button = create


_style_widgets()


# ------------------------------------------------------------------- helpers
def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def fmt_bytes(n):
    if not n:
        return "?"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def fmt_duration(s):
    if s is None:
        return ""
    s = int(s)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_clock(s, tenths=True):
    """0:07.5 / 1:02:03.4 style time for the editor."""
    s = max(float(s or 0), 0.0)
    if not tenths:
        s = round(s)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    secs = f"{sec:04.1f}" if tenths else f"{int(sec):02d}"
    return f"{int(h)}:{int(m):02d}:{secs}" if h else f"{int(m)}:{secs}"


def fmt_date(d):
    return f"{d[:4]}-{d[4:6]}-{d[6:]}" if d and len(d) == 8 else ""


def shorten(text, n):
    text = text or ""
    return text if len(text) <= n else text[: n - 1] + "…"


SIGN_IN_NEEDED = ("YouTube wants you to sign in. Under Settings → Sign-in, choose the browser you use "
                  "for YouTube, then try again.")


COOKIES_UNREADABLE = ("Couldn't read your browser's sign-in. Windows often blocks this for Chrome and Edge. "
                      "Sign in to YouTube in Firefox and choose Firefox under Settings → Sign-in, or set it "
                      "to None.")


def clean_err(e):
    msg = ANSI_RE.sub("", str(e)).strip()
    if "not a bot" in msg:
        return SIGN_IN_NEEDED
    if re.search(r"(?i)cookie database|decrypt with DPAPI|cookies database", msg):
        return COOKIES_UNREADABLE
    msg = re.sub(r"^ERROR:\s*", "", msg)
    msg = re.sub(r"^\[[^\]]+\]\s*[\w-]+:\s*", "", msg)
    return shorten(msg, 300) or e.__class__.__name__


def is_link(text):
    """True for a web address; anything else typed in the link box is a search."""
    text = text.strip()
    return bool(re.match(r"(?i)^([a-z][a-z0-9+.-]*://|www\.)\S+$", text)
                or re.match(r"(?i)^[\w-]+(\.[\w-]+)*\.[a-z]{2,}(:\d+)?/\S*$", text))


def fmt_views(n):
    if n is None:
        return ""
    for size, mark in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= size:
            return f"{n / size:.1f}".rstrip("0").rstrip(".") + f"{mark} views"
    return f"{n} view" + ("" if n == 1 else "s")


def fmt_age(timestamp, now=None):
    """How long ago, as search results give it: the site only says roughly."""
    if not timestamp:
        return ""
    seconds = max(0, (now or time.time()) - timestamp)
    for size, name in ((31536000, "year"), (2592000, "month"), (604800, "week"), (86400, "day"), (3600, "hour")):
        if seconds >= size:
            n = int(seconds // size)
            return f"{n} {name}{'' if n == 1 else 's'} ago"
    return "just now"


def load_image(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return Image.open(io.BytesIO(r.read())).convert("RGB")


def short_side(f):
    w, h = f.get("width"), f.get("height")
    return min(w, h) if w and h else h


def quality_options(info):
    """Return [(label, p or None)] with size estimates for a single video."""
    fmts = info.get("formats") or []
    size = lambda f: f.get("filesize") or f.get("filesize_approx") or 0
    vids = [f for f in fmts if f.get("vcodec") not in (None, "none") and short_side(f)]
    auds = [f for f in fmts if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    best_audio = max((size(f) for f in auds), default=0)
    ps = sorted({short_side(f) for f in vids}, reverse=True)
    opts = []
    for p in ps:
        vs = max((size(f) for f in vids if short_side(f) == p), default=0)
        est = f"  ·  ~{fmt_bytes(vs + best_audio)}" if vs else ""
        opts.append((f"{p}p{est}", p))
    if opts:
        opts.insert(0, ("Best" + opts[0][0][len(f"{ps[0]}p"):], None))
    else:
        opts = [("Best", None)]
    return opts, best_audio


def open_path(path):
    try:
        os.startfile(path)
    except Exception as e:
        messagebox.showerror("Can't open", str(e))


def reveal(path):
    if path and os.path.exists(path):
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
    else:
        folder = os.path.dirname(path) if path else ""
        if folder and os.path.isdir(folder):
            os.startfile(folder)


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------------- icons
# Icons are drawn with Pillow instead of using emoji/symbol characters, which
# many Windows fonts can't display (they show up as "?").
def _draw_icon(name, rgba, px):
    S = 4 * px  # supersample for smooth edges
    mask = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(mask)
    k = S / 100.0

    def P(*pts):
        return [(x * k, y * k) for x, y in pts]

    def line(pts, w):
        d.line(P(*pts), fill=255, width=int(w * k), joint="curve")
        for x, y in pts:  # round caps
            r = w * k / 2
            d.ellipse((x * k - r, y * k - r, x * k + r, y * k + r), fill=255)

    if name == "download":
        line([(50, 10), (50, 60)], 10)
        line([(28, 40), (50, 62), (72, 40)], 10)
        line([(14, 68), (14, 86), (86, 86), (86, 68)], 10)
    elif name == "queue":
        for y in (22, 50, 78):
            line([(36, y), (88, y)], 10)
            d.ellipse(P((8, y - 7), (22, y + 7)), fill=255)
    elif name == "history":
        d.ellipse(P((8, 8), (92, 92)), outline=255, width=int(9 * k))
        line([(50, 50), (50, 26)], 9)
        line([(50, 50), (67, 61)], 9)
    elif name == "settings":
        import math
        for i in range(8):
            a = math.radians(i * 45)
            line([(50, 50), (50 + 40 * math.cos(a), 50 + 40 * math.sin(a))], 16)
        d.ellipse(P((17, 17), (83, 83)), fill=255)
        d.ellipse(P((37, 37), (63, 63)), fill=0)
    elif name == "pause":
        d.rounded_rectangle(P((20, 14), (40, 86)), radius=4 * k, fill=255)
        d.rounded_rectangle(P((60, 14), (80, 86)), radius=4 * k, fill=255)
    elif name == "play":
        d.polygon(P((26, 12), (86, 50), (26, 88)), fill=255)
    elif name == "stop":
        d.rounded_rectangle(P((20, 20), (80, 80)), radius=6 * k, fill=255)
    elif name == "search":
        d.ellipse(P((10, 10), (66, 66)), outline=255, width=int(10 * k))
        line([(60, 60), (86, 86)], 13)
    elif name == "folder":
        d.polygon(P((8, 16), (40, 16), (50, 28), (8, 28)), fill=255)
        d.rounded_rectangle(P((8, 26), (92, 84)), radius=6 * k, fill=255)
    elif name == "retry":
        d.arc(P((16, 16), (84, 84)), start=60, end=360, fill=255, width=int(10 * k))
        d.polygon(P((70, 44), (98, 44), (84, 64)), fill=255)
    elif name in ("close", "cross"):
        line([(22, 22), (78, 78)], 11)
        line([(78, 22), (22, 78)], 11)
    elif name == "check":
        line([(14, 52), (38, 76), (86, 24)], 12)
    elif name == "globe":
        d.ellipse(P((8, 8), (92, 92)), outline=255, width=int(8 * k))
        d.ellipse(P((32, 8), (68, 92)), outline=255, width=int(7 * k))
        line([(10, 50), (90, 50)], 7)
    elif name == "link":
        d.rounded_rectangle(P((6, 34), (58, 66)), radius=16 * k, outline=255, width=int(9 * k))
        d.rounded_rectangle(P((42, 34), (94, 66)), radius=16 * k, outline=255, width=int(9 * k))
    elif name == "batch":
        for y in (18, 42, 66):
            d.rounded_rectangle(P((10, y), (90, y + 16)), radius=4 * k, fill=255)
    elif name == "paste":
        d.rounded_rectangle(P((16, 14), (84, 92)), radius=8 * k, outline=255, width=int(9 * k))
        d.rounded_rectangle(P((34, 6), (66, 24)), radius=4 * k, fill=255)
    elif name == "video":
        d.rounded_rectangle(P((8, 18), (92, 82)), radius=12 * k, outline=255, width=int(8 * k))
        d.polygon(P((42, 35), (66, 50), (42, 65)), fill=255)
    elif name == "music":
        line([(36, 72), (36, 20)], 9)
        line([(80, 64), (80, 12)], 9)
        line([(36, 20), (80, 12)], 11)
        d.ellipse(P((14, 60), (40, 84)), fill=255)
        d.ellipse(P((58, 52), (84, 76)), fill=255)
    elif name == "scissors":
        d.ellipse(P((8, 62), (38, 92)), outline=255, width=int(9 * k))
        d.ellipse(P((62, 62), (92, 92)), outline=255, width=int(9 * k))
        line([(32, 66), (78, 8)], 9)
        line([(68, 66), (22, 8)], 9)
    elif name == "split":
        line([(50, 8), (50, 92)], 9)
        d.polygon(P((38, 34), (38, 66), (14, 50)), fill=255)
        d.polygon(P((62, 34), (62, 66), (86, 50)), fill=255)
    elif name == "undo":
        d.arc(P((22, 26), (90, 94)), start=200, end=450, fill=255, width=int(10 * k))
        d.polygon(P((6, 44), (40, 24), (40, 64)), fill=255)
    elif name == "redo":
        d.arc(P((10, 26), (78, 94)), start=90, end=340, fill=255, width=int(10 * k))
        d.polygon(P((94, 44), (60, 24), (60, 64)), fill=255)
    elif name in ("zoom_in", "zoom_out"):
        d.ellipse(P((8, 8), (68, 68)), outline=255, width=int(9 * k))
        line([(62, 62), (90, 90)], 12)
        line([(24, 38), (52, 38)], 8)
        if name == "zoom_in":
            line([(38, 24), (38, 52)], 8)
    elif name == "save":
        d.rounded_rectangle(P((10, 10), (90, 90)), radius=int(12 * k), outline=255, width=int(9 * k))
        d.rectangle(P((30, 10), (66, 34)), fill=255)
        d.rounded_rectangle(P((28, 56), (72, 90)), radius=int(4 * k), outline=255, width=int(8 * k))
    elif name == "image":
        d.rounded_rectangle(P((6, 14), (94, 86)), radius=int(12 * k), outline=255, width=int(9 * k))
        d.polygon(P((16, 78), (40, 46), (58, 66), (68, 56), (86, 78)), fill=255)
        d.ellipse(P((60, 24), (76, 40)), fill=255)
    elif name == "transition":
        d.polygon(P((8, 16), (50, 50), (8, 84)), fill=255)
        d.polygon(P((92, 16), (50, 50), (92, 84)), fill=255)
    elif name == "text":
        line([(14, 16), (86, 16)], 12)
        line([(50, 16), (50, 88)], 12)
    elif name == "rotate":
        d.arc(P((12, 16), (84, 88)), start=120, end=400, fill=255, width=int(10 * k))
        d.polygon(P((62, 4), (94, 26), (60, 44)), fill=255)
    elif name == "flip":
        line([(50, 6), (50, 94)], 6)
        d.polygon(P((40, 20), (40, 80), (6, 80)), fill=255)
        d.polygon(P((60, 20), (60, 80), (94, 80)), outline=255, width=int(7 * k))
    elif name == "trash":
        line([(12, 22), (88, 22)], 9)
        line([(38, 20), (40, 8), (60, 8), (62, 20)], 8)
        d.polygon(P((20, 30), (80, 30), (74, 92), (26, 92)), outline=255, width=int(8 * k))
        line([(42, 44), (42, 78)], 7)
        line([(58, 44), (58, 78)], 7)
    elif name in ("speaker", "speaker_off"):
        d.polygon(P((8, 36), (28, 36), (52, 14), (52, 86), (28, 64), (8, 64)), fill=255)
        if name == "speaker":
            d.arc(P((44, 28), (76, 72)), start=-55, end=55, fill=255, width=int(8 * k))
            d.arc(P((44, 12), (96, 88)), start=-55, end=55, fill=255, width=int(8 * k))
        else:
            line([(64, 34), (92, 66)], 9)
            line([(92, 34), (64, 66)], 9)
    elif name == "plus":
        line([(50, 14), (50, 86)], 12)
        line([(14, 50), (86, 50)], 12)
    elif name == "copy":
        d.rounded_rectangle(P((30, 30), (90, 90)), radius=9 * k, outline=255, width=int(8 * k))
        line([(14, 66), (14, 22), (22, 12), (66, 12)], 8)
    elif name == "select_all":
        d.rounded_rectangle(P((10, 10), (90, 90)), radius=10 * k, outline=255, width=int(7 * k))
        d.rounded_rectangle(P((28, 34), (72, 66)), radius=4 * k, fill=255)
    elif name == "cc":
        d.rounded_rectangle(P((6, 18), (94, 82)), radius=12 * k, outline=255, width=int(8 * k))
        line([(22, 42), (36, 42)], 8)
        line([(46, 42), (78, 42)], 8)
        line([(22, 60), (50, 60)], 8)
        line([(60, 60), (78, 60)], 8)
    elif name == "close":
        line([(22, 22), (78, 78)], 12)
        line([(78, 22), (22, 78)], 12)
    elif name == "magnet":
        d.arc(P((14, 22), (86, 94)), start=0, end=180, fill=255, width=int(20 * k))
        d.rectangle(P((14, 8), (34, 58)), fill=255)
        d.rectangle(P((66, 8), (86, 58)), fill=255)
    elif name == "sparkle":  # a four-pointed star with a small companion
        d.polygon(P((44, 6), (53, 35), (82, 44), (53, 53), (44, 82), (35, 53), (6, 44), (35, 35)), fill=255)
        d.polygon(P((80, 62), (84, 74), (96, 78), (84, 82), (80, 94), (76, 82), (64, 78), (76, 74)), fill=255)
    elif name == "shield":
        d.polygon(P((50, 6), (88, 20), (86, 52), (50, 94), (14, 52), (12, 20)), outline=255, width=int(9 * k))
        line([(32, 50), (45, 63), (69, 37)], 9)
    elif name == "key":
        d.ellipse(P((6, 30), (46, 70)), outline=255, width=int(9 * k))
        line([(44, 50), (92, 50)], 9)
        line([(76, 50), (76, 68)], 9)
        line([(90, 50), (90, 64)], 9)
    elif name == "bolt":
        d.polygon(P((58, 4), (18, 56), (46, 56), (40, 96), (82, 40), (54, 40)), fill=255)
    elif name == "info":
        d.ellipse(P((8, 8), (92, 92)), outline=255, width=int(8 * k))
        line([(50, 46), (50, 72)], 10)
        d.ellipse(P((44, 24), (56, 36)), fill=255)
    elif name == "chev_down":
        line([(18, 36), (50, 66), (82, 36)], 11)
    elif name == "chev_up":
        line([(18, 64), (50, 34), (82, 64)], 11)
    elif name == "chev_left":
        line([(64, 14), (30, 50), (64, 86)], 12)
    elif name == "chev_right":
        line([(36, 14), (70, 50), (36, 86)], 12)
    mask = mask.resize((px * 2, px * 2), Image.LANCZOS)
    img = Image.new("RGBA", mask.size, rgba)
    img.putalpha(mask)
    return img


def _hex_rgba(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) + (255,)


def _gradient(size, tl, tr, bl, br):
    """A smooth four-corner colour gradient (RGB tuples), as an RGBA image."""
    corners = Image.new("RGB", (2, 2))
    corners.putdata([tl, tr, bl, br])
    return corners.resize(size, Image.BILINEAR).convert("RGBA")


# ----------------------------------------------------------------------- logo
_CUB_LIGHT, _CUB_MID, _CUB_DARK = (252, 208, 146), (228, 158, 90), (190, 112, 58)
_CUB_SNOUT, _CUB_EAR, _CUB_INK = (255, 238, 212), (232, 146, 120), (38, 22, 34)
_CUB_TINTS = (((34, 211, 238), (99, 179, 250)), ((129, 140, 248), (167, 139, 250)), ((192, 132, 252), (240, 132, 236)))

# Geometry for each detail level, in grid units (the tile is grid x grid). Small sizes sit on whole pixels.
_CUB_LEVELS = {
    "tiny": dict(grid=16, tile_r=4, ears=((4, 4.5), (12, 4.5)), ear_r=2.6, inner_r=1.2,
                 head=(8, 9.5, 6.1, 5.4), eyes=((5, 8), (11, 8)), eye_r=1.05,
                 snout=(8, 11.6, 2.9, 2.0), nose=(7, 10.2, 9, 11.8)),
    "t20": dict(grid=20, tile_r=5, ears=((5, 5.5), (15, 5.5)), ear_r=3.2, inner_r=1.5,
                head=(10, 11.5, 7.6, 6.7), eyes=((7, 10), (13, 10)), eye_r=1.05,
                snout=(10, 13.9, 3.4, 2.4), nose=(9, 12.4, 11, 14.0)),
    "small": dict(grid=24, tile_r=5.5, ears=((6, 6), (18, 6)), ear_r=3.5, inner_r=1.7,
                  head=(12, 11, 8.5, 7.3), eyes=((8, 10), (16, 10)), eye_r=1.2,
                  snout=(12, 13.7, 3.6, 2.5), nose=(10.9, 12.4, 13.1, 13.9),
                  strip=(2.5, 18.5, 21.5, 22.5, 0, 2, False), paws=((7, 19, 2.1), (17, 19, 2.1))),
    "mid": dict(grid=32, tile_r=7.2, ears=((8, 7.5), (24, 7.5)), ear_r=4.6, inner_r=2.4,
                head=(16, 13.8, 11, 9.3), eyes=((11, 13), (21, 13)), eye_r=1.6, catch=True,
                snout=(16, 17.6, 4.5, 3.3), nose=(14.5, 15.6, 17.5, 17.6),
                strip=(3, 23.5, 29, 29.5, 0, 2, True), paws=((9.5, 24, 2.7), (22.5, 24, 2.7))),
    "full": dict(grid=100, tile_r=22.5, ears=((28.5, 21.5), (71.5, 21.5)), ear_r=9.6, inner_r=5.4,
                 head=(50, 42.5, 26.5, 23.5), eyes=((40.5, 42), (59.5, 42)), eye_r=3.2, catch=True,
                 snout=(50, 52.6, 10.2, 7.2), nose=(46.8, 48.6, 53.2, 52.6), smile=True, blush=True,
                 body=(50, 95, 27, 24), strip=(14, 66, 86, 86, -4, 3, True),
                 paws=((30.5, 68.6, 6.9), (69.5, 66.2, 6.9)), shade=True, rim=True, sparkle=True),
}


def _cub_level(px):
    return "full" if px >= 44 else "mid" if px >= 28 else "small" if px >= 22 else "t20" if px >= 19 else "tiny"


def _cub_mask(S):
    return Image.new("L", (S, S), 0)


def _cub_paint(img, mask, src, alpha=255):
    from PIL import ImageChops
    if alpha != 255:
        mask = mask.point(lambda v: v * alpha // 255)
    if isinstance(src, tuple):
        layer = Image.new("RGBA", img.size, src + (255,))
        layer.putalpha(mask)
    else:
        layer = src.copy()
        layer.putalpha(ImageChops.multiply(layer.getchannel("A"), mask))
    img.alpha_composite(layer)


def _cub_radial(S, inner, outer, cx, cy, r):
    """inner colour at (cx, cy) easing to outer colour at radius r."""
    g = Image.radial_gradient("L").resize((max(2, int(2 * r)),) * 2, Image.BILINEAR)
    m = Image.new("L", (S, S), 255)
    m.paste(g, (int(cx - r), int(cy - r)))
    return Image.composite(Image.new("RGBA", (S, S), outer + (255,)), Image.new("RGBA", (S, S), inner + (255,)), m)


def _cub_vgrad(S, top, bottom):
    return Image.composite(Image.new("RGBA", (S, S), bottom + (255,)), Image.new("RGBA", (S, S), top + (255,)),
                           Image.linear_gradient("L").resize((S, S), Image.BILINEAR))


def _cub_hgrad(S, left, right):
    return Image.composite(Image.new("RGBA", (S, S), right + (255,)), Image.new("RGBA", (S, S), left + (255,)),
                           Image.linear_gradient("L").rotate(90).resize(
                               (S, S), Image.BILINEAR))


def draw_cub(px, level=None, ss=8):
    """The Clipcub mascot icon at px pixels: a bear cub hugging a film strip on an aurora tile. Drawn at ss times
    the size and scaled down; each small size has its own simpler drawing that sits on whole pixels."""
    from PIL import ImageChops
    L = _CUB_LEVELS[level or _cub_level(px)]
    S = px * ss
    u = S / L["grid"]  # one grid unit in supersampled pixels
    full = L["grid"] == 100

    def E(cx, cy, rx, ry=None):
        ry = rx if ry is None else ry
        return (u * (cx - rx), u * (cy - ry), u * (cx + rx), u * (cy + ry))

    def ell(*a, fill=255):
        m = _cub_mask(S)
        ImageDraw.Draw(m).ellipse(E(*a), fill=fill)
        return m

    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # --- the tile: deep indigo night, an aurora of cyan (top left) into violet (bottom right)
    tmask = _cub_mask(S)
    ImageDraw.Draw(tmask).rounded_rectangle((0, 0, S - 1, S - 1), radius=u * L["tile_r"], fill=255)
    bg = _cub_vgrad(S, (40, 30, 98), (12, 11, 36))
    q = max(8, S // 8)
    glow = Image.new("RGBA", (q, q), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-q * 0.4, -q * 0.45, q * 0.6, q * 0.42), fill=(34, 211, 238, 140 if full else 110))
    gd.ellipse((q * 0.42, q * 0.48, q * 1.4, q * 1.4), fill=(139, 92, 246, 200 if full else 170))
    glow = glow.filter(ImageFilter.GaussianBlur(q * 0.17)).resize((S, S), Image.BILINEAR)
    bg.alpha_composite(glow)
    _cub_paint(img, tmask, bg)
    if L.get("sparkle"):  # two small stars in the night
        for (sx, sy, r, a) in ((86, 13, 2.6, 230), (79, 22, 1.4, 170), (14, 58, 1.3, 120)):
            m = _cub_mask(S)
            ImageDraw.Draw(m).polygon([(u * sx, u * (sy - r)), (u * (sx + r * 0.28), u * (sy - r * 0.28)),
                                       (u * (sx + r), u * sy), (u * (sx + r * 0.28), u * (sy + r * 0.28)),
                                       (u * sx, u * (sy + r)), (u * (sx - r * 0.28), u * (sy + r * 0.28)),
                                       (u * (sx - r), u * sy), (u * (sx - r * 0.28), u * (sy - r * 0.28))], fill=a)
            _cub_paint(img, m, (235, 245, 255))
    if full:  # a fine inner highlight on the tile's edge, brightest at the top
        w = max(2, round(u * 0.7))
        edge = _cub_mask(S)
        ImageDraw.Draw(edge).rounded_rectangle((w / 2, w / 2, S - 1 - w / 2, S - 1 - w / 2),
                                               radius=u * L["tile_r"] - w / 2, outline=255, width=w)
        fade = Image.linear_gradient("L").resize((S, S), Image.BILINEAR).point(lambda v: 150 - v * 120 // 255)
        _cub_paint(img, ImageChops.multiply(edge, fade), (255, 255, 255))

    # --- silhouettes
    head = _cub_mask(S)
    dh = ImageDraw.Draw(head)
    for ex, ey in L["ears"]:
        dh.ellipse(E(ex, ey, L["ear_r"]), fill=255)
    dh.ellipse(E(*L["head"]), fill=255)
    body = ImageChops.multiply(ell(*L["body"]), tmask) if L.get("body") else None

    # contact shadow on the tile, under the head and strip
    if full:
        sh = ell(L["head"][0], L["head"][1] + 7, L["head"][2] * 0.96, L["head"][3], fill=150)
        x0, y0, x1, y1 = L["strip"][:4]
        ImageDraw.Draw(sh).rounded_rectangle((u * (x0 + 2), u * (y0 + 5), u * (x1 - 2), u * (y1 + 5)), radius=u * 5,
                                             fill=170)
        sh = sh.filter(ImageFilter.GaussianBlur(u * 3.2))
        _cub_paint(img, ImageChops.multiply(sh, tmask), (5, 3, 18))

    hx, hy, hrx, hry = L["head"]
    if full:
        fur = _cub_radial(S, _CUB_LIGHT, _CUB_DARK, u * (hx - 12), u * (hy - 17), u * 62)
        if body is not None:
            _cub_paint(img, body, _cub_radial(S, (206, 140, 82), (140, 82, 48), u * 40, u * 80, u * 40))
        _cub_paint(img, head, fur)
        # soft sheen on the upper left of the head
        sheen = ell(hx - 9, hy - 11, 11, 7.5, fill=120).filter(ImageFilter.GaussianBlur(u * 3.5))
        _cub_paint(img, ImageChops.multiply(sheen, head), (255, 246, 228))
        # shade where the head meets the strip
        ao = ell(hx, hy + 24, 24, 9, fill=150).filter(ImageFilter.GaussianBlur(u * 4))
        _cub_paint(img, ImageChops.multiply(ao, head), (120, 64, 40))
    else:
        _cub_paint(img, head, _cub_radial(S, _CUB_LIGHT, _CUB_MID, u * (hx - hrx * 0.4), u * (hy - hry * 0.6),
                                  u * hrx * 2.2))
    # inner ears
    for ex, ey in L["ears"]:
        side = -1 if ex < hx else 1
        m = ell(ex + side * L["ear_r"] * 0.06, ey + L["ear_r"] * 0.08, L["inner_r"])
        _cub_paint(img, m, _cub_radial(S, (244, 170, 140), (206, 116, 96), u * (ex - 1), u * (ey - 1), u * L["inner_r"] * 1.6)
               if full else _CUB_EAR)
    # aurora rim light: cyan catches the upper left edge, violet the lower right
    if L.get("rim"):
        d = round(u * 0.6)
        fm = head if body is None else ImageChops.lighter(head, body)
        br = ImageChops.subtract(fm, ImageChops.offset(fm, -d, -d)).filter(ImageFilter.GaussianBlur(u * 0.35))
        tl = ImageChops.subtract(fm, ImageChops.offset(fm, d, d)).filter(ImageFilter.GaussianBlur(u * 0.35))
        _cub_paint(img, ImageChops.multiply(br, tmask), (200, 176, 255), 130)
        _cub_paint(img, tl, (200, 248, 255), 60)
    # snout, nose, mouth
    sx, sy, srx, sry = L["snout"]
    _cub_paint(img, ell(sx, sy, srx, sry), _cub_radial(S, (255, 246, 230), (240, 214, 178), u * (sx - 2), u * (sy - 2.5),
                                                u * srx * 1.5) if full else _CUB_SNOUT)
    nx0, ny0, nx1, ny1 = L["nose"]
    m = _cub_mask(S)
    ImageDraw.Draw(m).rounded_rectangle((u * nx0, u * ny0, u * nx1, u * ny1), radius=u * (ny1 - ny0) * 0.48,
                                        fill=255)
    _cub_paint(img, m, _CUB_INK)
    if full:
        nw, nh, ncx = nx1 - nx0, ny1 - ny0, (nx0 + nx1) / 2
        _cub_paint(img, ell(ncx - nw * 0.16, ny0 + nh * 0.3, nw * 0.17, nh * 0.15), (255, 255, 255), 190)
        m = _cub_mask(S)
        dm = ImageDraw.Draw(m)
        w = max(2, round(u * 0.95))
        dm.line([(u * ncx, u * (ny1 - 0.2)), (u * ncx, u * (ny1 + 1.6))], fill=255, width=w)
        dm.arc((u * (ncx - 3.3), u * (ny1 - 0.4), u * ncx, u * (ny1 + 2.6)), 10, 170, fill=255, width=w)
        dm.arc((u * ncx, u * (ny1 - 0.4), u * (ncx + 3.3), u * (ny1 + 2.6)), 10, 170, fill=255, width=w)
        _cub_paint(img, m, _CUB_INK)
    # eyes with catch-lights
    r = L["eye_r"]
    for ex, ey in L["eyes"]:
        _cub_paint(img, ell(ex, ey, r, r * (1.1 if full else 1)), _CUB_INK)
        if L.get("catch"):
            _cub_paint(img, ell(ex - r * 0.3, ey - r * 0.38, r * 0.36), (255, 255, 255))
            if full:
                _cub_paint(img, ell(ex + r * 0.35, ey + r * 0.4, r * 0.14), (255, 255, 255), 170)
    if L.get("blush"):
        for s in (-1, 1):
            m = ell(hx + s * 16.2, 49.6, 3.6, 2.2, fill=130).filter(ImageFilter.GaussianBlur(u * 0.8))
            _cub_paint(img, m, (246, 120, 150))

    # --- the film strip, held up by two paws
    if L.get("strip"):
        x0, y0, x1, y1, tilt, frames, holes = L["strip"]
        h = y1 - y0
        cx, cy = u * (x0 + x1) / 2, u * (y0 + y1) / 2
        layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        sm = _cub_mask(S)
        ImageDraw.Draw(sm).rounded_rectangle((u * x0, u * y0, u * x1, u * y1), radius=u * h * 0.16, fill=255)
        _cub_paint(layer, sm, _cub_vgrad(S, (52, 46, 96), (18, 16, 42)))
        fy0, fy1 = (y0 + h * 0.24, y1 - h * 0.24) if holes else (y0 + h * 0.2, y1 - h * 0.2)
        gap = h * (0.09 if full else 0.12)
        fw = (x1 - x0 - gap * (frames + 1)) / frames
        tints = _CUB_TINTS if frames == 3 else (_CUB_TINTS[0], _CUB_TINTS[2])
        for i in range(frames):
            fx = x0 + gap + i * (fw + gap)
            fm = _cub_mask(S)
            ImageDraw.Draw(fm).rounded_rectangle((u * fx, u * fy0, u * (fx + fw), u * fy1),
                                                 radius=u * h * (0.08 if full else 0.05), fill=255)
            _cub_paint(layer, fm, _cub_hgrad(S, *tints[i]) if full else tints[i][0] if i == 0 else tints[i][1])
            if full:  # a glassy sheen on the top half of each frame
                gl = _cub_mask(S)
                ImageDraw.Draw(gl).rectangle((0, 0, S, u * (fy0 + (fy1 - fy0) * 0.42)), fill=80)
                _cub_paint(layer, ImageChops.multiply(gl, fm), (255, 255, 255))
        if holes:
            n = frames * 4 + 1 if full else frames * 3 + 1
            hw = (x1 - x0) / n * (0.46 if full else 0.5)
            hh = h * (0.1 if full else 0.13)
            m = _cub_mask(S)
            dm = ImageDraw.Draw(m)
            for row in (y0 + h * 0.12, y1 - h * 0.12):
                for i in range(n):
                    hcx = x0 + (x1 - x0) * (i + 0.5) / n
                    dm.rounded_rectangle((u * (hcx - hw / 2), u * (row - hh / 2), u * (hcx + hw / 2),
                                          u * (row + hh / 2)), radius=u * hh * 0.3, fill=255)
            _cub_paint(layer, m, (236, 232, 255))
        if full:  # a lit top edge
            e = _cub_mask(S)
            ImageDraw.Draw(e).rounded_rectangle((u * x0, u * y0, u * x1, u * y1), radius=u * h * 0.16, outline=255,
                                                width=max(2, round(u * 0.6)))
            top = _cub_mask(S)
            ImageDraw.Draw(top).rectangle((0, 0, S, u * (y0 + h * 0.5)), fill=255)
            _cub_paint(layer, ImageChops.multiply(e, top), (150, 140, 230), 200)
        if tilt:
            layer = layer.rotate(tilt, resample=Image.BICUBIC, center=(cx, cy))
            sm = sm.rotate(tilt, resample=Image.BICUBIC, center=(cx, cy))
        if full:  # the frames light up the tile a little, and the strip casts a soft shadow
            halo = sm.filter(ImageFilter.GaussianBlur(u * 4))
            _cub_paint(img, ImageChops.multiply(halo, tmask), (120, 110, 250), 110)
            shd = ImageChops.offset(sm.filter(ImageFilter.GaussianBlur(u * 1.4)), 0, round(u * 1.4))
            _cub_paint(img, shd, (6, 4, 20), 210)
        img.alpha_composite(layer)
        for (px_, py_, pr) in L.get("paws", ()):
            m = ell(px_, py_, pr, pr * 0.86)
            if full:
                shd = ImageChops.offset(m.filter(ImageFilter.GaussianBlur(u * 0.9)), round(u * 0.3), round(u * 1.1))
                _cub_paint(img, shd, (14, 8, 30), 160)
                _cub_paint(img, m, _cub_radial(S, _CUB_LIGHT, _CUB_MID, u * (px_ - 2.4), u * (py_ - 3), u * pr * 2.1))
                # two little toe creases
                t = _cub_mask(S)
                dt = ImageDraw.Draw(t)
                w = max(2, round(u * 0.6))
                for dx in (-pr * 0.3, pr * 0.3):
                    dt.line([(u * (px_ + dx), u * (py_ + pr * 0.25)), (u * (px_ + dx), u * (py_ + pr * 0.72))],
                            fill=255, width=w)
                _cub_paint(img, ImageChops.multiply(t, m), _CUB_DARK, 150)
            else:  # a touch darker than the head, with a dark seam, so paws don't melt into the chin
                ring = ell(px_, py_ - 0.25, pr + 0.55, pr * 0.86 + 0.55)
                _cub_paint(img, ring, (24, 16, 46), 200)
                _cub_paint(img, m, _CUB_MID)
    img = img.resize((px, px), Image.LANCZOS)
    return img


LOGO_FILE = os.path.join(PROJECT_DIR, "assets", "icon.png")  # draw_cub(256), written by build_icon_file
_LOGO_MASTER = []


def make_logo(px, scale=2):
    """The app logo at px*scale pixels. Big sizes come from the drawn 256 px icon (drawing the cub takes a while,
    and the window should appear fast); small ones, and a missing or unreadable file, are drawn here."""
    out = px * scale
    if out >= 44 and out <= 256:
        if not _LOGO_MASTER:
            try:
                im = Image.open(LOGO_FILE)
                im.load()
                _LOGO_MASTER.append(im.convert("RGBA") if im.size == (256, 256) else None)
            except (OSError, ValueError):
                _LOGO_MASTER.append(None)
        if _LOGO_MASTER[0] is not None:
            return _LOGO_MASTER[0].resize((out, out), Image.LANCZOS)
    return draw_cub(out)


def glow_logo(px, mode):
    """The logo with a soft aurora halo around it, for dark and light backgrounds (drawn at 2x)."""
    m = int(px * 0.55)
    full = (px + 2 * m) * 2
    out = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    halo = Image.new("L", (full // 4, full // 4), 0)
    q = m * 2 // 4
    ImageDraw.Draw(halo).rounded_rectangle((q, q + 2, full // 4 - q, full // 4 - q + 2), radius=px // 4,
                                           fill=150 if mode else 90)
    halo = halo.filter(ImageFilter.GaussianBlur(m / 4)).resize((full, full), Image.BILINEAR)
    tint = _gradient((full, full), GLOW_CYAN[mode], GLOW_CYAN[mode], GLOW_VIOLET[mode], GLOW_VIOLET[mode])
    tint.putalpha(halo)
    out.alpha_composite(tint)
    logo = make_logo(px, 2)
    out.alpha_composite(logo, (2 * m, 2 * m))
    return out


def build_icon_file(path):
    """Write the multi-size Windows .ico (each size drawn on its own so small sizes stay crisp) and icon.png."""
    sizes = [16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 128, 256]  # exact fits for 100-200% scaling
    imgs = [draw_cub(s) for s in sizes]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    imgs[-1].save(path, format="ICO", sizes=[(s, s) for s in sizes], append_images=imgs[:-1])
    imgs[-1].save(os.path.join(os.path.dirname(path), "icon.png"))  # the in-app logo and the README use this


# ----------------------------------------------------------------------- job
class Job:
    _next_id = 1

    def __init__(self, url, title, choices, title_is_url=False, thumb_url=None):
        self.thumb_url = thumb_url
        self.id = Job._next_id
        Job._next_id += 1
        self.url = url
        self.title = title
        self.title_is_url = title_is_url
        self.choices = choices
        self.status = "queued"
        self.phase = "Queued"
        self.progress = 0.0
        self.detail = "Waiting in queue"
        self.filepath = None
        self.cancel = threading.Event()
        self.pause = threading.Event()
        self.partials = set()  # temp files, removed if the job is cancelled
        self.dirty = True
        self.widgets = None
        self.rendered_status = None
        self.start_at = None  # set for a scheduled download

    def schedule(self, stamp):
        self.start_at = stamp
        self.status, self.phase = "scheduled", "Scheduled"
        self.detail = f"Starts {extras_ui.when_text(stamp)}"
        self.dirty = True

    def to_dict(self):
        return {"url": self.url, "title": self.title, "title_is_url": self.title_is_url,
                "choices": self.choices, "progress": self.progress, "thumb_url": self.thumb_url,
                "start_at": self.start_at}

    def remove_partials(self, thumbs_only=False):
        for p in list(self.partials):
            base = re.sub(r"(\.f[\w-]+)?\.\w+(\.part)?$", "", p)
            for ext in (".jpg", ".webp", ".png"):  # temporary thumbnail written before download
                try:
                    if os.path.exists(base + ext):
                        os.remove(base + ext)
                except OSError:
                    pass
            if thumbs_only:  # keep .part files so Retry can continue
                continue
            for f in (p, p + ".part", p + ".ytdl"):
                try:
                    is_temp = f.endswith((".part", ".ytdl")) or re.search(r"\.f[\w-]+\.\w+$", f)
                    if is_temp and os.path.exists(f):
                        os.remove(f)
                except OSError:
                    pass
        self.partials.clear()

    @property
    def active(self):
        return self.status in ("downloading", "processing")

    def summary(self):
        c = self.choices
        if c["kind"] == "Audio":
            s = f"Audio · {c['audio_format']}"
            if c["audio_format"] not in ("FLAC", "WAV"):
                s += f" · {c['audio_bitrate']} kbps"
        else:
            s = f"Video · {c['quality']} · {c['container']}"
        if c.get("start") is not None or c.get("end") is not None:
            s += f" · clip {fmt_duration(c.get('start') or 0)}–{fmt_duration(c['end']) if c.get('end') is not None else 'end'}"
        if c.get("sponsorblock"):
            s += " · no sponsors"
        return s


class ExportJob(Job):
    """An editor export. It runs in the queue like a download, but isn't kept between sessions."""

    def __init__(self, info, edit, out):
        super().__init__("", os.path.basename(out), {"kind": "Edit", "folder": os.path.dirname(out)})
        self.info, self.edit, self.out = info, edit, out
        self.detail = "Waiting to export"

    def summary(self):
        e = self.edit
        bits = [f"Edit · {e['format']}"]
        if e["format"] != "MP3" and e["quality"] not in ("Same as original",):
            bits.append(e["quality"].split(" (")[0])
        if e["aspect"] != "Original":
            bits.append(f"crop {e['aspect']}")
        if e["speed"] != 1.0:
            bits.append(f"{e['speed']:g}×")
        bits.append(fmt_clock(editor_engine.output_duration(e), False))
        return " · ".join(bits)


class ConvertJob(ExportJob):
    """A file on this PC being turned into another format."""

    def __init__(self, source, fmt, size, out):
        Job.__init__(self, "", os.path.basename(source), {"kind": "Edit", "folder": os.path.dirname(out)})
        self.source, self.fmt, self.size, self.out = source, fmt, size, out
        self.detail = "Waiting to convert"

    def summary(self):
        return f"Convert · {self.fmt} · {self.size}"


class FileJob(Job):
    """An ordinary file (not a video page), usually handed over by the browser."""

    def __init__(self, url, folder, name="", headers=None, path=None, title=None):
        shown = title or name or url.split("?")[0].rstrip("/").rsplit("/", 1)[-1] or url
        super().__init__(url, shown, {"kind": "File", "folder": folder})
        self.name, self.headers, self.path = name, headers or {}, path

    def to_dict(self):
        return dict(super().to_dict(), file={"name": self.name, "headers": self.headers, "path": self.path})

    def remove_partials(self, thumbs_only=False):
        if self.path and not thumbs_only:  # after an error the pieces are kept, so Retry continues
            fastdl.remove_partial(self.path)

    def summary(self):
        return "File"


def build_opts(job, settings, progress_hook, pp_hook):
    c = job.choices
    tmpl = TEMPLATES.get(settings["template"], TEMPLATES["Title"])
    if c.get("index"):
        tmpl = f"{c['index']:03d} - " + tmpl
    if c.get("start") is not None or c.get("end") is not None:
        tmpl = tmpl.replace(".%(ext)s", " (clip).%(ext)s")
    opts = {
        "paths": {"home": c["folder"]},
        "outtmpl": {"default": tmpl},
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "windowsfilenames": True,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [pp_hook],
        "retries": 10,
        "fragment_retries": 10,
        "concurrent_fragment_downloads": int(settings.get("connections") or 8),
        "continuedl": True,  # resume from .part files after a pause
    }
    if settings.get("cookies_browser", "None") != "None":
        opts["cookiesfrombrowser"] = (settings["cookies_browser"].lower(),)

    audio = c["kind"] == "Audio"
    pps = []
    if c.get("sponsorblock"):
        pps.append({"key": "SponsorBlock", "categories": SPONSOR_CATS, "when": "after_filter"})

    if audio:
        opts["format"] = "bestaudio/best"
        target = c["audio_format"].lower()
        if HAS_FFMPEG:
            pps.append({"key": "FFmpegExtractAudio", "preferredcodec": target,
                        "preferredquality": c["audio_bitrate"]})
    else:
        target = c["container"].lower()
        opts["format"] = "bv*+ba/b" if HAS_FFMPEG else "b"
        # resolution comes before file type, or MP4 would win over a sharper WebM
        sort = [f"res:{c['height']}" if c.get("height") else "res", "fps"]
        if target == "mp4":
            sort.append("ext:mp4:m4a")
        elif target == "webm":
            sort.append("ext:webm:webm")
        opts["format_sort"] = sort
        opts["merge_output_format"] = {"mp4": "mp4/mkv", "mkv": "mkv", "webm": "webm/mkv"}[target]
        if c.get("subs"):
            opts.update(writesubtitles=True, writeautomaticsub=True,
                        subtitleslangs=[c.get("sub_lang") or "en"])
            if HAS_FFMPEG:
                pps.append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": False})

    if c.get("sponsorblock") and HAS_FFMPEG:
        pps.append({"key": "ModifyChapters", "remove_sponsor_segments": SPONSOR_CATS})
    if c.get("metadata") and HAS_FFMPEG:
        pps.append({"key": "FFmpegMetadata", "add_chapters": True, "add_metadata": True})
    if c.get("embed_thumb") and HAS_FFMPEG and target not in ("wav", "webm"):
        opts["writethumbnail"] = True
        pps.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"})
        pps.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
    opts["postprocessors"] = pps

    start, end = c.get("start"), c.get("end")
    if start is not None or end is not None:
        opts["download_ranges"] = download_range_func(
            None, [(start or 0, end if end is not None else float("inf"))])
        opts["force_keyframes_at_cuts"] = True
    return opts


# ----------------------------------------------------------------------- app
def pick_font(families, *names):
    for n in names:
        if n in families:
            return n
    return "Segoe UI"


def write_theme(body_font):
    """Build the app's colour theme on top of CustomTkinter's built-in one."""
    t = load_json(os.path.join(os.path.dirname(ctk.__file__), "assets", "themes", "blue.json"), {})
    L = list
    t["CTk"]["fg_color"] = L(BG)
    t["CTkToplevel"]["fg_color"] = L(BG)
    t["CTkFrame"].update(corner_radius=16, border_width=0, fg_color=L(CARD), top_fg_color=L(INPUT),
                         border_color=L(BORDER))
    t["CTkButton"].update(corner_radius=10, border_width=0, fg_color=L(VIOLET), hover_color=L(VIOLET_HOVER),
                          border_color=L(BORDER), text_color=L(ON_VIOLET), text_color_disabled=L(FAINT))
    t["CTkLabel"].update(text_color=L(TEXT))
    t["CTkEntry"].update(corner_radius=10, border_width=1, fg_color=L(INPUT), border_color=L(INPUT_BORDER),
                         text_color=L(TEXT), placeholder_text_color=L(FAINT))
    t["CTkCheckBox"].update(corner_radius=6, border_width=2, fg_color=L(ACCENT), border_color=L(BORDER_STRONG),
                            hover_color=L(ACCENT_HOVER), checkmark_color=L(ON_ACCENT), text_color=L(TEXT))
    t["CTkSwitch"].update(border_width=2, fg_color=L(SWITCH_OFF), progress_color=L(ACCENT), button_color=L(MUTED),
                          button_hover_color=L(TEXT2), text_color=L(TEXT))
    t["CTkProgressBar"].update(fg_color=L(TRACK), progress_color=L(ACCENT))
    t["CTkOptionMenu"].update(corner_radius=10, fg_color=L(INPUT), button_color=L(INPUT),
                              button_hover_color=L(HOVER), text_color=L(TEXT), text_color_disabled=L(FAINT))
    t["CTkComboBox"].update(corner_radius=10, border_width=1, fg_color=L(INPUT), border_color=L(INPUT_BORDER),
                            button_color=L(INPUT_BORDER), button_hover_color=L(BORDER_STRONG), text_color=L(TEXT))
    t["CTkSlider"].update(fg_color=L(TRACK), progress_color=L(ACCENT_LINE), button_color=L(TEXT),
                          button_hover_color=L(ACCENT))
    t["CTkScrollbar"].update(button_color=L(SCROLL), button_hover_color=L(FAINT))
    t["CTkSegmentedButton"].update(corner_radius=10, border_width=3, fg_color=L(SEG_BG), selected_color=L(SEG_SEL),
                                   selected_hover_color=L(SEG_SEL), unselected_color=L(SEG_BG),
                                   unselected_hover_color=L(HOVER), text_color=L(TEXT2), text_color_disabled=L(FAINT))
    t["CTkTextbox"].update(corner_radius=10, border_width=0, fg_color=L(INPUT), border_color=L(BORDER),
                           text_color=L(TEXT2), scrollbar_button_color=L(SCROLL),
                           scrollbar_button_hover_color=L(FAINT))
    t["CTkScrollableFrame"].update(label_fg_color=L(CARD))
    t["DropdownMenu"].update(fg_color=L(POPUP), hover_color=L(HOVER), text_color=L(TEXT))
    t["CTkFont"]["Windows"] = {"family": body_font, "size": 13, "weight": "normal"}
    path = os.path.join(DATA_DIR, "theme.json")
    save_json(path, t)
    return path


def rounded_image(img, w, h, radius, scale=2):
    """Crop an image to fill w x h and round its corners (rendered at 2x for sharpness)."""
    W, H = w * scale, h * scale
    src = img.convert("RGB")
    r = max(W / src.width, H / src.height)
    src = src.resize((max(W, round(src.width * r)), max(H, round(src.height * r))), Image.LANCZOS)
    left, top = (src.width - W) // 2, (src.height - H) // 2
    src = src.crop((left, top, left + W, top + H)).convert("RGBA")
    mask = Image.new("L", (W * 2, H * 2), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, W * 2 - 1, H * 2 - 1), radius=radius * scale * 2, fill=255)
    src.putalpha(mask.resize((W, H), Image.LANCZOS))
    return src


def fmt_compact(n):
    if not n:
        return ""
    for div, suf in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if n >= div:
            v = n / div
            return f"{v:.1f}".rstrip("0").rstrip(".") + suf if v < 10 else f"{v:.0f}{suf}"
    return str(n)


class Tooltip:
    """Small hover hint for icon-only buttons."""

    def __init__(self, widget, text, font):
        self.widget, self.text, self.font = widget, text, font
        self.tip = self.job = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<Button-1>", self._hide, add="+")

    def _schedule(self, _=None):
        self._hide()
        self.job = self.widget.after(450, self._show)

    def _show(self):
        if not self.widget.winfo_exists():
            return
        self.tip = tk.Toplevel(self.widget)
        self.tip.overrideredirect(True)
        self.tip.attributes("-topmost", True)
        dark = ctk.get_appearance_mode() == "Dark"
        bg = TIP_BG[1] if dark else TIP_BG[0]
        tk.Label(self.tip, text=self.text, bg=bg, fg="#EEF2FF", font=(self.font, 9), padx=11, pady=6,
                 highlightthickness=1, highlightbackground=BORDER_STRONG[1] if dark else bg,
                 wraplength=360, justify="left").pack()
        self.tip.update_idletasks()
        x = self.widget.winfo_rootx() + self.widget.winfo_width() // 2 - self.tip.winfo_width() // 2
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.tip.geometry(f"+{x}+{y}")

    def _hide(self, _=None):
        if self.job:
            self.widget.after_cancel(self.job)
            self.job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None


class PopupMenu:
    """Right-click menu in the app's own style: a rounded card with icons, shortcut hints and hover rows.
    Items are dicts {label, icon, command, hint, enabled, danger}, or None for a divider line."""

    KEY = "#010203"  # see-through colour, so the card's rounded corners show what's behind

    def __init__(self, app):
        self.app = app
        self.win = None
        self.rows = []
        self.hot = -1

    def show(self, x_root, y_root, items):
        self.close()
        app = self.app
        w = tk.Toplevel(app)
        w.withdraw()
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=self.KEY)
        try:
            w.attributes("-transparentcolor", self.KEY)
        except tk.TclError:
            pass
        card = ctk.CTkFrame(w, fg_color=POPUP, bg_color=self.KEY, border_color=BORDER_STRONG, border_width=1,
                            corner_radius=14)
        card.pack()
        pad = ctk.CTkFrame(card, fg_color="transparent")
        pad.pack(padx=6, pady=6)
        self.rows = []
        for it in items:
            if it is None:
                line = BORDER_STRONG[1] if ctk.get_appearance_mode() == "Dark" else BORDER[0]
                tk.Frame(pad, height=1, bg=line, bd=0, highlightthickness=0).pack(fill="x", padx=12, pady=5)
                continue
            on = it.get("enabled", True)
            col = (RED if it.get("danger") else TEXT2) if on else FAINT
            row = ctk.CTkFrame(pad, fg_color="transparent", corner_radius=9, height=34, width=236)
            row.pack(fill="x")
            row.pack_propagate(False)
            ctk.CTkLabel(row, text="", image=app.icon(it["icon"], 15, col) if it.get("icon") else None, width=20
                         ).pack(side="left", padx=(10, 8))
            ctk.CTkLabel(row, text=it["label"], font=app.F["body"],
                         text_color=(RED if it.get("danger") else TEXT) if on else FAINT, anchor="w"
                         ).pack(side="left")
            if it.get("hint"):
                ctk.CTkLabel(row, text=it["hint"], font=app.F["small"], text_color=FAINT).pack(side="right",
                                                                                               padx=(12, 10))
            self.rows.append((row, it, on))
        self.win, self.hot = w, -1
        w.bind("<Motion>", self._motion)
        w.bind("<Leave>", lambda e: self._light(-1))
        w.bind("<ButtonRelease-1>", self._release)
        w.bind("<ButtonPress-1>", self._press_outside)
        w.bind("<ButtonPress-3>", self._press_outside)
        w.bind("<Escape>", lambda e: self.close())
        w.bind("<Up>", lambda e: self._step(-1))
        w.bind("<Down>", lambda e: self._step(1))
        w.bind("<Return>", lambda e: self._run(self.hot))
        self.had_focus = False
        w.bind("<FocusIn>", lambda e: setattr(self, "had_focus", True))
        w.bind("<FocusOut>", lambda e: w.after(80, lambda: self._focus_lost(w)))
        w.update_idletasks()
        ww, wh = w.winfo_reqwidth(), w.winfo_reqheight()
        sw, sh = app.winfo_screenwidth(), app.winfo_screenheight()
        x = min(x_root + 2, sw - ww - 4)
        y = y_root + 2 if y_root + wh + 8 < sh else max(4, y_root - wh - 2)
        w.geometry(f"+{x}+{y}")
        w.deiconify()
        w.lift()
        w.focus_force()
        try:
            w.grab_set()
        except tk.TclError:
            pass

    def _row_at(self, x_root, y_root):
        for n, (row, _, _) in enumerate(self.rows):
            rx, ry = row.winfo_rootx(), row.winfo_rooty()
            if rx <= x_root < rx + row.winfo_width() and ry <= y_root < ry + row.winfo_height():
                return n
        return -1

    def _light(self, n):
        if n == self.hot or not self.win:
            return
        if 0 <= self.hot < len(self.rows):
            self.rows[self.hot][0].configure(fg_color="transparent")
        self.hot = n
        if 0 <= n < len(self.rows) and self.rows[n][2]:
            self.rows[n][0].configure(fg_color=HOVER)
            self.win.configure(cursor="hand2")
        else:
            self.win.configure(cursor="")

    def _step(self, d):
        ok = [n for n, r in enumerate(self.rows) if r[2]]
        if ok:
            pos = ok.index(self.hot) + d if self.hot in ok else (0 if d > 0 else -1)
            self._light(ok[pos % len(ok)])

    def _motion(self, e):
        self._light(self._row_at(e.x_root, e.y_root))

    def _inside(self, x_root, y_root):
        w = self.win
        return w and w.winfo_rootx() <= x_root < w.winfo_rootx() + w.winfo_width() \
            and w.winfo_rooty() <= y_root < w.winfo_rooty() + w.winfo_height()

    def _press_outside(self, e):
        if not self._inside(e.x_root, e.y_root):
            self.close()

    def _release(self, e):
        if self._inside(e.x_root, e.y_root):
            self._run(self._row_at(e.x_root, e.y_root))

    def _focus_lost(self, w):
        # only when this menu had focus and the person moved to another program
        if self.win is w and self.had_focus and w.focus_get() is None:
            self.close()

    def _run(self, n):
        if not (0 <= n < len(self.rows)) or not self.rows[n][2]:
            return
        cmd = self.rows[n][1].get("command")
        self.close()
        if cmd:
            self.app.after(10, cmd)

    def close(self):
        if self.win:
            try:
                self.win.grab_release()
                self.win.destroy()
            except tk.TclError:
                pass
        self.win, self.rows, self.hot = None, [], -1


def _dark():
    return 1 if ctk.get_appearance_mode() == "Dark" else 0


def _rgb(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _mix(a, b, t):
    """Blend two RGB tuples: t=0 gives a, t=1 gives b."""
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def _pill_mask(w, h, r, box=None, ss=2):
    """Anti-aliased rounded-rectangle mask of size w x h (box = (x0, y0, x1, y1) inside it)."""
    x0, y0, x1, y1 = box or (0, 0, w, h)
    m = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(m).rounded_rectangle((x0 * ss, y0 * ss, x1 * ss - 1, y1 * ss - 1), radius=r * ss, fill=255)
    return m.resize((w, h), Image.LANCZOS)


def _glow(w, h, box, r, blur, alpha, left, right, q=4):
    """A soft coloured light around box, fading from colour `left` to `right` (drawn small, then scaled up)."""
    sw, sh = max(1, w // q), max(1, h // q)
    m = Image.new("L", (sw, sh), 0)
    x0, y0, x1, y1 = (v / q for v in box)
    ImageDraw.Draw(m).rounded_rectangle((x0, y0, x1, y1), radius=r / q, fill=alpha)
    m = m.filter(ImageFilter.GaussianBlur(max(0.5, blur / q))).resize((w, h), Image.BILINEAR)
    col = _gradient((w, h), left, right, left, right)
    col.putalpha(m)
    return col


_IMG_CACHE = {}


def _cached(key, make):
    """Pictures drawn once and kept (button faces, glows): rebuilt only when size, state or theme change."""
    img = _IMG_CACHE.get(key)
    if img is None:
        if len(_IMG_CACHE) > 160:
            _IMG_CACHE.clear()
        img = _IMG_CACHE[key] = make()
    return img


class GlowButton(tk.Canvas):
    """The main action of a screen: a violet pill lit from inside, with a soft aurora glow that brightens on
    hover. Its faces are drawn once per size and theme and then reused, so it costs nothing while idle.
    Works with the keyboard too (Tab to it, Enter or Space to press), with a cyan focus ring."""

    def __init__(self, master, app, text, command, icon=None, height=48, width=140, bg=CARD, font_size=15,
                 icon_size=17, margin=10, radius=None, backdrop=None):
        self.app, self.text, self.command, self.icon_name = app, text, command, icon
        self.backdrop = backdrop  # optional: () -> (key, picture of what's behind the button), to look see-through
        self.sf = ctk.ScalingTracker.get_widget_scaling(app)
        self.m, self.bh, self.bg_pair, self.fs, self.isz = margin, height, bg, font_size, icon_size
        self.radius = radius
        self.state, self.hot, self.down, self.focused = "normal", False, False, False
        sf = self.sf
        super().__init__(master, highlightthickness=0, bd=0, takefocus=1, cursor="hand2",
                         width=round((width + 2 * margin) * sf), height=round((height + 2 * margin) * sf),
                         bg=app._ed_color(bg))
        self.bind("<Configure>", lambda e: self._draw(), add="+")
        self.bind("<Enter>", lambda e: self._set(hot=True))
        self.bind("<Leave>", lambda e: self._set(hot=False, down=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(down=True))
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<FocusIn>", lambda e: self._set(focused=True))
        self.bind("<FocusOut>", lambda e: self._set(focused=False))
        self.bind("<Return>", lambda e: self.invoke())
        self.bind("<space>", lambda e: self.invoke() or "break")
        app._themed.append(self)

    def invoke(self):
        if self.state != "disabled" and self.command:
            self.command()

    def _release(self, e):
        inside = 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height()
        was = self.down
        self._set(down=False)
        if was and inside:
            self.invoke()

    def _set(self, **kw):
        old = (self.hot, self.down, self.focused)
        for k, v in kw.items():
            setattr(self, k, v)
        if old != (self.hot, self.down, self.focused):
            self._draw()

    def configure(self, cnf=None, **kw):
        changed = False
        if "text" in kw:
            self.text, changed = kw.pop("text"), True
        if "state" in kw:
            self.state, changed = kw.pop("state"), True
            super().configure(cursor="hand2" if self.state != "disabled" else "arrow")
        if "command" in kw:
            self.command = kw.pop("command")
        if cnf or kw:
            super().configure(cnf, **kw)
        if changed:
            self._draw()

    config = configure

    def cget(self, key):
        if key == "text":
            return self.text
        if key == "state":
            return self.state
        return super().cget(key)

    def retheme(self):
        super().configure(bg=self.app._ed_color(self.bg_pair))
        self._draw()

    def _face(self, W, H, mode, look, focus):
        sf, m = self.sf, round(self.m * self.sf)
        bh = H - 2 * m
        r = round((self.radius or self.bh / 2) * sf)
        box = (m, m, W - m, H - m)
        bg = _rgb(self.bg_pair[mode])
        img = Image.new("RGBA", (W, H), bg + (255,))
        behind = self.backdrop() if self.backdrop else None
        if behind and behind[1] is not None and behind[1].size == (W, H):
            img = behind[1].copy()
        if look == "off":
            fill = _gradient((W, H), *[_mix(bg, _rgb(BORDER_STRONG[mode]), 0.9)] * 4)
        else:
            v = _rgb(VIOLET[mode])
            hi = _mix(v, (255, 255, 255), 0.22 if mode else 0.12)
            lo = _mix(v, (88, 80, 236), 0.35)
            if look == "hot":
                hi, lo = _mix(hi, (255, 255, 255), 0.12), _mix(lo, (255, 255, 255), 0.1)
            elif look == "down":
                hi, lo = _mix(hi, (0, 0, 0), 0.12), _mix(lo, (0, 0, 0), 0.12)
            glow_a = {"hot": 150 if mode else 110, "down": 40, "rest": 80 if mode else 55}[look]
            img.alpha_composite(_glow(W, H, (m + 4 * sf, m + 4 * sf, W - m - 4 * sf, H - m + 1 * sf), r, 5.5 * sf,
                                      glow_a, GLOW_CYAN[mode], GLOW_VIOLET[mode]))
            fill = _gradient((W, H), hi, _mix(hi, lo, 0.5), _mix(hi, lo, 0.5), lo)
        img.paste(fill, (0, 0), _pill_mask(W, H, r, box))
        if look != "off":  # a hairline of light along the top edge
            sheen = Image.new("RGBA", (W, H), (255, 255, 255, 0))
            ImageDraw.Draw(sheen).rounded_rectangle((m, m, W - m - 1, m + bh * 0.55), radius=r,
                                                    fill=(255, 255, 255, 26 if mode else 30))
            img.alpha_composite(sheen)
        if focus:
            ring = Image.new("RGBA", (W, H), _rgb(ACCENT_LINE[mode]) + (255,))
            outer = _pill_mask(W, H, r + 3 * sf, (m - 3 * sf, m - 3 * sf, W - m + 3 * sf, H - m + 3 * sf))
            inner = _pill_mask(W, H, r + 1 * sf, (m - 1 * sf, m - 1 * sf, W - m + 1 * sf, H - m + 1 * sf))
            from PIL import ImageChops
            img.paste(ring, (0, 0), ImageChops.subtract(outer, inner))
        return ImageTk.PhotoImage(img)

    def _draw(self):
        W, H = self.winfo_width(), self.winfo_height()
        if W < 20 or H < 20:
            return
        mode = _dark()
        look = "off" if self.state == "disabled" else "down" if self.down else "hot" if self.hot else "rest"
        behind = self.backdrop()[0] if self.backdrop else None
        key = ("gb", W, H, mode, look, self.focused, self.bg_pair, self.radius, self.m, behind)
        face = _cached(key, lambda: self._face(W, H, mode, look, self.focused))
        self.delete("all")
        self.create_image(0, 0, image=face, anchor="nw")
        self._face_ref = face
        ink = self.app._ed_color(FAINT if look == "off" else ON_VIOLET)
        font = (self.app.fonts["semi"], -round(self.fs * self.sf))
        tw = self.app._measure(font, self.text)
        isz = round(self.isz * self.sf) if self.icon_name else 0
        gap = round(9 * self.sf) if isz else 0
        x = (W - tw - isz - gap) / 2
        cy = H / 2 + (1 if look == "down" else 0)
        if isz:
            self.create_image(round(x), round(cy), image=self.app._ed_icon_photo(self.icon_name, isz, ink), anchor="w")
        self.create_text(round(x + isz + gap), round(cy), text=self.text, fill=ink, font=font, anchor="w")


class Switch(tk.Canvas):
    """An on/off switch drawn smooth: a knob sitting inside its track with an even margin, sliding when
    flipped. (CustomTkinter's own switch has a knob as tall as the track and jagged edges.)"""

    W, H, PAD, STEPS = 44, 24, 3, 8

    def __init__(self, master, app, var, command=None):
        self.app, self.var, self.command, self.state = app, var, command, "normal"
        self.sf = ctk.ScalingTracker.get_widget_scaling(master)
        self.bg_pair = BG
        parent = master
        while parent is not None:  # sit on the colour of the card behind
            try:
                colour = parent.cget("fg_color")
            except (ValueError, tk.TclError):
                colour = "transparent"
            if colour != "transparent":
                self.bg_pair = colour
                break
            parent = parent.master
        self.size = round(self.W * self.sf), round(self.H * self.sf)
        super().__init__(master, width=self.size[0] + 4, height=self.size[1] + 4, highlightthickness=0, bd=0,
                         takefocus=1, cursor="hand2", bg=self._pick(self.bg_pair))
        self.pos, self.hot, self.anim = self.STEPS if var.get() else 0, False, None
        self.bind("<Button-1>", lambda e: self.toggle())
        self.bind("<space>", lambda e: self.toggle())
        self.bind("<Return>", lambda e: self.toggle())
        for event, hot in (("<Enter>", True), ("<Leave>", False), ("<FocusIn>", True), ("<FocusOut>", False)):
            self.bind(event, lambda e, h=hot: self._hover(h))
        var.trace_add("write", lambda *a: self.winfo_exists() and self._slide())
        app._themed.append(self)
        self._draw()

    def _pick(self, colour):
        return colour[_dark()] if isinstance(colour, (tuple, list)) else colour

    def get(self):
        return int(bool(self.var.get()))

    def toggle(self):
        if self.state == "disabled":
            return
        self.var.set(not self.var.get())
        if self.command:
            self.command()

    def configure(self, cnf=None, **kw):
        if "state" in kw:
            self.state = kw.pop("state")
            super().configure(cursor="arrow" if self.state == "disabled" else "hand2")
            self._draw()
        if cnf or kw:
            super().configure(cnf, **kw)

    config = configure

    def retheme(self):
        super().configure(bg=self._pick(self.bg_pair))
        self._draw()

    def _hover(self, hot):
        self.hot = hot
        self._draw()

    def _slide(self):
        if self.anim is None:
            self._step()

    def _step(self):
        goal = self.STEPS if self.var.get() else 0
        if self.pos != goal:
            gap = goal - self.pos
            self.pos += max(1, abs(gap) // 2) * (1 if gap > 0 else -1)
        self._draw()
        self.anim = self.after(14, self._step) if self.pos != goal else None

    def _draw(self):
        (W, H), mode, pos = self.size, _dark(), self.pos / self.STEPS
        off = self.state == "disabled"
        bg = _rgb(self._pick(self.bg_pair))
        hot, pad = self.hot and not off, self.PAD * self.sf

        def make():
            ss = 4  # drawn large, then shrunk, for smooth edges
            w, h, p = W * ss, H * ss, pad * ss
            img = Image.new("RGB", (w, h), bg)
            d = ImageDraw.Draw(img)
            track = _mix(_mix(bg, _rgb(BORDER_STRONG[mode]), 0.85), _rgb(ACCENT[mode]), pos)
            if hot:
                track = _mix(track, (255, 255, 255), 0.12 if mode else 0.06)
            knob = _mix(_rgb(MUTED[mode]) if mode else (255, 255, 255), (255, 255, 255), pos)
            if off:
                track, knob = _mix(track, bg, 0.5), _mix(knob, bg, 0.5)
            d.rounded_rectangle((0, 0, w - 1, h - 1), radius=h / 2, fill=track)
            x, k = p + (w - h) * pos, h - 2 * p
            d.ellipse((x, p + ss, x + k, p + k + ss), fill=_mix(track, (0, 0, 0), 0.22))  # a soft shadow
            d.ellipse((x, p, x + k, p + k), fill=knob)
            return ImageTk.PhotoImage(img.resize((W, H), Image.LANCZOS))

        self.picture = _cached(("switch", W, H, mode, bg, self.pos, hot, off), make)
        self.delete("all")
        self.create_image(2, 2, image=self.picture, anchor="nw")


class GlowBar(tk.Canvas):
    """A progress bar whose filled part glows softly in its colour. Redrawn only when the value moves."""

    def __init__(self, master, app, bg=CARD, height=6):
        self.app, self.bg_pair, self.h = app, bg, height
        self.sf = ctk.ScalingTracker.get_widget_scaling(app)
        self.frac, self.color = 0.0, ACCENT
        super().__init__(master, highlightthickness=0, bd=0, height=round((height + 10) * self.sf),
                         bg=app._ed_color(bg))
        self.bind("<Configure>", lambda e: self._draw(), add="+")
        app._themed.append(self)

    def set(self, v):
        v = min(max(float(v), 0.0), 1.0)
        if abs(v - self.frac) > 0.0005:
            self.frac = v
            self._draw()

    def configure(self, cnf=None, **kw):
        if "progress_color" in kw:
            c = kw.pop("progress_color")
            if c != self.color:
                self.color = c
                self._draw()
        if cnf or kw:
            super().configure(cnf, **kw)

    config = configure

    def retheme(self):
        super().configure(bg=self.app._ed_color(self.bg_pair))
        self._draw()

    def _draw(self):
        W, H = self.winfo_width(), self.winfo_height()
        if W < 10:
            return
        mode, sf = _dark(), self.sf
        bh = round(self.h * sf)
        y0 = (H - bh) // 2
        r = bh / 2
        fw = max(round(W * self.frac), bh if self.frac > 0 else 0)
        fw -= fw % 2
        key = ("bar", W, H, fw, mode, self.color, self.bg_pair)

        def make():
            bg = _rgb(self.bg_pair[mode])
            img = Image.new("RGBA", (W, H), bg + (255,))
            img.paste(Image.new("RGBA", (W, H), _rgb(TRACK[mode]) + (255,)), (0, 0), _pill_mask(W, H, r, (0, y0, W, y0 + bh)))
            if fw:
                col = _rgb(self.color[mode])
                img.alpha_composite(_glow(W, H, (0, y0, fw, y0 + bh), r, 4 * sf, 170 if mode else 90, col, col, q=2))
                fill = _gradient((W, H), _mix(col, (255, 255, 255), 0.18), col, _mix(col, (255, 255, 255), 0.18), col)
                img.paste(fill, (0, 0), _pill_mask(W, H, r, (0, y0, fw, y0 + bh)))
            return ImageTk.PhotoImage(img)

        if getattr(self, "_key", None) != key:
            self._key, self._ph = key, make()
            self.delete("all")
            self.create_image(0, 0, image=self._ph, anchor="nw")


class TopBar(tk.Canvas):
    """The app's header: the logo on the left, a floating pill of pages in the middle (the open page lit in
    cyan), and the supported-sites link on the right. Everything is drawn on one canvas from cached pictures."""

    ITEMS = (("download", "Download", "download"), ("queue", "Queue", "queue"), ("watch", "Watching", "retry"), ("history", "History", "history"),
             ("editor", "Editor", "scissors"), ("settings", "Settings", "settings"))

    def __init__(self, master, app):
        self.app = app
        self.sf = sf = ctk.ScalingTracker.get_widget_scaling(app)
        super().__init__(master, highlightthickness=0, bd=0, height=round(82 * sf), bg=app._ed_color(BG))
        self.active, self.hot, self.badge = "download", None, 0
        self.hits = []
        self.bind("<Configure>", lambda e: self.redraw(), add="+")
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._hover(None))
        self.bind("<Button-1>", self._click)
        app._themed.append(self)

    def retheme(self):
        self.configure(bg=self.app._ed_color(BG))
        self.redraw()

    def set_active(self, key):
        if key != self.active:
            self.active = key
            self.redraw()

    def set_badge(self, n):
        if n != self.badge:
            self.badge = n
            self.redraw()

    def _hover(self, key):
        if key != self.hot:
            self.hot = key
            self.configure(cursor="hand2" if key else "")
            self.redraw()

    def _at(self, x, y):
        for key, x0, y0, x1, y1 in self.hits:
            if x0 <= x < x1 and y0 <= y < y1:
                return key
        return None

    def _motion(self, e):
        self._hover(self._at(e.x, e.y))

    def _click(self, e):
        key = self._at(e.x, e.y)
        if key == "sites":
            self.app.open_sites()
        elif key:
            self.app.show_page(key)

    def _pill(self, w, h, fill, mode, border=None, glow=None, shadow=False):
        """A rounded pill picture with optional hairline border, glow or shadow (cached)."""
        sf = self.sf

        def make():
            m = round(14 * sf) if (glow or shadow) else 0
            W, H = w + 2 * m, h + 2 * m
            img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            if glow:
                img.alpha_composite(_glow(W, H, (m, m + 2 * sf, W - m, H - m + 2 * sf), h / 2, 6 * sf, glow,
                                          GLOW_CYAN[mode], _mix(GLOW_CYAN[mode], GLOW_VIOLET[mode], 0.5)))
            if shadow:
                sh = _glow(W, H, (m, m + 2 * sf, W - m, H - m + 2 * sf), h / 2, 4.5 * sf, 30, (40, 36, 110), (40, 36, 110))
                img.alpha_composite(sh)
            box = (m, m, W - m, H - m)
            if border:
                img.paste(Image.new("RGBA", (W, H), _rgb(border) + (255,)), (0, 0), _pill_mask(W, H, h / 2, box))
                box = (m + 1, m + 1, W - m - 1, H - m - 1)
            img.paste(Image.new("RGBA", (W, H), _rgb(fill) + (255,)), (0, 0), _pill_mask(W, H, h / 2 - 1, box))
            return ImageTk.PhotoImage(img), m
        return _cached(("pill", w, h, fill, mode, border, glow, shadow), make)

    def redraw(self):
        W = self.winfo_width()
        if W < 50:
            return
        app, sf, mode = self.app, self.sf, _dark()
        C = lambda pair: pair[mode]  # noqa: E731
        self.delete("all")
        self.hits = []
        self.refs = []
        cy = round(38 * sf)  # (room below for the soft shadow and glow to fade out)
        # brand
        logo = _cached(("logo", round(30 * sf), mode), lambda: ImageTk.PhotoImage(
            glow_logo(30, mode).resize((round(63 * sf),) * 2, Image.LANCZOS)))
        self.create_image(round(26 * sf), cy, image=logo, anchor="w")
        self.create_text(round(82 * sf), cy, text="Clipcub", anchor="w", fill=C(TEXT),
                         font=(app.fonts["display"], -round(16 * sf)))
        # pages
        font = (app.fonts["semi"], -round(13.5 * sf))
        bfont = (app.fonts["small"], -round(11 * sf))
        isz, pad, gap, ih = round(16 * sf), round(16 * sf), round(8 * sf), round(40 * sf)
        widths = []
        for key, label, ic in self.ITEMS:
            w = pad + isz + gap + app._measure(font, label) + pad
            if key == "queue" and self.badge:
                w += round(6 * sf) + max(round(20 * sf), app._measure(bfont, str(self.badge)) + round(12 * sf))
            widths.append(w)
        inset = round(5 * sf)
        cw, ch = sum(widths) + 2 * inset + 2 * round(2 * sf) * (len(widths) - 1), ih + 2 * inset
        x0 = max((W - cw) // 2, round(250 * sf))
        ph, m = self._pill(cw, ch, C(CARD), mode, border=C(BORDER), shadow=not mode)
        self.create_image(x0 - m, cy - ch // 2 - m, image=ph, anchor="nw")
        self.refs.append(ph)
        x = x0 + inset
        for (key, label, ic), w in zip(self.ITEMS, widths):
            on, hot = key == self.active, key == self.hot
            if on:
                ph, m = self._pill(w, ih, C(ACCENT), mode, glow=150 if mode else 90)
            elif hot:
                ph, m = self._pill(w, ih, C(HOVER), mode)
            else:
                ph = None
            if ph:
                self.create_image(x - m, cy - ih // 2 - m, image=ph, anchor="nw")
                self.refs.append(ph)
            ink = C(ON_ACCENT) if on else C(TEXT) if hot else C(TEXT2)
            self.create_image(x + pad, cy, image=app._ed_icon_photo(ic, isz, C(ON_ACCENT) if on else
                                                                     C(TEXT) if hot else C(MUTED)), anchor="w")
            tx = x + pad + isz + gap
            self.create_text(tx, cy, text=label, anchor="w", fill=ink, font=font)
            if key == "queue" and self.badge:
                bw = max(round(20 * sf), app._measure(bfont, str(self.badge)) + round(12 * sf))
                bx = tx + app._measure(font, label) + round(6 * sf)
                bph, bm = self._pill(bw, round(20 * sf), C(ON_ACCENT) if on else C(VIOLET), mode)
                self.create_image(bx - bm, cy - round(10 * sf) - bm, image=bph, anchor="nw")
                self.refs.append(bph)
                self.create_text(bx + bw / 2, cy, text=str(self.badge), fill=C(ACCENT) if on else C(ON_VIOLET),
                                 font=bfont)
            self.hits.append((key, x, cy - ih // 2, x + w, cy + ih // 2))
            x += w + round(4 * sf)
        # supported sites, on the right
        sfont = (app.fonts["semi"], -round(13 * sf))
        label = "Supported sites"
        sw = round(14 * sf) + round(15 * sf) + round(8 * sf) + app._measure(sfont, label) + round(14 * sf)
        sx = W - round(22 * sf) - sw
        if sx > x0 + cw + round(16 * sf):
            hot = self.hot == "sites"
            if hot:
                ph, m = self._pill(sw, round(36 * sf), C(HOVER), mode)
                self.create_image(sx - m, cy - round(18 * sf) - m, image=ph, anchor="nw")
                self.refs.append(ph)
            col = C(ACCENT_TEXT)
            self.create_image(sx + round(14 * sf), cy, image=app._ed_icon_photo("globe", round(15 * sf), col),
                              anchor="w")
            self.create_text(sx + round(37 * sf), cy, text=label, anchor="w", fill=col, font=sfont)
            self.hits.append(("sites", sx, cy - round(18 * sf), sx + sw, cy + round(18 * sf)))


STATUS_STYLE = {
    "queued": ("QUEUED", INPUT, MUTED),
    "scheduled": ("SCHEDULED", VIOLET_SOFT, VIOLET_TEXT),
    "downloading": ("DOWNLOADING", ACCENT_SOFT, ACCENT_TEXT),
    "processing": ("PROCESSING", ACCENT_SOFT, ACCENT_TEXT),
    "paused": ("PAUSED", AMBER_SOFT, AMBER),
    "done": ("COMPLETED", GREEN_SOFT, GREEN),
    "error": ("FAILED", RED_SOFT, RED),
    "cancelled": ("CANCELLED", INPUT, MUTED),
}


class App(extras_ui.ExtrasMixin, ctk.CTk, *_DND_BASE):
    def __init__(self):
        self.settings = {**DEFAULT_SETTINGS, **load_json(SETTINGS_FILE, {})}
        global SITE_COUNT
        SITE_COUNT = self.settings.get("site_count") or SITE_COUNT
        fonts = self.settings.get("fonts")
        if not (isinstance(fonts, dict) and set(fonts) == {"text", "semi", "display", "small", "icons"}):
            probe = tk.Tk()  # which fonts this PC has (checked once, then remembered)
            probe.withdraw()
            fams = set(tkfont.families(probe))
            probe.destroy()
            fonts = {
                "text": pick_font(fams, "Segoe UI Variable Text", "Segoe UI"),
                "semi": pick_font(fams, "Segoe UI Variable Text Semibold", "Segoe UI Semibold", "Segoe UI"),
                "display": pick_font(fams, "Segoe UI Variable Display Semib", "Segoe UI Semibold", "Segoe UI"),
                "small": pick_font(fams, "Segoe UI Variable Small Semibol", "Segoe UI Semibold", "Segoe UI"),
                "icons": next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in fams), ""),
            }
            self.settings["fonts"] = fonts
        self.fonts = fonts
        global ICON_FONT
        ICON_FONT = fonts.get("icons") or None
        self._themed = []  # canvases drawn by the app itself, redrawn when the theme changes
        ctk.set_appearance_mode(self.settings["appearance"])
        try:
            ctk.set_default_color_theme(write_theme(self.fonts["text"]))
        except Exception:
            ctk.set_default_color_theme("blue")
        super().__init__()
        self.title("Clipcub")
        self._set_icon(self)
        self.geometry("1280x840")
        self.minsize(1120, 740)

        self.events = queue.Queue()
        self.thumb_pool = ThreadPoolExecutor(max_workers=4)
        self.jobs = []
        self.history = load_json(HISTORY_FILE, [])
        self.info = None
        self.info_url = ""
        self.fetch_token = 0
        self.quality_map = {"Best": None}
        self.pl_vars = []
        self.tick = 0
        self.toast_after = None
        self.thumb_ref = None
        self.history_dirty = True
        self.current_page = "download"
        self.throttle = extras.Throttle()
        self.throttle.set_kb(self.settings.get("speed_limit_kb"))
        self.watch_init()
        self.bridge = None
        self._icons = {}
        try:
            self.last_clip = self.clipboard_get()
        except tk.TclError:
            self.last_clip = ""

        fn = self.fonts
        self.F = {
            "display": ctk.CTkFont(family=fn["display"], size=26),
            "brand": ctk.CTkFont(family=fn["display"], size=17),
            "title": ctk.CTkFont(family=fn["semi"], size=16),
            "h3": ctk.CTkFont(family=fn["semi"], size=14),
            "body": ctk.CTkFont(family=fn["text"], size=13),
            "body_semi": ctk.CTkFont(family=fn["semi"], size=13),
            "nav": ctk.CTkFont(family=fn["text"], size=14),
            "nav_active": ctk.CTkFont(family=fn["semi"], size=14),
            "small": ctk.CTkFont(family=fn["text"], size=12),
            "caption": ctk.CTkFont(family=fn["small"], size=11),
            "button": ctk.CTkFont(family=fn["semi"], size=13),
            "big_button": ctk.CTkFont(family=fn["semi"], size=15),
            "input": ctk.CTkFont(family=fn["text"], size=14),
            "hero_input": ctk.CTkFont(family=fn["text"], size=15),
            "job_title": ctk.CTkFont(family=fn["semi"], size=15),
            "preview_title": ctk.CTkFont(family=fn["display"], size=19),
        }

        self._init_vars()
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_sidebar()

        container = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        container.grid(row=1, column=0, sticky="nsew", padx=32, pady=(4, 24))
        container.grid_rowconfigure(0, weight=1)
        container.grid_columnconfigure(0, weight=1)
        self.pages = {}
        self.page_builders = {}
        # editor state used before the Editor page is built
        self.ed, self.ed_info, self.ed_token, self.ed_playing = None, None, 0, False
        for name, builder in (("download", self._build_download_page),
                              ("queue", self._build_queue_page),
                              ("watch", self._build_watch_page),
                              ("history", self._build_history_page),
                              ("editor", self._build_editor_page),
                              ("settings", self._build_settings_page)):
            frame = ctk.CTkFrame(container, fg_color=BG, corner_radius=0)
            frame.grid(row=0, column=0, sticky="nsew")
            self.pages[name] = frame
            if name in ("download", "queue"):
                builder(frame)
            else:  # built right after the window appears, or when first opened
                self.page_builders[name] = builder

        self._build_toast()
        ctk.AppearanceModeTracker.add(self._on_appearance, self)

        self._build_context_menu()
        self._setup_drop()
        self.bind("<Control-Return>", lambda e: self.add_current())
        self.bind("<Control-l>", lambda e: (self.url_entry.focus_set(), self.url_entry.select_range(0, "end")))
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.show_page("download")
        self.restore_unfinished()
        self.browser_link_apply()
        self.after(100, self.poll)
        self.after(250, self._build_next_page)

    def _ensure_page(self, name):
        builder = self.page_builders.pop(name, None)
        if builder:
            frame = self.pages[name]
            frame.grid_remove()  # built while hidden: no redraws while it fills up
            builder(frame)
            frame.grid()
            self.pages[self.current_page].tkraise()

    def _build_next_page(self):
        """Build one page that isn't built yet, then let the window breathe before the next."""
        for name in ("editor", "watch", "history", "settings"):
            if name in self.page_builders:
                self._ensure_page(name)
                self.after(60, self._build_next_page)
                return
        self.after(600, self._warm_up)  # all built: now load yt-dlp in the background for the first download

    def _warm_up(self):
        def work():
            if self.settings.get("site_count"):
                _ytdlp()
                return
            n = count_sites()
            if n:
                self.settings["site_count"] = n

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------ dropping files from Explorer
    def _setup_drop(self):
        self.drop_ok = False
        if TkinterDnD is None:
            return
        try:
            TkinterDnD._require(self)
            self.drop_target_register(DND_FILES)
        except Exception:  # noqa: BLE001  (the library could not load: the app works without it)
            return
        self.drop_ok = True
        self.drop_hint = ctk.CTkLabel(self, text="", corner_radius=21, fg_color=ACCENT, text_color="#FFFFFF",
                                      font=self.F["body_semi"], height=42)
        self.drop_files = []
        self.dnd_bind("<<DropEnter>>", self._drop_enter)
        self.dnd_bind("<<DropPosition>>", self._drop_position)
        self.dnd_bind("<<DropLeave>>", self._drop_leave)
        self.dnd_bind("<<Drop>>", self._drop)

    def _drop_paths(self, data):
        try:
            return [os.path.normpath(p) for p in self.tk.splitlist(data or "")]
        except tk.TclError:
            return []

    def _drop_target(self, x_root, y_root):
        """Where a drop at this point lands: ("track", row, T), ("editor",) or ("app",)."""
        if self.current_page == "editor" and self.ed:
            tl = self.ed_tl
            x, y = x_root - tl.winfo_rootx(), y_root - tl.winfo_rooty()
            if 0 <= x < tl.winfo_width() and 0 <= y < tl.winfo_height():
                row = self._ed_row(y)
                if row and row not in ("add", "s", "t"):
                    return ("track", row, self._ed_T_at(max(x, self._ed_geo()["x0"])))
            return ("editor",)
        return ("app",)

    def _drop_plan(self, paths, x_root, y_root):
        """(what the hint says, what the drop does) for these files at this point."""
        files = [p for p in paths if os.path.isfile(p)]
        if paths and not files:
            return "Drop a file, not a folder", None
        if not editor_engine.available():
            return "The editor needs ffmpeg. Run Install.bat again to add it.", None
        if not files:  # Windows may only say what's being dragged once it's dropped
            return "Drop to open in the editor", ("unknown",)
        p = files[0]
        kind = file_kind(p)
        if kind == "project":
            return f"Drop to open the project {shorten(os.path.basename(p), 40)}", ("project", p)
        has_v = bool(self.ed) and self.ed_info["has_video"]
        if kind == "subs":
            if has_v:
                return "Drop to add these subtitles", ("subs", p)
            return "Open a video first, then drop its subtitles on it", None
        if kind == "other":
            return "That isn't a video, song or subtitle file", None
        if not self.ed:
            return f"Drop to open {shorten(os.path.basename(p), 40)} in the editor", ("open", p)
        where = self._drop_target(x_root, y_root)
        if where[0] == "track":
            row, T = where[1], where[2]
            name = self._ed_track_name(row)
            if row[0] == "v" and kind == "video" and has_v:
                return f"Drop to add it to {name} at {fmt_clock(T)}", ("video", p, row, T)
            if row[0] == "a":
                what = "its sound" if kind == "video" else "it"
                return f"Drop to add {what} to {name} at {fmt_clock(T)}", ("sound", p, row, T)
            return "Sound goes on an audio track: drop it on Audio 1", None
        return f"Drop to open {shorten(os.path.basename(p), 32)} or add it to your edit", ("choose", p, kind)

    def _drop_show(self, text, x_root=None, y_root=None, plan=None):
        self.drop_hint.configure(text=f"   {text}   ",
                                 fg_color=ACCENT if plan else ("#475467", "#3A404C"))
        self.drop_hint.place(relx=0.5, rely=1.0, y=-26, anchor="s")
        self.drop_hint.lift()
        if self.ed:
            cv = self.ed_tl
            cv.delete("drop")
            if plan and plan[0] in ("video", "sound"):
                g = self._ed_geo()
                y0, y1 = g["rows"][plan[2]]
                x = self._ed_x(plan[3])
                acc = self._ed_color(ACCENT)
                cv.create_rectangle(g["x0"] - 4 * g["sf"], y0, g["x1"] + 4 * g["sf"], y1, outline=acc,
                                    width=2, dash=(6, 4), tags=("drop",))
                cv.create_line(x, y0 - 4, x, y1 + 4, fill=acc, width=3, tags=("drop",))

    def _drop_clear(self):
        self.drop_hint.place_forget()
        if self.ed:
            self.ed_tl.delete("drop")

    def _drop_enter(self, e):
        self.drop_files = self._drop_paths(e.data)
        return self._drop_position(e)

    def _drop_position(self, e):
        text, plan = self._drop_plan(self.drop_files, e.x_root, e.y_root)
        self._drop_show(text, e.x_root, e.y_root, plan)
        return e.action if plan else "refuse_drop"

    def _drop_leave(self, e):
        self._drop_clear()
        return e.action

    def _drop(self, e):
        self._drop_clear()
        paths = self._drop_paths(e.data)
        self.handle_drop(paths, e.x_root, e.y_root)
        return e.action

    def handle_drop(self, paths, x_root, y_root):
        self._ensure_page("editor")
        text, plan = self._drop_plan(paths, x_root, y_root)
        if not plan or plan[0] == "unknown":
            if paths:
                self.show_toast(text if not plan else "Nothing to open there", 4000)
            return
        files = [p for p in paths if os.path.isfile(p)]
        if len(files) > 1:
            self.show_toast("Dropped several files: using the first one", 3500)
        kind = plan[0]
        if kind == "open":
            self.ed_load(plan[1])
        elif kind == "project":
            self.ed_open_project(plan[1])
        elif kind == "subs":
            self.show_page("editor")
            self._ed_read_sub_file(plan[1])
        elif kind == "video":
            self._ed_add_video_path(plan[1], plan[3], plan[2])
        elif kind == "sound":
            self._ed_add_audio_path(plan[1], plan[3], plan[2])
        elif kind == "choose":
            p, fk = plan[1], plan[2]
            self.show_page("editor")
            name = shorten(os.path.basename(p), 30)
            items = [{"label": f"Open {name}", "icon": "folder", "hint": "New edit",
                      "command": lambda: self.ed_load(p)}, None]
            if fk == "video" and self.ed_info["has_video"]:
                end = editor_engine.clip_end(self.ed, self.ed["clips"][-1], "v") if self.ed["clips"] else 0.0
                items += [{"label": "Add to the end of Video 1", "icon": "video",
                           "command": lambda: self._ed_add_video_path(p, end, "v")},
                          {"label": "Add on a new video track", "icon": "plus", "hint": "At the playhead",
                           "command": lambda: self._ed_drop_new_track(p)}]
            items.append({"label": "Add its sound to Audio 1" if fk == "video" else "Add to Audio 1",
                          "icon": "music", "hint": "At the playhead",
                          "command": lambda: self._ed_add_audio_path(p, self.ed_t, "a0")})
            self.popup.show(x_root, y_root, items)

    # ------------------------------------------------------ right-click menu
    def _build_context_menu(self):
        """Cut / Copy / Paste / Select all on every text field and text box."""
        self.popup = PopupMenu(self)
        self.ctx_target = None
        self.bind_class("Entry", "<Button-3>", self._ctx_show, add="+")
        self.bind_class("Text", "<Button-3>", self._ctx_show, add="+")

    def _ctx_show(self, event):
        w = event.widget
        self.ctx_target = w
        editable = str(w.cget("state")) == "normal"
        try:
            has_sel = bool(w.selection_get()) if isinstance(w, tk.Entry) else bool(w.tag_ranges("sel"))
        except tk.TclError:
            has_sel = False
        try:
            has_clip = bool(self.clipboard_get())
        except tk.TclError:
            has_clip = False
        self.popup.show(event.x_root, event.y_root, [
            {"label": "Cut", "icon": "scissors", "hint": "Ctrl+X", "enabled": editable and has_sel,
             "command": lambda: self._ctx_do("<<Cut>>")},
            {"label": "Copy", "icon": "copy", "hint": "Ctrl+C", "enabled": has_sel,
             "command": lambda: self._ctx_do("<<Copy>>")},
            {"label": "Paste", "icon": "paste", "hint": "Ctrl+V", "enabled": editable and has_clip,
             "command": lambda: self._ctx_do("<<Paste>>")},
            None,
            {"label": "Select all", "icon": "select_all", "hint": "Ctrl+A",
             "command": lambda: self._ctx_do("select_all")},
        ])
        return "break"

    def _ctx_do(self, action):
        w = self.ctx_target
        if w is None or not w.winfo_exists():
            return
        w.focus_set()  # also clears an entry's placeholder text before pasting
        if action == "select_all":
            if isinstance(w, tk.Entry):
                w.select_range(0, "end")
                w.icursor("end")
            else:
                w.tag_add("sel", "1.0", "end-1c")
            return
        if isinstance(w, tk.Entry):
            owner = w.master  # the CTkEntry: its grey placeholder is real text in the box
            if getattr(owner, "_placeholder_text_active", False):
                owner._deactivate_placeholder()
            if action == "<<Paste>>":
                try:
                    text = self.clipboard_get()
                except tk.TclError:
                    return
                try:  # replace the selection, like a normal text box
                    w.delete("sel.first", "sel.last")
                except tk.TclError:
                    pass
                w.insert("insert", text.strip())
                return
        w.event_generate(action)

    # ------------------------------------------------------------- variables
    def _init_vars(self):
        s = self.settings
        self.folder_var = tk.StringVar(value=s["folder"])
        self.kind_var = tk.StringVar(value=s["kind"])
        self.quality_var = tk.StringVar(value="Best")
        self.container_var = tk.StringVar(value=s["container"])
        self.afmt_var = tk.StringVar(value=s["audio_format"])
        self.abr_var = tk.StringVar(value=s["audio_bitrate"])
        self.subs_var = tk.BooleanVar(value=s["subs"])
        self.sublang_var = tk.StringVar(value=s["sub_lang"])
        self.thumb_var = tk.BooleanVar(value=s["embed_thumb"])
        self.meta_var = tk.BooleanVar(value=s["metadata"])
        self.sponsor_var = tk.BooleanVar(value=s["sponsorblock"])
        self.appearance_var = tk.StringVar(value=s["appearance"])
        self.concurrent_var = tk.StringVar(value=str(s["max_concurrent"]))
        self.speed_var = tk.StringVar(value=str(s["speed_limit_kb"]))
        self.template_var = tk.StringVar(value=s["template"])
        self.cookies_var = tk.StringVar(value=s["cookies_browser"])
        self.clip_var = tk.BooleanVar(value=s["clipboard_watch"])
        self.autofetch_var = tk.BooleanVar(value=s["auto_fetch"])
        self.sound_var = tk.BooleanVar(value=s["sound"])
        self.openwhendone_var = tk.BooleanVar(value=s["open_when_done"])
        self.history_search = tk.StringVar()
        self.history_search.trace_add("write", lambda *a: self.render_history())

    def save_settings(self, *_):
        s = self.settings
        s["folder"] = self.folder_var.get().strip() or DEFAULT_SETTINGS["folder"]
        s["kind"] = self.kind_var.get()
        p = self.quality_map.get(self.quality_var.get())
        s["quality"] = str(p) if p else "Best"
        s["container"] = self.container_var.get()
        s["audio_format"] = self.afmt_var.get()
        s["audio_bitrate"] = self.abr_var.get()
        s["subs"] = self.subs_var.get()
        s["sub_lang"] = self.sublang_var.get().strip() or "en"
        s["embed_thumb"] = self.thumb_var.get()
        s["metadata"] = self.meta_var.get()
        s["sponsorblock"] = self.sponsor_var.get()
        s["appearance"] = self.appearance_var.get()
        s["max_concurrent"] = self.concurrent_var.get()
        speed = self.speed_var.get().strip()
        s["speed_limit_kb"] = speed if speed.isdigit() else "0"
        self.throttle.set_kb(s["speed_limit_kb"])
        self._speed_show()
        s["template"] = self.template_var.get()
        s["cookies_browser"] = self.cookies_var.get()
        s["clipboard_watch"] = self.clip_var.get()
        s["auto_fetch"] = self.autofetch_var.get()
        s["sound"] = self.sound_var.get()
        s["open_when_done"] = self.openwhendone_var.get()
        try:
            save_json(SETTINGS_FILE, s)
        except OSError:
            pass

    # ------------------------------------------------------- design helpers
    def icon(self, name, size=18, color="auto", nudge=0):
        """Drawn icon that follows the light/dark theme. color: auto | white | (light, dark).
        nudge moves the glyph down by that many pixels, to line it up with text beside it."""
        key = (name, size, str(color), nudge)
        if key not in self._icons:
            pair = {"auto": TEXT2, "white": ("#FFFFFF", "#FFFFFF")}.get(color, color) \
                if isinstance(color, str) else color

            def make(hexcol):
                img = _draw_icon(name, _hex_rgba(hexcol), size)
                if not nudge:
                    return img
                k = img.height // size  # icons are drawn at 2x
                out = Image.new("RGBA", (img.width, img.height + 2 * nudge * k), (0, 0, 0, 0))
                out.paste(img, (0, 2 * nudge * k))
                return out
            self._icons[key] = ctk.CTkImage(light_image=make(pair[0]), dark_image=make(pair[1]),
                                            size=(size, size + 2 * nudge))
        return self._icons[key]

    def _sf(self):
        return ctk.ScalingTracker.get_widget_scaling(self)

    def _dot_photo(self, color, px):
        """A smooth round dot of px pixels in one colour, for canvases (cached)."""
        def make():
            m = _pill_mask(px, px, px / 2, ss=4)
            img = Image.new("RGBA", (px, px), _rgb(color) + (255,))
            img.putalpha(m)
            return ImageTk.PhotoImage(img)
        return _cached(("dot", color, px), make)

    def _measure(self, font, text):
        """Width in pixels of text in a canvas font (remembered)."""
        cache = self.__dict__.setdefault("_measures", {})
        key = (font, text)
        if key not in cache:
            cache[key] = tkfont.Font(font=font).measure(text)
        return cache[key]

    def _dot_img(self, color, size=8):
        key = ("dot", str(color), size)
        if key not in self._icons:
            def draw(hexcol):
                big = Image.new("RGBA", (size * 8, size * 8), (0, 0, 0, 0))
                ImageDraw.Draw(big).ellipse((0, 0, size * 8 - 1, size * 8 - 1), fill=_hex_rgba(hexcol))
                return big.resize((size * 2, size * 2), Image.LANCZOS)
            self._icons[key] = ctk.CTkImage(light_image=draw(color[0]), dark_image=draw(color[1]),
                                            size=(size, size))
        return self._icons[key]

    def dot(self, master, color):
        """A small, smoothly anti-aliased status dot. Change its colour with .set_color()."""
        lbl = ctk.CTkLabel(master, text="", width=8, height=8, image=self._dot_img(color))
        lbl.set_color = lambda c: lbl.configure(image=self._dot_img(c))
        return lbl

    def _aurora_fill(self, W, H, n, strength=1.0):
        """A dim stage lit by the two aurora lights from opposite corners (n: 0 light, 1 dark)."""
        base = _rgb(INPUT[n]) if n else (236, 238, 250)
        im = Image.new("RGBA", (W, H), base + (255,))
        a = (60 if n else 70) * strength
        im.alpha_composite(_glow(W, H, (-W * 0.25, -H * 0.4, W * 0.55, H * 0.6), H * 0.5, H * 0.35, int(a),
                                 GLOW_CYAN[n], GLOW_CYAN[n]))
        im.alpha_composite(_glow(W, H, (W * 0.45, H * 0.35, W * 1.25, H * 1.4), H * 0.5, H * 0.35, int(a * 1.2),
                                 GLOW_VIOLET[n], GLOW_VIOLET[n]))
        return im

    def placeholder(self, w, h, icon_name, radius=10):
        """Stand-in picture: a dim stage lit by the aurora, with the icon in the middle (drawn once, then reused)."""
        key = ("ph", w, h, icon_name)
        if key not in self._icons:
            imgs = []
            for n in (0, 1):
                W, H = w * 2, h * 2
                im = self._aurora_fill(W, H, n)
                ImageDraw.Draw(im).rounded_rectangle((0, 0, W - 1, H - 1), radius=radius * 2,
                                                     outline=_hex_rgba(BORDER[n]), width=2)
                ic = _draw_icon(icon_name, _hex_rgba(TEXT2[n])[:3] + (200,), max(14, min(w, h) // 3))
                im.alpha_composite(ic, ((W - ic.width) // 2, (H - ic.height) // 2))
                im.putalpha(_pill_mask(W, H, radius * 2))
                imgs.append(im)
            self._icons[key] = ctk.CTkImage(imgs[0], imgs[1], size=(w, h))
        return self._icons[key]

    def orb(self, name, size=36, tint="cyan"):
        """A small glass tile lit from inside, holding an icon: used beside tips and section titles."""
        key = ("orb", name, size, tint)
        if key not in self._icons:
            imgs = []
            for n in (0, 1):
                S = size * 2
                c1, c2 = (GLOW_CYAN[n], GLOW_VIOLET[n]) if tint == "cyan" else (GLOW_VIOLET[n], GLOW_CYAN[n])
                base = _rgb(CARD[n])
                fill = _gradient((S, S), _mix(base, c1, 0.30 if n else 0.20), _mix(base, c1, 0.14 if n else 0.10),
                                 _mix(base, c2, 0.10 if n else 0.08), _mix(base, c2, 0.22 if n else 0.16))
                im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
                rim = Image.new("RGBA", (S, S), _mix(base, c1, 0.45 if n else 0.35) + (255,))
                im.paste(rim, (0, 0), _pill_mask(S, S, S * 0.3))
                im.paste(fill, (0, 0), _pill_mask(S, S, S * 0.3 - 2, (2, 2, S - 2, S - 2)))
                ink = ACCENT_TEXT[n] if tint == "cyan" else VIOLET_TEXT[n]
                ic = _draw_icon(name, _hex_rgba(ink), int(size * 0.46))
                im.alpha_composite(ic, ((S - ic.width) // 2, (S - ic.height) // 2))
                imgs.append(im)
            self._icons[key] = ctk.CTkImage(imgs[0], imgs[1], size=(size, size))
        return self._icons[key]

    def hero_icon(self, name, size=64):
        """Empty-state emblem: an aurora glass tile floating in its own soft light. Drawn once per icon and size."""
        key = ("hero", name, size)
        if key not in self._icons:
            m = int(size * 0.55)
            full = size + 2 * m
            imgs = []
            for n in (0, 1):
                S = full * 2
                im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
                t0 = 2 * m
                im.alpha_composite(_glow(S, S, (t0 + size * 0.2, t0 + size * 0.4, t0 + 1.8 * size, t0 + 2.0 * size),
                                         size * 0.5, m * 0.62, 170 if n else 120, GLOW_CYAN[n], GLOW_VIOLET[n], q=2))
                tile = self.orb(name, size * 2).cget("dark_image" if n else "light_image")
                big = tile.resize((2 * size, 2 * size), Image.LANCZOS)
                if big.width != 2 * size:
                    big = big.resize((2 * size, 2 * size))
                ic_tile = Image.new("RGBA", (2 * size, 2 * size), (0, 0, 0, 0))
                ic_tile.alpha_composite(big)
                im.alpha_composite(ic_tile, (t0, t0))
                imgs.append(im)
            self._icons[key] = ctk.CTkImage(imgs[0], imgs[1], size=(full, full))
        return self._icons[key]

    def card(self, master, **kw):
        kw.setdefault("corner_radius", 18)
        kw.setdefault("fg_color", CARD)
        kw.setdefault("border_color", BORDER)
        return ctk.CTkFrame(master, border_width=1, **kw)

    def ghost(self, master, text, cmd, icon=None, color=TEXT2, height=36, border=True, tip=None, **kw):
        b = ctk.CTkButton(master, text=text, command=cmd,
                          image=self.icon(icon, 15, color, nudge=1 if text else 0) if icon else None, compound="left",
                          fg_color="transparent", hover_color=HOVER, text_color=color,
                          border_width=1 if border else 0, border_color=INPUT_BORDER, height=height,
                          width=kw.pop("width", height if not text else 40), font=self.F["button"],
                          corner_radius=kw.pop("corner_radius", 10), **kw)
        if tip:
            Tooltip(b, tip, self.fonts["text"])
        return b

    def soft(self, master, text, cmd, icon=None, height=34, **kw):
        return ctk.CTkButton(master, text=text, command=cmd,
                             image=self.icon(icon, 14, VIOLET_TEXT, nudge=1) if icon else None, compound="left",
                             fg_color=VIOLET_SOFT, hover_color=VIOLET_SOFT_HOVER, text_color=VIOLET_TEXT,
                             height=height, width=kw.pop("width", 40), font=self.F["button"],
                             corner_radius=kw.pop("corner_radius", 10), **kw)

    def primary(self, master, text, cmd, icon=None, height=40, font=None, icon_size=16, **kw):
        return ctk.CTkButton(master, text=text, command=cmd,
                             image=self.icon(icon, icon_size, ON_VIOLET, nudge=1) if icon else None, compound="left",
                             height=height, width=kw.pop("width", 40), font=font or self.F["button"],
                             text_color_disabled=FAINT, corner_radius=kw.pop("corner_radius", 10), **kw)

    def switch(self, master, var):
        return Switch(master, self, var, command=self.save_settings)

    def caption(self, master, text):
        return ctk.CTkLabel(master, text=text.upper(), font=self.F["caption"], text_color=MUTED, anchor="w",
                            height=16)

    def icon_tile(self, master, name, size=34, fg=ACCENT_SOFT, color=ACCENT_TEXT, radius=10):
        return ctk.CTkLabel(master, text="", image=self.icon(name, max(12, int(size * 0.46)), color),
                            fg_color=fg, corner_radius=radius, width=size, height=size)

    def field(self, master, icon_name=None, **entry_kw):
        """An input with an optional leading icon and a cyan focus ring."""
        f = ctk.CTkFrame(master, fg_color=INPUT, border_width=1, border_color=INPUT_BORDER, corner_radius=10)
        f.grid_columnconfigure(1, weight=1)
        if icon_name:
            ctk.CTkLabel(f, text="", image=self.icon(icon_name, 15, MUTED), width=18).grid(
                row=0, column=0, padx=(12, 2))
        e = ctk.CTkEntry(f, border_width=0, fg_color=INPUT, **entry_kw)
        e.grid(row=0, column=1, sticky="we", padx=(4 if icon_name else 6, 6), pady=2)
        e.bind("<FocusIn>", lambda _: f.configure(border_color=ACCENT), add="+")
        e.bind("<FocusOut>", lambda _: f.configure(border_color=INPUT_BORDER), add="+")
        return f, e

    def empty_state(self, master, icon_name, title, subtitle):
        f = ctk.CTkFrame(master, fg_color="transparent")
        ctk.CTkLabel(f, text="", image=self.hero_icon(icon_name, 60)).pack(pady=(0, 0))
        ctk.CTkLabel(f, text=title, font=ctk.CTkFont(family=self.fonts["display"], size=19)).pack()
        ctk.CTkLabel(f, text=subtitle, font=self.F["body"], text_color=MUTED).pack(pady=(4, 0))
        return f

    def _header(self, page, title, subtitle=""):
        head = ctk.CTkFrame(page, fg_color="transparent")
        head.grid(row=0, column=0, columnspan=2, sticky="we", pady=(6, 18))
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text=title, font=self.F["display"], anchor="w", height=36).grid(row=0, column=0,
                                                                                          sticky="w")
        sub = ctk.CTkLabel(head, text=subtitle, font=self.F["body"], text_color=MUTED, anchor="w", height=20)
        sub.grid(row=1, column=0, sticky="w")
        actions = ctk.CTkFrame(head, fg_color="transparent", width=1, height=1)
        actions.grid(row=0, column=1, rowspan=2, sticky="e")
        return sub, actions

    # --------------------------------------------------------------- toasts
    def _build_toast(self):
        """Toasts float in their own small borderless window, so their round ends show whatever is behind."""
        key = PopupMenu.KEY
        w = self.toast_win = tk.Toplevel(self)
        w.withdraw()
        w.overrideredirect(True)
        w.configure(bg=key)
        try:
            w.attributes("-transparentcolor", key)
        except tk.TclError:
            pass
        w.transient(self)
        box = ctk.CTkFrame(w, fg_color=TOAST_BG, bg_color=key, corner_radius=22, height=44)
        box.pack()
        self.toast_dot = ctk.CTkLabel(box, text="", width=8, image=self._dot_img(ACCENT))
        self.toast_dot.pack(side="left", padx=(20, 0), pady=12)
        self.toast = ctk.CTkLabel(box, text="", fg_color="transparent", text_color=TOAST_FG,
                                  font=self.F["body_semi"], height=20)
        self.toast.pack(side="left", padx=(10, 22), pady=12)

    def show_toast(self, text, ms=3000):
        self.toast.configure(text=text)
        bad = text.startswith(("Couldn't", "Failed", "The editor needs", "That isn't"))
        self.toast_dot.configure(image=self._dot_img(RED if bad else ACCENT))
        w = self.toast_win
        try:
            w.attributes("-alpha", self.attributes("-alpha"))  # stays as see-through as the main window
        except tk.TclError:
            pass
        w.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - w.winfo_reqwidth()) // 2
        y = self.winfo_rooty() + self.winfo_height() - w.winfo_reqheight() - int(28 * self._sf())
        w.geometry(f"+{x}+{y}")
        w.deiconify()
        w.lift()
        if self.toast_after:
            self.after_cancel(self.toast_after)
        self.toast_after = self.after(ms, w.withdraw)

    # ------------------------------------------------------------ theming
    def _on_appearance(self, mode=None):
        """Redraw everything the app paints itself (header, hero, glowing buttons and bars) in the new theme."""
        if getattr(self, "_retheme_job", None):
            self.after_cancel(self._retheme_job)

        def run():
            self._retheme_job = None
            self._themed = [w for w in self._themed if w.winfo_exists()]
            for w in self._themed:
                w.retheme()
            if hasattr(self, "hero"):
                self._hero_draw()
            if self.ed:
                self._ed_changed()
        self._retheme_job = self.after(30, run)

    # --------------------------------------------------------------- header
    def _build_sidebar(self):
        """The top bar with the pages (it replaced the old sidebar; the name stays for older callers)."""
        self.topbar = TopBar(self, self)
        self.topbar.grid(row=0, column=0, sticky="we")
        self.nav = {k: self.topbar for k, _, _ in TopBar.ITEMS}

    def show_page(self, name):
        self._ensure_page(name)
        self.pages[name].tkraise()
        self.current_page = name
        self.topbar.set_active(name)
        if name == "history" and self.history_dirty:
            self.render_history()

    def _update_nav_badge(self):
        pending = sum(1 for j in self.jobs if j.status in ("queued", "paused") or j.active)
        self.topbar.set_badge(pending)

    # --------------------------------------------------------- download page
    def _build_search_view(self, page):
        self.search_results, self.search_words = [], ""
        self.search_view = view = self.card(page)
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(view, fg_color="transparent")
        head.grid(row=0, column=0, sticky="we", padx=20, pady=(14, 6))
        ctk.CTkLabel(head, text="Search results", font=self.F["title"]).pack(side="left")
        self.search_count = ctk.CTkLabel(head, text="", font=self.F["small"], text_color=MUTED)
        self.search_count.pack(side="left", padx=12)
        self.ghost(head, "Close", lambda: self._show_lower(self.tips_card), "close", height=30,
                   border=False).pack(side="right")
        self.search_list = ctk.CTkScrollableFrame(view, fg_color="transparent")
        self.search_list.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 12))

    def _build_download_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        self.dl_page = page
        sf = self._sf()
        self.hero_compact, self.hero_focus, self.hero_status = False, False, ("", "idle")
        self._hero_job = None
        # the hero: aurora light, headline and the link capsule, painted on one canvas
        self.hero = tk.Canvas(page, highlightthickness=0, bd=0, bg=self._ed_color(BG), height=round(312 * sf))
        self.hero.grid(row=1, column=0, sticky="we")
        self.hero.bind("<Configure>", lambda e: self._hero_schedule(), add="+")
        self.url_entry = ctk.CTkEntry(self.hero, border_width=0, fg_color=CAPSULE, bg_color=CAPSULE, height=40,
                                      font=self.F["hero_input"], text_color=TEXT,
                                      placeholder_text="Paste a link, or type words to search")
        self.url_entry.bind("<Return>", lambda e: self.fetch())
        self.url_entry.bind("<KeyRelease>", lambda e: self._label_fetch(), add="+")
        self.url_entry.bind("<FocusIn>", lambda e: self._hero_set(focus=True), add="+")
        self.url_entry.bind("<FocusOut>", lambda e: self._hero_set(focus=False), add="+")
        self.hero_btns = []
        for ic, cmd, tip in (("paste", self.paste_url, "Paste the link you copied and fetch it"),
                             ("batch", self.open_batch, "Batch: add many links at once")):
            b = ctk.CTkButton(self.hero, text="", image=self.icon(ic, 17, MUTED), width=42, height=42,
                              corner_radius=21, fg_color=CAPSULE, bg_color=CAPSULE, hover_color=HOVER,
                              command=cmd)
            Tooltip(b, tip, self.fonts["text"])
            self.hero_btns.append(b)
        self.fetch_btn = GlowButton(self.hero, self, "Fetch", self.fetch, "search", height=46, width=112,
                                    bg=CAPSULE, font_size=14, icon_size=15, margin=10, backdrop=self._hero_behind)
        self._hero_faces = {}  # the last few hero pictures: {key: (photo, picture)}

        # start view: tips, shown until a link is fetched
        self.tips_card = start = ctk.CTkFrame(page, fg_color="transparent")
        start.grid_columnconfigure((0, 2), weight=1)
        tips = ctk.CTkFrame(start, fg_color="transparent")
        tips.grid(row=0, column=1, sticky="n", pady=(10, 0))
        for i, (ic, t) in enumerate((
                ("paste", "Copy a YouTube link anywhere. It's picked up automatically."),
                ("download", "Enter fetches the link  ·  Ctrl+Enter downloads  ·  Ctrl+L focuses the link box."),
                ("queue", "Playlists: tick exactly the videos you want. Each playlist gets its own folder."),
                ("music", "Audio mode saves MP3, M4A, OPUS, FLAC or WAV, with cover art and tags."),
                ("pause", "Pause any download and resume it later, even after closing the app."),
                ("globe", f"Works with about {SITE_COUNT:,} websites, not just YouTube."))):
            cell = ctk.CTkFrame(tips, fg_color="transparent")
            cell.grid(row=i // 3, column=i % 3, sticky="nw", padx=14, pady=10)
            ctk.CTkLabel(cell, text="", image=self.orb(ic, 36, "cyan" if i % 2 == 0 else "violet")).pack(
                side="left", anchor="n")
            ctk.CTkLabel(cell, text=t, font=self.F["body"], text_color=TEXT2, anchor="w", justify="left",
                         wraplength=236).pack(side="left", anchor="n", padx=(12, 0), pady=(7, 0))
        self.dl_note = note = ctk.CTkFrame(page, fg_color="transparent")
        ctk.CTkLabel(note, text="", image=self.icon("check", 12, MUTED), width=14).pack(side="left")
        ctk.CTkLabel(note, text="Only download videos you own or have permission to download.",
                     font=self.F["small"], text_color=MUTED).pack(side="left", padx=(7, 0))

        self._build_search_view(page)

        # results: preview and options, shown once a link is fetched
        self.results = res = ctk.CTkFrame(page, fg_color="transparent")
        res.grid_columnconfigure(0, weight=1)
        res.grid_rowconfigure(0, weight=1)
        left = ctk.CTkFrame(res, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(1, weight=1)

        prev = self.card(left)
        prev.grid(row=0, column=0, sticky="we")
        prev.grid_columnconfigure(1, weight=1)
        self.blank_thumb = self.placeholder(272, 153, "video", 12)
        self.thumb_label = ctk.CTkLabel(prev, text="", image=self.blank_thumb)
        self.thumb_label.grid(row=0, column=0, rowspan=4, padx=16, pady=16, sticky="nw")
        self.title_label = ctk.CTkLabel(prev, text="No video loaded", font=self.F["preview_title"], anchor="w",
                                        justify="left", wraplength=360)
        self.title_label.grid(row=0, column=1, sticky="we", padx=(4, 20), pady=(20, 4))
        self.channel_label = ctk.CTkLabel(prev, text="Paste a link above and press Fetch to see a preview here.",
                                          text_color=MUTED, font=self.F["body"], anchor="w", justify="left",
                                          wraplength=360)
        self.channel_label.grid(row=1, column=1, sticky="we", padx=(4, 20))
        self.chips = ctk.CTkFrame(prev, fg_color="transparent", width=1, height=1)
        self.chips.grid(row=2, column=1, sticky="nw", padx=(4, 20), pady=(12, 0))
        self.load_pl_btn = self.soft(prev, "Load the whole playlist", lambda: self.fetch(self.info_url, playlist=True),
                                     "queue", height=32)
        self.cover_btn = self.soft(prev, "Save cover image", self.save_cover, "download", height=32)
        self.back_btn = self.ghost(prev, "Back to results", lambda: self._show_lower(self.search_view),
                                   height=30, border=False)
        self.signin_btn = self.soft(prev, "Open sign-in settings", self.show_sign_in,
                                    "settings", height=32)
        prev.bind("<Configure>", lambda e: [w.configure(wraplength=max(200, int(
            e.width / prev._get_widget_scaling()) - 272 - 70)) for w in (self.title_label, self.channel_label)],
            add="+")

        self.desc_card = self.card(left)
        self.desc_card.grid_columnconfigure(0, weight=1)
        self.desc_card.grid_rowconfigure(1, weight=1)
        self.caption(self.desc_card, "Description").grid(row=0, column=0, sticky="w", padx=20, pady=(16, 6))
        self.desc_box = ctk.CTkTextbox(self.desc_card, wrap="word", fg_color="transparent", font=self.F["body"])
        self.desc_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))

        self.pl_card = self.card(left)
        self.pl_card.grid_columnconfigure(0, weight=1)
        self.pl_card.grid_rowconfigure(1, weight=1)
        plh = ctk.CTkFrame(self.pl_card, fg_color="transparent")
        plh.grid(row=0, column=0, sticky="we", padx=20, pady=(14, 6))
        ctk.CTkLabel(plh, text="Playlist", font=self.F["title"]).pack(side="left")
        self.pl_count = ctk.CTkLabel(plh, text="", font=self.F["small"], text_color=ACCENT_TEXT,
                                     fg_color=ACCENT_SOFT, corner_radius=8, height=24)
        self.pl_count.pack(side="left", padx=12)
        self.ghost(plh, "None", lambda: self.pl_select(False), height=30, border=False).pack(side="right")
        self.ghost(plh, "All", lambda: self.pl_select(True), height=30, border=False).pack(side="right", padx=4)
        self.pl_list = ctk.CTkScrollableFrame(self.pl_card, fg_color="transparent")
        self.pl_list.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 12))

        # right column: options
        right = self.card(res, width=376)
        right.grid(row=0, column=1, sticky="ns")
        right.grid_propagate(False)
        right.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)
        opt = ctk.CTkScrollableFrame(right, fg_color="transparent")
        opt.grid(row=0, column=0, sticky="nsew", padx=(8, 4), pady=(10, 0))
        opt.grid_columnconfigure((0, 1), weight=1)
        r = 0

        def cap(text, top=20):
            nonlocal r
            self.caption(opt, text).grid(row=r, column=0, columnspan=2, sticky="w", padx=12, pady=(top, 8))
            r += 1

        cap("Format", 8)
        ctk.CTkSegmentedButton(opt, values=["Video", "Audio"], variable=self.kind_var, height=38,
                               font=self.F["body_semi"], command=lambda v: self._update_kind()).grid(
            row=r, column=0, columnspan=2, sticky="we", padx=12)
        r += 1
        self.kind_row = r
        r += 1

        self.video_frame = ctk.CTkFrame(opt, fg_color="transparent")
        self.video_frame.grid_columnconfigure((0, 1), weight=1)
        for col, text in ((0, "Quality"), (1, "Container")):
            ctk.CTkLabel(self.video_frame, text=text, text_color=MUTED, font=self.F["small"], height=18).grid(
                row=0, column=col, sticky="w", padx=(2 if col == 0 else 10, 0), pady=(0, 4))
        self.quality_menu = ctk.CTkOptionMenu(self.video_frame, variable=self.quality_var, dynamic_resizing=False,
                                              height=36, font=self.F["body"], dropdown_font=self.F["body"],
                                              values=self._standard_quality_labels(), command=self.save_settings)
        self.quality_menu.grid(row=1, column=0, sticky="we")
        ctk.CTkOptionMenu(self.video_frame, variable=self.container_var, values=CONTAINERS, height=36,
                          font=self.F["body"], dropdown_font=self.F["body"],
                          command=self.save_settings).grid(row=1, column=1, sticky="we", padx=(8, 0))

        self.audio_frame = ctk.CTkFrame(opt, fg_color="transparent")
        self.audio_frame.grid_columnconfigure((0, 1), weight=1)
        for col, text in ((0, "Audio format"), (1, "Bitrate (kbps)")):
            ctk.CTkLabel(self.audio_frame, text=text, text_color=MUTED, font=self.F["small"], height=18).grid(
                row=0, column=col, sticky="w", padx=(2 if col == 0 else 10, 0), pady=(0, 4))
        ctk.CTkOptionMenu(self.audio_frame, variable=self.afmt_var, values=AUDIO_FORMATS, height=36,
                          font=self.F["body"], dropdown_font=self.F["body"],
                          command=lambda v: (self._update_kind(), self.save_settings())).grid(row=1, column=0,
                                                                                              sticky="we")
        self.abr_menu = ctk.CTkOptionMenu(self.audio_frame, variable=self.abr_var, values=BITRATES, height=36,
                                          font=self.F["body"], dropdown_font=self.F["body"],
                                          command=self.save_settings)
        self.abr_menu.grid(row=1, column=1, sticky="we", padx=(8, 0))
        self.audio_size = ctk.CTkLabel(self.audio_frame, text="", text_color=MUTED, font=self.F["small"], height=18)
        self.audio_size.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))

        cap("Save to")
        frow = ctk.CTkFrame(opt, fg_color="transparent")
        frow.grid(row=r, column=0, columnspan=2, sticky="we", padx=12)
        r += 1
        frow.grid_columnconfigure(0, weight=1)
        ffld, fent = self.field(frow, "folder", textvariable=self.folder_var, height=32, font=self.F["small"])
        ffld.grid(row=0, column=0, sticky="we")
        self.ghost(frow, "", self.browse_folder, "folder", height=38, tip="Choose folder").grid(row=0, column=1,
                                                                                          padx=(8, 0))
        ctk.CTkButton(opt, text="Open this folder", height=26, width=40, fg_color="transparent",
                      text_color=ACCENT_TEXT, hover_color=ACCENT_SOFT, font=self.F["small"], anchor="w",
                      command=lambda: self._open_folder(self.folder_var.get())).grid(row=r, column=0, sticky="w",
                                                                                     padx=8, pady=(6, 0))
        r += 1
        cap("Extras", 16)

        def switch_row(text, var, extra=None):
            nonlocal r
            row = ctk.CTkFrame(opt, fg_color="transparent")
            row.grid(row=r, column=0, columnspan=2, sticky="we", padx=12, pady=5)
            r += 1
            row.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(row, text=text, font=self.F["body"], text_color=TEXT2, anchor="w").grid(row=0, column=0,
                                                                                               sticky="w")
            if extra:
                extra(row).grid(row=0, column=1, padx=(6, 10))
            sw = self.switch(row, var)
            sw.grid(row=0, column=2, sticky="e")
            return sw

        self.subs_cb = switch_row("Subtitles", self.subs_var,
                                  lambda m: ctk.CTkEntry(m, textvariable=self.sublang_var, width=48, height=28,
                                                         font=self.F["small"], justify="center"))
        switch_row("Embed cover art", self.thumb_var)
        switch_row("Metadata & chapters", self.meta_var)
        switch_row("Skip sponsor segments", self.sponsor_var)

        cap("Trim  (optional)")
        for col, text in ((0, "Start"), (1, "End")):
            ctk.CTkLabel(opt, text=text, text_color=MUTED, font=self.F["small"], height=18).grid(
                row=r, column=col, sticky="w", padx=(14, 4) if col == 0 else (6, 12), pady=(0, 4))
        r += 1
        self.trim_start = ctk.CTkEntry(opt, placeholder_text="0:45", height=36, font=self.F["body"])
        self.trim_start.grid(row=r, column=0, sticky="we", padx=(12, 4))
        self.trim_end = ctk.CTkEntry(opt, placeholder_text="2:10", height=36, font=self.F["body"])
        self.trim_end.grid(row=r, column=1, sticky="we", padx=(4, 12))
        r += 1

        if not HAS_FFMPEG:
            ctk.CTkLabel(opt, text="ffmpeg not found: quality is limited and audio conversion and embedding "
                                   "are turned off.", text_color=RED, fg_color=RED_SOFT, corner_radius=10,
                         font=self.F["small"], justify="left", wraplength=300).grid(
                row=r, column=0, columnspan=2, sticky="we", padx=12, pady=(12, 4), ipady=8)
            r += 1
        ctk.CTkFrame(opt, height=8, width=1, fg_color="transparent").grid(row=r, column=0)

        self.dl_btn = GlowButton(right, self, "Download", self.add_current, "download", height=52, width=300,
                                 font_size=15, icon_size=18, margin=10)
        self.dl_btn.grid(row=1, column=0, sticky="we", padx=8, pady=(2, 0))
        self.ghost(right, "Download later…", self.schedule_current, "history", height=30, border=False).grid(
            row=2, column=0, pady=(0, 6))
        self._show_lower(self.tips_card)
        self._update_kind()
        self.set_status("Tip: copy a YouTube link anywhere and it appears here automatically.")

    # ---- the hero: drawn once per size and theme, then reused
    def _hero_set(self, **kw):
        changed = False
        for k, v in kw.items():
            if getattr(self, "hero_" + k) != v:
                setattr(self, "hero_" + k, v)
                changed = True
        if changed:
            if "compact" in kw:
                sf = self._sf()
                self.hero.configure(height=round((118 if self.hero_compact else 312) * sf))
            self._hero_draw()

    def _hero_schedule(self):
        """Redraw soon after a resize (once the size settles), right away if this size was drawn before."""
        if self._hero_job:
            self.after_cancel(self._hero_job)
        key = self._hero_key()
        if key and key in self._hero_faces:
            self._hero_draw()
        else:
            self._hero_job = self.after(70, self._hero_draw)

    def _hero_key(self):
        W, H = self.hero.winfo_width(), self.hero.winfo_height()
        if W < 100 or H < 40:
            return None
        return ("hero", W, H, _dark(), self.hero_compact, self.hero_focus)

    def _hero_capsule(self, W):
        """(x0, y0, x1, y1) of the link capsule, in canvas pixels."""
        sf = self._sf()
        cw = min(round(800 * sf), W - round(48 * sf))
        y0 = round((14 if self.hero_compact else 186) * sf)
        x0 = (W - cw) // 2
        return x0, y0, x0 + cw, y0 + round(66 * sf)

    def _hero_image(self, W, H, mode, compact, focus):
        sf = self._sf()
        bg = _rgb(BG[mode])
        img = Image.new("RGBA", (W, H), bg + (255,))
        cx = W / 2
        # the aurora: a ribbon of light drifting from cyan to violet, drawn small and blurred, then scaled up
        from PIL import ImageChops
        q = 6
        sw, sh = W // q + 1, H // q + 1
        ribbon = Image.new("L", (sw, sh), 0)
        d = ImageDraw.Draw(ribbon)
        import math
        span = min(W * 0.78, 1150 * sf)
        base_y = (66 if compact else 118) * sf
        amp = (10 if compact else 34) * sf
        for i in range(9):
            t = i / 8
            x = cx - span / 2 + span * t
            y = base_y + math.sin(t * math.pi * 1.6 + 0.6) * amp
            rx, ry = span / 7.5, (26 if compact else 58) * sf
            a = int((150 if mode else 120) * (0.55 + 0.45 * math.sin(t * math.pi)))
            d.ellipse(((x - rx) / q, (y - ry) / q, (x + rx) / q, (y + ry) / q), fill=a)
        ribbon = ribbon.filter(ImageFilter.GaussianBlur((22 if compact else 34) * sf / q))
        if not compact:  # a wide, faint halo under the headline
            halo = Image.new("L", (sw, sh), 0)
            ImageDraw.Draw(halo).ellipse(((cx - span * 0.42) / q, 40 * sf / q, (cx + span * 0.42) / q, 250 * sf / q),
                                         fill=60 if mode else 55)
            halo = halo.filter(ImageFilter.GaussianBlur(40 * sf / q))
            ribbon = ImageChops.add(ribbon, halo)
        ribbon = ribbon.resize((W, H), Image.BILINEAR)
        # fade out towards every edge, so the light never ends in a visible line
        from PIL import ImageChops
        ramp = Image.linear_gradient("L")
        vert = ramp.resize((1, H)).point(lambda v: int(255 * min(1.0, (255 - v) / 255 * 1.7)))
        top = ramp.resize((1, H)).point(lambda v: int(255 * min(1.0, v / 255 * (5.0 if compact else 4.0))))
        vert = ImageChops.multiply(vert, top).resize((W, H))
        edge = round(min(W * 0.16, 220 * sf))
        horiz = Image.new("L", (W, 1), 255)
        horiz.putdata([int(255 * min(1.0, x / edge, (W - 1 - x) / edge)) for x in range(W)])
        ribbon = ImageChops.multiply(ImageChops.multiply(ribbon, vert), horiz.resize((W, H)))
        light = _gradient((W, H), GLOW_CYAN[mode], GLOW_VIOLET[mode], GLOW_CYAN[mode], GLOW_VIOLET[mode])
        if not mode:  # at dawn the lights are paler
            light = Image.blend(light, Image.new("RGBA", (W, H), (255, 255, 255, 255)), 0.25)
        light.putalpha(ribbon)
        img.alpha_composite(light)
        # headline, with its last words in aurora light
        if not compact:
            self._hero_headline(img, W, mode, sf)
        # the capsule: a soft glow, then the body, then a hairline of light around it
        x0, y0, x1, y1 = self._hero_capsule(W)
        r = (y1 - y0) / 2
        if mode:
            img.alpha_composite(_glow(W, H, (x0, y0 + 4 * sf, x1, y1 + 4 * sf), r, 18 * sf, 120 if focus else 70,
                                      GLOW_CYAN[mode], GLOW_VIOLET[mode]))
        else:
            img.alpha_composite(_glow(W, H, (x0, y0 + 8 * sf, x1, y1 + 8 * sf), r, 16 * sf, 40, (60, 40, 140),
                                      (60, 40, 140)))
            if focus:
                img.alpha_composite(_glow(W, H, (x0, y0, x1, y1), r, 10 * sf, 90, GLOW_CYAN[mode], GLOW_VIOLET[mode]))
        bw = round((2 if focus else 1) * sf)
        rim = _gradient((W, H), _rgb(ACCENT_LINE[mode]), _rgb(VIOLET[mode]), _rgb(ACCENT_LINE[mode]), _rgb(VIOLET[mode]))
        if not focus:
            soft_rim = _rgb(BORDER_STRONG[mode]) if mode else _rgb(INPUT_BORDER[mode])
            rim = Image.blend(rim, Image.new("RGBA", (W, H), soft_rim + (255,)), 0.55 if mode else 0.62)
        img.paste(rim, (0, 0), _pill_mask(W, H, r, (x0, y0, x1, y1)))
        img.paste(Image.new("RGBA", (W, H), _rgb(CAPSULE[mode]) + (255,)), (0, 0),
                  _pill_mask(W, H, r - bw, (x0 + bw, y0 + bw, x1 - bw, y1 - bw)))
        return ImageTk.PhotoImage(img), img

    def _hero_behind(self):
        """(key, picture) of the hero behind the Fetch button, so its glow can spill over the capsule."""
        key = self._hero_key()
        face = self._hero_faces.get(key)
        pos = getattr(self, "_fetch_pos", None)
        if not face or not pos:
            return None, None
        x, y, w, h = pos
        return (key, pos), face[1].crop((x, y, x + w, y + h))

    def _hero_headline(self, img, W, mode, sf):
        from PIL import ImageFont
        size = round(46 * sf)
        font = _cached(("hfont", size), lambda: self._headline_font(size))
        if font is None:
            return
        a, b = "Save anything ", "you love"
        d = ImageDraw.Draw(img)
        wa, wb = d.textlength(a, font=font), d.textlength(b, font=font)
        x = round((W - wa - wb) / 2)
        y = round(70 * sf)
        d.text((x, y), a, font=font, fill=_rgb(TEXT[mode]) + (255,))
        mask = Image.new("L", img.size, 0)
        ImageDraw.Draw(mask).text((x + wa, y), b, font=font, fill=255)
        lo, hi = round(x + wa), round(x + wa + wb)
        c1 = (34, 211, 238) if mode else (8, 145, 178)
        c2 = (196, 181, 253) if mode else (124, 58, 237)
        row = Image.new("RGBA", (img.width, 1))
        row.putdata([_mix(c1, c2, min(max((x - lo) / max(hi - lo, 1), 0.0), 1.0)) + (255,) for x in range(img.width)])
        img.paste(row.resize(img.size), (0, 0), mask)
        del ImageFont

    @staticmethod
    def _headline_font(size):
        from PIL import ImageFont
        fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        try:
            f = ImageFont.truetype(os.path.join(fonts, "SegUIVar.ttf"), size)
            f.set_variation_by_name("Semibold Display")
            return f
        except Exception:  # noqa: BLE001  (older Windows: plain Segoe UI Semibold)
            for name in ("seguisb.ttf", "segoeui.ttf"):
                try:
                    return ImageFont.truetype(os.path.join(fonts, name), size)
                except OSError:
                    continue
        return None

    def _hero_draw(self):
        self._hero_job = None
        if not self.winfo_viewable():  # paint the light once the window is on screen, not before
            self._hero_job = self.after(40, self._hero_draw)
            return
        cv = self.hero
        key = self._hero_key()
        if not key:
            return
        _, W, H, mode, compact, focus = key
        sf = self._sf()
        if key not in self._hero_faces:
            if len(self._hero_faces) >= 6:
                self._hero_faces.pop(next(iter(self._hero_faces)))
            self._hero_faces[key] = self._hero_image(W, H, mode, compact, focus)
        face = self._hero_faces[key][0]
        C = lambda pair: pair[mode]  # noqa: E731
        cv.configure(bg=C(BG))
        cv.delete("all")
        cv.create_image(0, 0, image=face, anchor="nw")
        cx = W // 2
        if not compact:
            # a quiet line above the headline
            efont = (self.fonts["small"], -round(12 * sf))
            text = "Video  ·  Music  ·  Playlists  ·  Editor"
            cv.create_text(cx, round(46 * sf), text=text, fill=C(MUTED), font=efont)
            sub = f"Paste a link from about {SITE_COUNT:,} websites. Preview it, pick a format, and it's yours."
            cv.create_text(cx, round(150 * sf), text=sub, fill=C(TEXT2), font=(self.fonts["text"], -round(15 * sf)))
        x0, y0, x1, y1 = self._hero_capsule(W)
        cy = (y0 + y1) // 2
        cv.create_image(x0 + round(24 * sf), cy, image=self._ed_icon_photo("link", round(18 * sf), C(ACCENT_TEXT)),
                        anchor="w")
        fw, fh = round((112 + 20) * sf), round((46 + 20) * sf)
        fx, fy = x1 - round(6 * sf) - fw + round(10 * sf), cy - fh // 2
        self._fetch_pos = (fx, fy, fw, fh)
        cv.create_window(fx, fy, window=self.fetch_btn, anchor="nw", width=fw, height=fh)
        self.fetch_btn._draw()
        bx = fx + round(4 * sf)
        for b in reversed(self.hero_btns):
            cv.create_window(bx, cy, window=b, anchor="e")
            bx -= round(44 * sf)
        ex0 = x0 + round(54 * sf)
        cv.create_window(ex0, cy, window=self.url_entry, anchor="w", width=max(60, bx - ex0 - round(8 * sf)))
        # status line under the capsule
        text, kind = self.hero_status
        col = {"idle": C(FAINT), "busy": C(ACCENT_LINE), "ok": C(GREEN), "error": C(RED)}[kind]
        ink = {"idle": C(MUTED), "busy": C(TEXT2), "ok": C(TEXT2), "error": C(RED)}[kind]
        sfont = (self.fonts["text"], -round(12.5 * sf))
        sy = y1 + round(20 * sf)
        tw = self._measure(sfont, text)
        maxw = x1 - x0 - round(40 * sf)
        if tw > maxw:
            tw = maxw
        sx = cx - (tw + round(14 * sf)) // 2
        dot = self._dot_photo(col, round(7 * sf))
        cv.create_image(sx, sy, image=dot, anchor="w")
        cv.create_text(sx + round(14 * sf), sy, text=text, fill=ink, font=sfont, anchor="w", width=maxw)

    def set_status(self, text, kind="idle"):
        self.hero_status = (text, kind)
        if hasattr(self, "hero"):
            self._hero_draw()

    def _standard_quality_labels(self):
        self.quality_map = {"Best": None, **{f"{p}p": p for p in STANDARD_P}}
        labels = list(self.quality_map)
        self.quality_var.set(self._pick_quality(labels))
        return labels

    def _pick_quality(self, labels):
        pref = self.settings.get("quality", "Best")
        if pref == "Best" or not pref.isdigit():
            return labels[0]
        pref = int(pref)
        for lab in labels:
            p = self.quality_map.get(lab)
            if p and p <= pref:
                return lab
        return labels[-1]

    def _update_kind(self):
        if self.kind_var.get() == "Video":
            self.audio_frame.grid_forget()
            self.video_frame.grid(row=self.kind_row, column=0, columnspan=2, sticky="we", padx=12, pady=(16, 0))
            self.subs_cb.configure(state="normal")
        else:
            self.video_frame.grid_forget()
            self.audio_frame.grid(row=self.kind_row, column=0, columnspan=2, sticky="we", padx=12, pady=(16, 0))
            self.subs_cb.configure(state="disabled")
            lossless = self.afmt_var.get() in ("FLAC", "WAV")
            self.abr_menu.configure(state="disabled" if lossless else "normal")
        self.save_settings()

    def _show_lower(self, card):
        """Show the start view (tips) or the results, with the description or playlist under the preview."""
        page = self.dl_page
        start = card is self.tips_card
        searching = card is self.search_view
        self.search_view.grid_forget()
        if searching:
            self.tips_card.grid_forget()
            self.dl_note.grid_forget()
            self.results.grid_forget()
            self.search_view.grid(row=2, column=0, sticky="nsew", pady=(16, 0))
        elif start:  # the hero and tips sit in the middle of the page, the note at its foot
            self.results.grid_forget()
            self.tips_card.grid(row=2, column=0, sticky="nsew")
            self.dl_note.grid(row=4, column=0, pady=(8, 0))
        else:  # the capsule moves to the top, the preview and options fill the page
            self.tips_card.grid_forget()
            self.dl_note.grid_forget()
            for c in (self.desc_card, self.pl_card):
                c.grid_forget()
            card.grid(row=1, column=0, sticky="nsew", pady=(16, 0))
            self.results.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        page.grid_rowconfigure(0, weight=1 if start else 0)
        page.grid_rowconfigure(2, weight=0 if start else 1)
        page.grid_rowconfigure(3, weight=2 if start else 0)
        self._hero_set(compact=card is not self.tips_card)

    def _fetch_failed(self, msg):
        """A link that couldn't be read: say so in the preview, and keep the options and Download at hand."""
        self.title_label.configure(text="Couldn't load this link")
        self.channel_label.configure(text="You can still try to download it with the options on the right.",
                                     text_color=MUTED)
        self.thumb_label.configure(image=self.blank_thumb)
        self._set_chips([])
        self.load_pl_btn.grid_forget()
        self.cover_btn.grid_forget()
        if msg in (SIGN_IN_NEEDED, COOKIES_UNREADABLE):
            self.signin_btn.grid(row=4, column=0, sticky="w", padx=16, pady=(0, 16))
        else:
            self.signin_btn.grid_forget()
        if any(e["url"] == self.url_entry.get().strip() for e in self.search_results):
            self.back_btn.grid(row=4, column=1, sticky="e", padx=(4, 20), pady=(0, 16))
        else:
            self.back_btn.grid_forget()
        self.desc_box.configure(state="normal")
        self.desc_box.delete("1.0", "end")
        self.desc_box.insert("1.0", msg)
        self.desc_box.configure(state="disabled")
        self._show_lower(self.desc_card)

    def paste_url(self):
        try:
            text = self.clipboard_get().strip()
        except tk.TclError:
            return
        self.url_entry.delete(0, "end")
        self.url_entry.insert(0, text)
        self.fetch()

    def browse_folder(self):
        d = filedialog.askdirectory(initialdir=self.folder_var.get() or DEFAULT_SETTINGS["folder"])
        if d:
            self.folder_var.set(os.path.normpath(d))
            self.save_settings()

    def _open_folder(self, d):
        d = d or DEFAULT_SETTINGS["folder"]
        os.makedirs(d, exist_ok=True)
        os.startfile(d)

    # ---------------------------------------------------------------- fetch
    def fetch(self, url=None, playlist=None):
        url = (url or self.url_entry.get()).strip()
        if not url:
            self.set_status("Paste a link first.", "error")
            return
        if url != self.url_entry.get().strip():
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, url)
        if not is_link(url):
            self.search(url)
            return
        self._label_fetch()
        self.fetch_token += 1
        is_pl = playlist if playlist is not None else (
            "list=" in url and "watch?" not in url and "youtu.be/" not in url)
        self.set_status("Fetching info…", "busy")
        self.fetch_btn.configure(state="disabled")  # the status line says "Fetching info…"
        threading.Thread(target=self._fetch_worker, args=(url, is_pl, self.fetch_token), daemon=True).start()

    def _fetch_worker(self, url, is_pl, tok):
        opts = {"quiet": True, "no_warnings": True, "skip_download": True,
                "noplaylist": not is_pl, "extract_flat": "in_playlist"}
        if self.settings.get("cookies_browser", "None") != "None":
            opts["cookiesfrombrowser"] = (self.settings["cookies_browser"].lower(),)
        try:
            with _ytdlp().YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
            if info.get("_type") == "playlist":
                info["entries"] = [e for e in (info.get("entries") or []) if e]
            thumb = info.get("thumbnail")
            if not thumb:
                thumbs = info.get("thumbnails") or []
                if not thumbs and info.get("entries"):
                    thumbs = info["entries"][0].get("thumbnails") or []
                thumb = thumbs[-1].get("url") if thumbs else None
            img = None
            info["_cover"] = thumb
            if thumb:
                try:
                    img = load_image(thumb)
                except Exception:
                    img = None
            self.events.put(("info", tok, url, info, img))
        except Exception as e:
            self.events.put(("fetch_error", tok, clean_err(e)))

    def save_cover(self):
        """The cover art on its own, as a picture file in the download folder."""
        if not self.info or not self.info.get("_cover"):
            return
        url = self.info["_cover"]
        folder = self.folder_var.get() or DEFAULT_SETTINGS["folder"]
        title = self.info.get("title") or "cover"
        self.set_status("Saving the cover image…", "busy")

        def work():
            try:
                image = load_image(url)
                os.makedirs(folder, exist_ok=True)
                name = sanitize_filename(shorten(title, 80)) + " - cover"
                path, n = os.path.join(folder, name + ".jpg"), 2
                while os.path.exists(path):
                    path, n = os.path.join(folder, f"{name} ({n}).jpg"), n + 1
                image.save(path, "JPEG", quality=95)
                self.events.put(("cover", f"Cover saved: {os.path.basename(path)}", "ok"))
            except Exception as e:
                self.events.put(("cover", "Couldn't save the cover: " + clean_err(e), "error"))

        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- search
    def _label_fetch(self):
        text = self.url_entry.get().strip()
        label = "Search" if text and not is_link(text) else "Fetch"
        if label != getattr(self, "_fetch_label", "Fetch"):
            self._fetch_label = label
            self.fetch_btn.configure(text=label)

    def search(self, words):
        """Look the words up on YouTube and list what comes back."""
        self.fetch_token += 1
        self._label_fetch()
        self.set_status("Searching…", "busy")
        self.fetch_btn.configure(state="disabled")
        tok = self.fetch_token

        def work():
            try:
                opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": True,
                        "extractor_args": {"youtubetab": {"approximate_date": [""]}}}
                with _ytdlp().YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(f"ytsearch20:{words}", download=False)
                found = [e for e in info.get("entries") or [] if e and e.get("url")]
                self.events.put(("search", tok, words, found))
            except Exception as e:
                self.events.put(("search_error", tok, clean_err(e)))

        threading.Thread(target=work, daemon=True).start()

    def _show_results(self, words, found):
        self.search_results, self.search_words = found, words
        for w in self.search_list.winfo_children():
            w.destroy()
        self.search_count.configure(text=f"{len(found)} for “{shorten(words, 40)}”")
        blank = self.placeholder(128, 72, "video", 8)
        for e in found:
            row = ctk.CTkFrame(self.search_list, fg_color="transparent")
            row.pack(fill="x", padx=4, pady=4)
            row.grid_columnconfigure(1, weight=1)
            pic = ctk.CTkLabel(row, text="", image=blank)
            pic.grid(row=0, column=0, rowspan=2, padx=(4, 14))
            title = ctk.CTkLabel(row, text=shorten(e.get("title") or "Untitled", 90), font=self.F["body_semi"],
                                 anchor="w", justify="left")
            title.grid(row=0, column=1, sticky="swe")
            about = ctk.CTkFrame(row, fg_color="transparent")
            about.grid(row=1, column=1, sticky="nw")
            channel = e.get("channel") or e.get("uploader") or ""
            if channel:
                ctk.CTkLabel(about, text=channel, font=self.F["small"], text_color=TEXT2, height=20).pack(side="left")
            if e.get("channel_is_verified"):
                tick = ctk.CTkLabel(about, text="", image=self.icon("check", 11, ACCENT_TEXT), width=18, height=20)
                tick.pack(side="left", padx=(3, 0))
                Tooltip(tick, "Verified channel", self.fonts["text"])
            facts = [fmt_views(e.get("view_count")), fmt_age(e.get("timestamp")),
                     fmt_duration(e.get("duration")) if e.get("duration") else ""]
            facts = "   ·   ".join(f for f in facts if f)
            if facts:
                ctk.CTkLabel(about, text=("   ·   " if channel else "") + facts, font=self.F["small"],
                             text_color=MUTED, height=20).pack(side="left")
            self.soft(row, "Select", lambda u=e["url"]: self.fetch(u), height=32, width=80).grid(
                row=0, column=2, rowspan=2, padx=(10, 8))
            for w in (pic, title):
                w.bind("<Button-1>", lambda ev, u=e["url"]: self.fetch(u))
                w.configure(cursor="hand2")
            thumbs = e.get("thumbnails") or []
            if thumbs:
                self._load_result_thumb(pic, thumbs[0].get("url"), found)
        self.search_list._parent_canvas.yview_moveto(0)
        self._show_lower(self.search_view)

    def _load_result_thumb(self, label, url, found):
        def work():
            if found is not self.search_results:  # a newer search replaced this one
                return
            try:
                self.events.put(("search_thumb", label, load_image(url)))
            except Exception:
                pass

        self.thumb_pool.submit(work)

    def _set_chips(self, items):
        for w in self.chips.winfo_children():
            w.destroy()
        row = None
        for i, text in enumerate(t for t in items if t):
            if i % 3 == 0:
                row = ctk.CTkFrame(self.chips, fg_color="transparent", width=1, height=1)
                row.pack(anchor="w", pady=(0, 6))
            ctk.CTkLabel(row, text=text, font=self.F["small"], text_color=TEXT2, fg_color=INPUT,
                         corner_radius=13, height=26).pack(side="left", padx=(0, 6), ipadx=9)

    def _show_info(self, url, info, img):
        self.info, self.info_url = info, url
        self.signin_btn.grid_forget()
        is_pl = info.get("_type") == "playlist"
        self.title_label.configure(text=shorten(info.get("title") or "Untitled", 120))
        channel = info.get("channel") or info.get("uploader") or ""
        if img:
            self.thumb_ref = ctk.CTkImage(rounded_image(img, 272, 153, 12), size=(272, 153))
            self.thumb_label.configure(image=self.thumb_ref)
        else:
            self.thumb_label.configure(image=self.blank_thumb)
        if any(e["url"] == url for e in self.search_results):
            self.back_btn.grid(row=4, column=1, sticky="e", padx=(4, 20), pady=(0, 16))
        else:
            self.back_btn.grid_forget()
        if info.get("_cover"):
            self.cover_btn.grid(row=4, column=0, sticky="w", padx=16, pady=(0, 16))
        else:
            self.cover_btn.grid_forget()

        if is_pl:
            entries = info["entries"]
            self.channel_label.configure(text=channel or "Playlist", text_color=TEXT2)
            total = sum(e.get("duration") or 0 for e in entries)
            self._set_chips(["Playlist", f"{len(entries)} videos", fmt_duration(total) if total else ""])
            self.load_pl_btn.grid_forget()
            for w in self.pl_list.winfo_children():
                w.destroy()
            self.pl_vars = []
            for i, e in enumerate(entries, 1):
                var = tk.BooleanVar(value=True)
                row = ctk.CTkFrame(self.pl_list, fg_color="transparent")
                row.pack(fill="x", padx=4, pady=1)
                row.grid_columnconfigure(2, weight=1)
                ctk.CTkCheckBox(row, text="", variable=var, width=22, checkbox_width=18, checkbox_height=18,
                                command=self._update_dl_button).grid(row=0, column=0, padx=(8, 4), pady=5)
                ctk.CTkLabel(row, text=f"{i:02d}", font=self.F["small"], text_color=FAINT, width=26).grid(
                    row=0, column=1)
                ctk.CTkLabel(row, text=shorten(e.get("title") or e.get("id") or "?", 72), font=self.F["body"],
                             text_color=TEXT2, anchor="w").grid(row=0, column=2, sticky="we", padx=8)
                ctk.CTkLabel(row, text=fmt_duration(e.get("duration")), font=self.F["small"],
                             text_color=MUTED).grid(row=0, column=3, padx=(4, 12))
                self.pl_vars.append((var, i, e))
            self._show_lower(self.pl_card)
            self.quality_menu.configure(values=self._standard_quality_labels())
            self.audio_size.configure(text="")
        else:
            self.channel_label.configure(text=channel, text_color=TEXT2)
            site = info.get("extractor_key", "Youtube")
            self._set_chips([fmt_duration(info.get("duration")),
                             f"{fmt_compact(info.get('view_count'))} views" if info.get("view_count") else "",
                             fmt_date(info.get("upload_date")),
                             f"{fmt_compact(info.get('like_count'))} likes" if info.get("like_count") else "",
                             site if site != "Youtube" else ""])
            if "list=" in url:
                self.load_pl_btn.grid(row=3, column=1, sticky="w", pady=(6, 16))
            else:
                self.load_pl_btn.grid_forget()
            self.desc_box.configure(state="normal")
            self.desc_box.delete("1.0", "end")
            self.desc_box.insert("1.0", info.get("description") or "No description.")
            self.desc_box.configure(state="disabled")
            self._show_lower(self.desc_card)
            opts, best_audio = quality_options(info)
            self.quality_map = dict((lab, p) for lab, p in opts)
            labels = [lab for lab, _ in opts]
            self.quality_menu.configure(values=labels)
            self.quality_var.set(self._pick_quality(labels))
            self.audio_size.configure(text=f"Source audio ≈ {fmt_bytes(best_audio)}" if best_audio else "")
        self._update_dl_button()

    def pl_select(self, value):
        for var, _, _ in self.pl_vars:
            var.set(value)
        self._update_dl_button()

    def _update_dl_button(self):
        if self.info and self.info.get("_type") == "playlist":
            n = sum(v.get() for v, _, _ in self.pl_vars)
            self.pl_count.configure(text=f"  {n} of {len(self.pl_vars)} selected  ")
            self.dl_btn.configure(text=f"Download {n} video{'s' if n != 1 else ''}")
        else:
            self.dl_btn.configure(text="Download")

    # ------------------------------------------------------------ add jobs
    def gather_choices(self, allow_trim=True):
        def parse(text, label):
            text = text.strip()
            if not text:
                return None
            v = parse_duration(text)
            if v is None:
                raise ValueError(f"Can't read the {label} time “{text}”. Use a format like 1:30 or 90.")
            return v

        start = parse(self.trim_start.get(), "start") if allow_trim else None
        end = parse(self.trim_end.get(), "end") if allow_trim else None
        if start is not None and end is not None and end <= start:
            raise ValueError("The trim end time must be after the start time.")
        p = self.quality_map.get(self.quality_var.get())
        return {
            "kind": self.kind_var.get(), "height": p, "quality": f"{p}p" if p else "Best",
            "container": self.container_var.get(), "audio_format": self.afmt_var.get(),
            "audio_bitrate": self.abr_var.get(), "subs": self.subs_var.get(),
            "sub_lang": self.sublang_var.get().strip() or "en", "embed_thumb": self.thumb_var.get(),
            "metadata": self.meta_var.get(), "sponsorblock": self.sponsor_var.get(),
            "start": start, "end": end,
            "folder": self.folder_var.get().strip() or DEFAULT_SETTINGS["folder"],
        }

    def add_current(self):
        new = self.current_jobs()
        if new:
            self._enqueue(new)
            self.trim_start.delete(0, "end")
            self.trim_end.delete(0, "end")

    def current_jobs(self):
        """The downloads described by the Download page right now (None if something is missing)."""
        url = self.url_entry.get().strip()
        if not url:
            self.set_status("Paste a link first.", "error")
            return
        if not is_link(url):
            self.search(url)
            return
        try:
            choices = self.gather_choices()
        except ValueError as e:
            messagebox.showwarning("Check the trim times", str(e))
            return
        self.save_settings()
        new = []
        if self.info and self.info_url == url and self.info.get("_type") == "playlist":
            sub = sanitize_filename(self.info.get("title") or "Playlist", restricted=False).replace("%", "_")
            folder = os.path.join(choices["folder"], sub)
            for var, idx, e in self.pl_vars:
                if not var.get():
                    continue
                c = dict(choices, folder=folder, index=idx, start=None, end=None)
                eurl = e.get("url") or f"https://www.youtube.com/watch?v={e.get('id')}"
                thumbs = e.get("thumbnails") or []
                new.append(Job(eurl, e.get("title") or eurl, c, title_is_url=not e.get("title"),
                               thumb_url=thumbs[-1].get("url") if thumbs else None))
            if not new:
                messagebox.showinfo("Nothing selected", "Tick at least one video in the playlist.")
                return
        elif self.info and self.info_url == url:
            new.append(Job(self.info.get("webpage_url") or url, self.info.get("title") or url, choices,
                           thumb_url=self.info.get("thumbnail")))
        else:
            new.append(Job(url, url, choices, title_is_url=True))
        return new

    def _enqueue(self, jobs, show=True):
        for j in jobs:
            self.jobs.append(j)
            self._make_job_widget(j)
        self._refresh_queue_empty()
        self._update_nav_badge()
        self.show_toast(f"Added {len(jobs)} item{'s' if len(jobs) != 1 else ''} to the queue")
        if show:
            self.show_page("queue")

    @staticmethod
    def _set_icon(win, delay=0):
        """Use our icon in the title bar and taskbar (CTkToplevel resets it after ~200 ms)."""
        if os.path.isfile(ICON_FILE):
            def apply():
                try:
                    win.iconbitmap(ICON_FILE)
                except tk.TclError:
                    pass
            win.after(delay, apply) if delay else apply()

    def _dialog(self, title, subtitle, size):
        top = ctk.CTkToplevel(self)
        top.title(title)
        self._set_icon(top, delay=260)
        top.geometry(size)
        top.transient(self)
        top.after(150, top.lift)
        top.grid_columnconfigure(0, weight=1)
        top.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(top, fg_color="transparent")
        head.grid(row=0, column=0, sticky="we", padx=26, pady=(24, 14))
        ctk.CTkLabel(head, text=title, font=ctk.CTkFont(family=self.fonts["display"], size=22),
                     anchor="w").pack(anchor="w")
        ctk.CTkLabel(head, text=subtitle, font=self.F["body"], text_color=MUTED, anchor="w", justify="left",
                     wraplength=560).pack(anchor="w", pady=(2, 0))
        foot = ctk.CTkFrame(top, fg_color="transparent")
        foot.grid(row=2, column=0, sticky="we", padx=26, pady=(14, 22))
        return top, foot

    def open_batch(self):
        top, foot = self._dialog("Batch download",
                                 "Paste one link per line. The format options from the Download page are "
                                 "used for all of them.", "640x480")
        box = ctk.CTkTextbox(top, wrap="none", border_width=1, border_color=INPUT_BORDER, font=self.F["body"],
                             text_color=TEXT)
        box.grid(row=1, column=0, sticky="nsew", padx=26)
        box.focus_set()

        def add():
            urls = [u.strip() for u in box.get("1.0", "end").splitlines() if u.strip()]
            urls = [u for u in urls if u.startswith("http") or "youtu" in u]
            if not urls:
                messagebox.showinfo("No links", "Paste at least one link.", parent=top)
                return
            choices = self.gather_choices(allow_trim=False)
            self._enqueue([Job(u, u, dict(choices), title_is_url=True) for u in urls])
            top.destroy()

        self.primary(foot, "Add to queue", add, "download", height=40, width=150).pack(side="right")
        self.ghost(foot, "Cancel", top.destroy, height=40, width=90).pack(side="right", padx=8)

    def open_sites(self):
        top, foot = self._dialog("Supported websites",
                                 f"Downloads run on yt-dlp, which works with about {SITE_COUNT:,} websites.",
                                 "720x700")
        body = ctk.CTkScrollableFrame(top, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=16)
        body.grid_columnconfigure(0, weight=1)

        def section(title):
            c = self.card(body)
            c.pack(fill="x", pady=(0, 12), padx=(10, 4))
            c.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(c, text=title, font=self.F["title"], anchor="w").grid(row=0, column=0, columnspan=2,
                                                                               sticky="w", padx=20, pady=(16, 8))
            return c

        c = section("YouTube: fully supported")
        for i, t in enumerate(("Videos and Shorts, in any available quality up to 4K/8K",
                               "YouTube Music: save songs as MP3, M4A, OPUS, FLAC or WAV",
                               "Playlists and channels: pick which videos to download",
                               "Live streams once they've ended, plus subtitles, chapters and thumbnails")):
            self.icon_tile(c, "check", 22, GREEN_SOFT, GREEN, 7).grid(row=i + 1, column=0, padx=(20, 10), pady=4)
            ctk.CTkLabel(c, text=t, font=self.F["body"], text_color=TEXT2, anchor="w").grid(row=i + 1, column=1,
                                                                                         sticky="w")
        ctk.CTkFrame(c, height=10, width=1, fg_color="transparent").grid(row=9, column=0)

        c = section("Popular other sites")
        chips = ctk.CTkFrame(c, fg_color="transparent")
        chips.grid(row=1, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 6))
        for i, name in enumerate(("Vimeo", "Dailymotion", "X (Twitter)", "Facebook", "Instagram", "TikTok",
                                  "Reddit", "Twitch", "SoundCloud", "Bandcamp", "Mixcloud", "Bilibili", "Rumble",
                                  "TED", "Streamable", "Pinterest", "Archive.org")):
            ctk.CTkLabel(chips, text=name, font=self.F["small"], text_color=TEXT2, fg_color=INPUT,
                         corner_radius=14, height=28).grid(row=i // 6, column=i % 6, padx=(0, 6), pady=(0, 6),
                                                          sticky="w", ipadx=9)
        ctk.CTkLabel(c, text="…and many news, sports and education sites.", font=self.F["small"],
                     text_color=MUTED).grid(row=2, column=0, columnspan=2, sticky="w", padx=20, pady=(0, 16))

        c = section("Good to know")
        for i, (ic, color, soft_bg, t) in enumerate((
                ("link", ACCENT_TEXT, ACCENT_SOFT,
                 "Some sites (Instagram, Facebook, private or age-restricted videos) need you to be signed in. "
                 "Sign in on that site in your browser, then choose it under Settings → Use cookies from."),
                ("close", RED, RED_SOFT,
                 "Copy-protected (DRM) services can't be downloaded: Netflix, Prime Video, Disney+, Hulu, "
                 "Spotify, Apple Music and similar."),
                ("retry", ACCENT_TEXT, ACCENT_SOFT,
                 "Websites change often. If a site stops working, use Settings → Update yt-dlp."),
                ("paste", ACCENT_TEXT, ACCENT_SOFT,
                 "The clipboard pickup only watches for YouTube links. For other sites, paste the link yourself."),
                ("check", GREEN, GREEN_SOFT, "Only download videos you own or have permission to download."))):
            self.icon_tile(c, ic, 22, soft_bg, color, 7).grid(row=i + 1, column=0, padx=(20, 10), pady=5,
                                                               sticky="n")
            ctk.CTkLabel(c, text=t, font=self.F["body"], text_color=TEXT2, anchor="w", justify="left",
                         wraplength=520).grid(row=i + 1, column=1, sticky="w", padx=(0, 20), pady=5)
        ctk.CTkFrame(c, height=10, width=1, fg_color="transparent").grid(row=9, column=0)

        c = section("Check a link")
        row = ctk.CTkFrame(c, fg_color="transparent")
        row.grid(row=1, column=0, columnspan=2, sticky="we", padx=20)
        row.grid_columnconfigure(0, weight=1)
        fld, entry = self.field(row, "link", height=36, font=self.F["body"],
                                placeholder_text="Paste any video link to see if it's supported")
        fld.grid(row=0, column=0, sticky="we")
        res = ctk.CTkFrame(c, fg_color="transparent")
        res.grid(row=2, column=0, columnspan=2, sticky="we", padx=20, pady=(10, 18))
        dot = self.dot(res, FAINT)
        dot.pack(side="left")
        result = ctk.CTkLabel(res, text="The result appears here.", font=self.F["small"], text_color=MUTED,
                              anchor="w", justify="left", wraplength=560)
        result.pack(side="left", padx=9)

        def check(*_):
            url = entry.get().strip()
            if not url:
                return
            hits = [ie for ie in _ytdlp().extractor.gen_extractor_classes()
                    if ie.ie_key() != "Generic" and ie.suitable(url)]
            if hits and hits[0].ie_key() == "KnownDRM":
                color, text = RED, "This site uses copy protection (DRM), so it can't be downloaded."
            elif hits:
                color, text = GREEN, f"Supported: handled by yt-dlp's “{hits[0].IE_NAME}” module."
            else:
                color, text = AMBER, ("No dedicated support for this site. The app will still try (it can often "
                                      "find a video on an ordinary web page), but it may not work.")
            dot.set_color(color)
            result.configure(text=text, text_color=color)

        self.primary(row, "Check", check, height=40, width=90).grid(row=0, column=1, padx=(8, 0))
        entry.bind("<Return>", check)

        self.ghost(foot, "Full list online", lambda: webbrowser.open(SUPPORTED_LIST_URL), "link",
                   height=40).pack(side="left")
        self.primary(foot, "Done", top.destroy, height=40, width=100).pack(side="right")

    # ------------------------------------------------------------ queue page
    def _build_queue_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        self.queue_stats, actions = self._header(page, "Queue", "")
        for text, cmd, ic, color in (("Pause all", self.pause_all, "pause", TEXT2),
                                     ("Resume all", self.resume_all, "play", TEXT2),
                                     ("Retry failed", self.retry_failed, "retry", TEXT2),
                                     ("Clear finished", self.clear_finished, "check", TEXT2),
                                     ("Cancel all", self.cancel_all, "close", RED)):
            self.ghost(actions, text, cmd, ic, color=color, height=36).pack(side="left", padx=(8, 0))
        tools = ctk.CTkFrame(page.winfo_children()[0], fg_color="transparent")
        tools.grid(row=2, column=0, columnspan=2, sticky="we", pady=(10, 0))
        self.soft(tools, "Convert files", self.open_convert, "retry", height=36).pack(side="left")
        self.speed_menu(tools).pack(side="right")
        ctk.CTkLabel(tools, text="Speed limit", font=self.F["small"], text_color=MUTED).pack(side="right", padx=8)
        self.queue_list = ctk.CTkScrollableFrame(page, fg_color="transparent")
        self.queue_list.grid(row=1, column=0, sticky="nsew")
        self.queue_empty = self.empty_state(self.queue_list, "queue", "Your queue is empty",
                                            "Downloads and exports you start will appear here.")
        self._refresh_queue_empty()

    def _refresh_queue_empty(self):
        if self.jobs:
            self.queue_empty.pack_forget()
        else:
            self.queue_empty.pack(pady=(100, 0))
        counts = {}
        for j in self.jobs:
            key = "active" if j.active else j.status
            counts[key] = counts.get(key, 0) + 1
        parts = [f"{counts[k]} {label}" for k, label in (("active", "downloading"), ("queued", "waiting"),
                                                        ("scheduled", "scheduled"), ("paused", "paused"),
                                                        ("done", "completed"),
                                                        ("error", "failed")) if counts.get(k)]
        self.queue_stats.configure(text="   ·   ".join(parts) if parts else "Nothing in the queue yet.")

    def _make_job_widget(self, job):
        card = self.card(self.queue_list, corner_radius=18)
        card.pack(fill="x", pady=(0, 12), padx=(0, 10))
        card.grid_columnconfigure(1, weight=1)
        card.grid_rowconfigure(3, weight=1)
        icon_name = {"Audio": "music", "Edit": "scissors", "File": "download"}.get(job.choices.get("kind"), "video")
        thumb = ctk.CTkLabel(card, text="", image=self.placeholder(176, 99, icon_name, 12))
        thumb.grid(row=0, column=0, rowspan=4, padx=(16, 20), pady=16, sticky="nw")
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.grid(row=0, column=1, sticky="we", padx=(0, 18), pady=(18, 0))
        top.grid_columnconfigure(0, weight=1)
        title = ctk.CTkLabel(top, text="", font=self.F["job_title"], anchor="w", height=22)
        title.grid(row=0, column=0, sticky="we")
        pill = ctk.CTkLabel(top, text="", font=self.F["caption"], corner_radius=11, height=22)
        pill.grid(row=0, column=1, sticky="e", padx=(12, 0), ipadx=9)
        meta = ctk.CTkLabel(card, text=job.summary(), text_color=MUTED, font=self.F["small"], anchor="w", height=18)
        meta.grid(row=1, column=1, sticky="we", padx=(0, 18), pady=(2, 0))
        bar = GlowBar(card, self, bg=CARD, height=6)
        bar.grid(row=2, column=1, sticky="we", padx=(0, 18), pady=(6, 0))
        bottom = ctk.CTkFrame(card, fg_color="transparent")
        bottom.grid(row=3, column=1, sticky="swe", padx=(0, 14), pady=(0, 14))
        bottom.grid_columnconfigure(0, weight=1)
        status = ctk.CTkLabel(bottom, text="", font=self.F["small"], text_color=MUTED, anchor="w", justify="left",
                              wraplength=460)
        status.grid(row=0, column=0, sticky="we")
        btns = ctk.CTkFrame(bottom, fg_color="transparent")
        btns.grid(row=0, column=1, sticky="e")
        job.widgets = {"card": card, "thumb": thumb, "title": title, "pill": pill, "bar": bar, "status": status,
                       "btns": btns}
        job.rendered_status = None
        job.dirty = True
        if job.thumb_url:
            self._load_job_thumb(job)

    def _load_job_thumb(self, job):
        url = job.thumb_url

        def work():
            try:
                img = load_image(url)
            except Exception:
                return
            self.events.put(("job_thumb", job, img))

        self.thumb_pool.submit(work)

    def _render_job(self, job):
        w = job.widgets
        if not w:
            return
        w["title"].configure(text=shorten(job.title, 78))
        text, bg, fg = STATUS_STYLE[job.status]
        if isinstance(job, ExportJob) and job.status == "processing":
            text = "CONVERTING" if isinstance(job, ConvertJob) else "EXPORTING"
        w["pill"].configure(text=text, fg_color=bg, text_color=fg)
        if job.status in ("queued", "scheduled", "error", "cancelled"):
            w["bar"].grid_remove()
        else:
            w["bar"].grid()
            w["bar"].configure(progress_color={"done": GREEN, "paused": AMBER}.get(job.status, ACCENT))
            w["bar"].set(job.progress)
        if job.status == "downloading":
            line = f"{job.phase}   ·   {job.detail}" if job.detail else job.phase
        else:
            line = job.detail
        w["status"].configure(text=line, text_color=RED if job.status == "error" else MUTED)
        if job.rendered_status != job.status:
            job.rendered_status = job.status
            for b in w["btns"].winfo_children():
                b.destroy()

            def btn(text, cmd, icon, kind="ghost"):
                """The main action as a labelled button; the others as round icon buttons with a hint."""
                if kind == "soft":
                    b = self.soft(w["btns"], text, cmd, icon, height=34, corner_radius=17)
                else:
                    b = self.ghost(w["btns"], "", cmd, icon, color=RED if kind == "danger" else TEXT2,
                                   height=34, width=34, border=False, tip=text, corner_radius=17)
                b.pack(side="left", padx=(6, 0))

            if job.status == "scheduled":
                btn("Start now", lambda: self.start_now(job), "play", "soft")
                btn("Cancel", lambda: self.cancel_job(job), "close", "danger")
            elif job.status == "queued" and isinstance(job, ExportJob):
                btn("Cancel", lambda: self.cancel_job(job), "close", "danger")
            elif job.status in ("queued", "downloading"):
                btn("Pause", lambda: self.pause_job(job), "pause")
                btn("Cancel", lambda: self.cancel_job(job), "close", "danger")
            elif job.status == "processing":
                btn("Cancel", lambda: self.cancel_job(job), "close", "danger")
            elif job.status == "paused":
                btn("Resume", lambda: self.resume_job(job), "play", "soft")
                btn("Cancel", lambda: self.cancel_job(job), "close", "danger")
            elif job.status == "done":
                if isinstance(job, FileJob):  # a downloaded program is never started from here
                    btn("Show in folder", lambda: reveal(job.filepath), "folder", "soft")
                else:
                    btn("Open", lambda: open_path(job.filepath) if job.filepath else None, "play", "soft")
                if not isinstance(job, FileJob) and job.filepath and editor_engine.available():
                    btn("Edit in the Editor", lambda: self.ed_load(job.filepath), "scissors")
                if not isinstance(job, FileJob):
                    btn("Show in folder", lambda: reveal(job.filepath or os.path.join(job.choices["folder"], "x")),
                        "folder")
                btn("Remove from the list", lambda: self.remove_job(job), "close")
            else:
                btn("Retry", lambda: self.retry_job(job), "retry", "soft")
                btn("Remove from the list", lambda: self.remove_job(job), "close")
        job.dirty = False

    def cancel_job(self, job):
        if job.status in ("queued", "paused", "scheduled"):
            job.status, job.detail, job.start_at = "cancelled", "", None
            job.remove_partials()
        elif job.active:
            job.cancel.set()
            job.detail = "Cancelling…"
        job.dirty = True

    def pause_job(self, job):
        if job.status == "queued" and not isinstance(job, ExportJob):
            job.status, job.detail = "paused", "Won't start until you resume it"
        elif job.status == "downloading":
            job.pause.set()
            job.detail = "Pausing…"
        job.dirty = True

    def resume_job(self, job):
        if job.status != "paused":
            return
        job.pause.clear()
        job.status, job.phase, job.detail = "queued", "Queued", "Resuming where it left off…"
        job.dirty = True

    def pause_all(self):
        for j in self.jobs:
            self.pause_job(j)

    def resume_all(self):
        for j in self.jobs:
            self.resume_job(j)

    def retry_job(self, job):
        job.cancel = threading.Event()
        job.pause.clear()
        job.status, job.phase, job.progress, job.detail = "queued", "Queued", 0.0, "Waiting in queue"
        job.dirty = True

    def remove_job(self, job):
        if job.active:
            return
        if job.widgets:
            job.widgets["card"].destroy()
        self.jobs.remove(job)
        self._refresh_queue_empty()
        self._update_nav_badge()

    def clear_finished(self):
        for j in [j for j in self.jobs if j.status in ("done", "cancelled")]:
            self.remove_job(j)

    def cancel_all(self):
        for j in self.jobs:
            self.cancel_job(j)

    def retry_failed(self):
        for j in self.jobs:
            if j.status in ("error", "cancelled"):
                self.retry_job(j)

    # ----------------------------------------------------------- job worker
    def _start_job(self, job):
        if isinstance(job, ExportJob):
            job.status, job.phase, job.progress, job.detail = "processing", "Exporting", 0.0, "Starting the export…"
            job.dirty = True
            run = self._run_convert if isinstance(job, ConvertJob) else self._run_export
            if isinstance(job, ConvertJob):
                job.phase, job.detail = "Converting", "Starting…"
            threading.Thread(target=run, args=(job,), daemon=True).start()
            return
        job.status, job.phase, job.detail = "downloading", "Starting", "Connecting…"
        job.dirty = True
        settings = dict(self.settings)
        run = self._run_file if isinstance(job, FileJob) else self._run_job
        threading.Thread(target=run, args=(job, settings), daemon=True).start()

    def _run_job(self, job, settings):
        def phook(d):
            for key in ("tmpfilename", "filename"):
                if d.get(key):
                    job.partials.add(d[key])
            if job.cancel.is_set() or job.pause.is_set():
                raise Cancelled("Stopped")
            info = d.get("info_dict") or {}
            if job.title_is_url and info.get("title"):
                job.title, job.title_is_url = info["title"], False
            if not job.thumb_url and info.get("thumbnail"):
                job.thumb_url = info["thumbnail"]
                self._load_job_thumb(job)
            if d["status"] == "downloading":
                self.throttle.feed((job.id, d.get("filename")), d.get("downloaded_bytes") or 0,
                                   lambda: job.cancel.is_set() or job.pause.is_set())
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes") or 0
                if total:
                    job.progress = min(done / total, 1.0)
                elif d.get("fragment_count"):
                    job.progress = (d.get("fragment_index") or 0) / d["fragment_count"]
                if job.choices["kind"] == "Video":
                    job.phase = "Downloading audio" if info.get("vcodec") == "none" else "Downloading video"
                else:
                    job.phase = "Downloading"
                bits = [f"{fmt_bytes(done)} of {fmt_bytes(total)}" if total else fmt_bytes(done)]
                if d.get("speed"):
                    bits.append(f"{fmt_bytes(d['speed'])}/s")
                if d.get("eta") is not None:
                    bits.append(f"{fmt_duration(d['eta'])} left")
                job.status, job.detail = "downloading", "   ·   ".join(bits)
                job.dirty = True

        def pphook(d):
            if d.get("status") == "started":
                name = d.get("postprocessor", "")
                job.status, job.progress = "processing", 1.0
                job.detail = next((v for k, v in PP_NAMES.items() if k in name), "Processing") + "…"
                job.dirty = True

        try:
            os.makedirs(job.choices["folder"], exist_ok=True)
            opts = build_opts(job, settings, phook, pphook)
            for attempt in range(1, 4):
                try:
                    with _ytdlp().YoutubeDL(opts) as ydl:
                        info = ydl.extract_info(job.url, download=True)
                    break
                except Exception as e:
                    # a site can refuse an address it has just given out; asking again gets a fresh one
                    if attempt == 3 or "HTTP Error 403" not in str(e) or job.cancel.is_set() or job.pause.is_set():
                        raise
                    job.detail = "The site refused the download. Trying again…"
                    job.dirty = True
                    job.cancel.wait(2 * attempt)
            if not info:
                raise RuntimeError("Nothing was downloaded.")
            if info.get("title"):
                job.title = info["title"]
            rd = info.get("requested_downloads") or []
            job.filepath = rd[-1].get("filepath") if rd else None
            size = os.path.getsize(job.filepath) if job.filepath and os.path.exists(job.filepath) else 0
            job.status, job.progress = "done", 1.0
            job.detail = f"{fmt_bytes(size)}   ·   {os.path.basename(job.filepath or '')}"
        except BaseException as e:  # noqa: BLE001 - surface every failure in the UI
            if job.cancel.is_set():
                job.status, job.detail = "cancelled", ""
                job.remove_partials()
            elif job.pause.is_set():
                job.status = "paused"
                job.detail = f"{job.progress * 100:.0f}% of current part saved. Resume continues from there."
            else:
                job.status, job.detail = "error", clean_err(e)
                job.remove_partials(thumbs_only=True)
        job.dirty = True
        self.events.put(("job_done", job))

    def _run_file(self, job, settings):
        def stop():
            return job.cancel.is_set() or job.pause.is_set()

        try:
            os.makedirs(job.choices["folder"], exist_ok=True)
            size, ranged, suggested = fastdl.inspect(job.url, job.headers)
            if not job.path:
                name = fastdl.safe_name(job.name or suggested)
                job.path = fastdl.unique_path(job.choices["folder"], name)
                job.title = os.path.basename(job.path)
            connections = int(settings.get("connections") or 8)
            mark = [time.monotonic(), None]  # for the speed shown on the card

            def progress(done):
                self.throttle.feed((job.id, job.path), done, stop)
                now = time.monotonic()
                if mark[1] is None:
                    mark[:] = now, done
                if size:
                    job.progress = min(done / size, 1.0)
                bits = [f"{fmt_bytes(done)} of {fmt_bytes(size)}" if size else fmt_bytes(done)]
                if now - mark[0] > 0.5:
                    speed = (done - mark[1]) / (now - mark[0])
                    bits.append(f"{fmt_bytes(speed)}/s")
                    if size and speed > 0:
                        bits.append(f"{fmt_duration((size - done) / speed)} left")
                    job.detail = "   ·   ".join(bits)
                    job.dirty = True

            job.phase = "Downloading"
            fastdl.download(job.url, job.path, size, ranged, connections, job.headers, stop, progress)
            job.filepath = job.path
            job.status, job.progress = "done", 1.0
            job.detail = f"{fmt_bytes(os.path.getsize(job.path))}   ·   {os.path.basename(job.path)}"
        except BaseException as e:  # noqa: BLE001
            if job.cancel.is_set():
                job.status, job.detail = "cancelled", ""
                job.remove_partials()
                job.path = None
            elif job.pause.is_set():
                job.status, job.detail = "paused", "Saved so far. Resume continues from there."
            else:
                job.status, job.detail = "error", clean_err(e)
        job.dirty = True
        self.events.put(("job_done", job))

    # ---------------------------------------------------------- browser extension
    def browser_link_apply(self):
        """Start or stop listening for the extension, following the setting."""
        on = self.settings.get("browser_link")
        if on and not self.bridge:
            def accepts(req):
                return req["type"] != "file" or fastdl.can_fetch(req["url"], {
                    k: v for k, v in (("Referer", req["referrer"]), ("User-Agent", req["agent"])) if v})

            self.bridge = bridge.start(lambda req: self.events.put(("browser", req)), accepts=accepts)
            if not self.bridge:
                self.show_toast("Couldn't connect to the browser: is Clipcub already open?", 5000)
        elif not on and self.bridge:
            self.bridge.shutdown()
            self.bridge.server_close()
            self.bridge = None

    def browser_add(self, req):
        folder = self.folder_var.get().strip() or DEFAULT_SETTINGS["folder"]
        if req["type"] == "file":
            headers = {k: v for k, v in (("Referer", req["referrer"]), ("User-Agent", req["agent"])) if v}
            job = FileJob(req["url"], folder, req["filename"], headers)
        else:
            try:
                choices = self.gather_choices(allow_trim=False)
            except ValueError:
                return
            job = Job(req["url"], req["title"] or req["url"], choices, title_is_url=True)
        self._enqueue([job], show=False)
        self.save_unfinished()

    def _on_job_done(self, job):
        if isinstance(job, ExportJob):
            getattr(self, "ed_reserved", set()).discard(job.out)
        if job.status == "done":
            size = os.path.getsize(job.filepath) if job.filepath and os.path.exists(job.filepath) else 0
            self.history.insert(0, {"title": job.title, "url": job.url, "path": job.filepath,
                                    "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                                    "size": size, "summary": job.summary()})
            del self.history[2000:]
            try:
                save_json(HISTORY_FILE, self.history)
            except OSError:
                pass
            self.history_dirty = True
            if self.current_page == "history":
                self.render_history()
            verb = "Converted" if isinstance(job, ConvertJob) else "Exported" if isinstance(job, ExportJob) else "Downloaded"
            self.show_toast(f"{verb}  ·  {shorten(job.title, 50)}")
        elif job.status == "error":
            self.show_toast(f"Failed  ·  {shorten(job.title, 50)}")
        if job.status in ("done", "error") and not any(j.active or j.status == "queued" for j in self.jobs):
            if self.sound_var.get():
                self.bell()
            if self.openwhendone_var.get() and job.status == "done":
                reveal(job.filepath)

    # ------------------------------------------------------------ editor page
    def _build_editor_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        self.ed_sub, actions = self._header(page, "Editor", "Open a video to trim, crop and adjust it.")
        self.ed_frame_btn = self.ghost(actions, "Save frame", self.ed_save_frame, "image", height=36,
                                       tip="Save the picture at the playhead as a PNG, next to the original")
        self.ed_save_btn = self.ghost(actions, "Save project", self.ed_save_project, "save", height=36,
                                      tip="Save this edit to a project file to carry on later  (Ctrl+S)")
        self.ed_open_btn = self.ghost(actions, "Open video", self.ed_open_dialog, "folder", height=36,
                                      tip="Open a video, a song or a saved project  (Ctrl+O)")
        self.ed_open_btn.pack(side="right")
        self.ed_project_path = None
        self.ed_saved_json = None
        self.ed_pending_project = None
        self.ed_redo = []
        self.ed_zoom = 1.0
        self.ed_scroll = 0.0
        self.ed_snap = None

        self.ed_info = None
        self.ed = None
        self.ed_undo = []
        self.ed_last_push = (None, 0.0)
        self.ed_t = 0.0
        self.ed_frame = None
        self.ed_frame_busy = False
        self.ed_frame_want = None
        self.ed_tiles = {}
        self.ed_tile_n = 0
        self.ed_token = 0
        self.ed_drag = None
        self.ed_sel = None
        self.ed_playing = False
        self.ed_play_job = None
        self.ed_xtiles = {}
        self.ed_resume = False
        self.ed_strip_photos = []
        self.ed_procs = []
        self.ed_waves = {}
        self.ed_in_gap = False
        self.ed_reserved = set()
        self.ed_photo = None
        self.ed_strip_photo = None
        self.ed_syncing = False

        # empty state (no file yet, or no ffmpeg)
        self.ed_empty = ctk.CTkFrame(page, fg_color="transparent")
        self.ed_empty.grid(row=1, column=0, sticky="nsew")
        inner = ctk.CTkFrame(self.ed_empty, fg_color="transparent")
        inner.place(relx=0.5, rely=0.42, anchor="center")
        if editor_engine.available():
            self.empty_state(inner, "scissors", "Open a video to start editing",
                             "Pick a file, or click Edit on anything in History or the Queue.").pack()
            GlowButton(inner, self, "Open video", self.ed_open_dialog, "folder", height=46, width=170, bg=BG,
                       font_size=14, icon_size=16).pack(pady=(14, 0))
            ctk.CTkLabel(inner, text="Your original file is never changed. Edits are saved as a new file.",
                         font=self.F["small"], text_color=FAINT).pack(pady=(14, 0))
        else:
            self.ed_open_btn.configure(state="disabled")
            self.empty_state(inner, "scissors", "The editor needs ffmpeg",
                             "Run Install.bat again to add it, then restart the app.").pack()

        # workspace
        self.ed_body = ctk.CTkFrame(page, fg_color="transparent")
        self.ed_body.grid_columnconfigure(0, weight=1)
        self.ed_body.grid_rowconfigure(0, weight=1)
        left = ctk.CTkFrame(self.ed_body, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(0, weight=1)

        pv = ctk.CTkFrame(left, fg_color=STAGE, border_width=1, border_color=STAGE_BORDER, corner_radius=18)
        pv.grid(row=0, column=0, sticky="nsew")
        pv.grid_columnconfigure(0, weight=1)
        pv.grid_rowconfigure(0, weight=1)
        self.ed_canvas = tk.Canvas(pv, bg=PREVIEW_BG, highlightthickness=0, bd=0, cursor="arrow")
        self.ed_canvas.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
        self.ed_canvas.bind("<Configure>", lambda e: self._ed_draw_preview())
        self.ed_canvas.bind("<ButtonPress-1>", self._ed_crop_press)
        self.ed_canvas.bind("<B1-Motion>", self._ed_crop_move)
        self.ed_canvas.bind("<ButtonRelease-1>", self._ed_preview_release)
        self.ed_canvas.bind("<MouseWheel>", self._ed_preview_wheel)

        tl = self.card(left)
        tl.grid(row=2, column=0, sticky="we")
        self.ed_left, self.ed_tl_card = left, tl
        self._ed_make_splitter(left)
        left.bind("<Configure>", lambda e: self._ed_left_resized(), add="+")
        tl.bind("<Configure>", lambda e: self._ed_tl_card_resized(), add="+")
        tl.grid_columnconfigure(0, weight=1)
        bar = ctk.CTkFrame(tl, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="we", padx=14, pady=(12, 8))
        bar.grid_columnconfigure(4, weight=1)
        self.ghost(bar, "", lambda: self._ed_step(-1), "chev_left", height=34, width=34,
                   tip="Previous frame  (Left arrow)").grid(row=0, column=0)
        self.ed_play_btn = self.soft(bar, "Play", self.ed_play, "play", height=34, width=92)
        self.ed_play_btn.grid(row=0, column=1, padx=6)
        Tooltip(self.ed_play_btn, "Play or pause  (Space). Click or drag the timeline to jump anywhere.",
                self.fonts["text"])
        self.ghost(bar, "", lambda: self._ed_step(1), "chev_right", height=34, width=34,
                   tip="Next frame  (Right arrow)").grid(row=0, column=2)
        self.ed_time = ctk.CTkLabel(bar, text="0:00.0 / 0:00.0", font=self.F["body_semi"], text_color=TEXT2)
        self.ed_time.grid(row=0, column=3, padx=(14, 0))
        # edit tools: beside the transport when there's room, on their own row in a narrow window
        etools = ctk.CTkFrame(bar, fg_color="transparent")
        etools.grid(row=0, column=5, sticky="e")
        self.ghost(etools, "Split", self.ed_split, "split", height=34,
                   tip="Cut the clip at the playhead into two clips  (S)"
                   ).pack(side="left", padx=(0, 6))
        self.ed_remove_btn = self.ghost(etools, "Delete", self.ed_delete_clip, "trash", height=34,
                                        tip="Delete the selected clip  (Delete or Backspace). "
                                            "Drag a clip to move it; hold Alt to stop it snapping.")
        self.ed_remove_btn.pack(side="left", padx=(0, 6))
        self.ghost(etools, "", self.ed_close_gaps, "magnet", height=34,
                   tip="Close gaps: slide the clips together so there are no gaps").pack(side="left", padx=(0, 6))
        self.ghost(etools, "", self.ed_undo_last, "undo", height=34, width=34, tip="Undo  (Ctrl+Z)").pack(
            side="left")
        self.ghost(etools, "", self.ed_redo_last, "redo", height=34, width=34, tip="Redo  (Ctrl+Y)").pack(
            side="left", padx=(6, 0))
        transport = [w for w in bar.winfo_children() if w is not etools]
        self.ed_compact = None

        def fit_bar(_=None):
            sf = bar._get_widget_scaling()
            need = sum(w.winfo_reqwidth() for w in transport) + etools.winfo_reqwidth() + int(40 * sf)
            compact = bar.winfo_width() < need
            if compact == self.ed_compact:
                return
            self.ed_compact = compact
            if compact:
                etools.grid_configure(row=1, column=0, columnspan=6, sticky="w", pady=(8, 0))
                self.ed_cuts.grid_configure(row=1, column=0, columnspan=2, padx=0, pady=(2, 0))
            else:
                etools.grid_configure(row=0, column=5, columnspan=1, sticky="e", pady=0)
                self.ed_cuts.grid_configure(row=0, column=1, columnspan=1, padx=(16, 0), pady=0)

        bar.bind("<Configure>", fit_bar, add="+")

        self.ed_tl = tk.Canvas(tl, height=150, highlightthickness=0, bd=0, cursor="hand2")
        self.ed_tl.grid(row=1, column=0, sticky="we", padx=(6, 14))
        self.ed_tl.bind("<Configure>", lambda e: self._ed_timeline_resized())
        self.ed_tl.bind("<ButtonPress-1>", self._ed_tl_press)
        self.ed_tl.bind("<B1-Motion>", self._ed_tl_move)
        self.ed_tl.bind("<ButtonRelease-1>", self._ed_tl_release)
        self.ed_tl.bind("<Button-3>", self._ed_tl_menu)
        self.ed_tl.bind("<Control-MouseWheel>", self._ed_wheel_zoom)
        self.ed_tl.bind("<MouseWheel>", self._ed_wheel_scroll)
        self.ed_tl.bind("<Shift-MouseWheel>", self._ed_wheel_scroll)
        info = ctk.CTkFrame(tl, fg_color="transparent")
        info.grid(row=2, column=0, sticky="we", padx=16, pady=(8, 12))
        info.grid_columnconfigure(1, weight=1)
        self.ed_keep = ctk.CTkLabel(info, text="", font=self.F["small"], text_color=MUTED, height=18)
        self.ed_keep.grid(row=0, column=0, sticky="w")
        self.ed_cuts = ctk.CTkLabel(info, text="", font=self.F["small"], text_color=ACCENT_TEXT, height=18)
        self.ed_cuts.grid(row=0, column=1, sticky="w", padx=(16, 0))
        self.ed_len = ctk.CTkLabel(info, text="", font=self.F["small"], text_color=MUTED, height=18)
        self.ed_len.grid(row=0, column=2, sticky="e")
        zoom = ctk.CTkFrame(info, fg_color="transparent")
        zoom.grid(row=0, column=3, sticky="e", padx=(14, 0))
        self.ghost(zoom, "", lambda: self.ed_zoom_by(1 / 1.6), "zoom_out", height=26, width=30, border=False,
                   tip="Zoom out  (minus key)").pack(side="left")
        self.ed_zoom_lbl = ctk.CTkButton(zoom, text="Fit", width=46, height=26, fg_color="transparent",
                                         hover_color=HOVER, text_color=TEXT2, font=self.F["small"],
                                         command=lambda: self.ed_zoom_by(0))
        self.ed_zoom_lbl.pack(side="left")
        Tooltip(self.ed_zoom_lbl, "Show the whole timeline. Ctrl + mouse wheel zooms where you point; "
                                  "the wheel scrolls when zoomed in.", self.fonts["text"])
        self.ghost(zoom, "", lambda: self.ed_zoom_by(1.6), "zoom_in", height=26, width=30, border=False,
                   tip="Zoom in  (plus key)").pack(side="left")

        # tools
        right = ctk.CTkFrame(self.ed_body, fg_color="transparent", width=330)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)
        tools = ctk.CTkScrollableFrame(right, fg_color="transparent", width=300)
        tools.grid(row=0, column=0, sticky="nsew")
        self.ed_tools = tools

        self.ed_acc = {}  # tool sections: key -> {card, head, body, title, summary, chev, icon}
        self.ed_acc_open = None
        self.ed_acc_before = None  # what was open before the Selected clip section opened by itself

        def section(title, master=tools, key=None, icon=None):
            """A tool section that folds: a header (icon, title, live summary, chevron) and the tools below it.
            Returns the body, where the tools go; the card is body.card."""
            if master is not tools:  # Export: always open, no header
                c = self.card(master)
                c.grid_columnconfigure(0, weight=1)
                self.caption(c, title).grid(row=0, column=0, columnspan=3, sticky="w", padx=16, pady=(14, 8))
                return c
            return self._ed_acc_section(tools, key, title, icon)

        def slider_row(master, row, label, frm, to, steps, key, fmt):
            ctk.CTkLabel(master, text=label, font=self.F["body"], height=20).grid(row=row, column=0, sticky="w",
                                                                                  padx=16)
            val = ctk.CTkLabel(master, text="", font=self.F["body_semi"], text_color=TEXT2, height=20)
            val.grid(row=row, column=1, sticky="e", padx=16)
            s = ctk.CTkSlider(master, from_=frm, to=to, number_of_steps=steps, height=18,
                              command=lambda v, k=key, l=val, f=fmt: self._ed_slider(k, v, l, f))
            s.grid(row=row + 1, column=0, columnspan=2, sticky="we", padx=10, pady=(2, 8))
            self.ed_sliders[key] = (s, val, fmt)

        self.ed_sliders = {}
        c = section("Selected clip", key="clip", icon="speaker")
        c.grid_columnconfigure(1, weight=1)
        self.ed_clip_card = c.card
        self.ed_clip_name = ctk.CTkLabel(c, text="", font=self.F["body"], text_color=TEXT2, anchor="w", height=20)
        # the header's summary already names the clip, so this line stays out of view
        ctk.CTkFrame(c, height=4, fg_color="transparent").grid(row=1, column=0)
        slider_row(c, 2, "Volume", 0, 200, 40, "clip_vol", lambda v: f"{v:.0f}%")
        slider_row(c, 4, "Fade in", 0, 5, 50, "clip_fin", lambda v: f"{v:.1f} s" if v >= 0.05 else "Off")
        slider_row(c, 6, "Fade out", 0, 5, 50, "clip_fout", lambda v: f"{v:.1f} s" if v >= 0.05 else "Off")
        ctk.CTkFrame(c, height=6, fg_color="transparent").grid(row=8, column=0)
        c.card.pack_forget()

        c = section("Text", key="text", icon="text")
        self.ed_text_card = c.card
        c.grid_columnconfigure(1, weight=1)
        tr = ctk.CTkFrame(c, fg_color="transparent")
        tr.grid(row=1, column=0, columnspan=2, sticky="we", padx=12, pady=(0, 8))
        self.ed_text_add = self.soft(tr, "Add text", self.ed_add_text, "plus", height=32)
        self.ed_text_add.pack(side="left")
        Tooltip(self.ed_text_add, "Add a title or any text at the playhead (T)", self.fonts["text"])
        self.ed_text_status = ctk.CTkLabel(tr, text="", font=self.F["small"], text_color=MUTED, anchor="w",
                                           justify="left", wraplength=150)
        self.ed_text_status.pack(side="left", padx=(10, 0))
        self.ed_text_box = ctk.CTkTextbox(c, height=64, font=self.F["body"], fg_color=INPUT, border_width=1,
                                          border_color=INPUT_BORDER, corner_radius=8, wrap="word")
        self.ed_text_box.grid(row=2, column=0, columnspan=2, sticky="we", padx=12)
        self.ed_text_box.bind("<KeyRelease>", lambda e: self._ed_text_typed())
        self.ed_text_size = ctk.CTkSegmentedButton(c, values=list(editor_engine.TEXT_SIZES), height=30,
                                                   font=self.F["small"], command=lambda v: self._ed_text_set("size", v))
        self.ed_text_size.grid(row=3, column=0, columnspan=2, sticky="we", padx=12, pady=(8, 0))
        self.ed_text_style = ctk.CTkSegmentedButton(c, values=list(editor_engine.TEXT_STYLES), height=30,
                                                    font=self.F["small"],
                                                    command=lambda v: self._ed_text_set("style", v))
        self.ed_text_style.grid(row=4, column=0, columnspan=2, sticky="we", padx=12, pady=(8, 0))
        sw = ctk.CTkFrame(c, fg_color="transparent")
        sw.grid(row=5, column=0, columnspan=2, sticky="we", padx=12, pady=(10, 0))
        self.ed_text_swatches = {}
        for col in editor_engine.TEXT_COLORS:
            b = ctk.CTkButton(sw, text="", width=26, height=26, corner_radius=13, fg_color=col, hover_color=col,
                              border_width=2, border_color=BORDER_STRONG,
                              command=lambda v=col: self._ed_text_set("color", v))
            b.pack(side="left", padx=(0, 7))
            self.ed_text_swatches[col] = b
        self.ed_text_pos = ctk.CTkSegmentedButton(c, values=["Top", "Middle", "Bottom"], height=30,
                                                  font=self.F["small"], command=self._ed_text_place)
        self.ed_text_pos.grid(row=6, column=0, columnspan=2, sticky="we", padx=12, pady=(10, 0))
        self.ed_text_fade = tk.BooleanVar(value=True)
        self.ed_text_fade_cb = ctk.CTkCheckBox(c, text="Fade in and out", variable=self.ed_text_fade,
                                               font=self.F["body"], checkbox_width=18, checkbox_height=18,
                                               command=lambda: self._ed_text_set("fade", self.ed_text_fade.get()))
        self.ed_text_fade_cb.grid(row=7, column=0, columnspan=2, sticky="w", padx=14, pady=(10, 0))
        self.ed_text_hint = ctk.CTkLabel(c, text="", font=self.F["small"], text_color=MUTED, height=18, anchor="w",
                                         justify="left", wraplength=250)
        self.ed_text_hint.grid(row=8, column=0, columnspan=2, sticky="w", padx=16, pady=(6, 14))

        c = section("Crop and rotate", key="crop", icon="rotate")
        self.ed_aspect = ctk.CTkSegmentedButton(c, values=list(editor_engine.ASPECTS), height=32,
                                                font=self.F["small"], command=self._ed_set_aspect)
        self.ed_aspect.grid(row=1, column=0, columnspan=2, sticky="we", padx=12)
        rr = ctk.CTkFrame(c, fg_color="transparent")
        rr.grid(row=2, column=0, columnspan=2, sticky="we", padx=12, pady=(10, 4))
        self.ed_rot_btn = self.ghost(rr, "Rotate", self.ed_rotate, "rotate", height=32)
        self.ed_rot_btn.pack(side="left")
        self.ed_flip_btn = self.ghost(rr, "Flip", self.ed_flip, "flip", height=32, tip="Mirror left to right")
        self.ed_flip_btn.pack(side="left", padx=8)
        self.ed_crop_hint = ctk.CTkLabel(c, text="", font=self.F["small"], text_color=MUTED, height=18,
                                         anchor="w", justify="left", wraplength=250)
        self.ed_crop_hint.grid(row=3, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 14))

        c = section("Speed and sound", key="sound", icon="music")
        c.grid_columnconfigure(1, weight=1)
        slider_row(c, 1, "Speed", 0.25, 2.0, 7, "speed", lambda v: f"{v:g}×")
        slider_row(c, 3, "Video sound", 0, 200, 20, "volume", lambda v: f"{v:.0f}%")
        slider_row(c, 5, "Added audio", 0, 200, 20, "music_volume", lambda v: f"{v:.0f}%")
        cb = ctk.CTkFrame(c, fg_color="transparent")
        cb.grid(row=7, column=0, columnspan=2, sticky="w", padx=14, pady=(0, 10))
        self.ed_sep_btn = self.ghost(c, "Separate audio", lambda: self.ed_separate_audio(), "music", height=32,
                                     tip="Move the video's sound onto its own audio track, so you can\n"
                                         "move, trim or delete it apart from the picture")
        self.ed_sep_btn.grid(row=8, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 8))
        duck = tk.BooleanVar()
        self.ed_duck_cb = ctk.CTkCheckBox(c, text="Lower music when people talk", variable=duck, font=self.F["body"],
                                          checkbox_width=18, checkbox_height=18,
                                          command=lambda: self._ed_check("duck", duck))
        self.ed_duck_cb.grid(row=9, column=0, columnspan=2, sticky="w", padx=14, pady=(0, 14))
        Tooltip(self.ed_duck_cb, "Added music gets quieter while the video's own sound plays,\n"
                                 "so voices stay clear", self.fonts["text"])
        self.ed_checks = {}
        for key, text in (("mute", "Mute video"), ("fade_in", "Fade in"), ("fade_out", "Fade out")):
            var = tk.BooleanVar()
            ctk.CTkCheckBox(cb, text=text, variable=var, font=self.F["body"], checkbox_width=18,
                            checkbox_height=18, width=20,
                            command=lambda k=key, v=var: self._ed_check(k, v)).pack(side="left", padx=(0, 14))
            self.ed_checks[key] = var
        self.ed_checks["duck"] = duck

        c = section("Subtitles", key="subs", icon="cc")
        c.grid_columnconfigure(1, weight=1)
        self.ed_sub_status = ctk.CTkLabel(c, text="", font=self.F["body"], text_color=TEXT2, anchor="w",
                                          justify="left", wraplength=250, height=20)
        self.ed_sub_status.grid(row=1, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 8))
        br = ctk.CTkFrame(c, fg_color="transparent")
        br.grid(row=2, column=0, columnspan=2, sticky="we", padx=12, pady=(0, 10))
        br.grid_columnconfigure(2, weight=1)
        self.ed_sub_add = self.ghost(br, "Add file", self.ed_add_subs, "plus", height=32,
                                     tip="Attach a subtitle file: .srt, .vtt or .ass")
        self.ed_sub_add.grid(row=0, column=0)
        self.ed_sub_video = self.ghost(br, "From video", self.ed_use_video_subs, "video", height=32,
                                       tip="Use the subtitles stored inside this video")
        self.ed_sub_video.grid(row=0, column=1, padx=(8, 0))
        self.ed_sub_remove = self.ghost(br, "", self.ed_remove_subs, "trash", height=32, color=MUTED,
                                        tip="Remove the subtitles")
        self.ed_sub_remove.grid(row=0, column=3)
        self.ed_sub_mode = ctk.CTkSegmentedButton(c, values=list(editor_engine.SUB_MODES), height=32,
                                                  font=self.F["small"],
                                                  command=lambda v: self._ed_sub_set("mode", v))
        self.ed_sub_mode.grid(row=3, column=0, columnspan=2, sticky="we", padx=12)
        self.ed_sub_size = ctk.CTkSegmentedButton(c, values=list(editor_engine.SUB_SIZES), height=30,
                                                  font=self.F["small"],
                                                  command=lambda v: self._ed_sub_set("size", v))
        self.ed_sub_size.grid(row=4, column=0, columnspan=2, sticky="we", padx=12, pady=(8, 10))
        slider_row(c, 5, "Timing", -5, 5, 100, "sub_offset",
                   lambda v: f"{v:+.1f} s" if abs(v) >= 0.05 else "0 s")
        self.ed_sub_hint = ctk.CTkLabel(c, text="", font=self.F["small"], text_color=MUTED, height=18, anchor="w",
                                        justify="left", wraplength=250)
        self.ed_sub_hint.grid(row=7, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 14))

        c = section("Look", key="look", icon="sparkle")
        c.grid_columnconfigure(1, weight=1)
        slider_row(c, 1, "Brightness", -100, 100, 40, "brightness", lambda v: f"{v:+.0f}" if v else "0")
        slider_row(c, 3, "Contrast", -100, 100, 40, "contrast", lambda v: f"{v:+.0f}" if v else "0")
        slider_row(c, 5, "Colour", -100, 100, 40, "saturation", lambda v: f"{v:+.0f}" if v else "0")
        self.ghost(c, "Reset look", self.ed_reset_look, "retry", height=30, border=False, color=MUTED).grid(
            row=7, column=0, sticky="w", padx=8, pady=(0, 10))
        self.ed_look_card = c.card

        c = section("Export", right)
        c.grid(row=1, column=0, sticky="we", pady=(12, 0), padx=(16, 24))
        c.grid_columnconfigure(1, weight=1)
        self.ed_format = ctk.CTkSegmentedButton(c, values=editor_engine.EXPORT_FORMATS, height=34,
                                                font=self.F["body_semi"], command=self._ed_set_format)
        self.ed_format.grid(row=1, column=0, columnspan=2, sticky="we", padx=12)
        ctk.CTkLabel(c, text="Quality", text_color=MUTED, font=self.F["small"], height=18).grid(
            row=2, column=0, sticky="w", padx=16, pady=(10, 4))
        self.ed_preset_btn = ctk.CTkButton(c, text="Presets", width=60, height=22, fg_color="transparent",
                                           hover_color=ACCENT_SOFT, text_color=ACCENT_TEXT, font=self.F["small"],
                                           command=self.ed_presets_menu)
        self.ed_preset_btn.grid(row=2, column=1, sticky="e", padx=10, pady=(10, 4))
        Tooltip(self.ed_preset_btn, "One click setups for Shorts, Reels, square posts and small files",
                self.fonts["text"])
        self.ed_quality_var = tk.StringVar()
        self.ed_quality = ctk.CTkOptionMenu(c, variable=self.ed_quality_var, values=["Same as original"],
                                            height=36, font=self.F["body"], dropdown_font=self.F["body"],
                                            dynamic_resizing=False, command=self._ed_set_quality)
        self.ed_quality.grid(row=3, column=0, columnspan=2, sticky="we", padx=12)
        self.ed_estimate = ctk.CTkLabel(c, text="", font=self.F["small"], text_color=MUTED, height=18, anchor="w",
                                        justify="left", wraplength=250)
        self.ed_estimate.grid(row=4, column=0, columnspan=2, sticky="w", padx=16, pady=(10, 0))
        self.ed_hint = ctk.CTkLabel(c, text="", font=self.F["small"], text_color=GREEN, height=18, anchor="w",
                                    justify="left", wraplength=250)
        self.ed_hint.grid(row=5, column=0, columnspan=2, sticky="w", padx=16)
        GlowButton(c, self, "Export", self.ed_export, "download", height=46, width=240, font_size=15,
                   icon_size=17, margin=8).grid(row=6, column=0, columnspan=2, sticky="we", padx=6, pady=(6, 12))

        for seq, fn in (("<Left>", lambda: self._ed_step(-1)), ("<Right>", lambda: self._ed_step(1)),
                        ("<space>", self.ed_play), ("<Control-z>", self.ed_undo_last),
                        ("<Control-y>", self.ed_redo_last), ("<Control-s>", self.ed_save_project),
                        ("<plus>", lambda: self.ed_zoom_by(1.6)), ("<equal>", lambda: self.ed_zoom_by(1.6)),
                        ("<minus>", lambda: self.ed_zoom_by(1 / 1.6)),
                        ("<Delete>", self.ed_delete_clip), ("<BackSpace>", self.ed_delete_clip),
                        ("<s>", self.ed_split), ("<t>", self.ed_add_text)):
            self.bind(seq, lambda e, f=fn: self._ed_key(f), add="+")
        self.bind("<Control-o>", lambda e: self.current_page == "editor" and self.ed_open_dialog(), add="+")
        # with Shift: redo / save as (without Shift these keys arrive in capitals when Caps Lock is on)
        self.bind("<Control-Z>", lambda e: self._ed_key(self.ed_redo_last if e.state & 1 else self.ed_undo_last),
                  add="+")
        self.bind("<Control-S>", lambda e: self._ed_key(lambda: self.ed_save_project(bool(e.state & 1))), add="+")

    # ---- loading
    def ed_open_dialog(self):
        path = filedialog.askopenfilename(
            title="Open a video, song or project to edit",
            filetypes=[("Videos, songs and projects", "*.mp4 *.mkv *.webm *.mov *.m4v *.avi *.mp3 *.m4a *.opus "
                                                      "*.flac *.wav *.ogg *" + editor_engine.PROJECT_EXT),
                       ("Editor projects", "*" + editor_engine.PROJECT_EXT), ("All files", "*.*")])
        if not path:
            return
        path = os.path.normpath(path)
        if file_kind(path) == "project":
            self.ed_open_project(path)
        else:
            self.ed_load(path)

    def _ed_snapshot_json(self):
        import json
        return json.dumps(self.ed, sort_keys=True) if self.ed else None

    def _ed_is_dirty(self):
        return bool(self.ed) and self._ed_snapshot_json() != self.ed_saved_json

    def _ed_may_discard(self, doing="open another file"):
        """Ask to save changes first. False when the person cancels."""
        if not self._ed_is_dirty():
            return True
        name = os.path.basename(self.ed_project_path or self.ed_info["path"])
        ans = messagebox.askyesnocancel(
            "Save your edit?", f"Your edit of {name} has changes that aren't saved.\n\n"
                               f"Save them as a project before you {doing}?", parent=self)
        if ans is None:
            return False
        return self.ed_save_project() if ans else True

    def ed_load(self, path, project=None):
        self._ensure_page("editor")
        if not editor_engine.available():
            self.show_page("editor")
            return
        if not path or not os.path.exists(path):
            self.show_toast("That file isn't there any more")
            return
        if not self._ed_may_discard():
            return
        self._ed_stop_player()
        self.ed_token += 1
        tok = self.ed_token
        self.ed_pending_project = dict(project, tok=tok) if project else None
        self.show_page("editor")
        self.ed_sub.configure(text=f"Opening {os.path.basename(path)}…")

        def work():
            try:
                info = editor_engine.probe(path)
            except Exception as e:  # noqa: BLE001
                self.events.put(("ed_error", tok, clean_err(e)))
                return
            self.events.put(("ed_loaded", tok, info))
            info["keyframes"] = editor_engine.keyframes(info)
            if not info["has_video"]:
                self.ed_waves[path] = editor_engine.waveform(path)
            self.events.put(("ed_refresh", tok))

        threading.Thread(target=work, daemon=True).start()

    def ed_open_project(self, path):
        try:
            media, edit = editor_engine.read_project(path)
        except ValueError as ex:
            self.show_toast(str(ex), 5000)
            return
        if not os.path.exists(media):  # moved together with the project?
            near = os.path.join(os.path.dirname(path), os.path.basename(media))
            if not os.path.exists(near):
                self.show_toast(f"Can't find {shorten(os.path.basename(media), 40)}, the video this project "
                                "edits. Put it back where it was, or next to the project file.", 6000)
                return
            media = near
        self.ed_load(media, project={"path": path, "edit": edit})

    def _ed_apply_project(self, proj):
        E, info = editor_engine, self.ed_info
        edit = proj["edit"]
        if not info["has_video"] and edit["format"] != "MP3":
            edit["format"], edit["quality"] = "MP3", E.QUALITY["MP3"][0]
        files = E.project_files(edit, info)
        missing = {p for p in files if not os.path.exists(p)}
        gone = E.drop_missing(edit, missing) if missing else 0
        self.ed = edit
        self.ed_project_path = proj["path"]
        tok = self.ed_token
        for p, kind in files.items():
            if p in missing:
                continue
            if kind == "video":
                dur = max((c.get("src_dur") or c["b"] for k in E.video_keys(edit) for c in E.track(edit, k)
                           if c.get("path") == p), default=1.0)
                self.ed_xtiles[p] = {"tiles": {}, "n": 16, "dur": dur}
                self._ed_make_tiles(p, dur, 16)
        for p in {c.get("path") or info["path"] for _, c in E.all_sound_clips(edit)} - missing:
            if not self.ed_waves.get(p):
                def work(q=p):
                    self.ed_waves[q] = E.waveform(q)
                    self.events.put(("ed_refresh", tok))

                threading.Thread(target=work, daemon=True).start()
        msg = f"Opened the project {shorten(os.path.basename(proj['path']), 40)}"
        if gone:
            msg += (f". {gone} clip(s) were left out because their file is missing: "
                    + ", ".join(shorten(os.path.basename(p), 30) for p in sorted(missing)))
        self.show_toast(msg, 6000 if gone else 3500)

    def _ed_loaded(self, info):
        self.ed_info = info
        self.ed = editor_engine.new_edit(info)
        self.ed_project_path = None
        self.ed_redo = []
        self.ed_zoom, self.ed_scroll = 1.0, 0.0
        self.ed_undo = []
        self.ed_t = 0.0
        self.ed_sel = None
        self.ed_in_gap = False
        self.ed_frame = None
        self.ed_tiles = {}
        self.ed_tile_n = 0
        self.ed_xtiles = {}
        self.ed_empty.grid_remove()
        self.ed_body.grid(row=1, column=0, sticky="nsew")
        self.ed_cues = []
        proj = self.ed_pending_project if (self.ed_pending_project or {}).get("tok") == self.ed_token else None
        self.ed_pending_project = None
        if proj:
            self._ed_apply_project(proj)
        self._ed_sync_controls()
        self._ed_request_frame(0.0)
        self.after(50, self._ed_timeline_resized)
        if info["has_video"] and info.get("subs") and not proj:
            self._ed_load_video_subs(info["subs"][0], auto=True)
        self.ed_saved_json = self._ed_snapshot_json()
        self._ed_title()

    def _ed_title(self):
        bits = []
        if self.ed_project_path:
            bits.append("Project: " + os.path.basename(self.ed_project_path))
        info = self.ed_info
        bits += [os.path.basename(info["path"]), fmt_clock(info["duration"], False)]
        if info["has_video"]:
            bits += [f"{info['width']}×{info['height']}", f"{info['fps']:.0f} fps"]
        else:
            bits.append("sound only")
        bits.append(fmt_bytes(info["size"]))
        self.ed_sub.configure(text="   ·   ".join(bits))
        for b in (self.ed_save_btn, self.ed_frame_btn):
            b.pack(side="right", padx=(0, 8))
        self.ed_frame_btn.configure(state="normal" if info["has_video"] else "disabled")

    def ed_save_project(self, ask=False):
        """Save the edit as a project. Returns True once saved."""
        if not self.ed:
            return False
        path = self.ed_project_path
        if ask or not path:
            stem = os.path.splitext(os.path.basename(self.ed_info["path"]))[0]
            path = filedialog.asksaveasfilename(
                title="Save the edit as a project", initialdir=os.path.dirname(path or self.ed_info["path"]),
                initialfile=stem + editor_engine.PROJECT_EXT, defaultextension=editor_engine.PROJECT_EXT,
                filetypes=[("Editor projects", "*" + editor_engine.PROJECT_EXT)])
            if not path:
                return False
            path = os.path.normpath(path)
        try:
            editor_engine.save_project(path, self.ed_info, self.ed)
        except OSError as ex:
            self.show_toast(f"Couldn't save the project: {clean_err(ex)}", 5000)
            return False
        self.ed_project_path = path
        self.ed_saved_json = self._ed_snapshot_json()
        self._ed_title()
        self.show_toast(f"Project saved  ·  {shorten(os.path.basename(path), 50)}. Open it any time to carry on.")
        return True

    def ed_save_frame(self):
        if not self.ed or not self.ed_info["has_video"]:
            return
        info, T, tok = self.ed_info, self.ed_t, self.ed_token
        stem = os.path.splitext(info["path"])[0]
        m, sec = divmod(T, 60)
        base = f"{stem} frame {int(m)}m{sec:04.1f}s"
        out, n = base + ".png", 2
        while os.path.exists(out):
            out, n = f"{base} ({n}).png", n + 1
        edit = __import__("copy").deepcopy(self.ed)
        self.show_toast("Saving the frame…", 1500)

        def work():
            err = editor_engine.snapshot(info, edit, T, out)
            self.events.put(("ed_snap", tok, out, err))

        threading.Thread(target=work, daemon=True).start()

    # ---- frames
    def _ed_request_frame(self, t, path=None):
        """Fetch the picture at time t of a video file (the opened one unless another is given)."""
        if not self.ed_info or not self.ed_info["has_video"]:
            self._ed_draw_preview()
            return
        path = path or self.ed_info["path"]
        self.ed_frame_want = (t, path)
        if self.ed_frame_busy:
            return
        self.ed_frame_busy = True
        tok = self.ed_token
        W, H = self.ed_info["width"], self.ed_info["height"]

        def work(tt, pp):
            img = editor_engine.grab_frame(pp, tt, width=1280)
            if img is not None and W and H and abs(img.width / img.height - W / H) > 0.01:
                # another video with a different shape: fit it inside the frame with black bars, as the export does
                cw, ch = (img.width, round(img.width * H / W)) if img.width / img.height > W / H \
                    else (round(img.height * W / H), img.height)
                box = Image.new("RGB", (cw, ch), (0, 0, 0))
                box.paste(img, ((cw - img.width) // 2, (ch - img.height) // 2))
                img = box
            self.events.put(("ed_frame", tok, tt, img))

        self.ed_frame_want = None
        threading.Thread(target=work, args=(t, path), daemon=True).start()

    def _ed_frame_arrived(self, t, img):
        self.ed_frame_busy = False
        if img is not None:
            self.ed_frame = img
            self._ed_draw_preview()
        if self.ed_frame_want is not None:
            self._ed_request_frame(*self.ed_frame_want)

    def _ed_look_image(self, img):
        """The frame with rotation, flip and look applied (the crop is drawn on top)."""
        from PIL import ImageEnhance
        e = self.ed
        rot = e["rotate"] % 360
        if rot:
            img = img.transpose({90: Image.ROTATE_270, 180: Image.ROTATE_180, 270: Image.ROTATE_90}[rot])
        if e["mirror"]:
            img = img.transpose(Image.FLIP_LEFT_RIGHT)
        if e["brightness"]:
            img = ImageEnhance.Brightness(img).enhance(1 + e["brightness"] / 100 * 0.6)
        if e["contrast"]:
            img = ImageEnhance.Contrast(img).enhance(1 + e["contrast"] / 100 * 0.5)
        if e["saturation"]:
            img = ImageEnhance.Color(img).enhance(1 + e["saturation"] / 100)
        return img

    def _ed_draw_preview(self):
        cv = self.ed_canvas
        cw, ch = cv.winfo_width(), cv.winfo_height()
        cv.delete("all")
        stage = self._ed_color(STAGE)
        if cv.cget("bg") != stage:
            cv.configure(bg=stage)
        if not self.ed or cw < 20 or ch < 20:
            return
        if not self.ed_info["has_video"] and not self.ed_in_gap:
            ic = _draw_icon("music", (139, 147, 161, 255), 40)
            self.ed_photo = ImageTk.PhotoImage(ic)
            cv.create_image(cw // 2, ch // 2 - 14, image=self.ed_photo)
            cv.create_text(cw // 2, ch // 2 + 40, text="Sound only", fill="#8B93A1",
                           font=(self.fonts["text"], 11))
            return
        if self.ed_in_gap:
            cv.create_text(cw // 2, ch // 2 - 10, text="Gap", fill="#C4C9D2", font=(self.fonts["semi"], 13))
            cv.create_text(cw // 2, ch // 2 + 14, text="Exports as black. Added audio still plays here.",
                           fill="#8B93A1", font=(self.fonts["text"], 10))
            return
        if self.ed_playing and getattr(self, "ed_play_img", None) is not None:
            self._ed_draw_playing()
            return
        if self.ed_frame is None:
            cv.create_text(cw // 2, ch // 2, text="Loading…", fill="#8B93A1", font=(self.fonts["text"], 11))
            return
        e = self.ed
        key = (id(self.ed_frame), cw, ch, e["rotate"], e["mirror"], e["brightness"], e["contrast"], e["saturation"])
        if getattr(self, "_pv_cache", (None,))[0] == key:
            img = self._pv_cache[1]
        else:
            img = self._ed_look_image(self.ed_frame)
            s = min(cw / img.width, ch / img.height)
            img = img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))), Image.BILINEAR)
            self._pv_cache = (key, img)
        w, h = img.size
        x0, y0 = (cw - w) // 2, (ch - h) // 2
        self.ed_view = (x0, y0, w, h)
        crop = editor_engine.crop_rect(self.ed_info, self.ed)
        box = None
        if crop:
            W, H = editor_engine.display_size(self.ed_info, self.ed)
            k = w / W
            box = (int(crop[0] * k), int(crop[1] * k), int((crop[0] + crop[2]) * k), int((crop[1] + crop[3]) * k))
        pkey = (key, box)
        if getattr(self, "_pv_photo", (None,))[0] != pkey:
            if box:
                dim = Image.eval(img, lambda v: int(v * 0.35))
                dim.paste(img.crop(box), box[:2])
                img = dim
            self._pv_photo = (pkey, ImageTk.PhotoImage(img))
        self.ed_photo = self._pv_photo[1]
        cv.create_image(x0, y0, image=self.ed_photo, anchor="nw")
        if box:
            acc = self._ed_color(ACCENT)
            cv.create_rectangle(x0 + box[0], y0 + box[1], x0 + box[2] - 1, y0 + box[3] - 1, outline=acc, width=2)
            for xx in (box[0], box[2]):
                for yy in (box[1], box[3]):
                    cv.create_rectangle(x0 + xx - 4, y0 + yy - 4, x0 + xx + 4, y0 + yy + 4, fill=acc, outline="")
            cv.configure(cursor="fleur")
        else:
            cv.configure(cursor="arrow")
        self._ed_draw_pips(cv, x0, y0, w, h)
        area = (x0 + box[0], y0 + box[1], box[2] - box[0], box[3] - box[1]) if box else (x0, y0, w, h)
        self._ed_draw_cue(cv, *area)
        self._ed_draw_texts(cv, *area)

    def _ed_draw_cue(self, cv, x0, y0, w, h):
        """The subtitle line at the playhead, drawn the way the export shows it."""
        sub = self.ed.get("subs") if self.ed else None
        if not sub or self.ed["format"] == "MP3":
            return
        text = editor_engine.cue_at(getattr(self, "ed_cues", []), self.ed_t)
        if not text:
            return
        px = max(8, int(h * editor_engine.SUB_SIZES.get(sub.get("size"), 19) / 288 * 0.78))  # matches libass
        font = (self.fonts["semi"], -px, "bold")
        x, y = x0 + w / 2, y0 + h - h * 14 / 288
        o = max(1, round(px / 12))
        for dx in (-o, 0, o):
            for dy in (-o, 0, o):
                if dx or dy:
                    cv.create_text(x + dx, y + dy, text=text, font=font, fill="#000000", anchor="s",
                                   justify="center", width=w * 0.92)
        cv.create_text(x, y, text=text, font=font, fill="#FFFFFF", anchor="s", justify="center", width=w * 0.92)

    def _ed_preview_release(self, e):
        moved_text = self.ed_drag and self.ed_drag[0] in ("text", "pip")
        self.ed_drag = None
        if moved_text:
            self._ed_changed()
            self._ed_sync_text()

    def _ed_crop_press(self, e):
        i = self._ed_text_hit(e) if self.ed and not self.ed_playing else None
        if i is not None:
            c = self.ed["texts"][i]
            self.ed_sel = ("t", i)
            self._ed_push(f"text-move-{i}")
            self.ed_drag = ("text", i, e.x, e.y, c["x"], c["y"])
            self._ed_sync_text()
            self._ed_draw_timeline()
            self._ed_draw_preview()
            return
        hit = self._ed_pip_hit(e) if self.ed and not self.ed_playing else None
        if hit:
            pip = editor_engine.track(self.ed, hit[0])[hit[1]]["pip"]
            self.ed_sel = hit
            self._ed_push(f"pip-move-{hit}")
            self.ed_drag = ("pip", hit, e.x, e.y, pip["x"], pip["y"])
            self._ed_draw_timeline()
            self._ed_draw_preview()
            return
        if self.ed and editor_engine.crop_rect(self.ed_info, self.ed):
            self._ed_push("crop-move")
            self.ed_drag = ("crop", e.x, e.y, self.ed["cx"], self.ed["cy"])

    def _ed_crop_move(self, e):
        if self.ed_drag and self.ed_drag[0] == "pip":
            _, (k, i), x, y, px, py = self.ed_drag
            _, _, w, h = self.ed_pip_area
            pip = editor_engine.track(self.ed, k)[i]["pip"]
            pip["x"] = round(min(max(px + (e.x - x) / max(w, 1), 0.0), 1.0), 4)
            pip["y"] = round(min(max(py + (e.y - y) / max(h, 1), 0.0), 1.0), 4)
            self._ed_draw_preview()
            return
        if self.ed_drag and self.ed_drag[0] == "text":
            _, i, x, y, tx, ty = self.ed_drag
            _, _, w, h = self.ed_text_area
            c = self.ed["texts"][i]
            c["x"] = round(min(max(tx + (e.x - x) / max(w, 1), 0.0), 1.0), 4)
            c["y"] = round(min(max(ty + (e.y - y) / max(h, 1), 0.0), 1.0), 4)
            if abs(c["x"] - 0.5) < 0.015:  # click to the centre line
                c["x"] = 0.5
            self._ed_draw_preview()
            return
        if not self.ed_drag or self.ed_drag[0] != "crop" or not hasattr(self, "ed_view"):
            return
        _, x, y, cx, cy = self.ed_drag
        _, _, w, h = self.ed_view
        W, H = editor_engine.display_size(self.ed_info, self.ed)
        c = editor_engine.crop_rect(self.ed_info, self.ed)
        hx, hy = c[2] / W / 2, c[3] / H / 2
        self.ed["cx"] = min(max(cx + (e.x - x) / w, hx), 1 - hx)
        self.ed["cy"] = min(max(cy + (e.y - y) / h, hy), 1 - hy)
        self._ed_draw_preview()

    # ---- timeline: video tracks (higher ones play on top) and audio tracks. Clips sit where you put them.
    def _ed_color(self, pair):
        return pair[1] if ctk.get_appearance_mode() == "Dark" else pair[0]

    def _ed_track_name(self, k):
        if k == "s":
            return "Subtitles"
        if k == "t":
            return "Text"
        if k == "v":
            return "Video 1"
        return f"Video {int(k[1:]) + 1}" if k[0] == "v" else f"Audio {int(k[1:]) + 1}"

    def _ed_row_order(self):
        """Tracks from top to bottom: the highest video track first, then audio tracks."""
        E = editor_engine
        if not self.ed:
            return ["v", "a0"]
        subs = ["s"] if self.ed.get("subs") and self.ed_info["has_video"] else []
        text = ["t"] if self.ed_info["has_video"] else []
        return text + list(reversed(E.video_keys(self.ed))) + subs + [k for k in E.track_keys(self.ed) if k[0] == "a"]

    def _ed_geo(self):
        """Pixel layout of the timeline canvas: a ruler, the tracks, and a row to add tracks."""
        if getattr(self, "_geo_frozen", None):
            return self._geo_frozen
        sf = ctk.ScalingTracker.get_widget_scaling(self)
        key = (self.ed_tl.winfo_width(), tuple(self._ed_row_order()), sf, self._ed_tl_limit(sf),
               getattr(self, "ed_vscroll", 0))
        cached = getattr(self, "_geo_cache", None)
        if cached and cached[0] == key:
            return cached[1]
        g = self._ed_geo_make()
        self._geo_cache = (key, g)
        return g

    def _ed_geo_make(self):
        sf = ctk.ScalingTracker.get_widget_scaling(self)
        g = {"sf": sf, "hw": int(150 * sf), "rh": int(20 * sf), "rows": {}}
        top = y = g["rh"] + int(4 * sf)
        for k in self._ed_row_order():
            h = int({"v": 54, "s": 28, "t": 32}.get(k[0], 40) * sf)
            g["rows"][k] = (y, y + h)
            y += h + int(6 * sf)
        # when the tracks don't fit the height the timeline is given, they scroll up and down
        bottom = int(36 * sf)  # the add-track row and the scrollbar
        limit = self._ed_tl_limit(sf)
        g["vmax"] = 0
        if limit and y + bottom > limit:
            vb = max(limit - bottom, top + int(40 * sf))
            g["vmax"] = y - vb
            self.ed_vscroll = min(max(getattr(self, "ed_vscroll", 0), 0), g["vmax"])
            d = self.ed_vscroll
            g["rows"] = {k: (a - d, b - d) for k, (a, b) in g["rows"].items()}
            y = vb
        else:
            self.ed_vscroll = 0
        g["view"] = (top, y)
        g["add"] = (y, y + int(22 * sf))
        g["sb"] = (g["add"][1] + int(2 * sf), g["add"][1] + int(10 * sf))
        g["h"] = g["sb"][1] + int(4 * sf)
        g["x0"] = g["hw"] + int(6 * sf)
        g["x1"] = max(self.ed_tl.winfo_width() - int(12 * sf), g["x0"] + 10)
        return g

    def _ed_view_len(self):
        """Seconds shown across the timeline. Kept steady while something is being dragged."""
        if self.ed_drag and self.ed_drag[0] in ("move", "left", "right"):
            return self.ed_drag[-1]
        if getattr(self, "_vl_frozen", None) is not None:
            return self._vl_frozen
        return max(editor_engine.timeline_end(self.ed) * 1.12 + 1.0, 5.0)

    def _ed_span(self):
        """Seconds visible across the timeline at the current zoom."""
        return self._ed_view_len() / max(self.ed_zoom, 1.0)

    def _ed_clamp_scroll(self):
        self.ed_scroll = min(max(self.ed_scroll, 0.0), max(self._ed_view_len() - self._ed_span(), 0.0))

    def _ed_x(self, T):
        g = self._ed_geo()
        return g["x0"] + (g["x1"] - g["x0"]) * (T - self.ed_scroll) / self._ed_span()

    def _ed_T_at(self, x):
        g = self._ed_geo()
        return max(self.ed_scroll + max(x - g["x0"], 0) / max(g["x1"] - g["x0"], 1) * self._ed_span(), 0.0)

    def ed_zoom_by(self, factor, x=None):
        """Zoom the timeline (factor 0 = show everything), keeping the time under x (or the playhead) still."""
        if not self.ed:
            return
        g = self._ed_geo()
        view = self._ed_view_len()
        zmax = max(view / 1.0, 1.0)  # at most about one second across
        old = self.ed_zoom
        self.ed_zoom = 1.0 if factor == 0 else min(max(old * factor, 1.0), zmax)
        if x is None:
            xp = self._ed_x(self.ed_t)
            x = xp if g["x0"] <= xp <= g["x1"] else (g["x0"] + g["x1"]) / 2
        T = self.ed_scroll + max(x - g["x0"], 0) / max(g["x1"] - g["x0"], 1) * view / old
        self.ed_scroll = T - max(x - g["x0"], 0) / max(g["x1"] - g["x0"], 1) * self._ed_span()
        self._ed_clamp_scroll()
        self.ed_zoom_lbl.configure(text="Fit" if self.ed_zoom <= 1.001 else f"{self.ed_zoom:.0f}×"
                                   if self.ed_zoom >= 10 else f"{self.ed_zoom:.1f}×")
        self._ed_draw_timeline()

    def _ed_wheel_zoom(self, e):
        self.ed_zoom_by(1.25 if e.delta > 0 else 0.8, e.x)
        return "break"

    def _ed_wheel_scroll(self, e):
        if not self.ed:
            return None
        g = self._ed_geo()
        if g["vmax"] and not e.state & 1:  # Shift+wheel still moves through time
            self.ed_vscroll = min(max(self.ed_vscroll - (e.delta / 120) * 48 * g["sf"], 0), g["vmax"])
            self._ed_draw_timeline()
            return "break"
        if self.ed_zoom <= 1.001:
            return None
        self.ed_scroll -= (e.delta / 120) * self._ed_span() * 0.15
        self._ed_clamp_scroll()
        self._ed_draw_timeline()
        return "break"

    def _ed_follow(self):
        """Scroll so the playhead is in view (when zoomed in)."""
        if self.ed_zoom <= 1.001 or self.ed_drag:
            return False
        span = self._ed_span()
        if self.ed_scroll <= self.ed_t <= self.ed_scroll + span:
            return False
        self.ed_scroll = self.ed_t - (span * 0.05 if self.ed_playing else span / 2)
        self._ed_clamp_scroll()
        return True

    # ---- resizing the preview and the timeline
    def _ed_make_splitter(self, left):
        """A handle between the preview and the timeline: drag it to give either one more room."""
        h = tk.Canvas(left, height=16, highlightthickness=0, bd=0, cursor="sb_v_double_arrow")
        h.grid(row=1, column=0, sticky="we")
        self.ed_splitter = h

        def paint(hover=False):
            h.delete("all")
            bg = self._ed_color(BG)
            h.configure(bg=bg)
            w = h.winfo_width()
            col = self._ed_color(ACCENT if hover or getattr(self, "_split_drag", None) else BORDER_STRONG)
            h.create_line(w / 2 - 22, 8, w / 2 + 22, 8, fill=col, width=4, capstyle="round")

        def press(e):
            self._split_drag = (e.y_root, int(self.ed_tl.cget("height")))
            paint(True)

        def move(e):
            if not getattr(self, "_split_drag", None) or not self.ed:
                return
            y0, h0 = self._split_drag
            sf = ctk.ScalingTracker.get_widget_scaling(self)
            self.settings["ed_tl_h"] = round(max(h0 - (e.y_root - y0), 1) / sf)
            self._ed_draw_timeline()

        def release(e):
            self._split_drag = None
            paint(False)
            save_json(SETTINGS_FILE, self.settings)

        def reset(e):
            self.settings.pop("ed_tl_h", None)
            save_json(SETTINGS_FILE, self.settings)
            self._ed_draw_timeline()

        h.bind("<Configure>", lambda e: paint())
        h.bind("<Enter>", lambda e: paint(True))
        h.bind("<Leave>", lambda e: paint(bool(getattr(self, "_split_drag", None))))
        h.bind("<ButtonPress-1>", press)
        h.bind("<B1-Motion>", move)
        h.bind("<ButtonRelease-1>", release)
        h.bind("<Double-Button-1>", reset)
        self.ed_splitter_reset = reset
        Tooltip(h, "Drag to resize the preview and the timeline. Double-click to reset", self.fonts["text"])
        self.ed_splitter_paint = paint

    def _ed_tl_limit(self, sf):
        """Tallest the timeline canvas may be: what the user chose with the handle (or half the room), always
        leaving the preview some space."""
        left = getattr(self, "ed_left", None)
        if left is None:
            return None
        lh = left.winfo_height()
        if lh < 100:
            return None
        extras = getattr(self, "_tl_extras", None)  # the timeline card's toolbar and footer, measured when settled
        if extras is None:
            return None
        room = lh - extras - self.ed_splitter.winfo_height()
        want = self.settings.get("ed_tl_h")
        want = want * sf if want else room * 0.5
        return int(max(min(want, room - 180 * sf), 120 * sf))

    def _ed_tl_card_resized(self):
        """Remember how much of the timeline card isn't the timeline itself, once its layout has settled."""
        c, card = self.ed_tl, self.ed_tl_card
        if c.winfo_height() == int(c.cget("height")) and card.winfo_height() > c.winfo_height():
            extras = card.winfo_height() - c.winfo_height()
            if extras != getattr(self, "_tl_extras", None):
                self._tl_extras = extras
                self._ed_left_resized()

    def _ed_left_resized(self):
        if self.ed and getattr(self, "_geo_cache", None) and \
                self._geo_cache[0][3] != self._ed_tl_limit(ctk.ScalingTracker.get_widget_scaling(self)):
            self._ed_draw_timeline()

    def _ed_reveal_row(self, k):
        """Scroll the tracks so row k is in view."""
        g = self._ed_geo()
        if not g["vmax"] or k not in g["rows"]:
            return
        y0, y1 = g["rows"][k]
        vt, vb = g["view"]
        if y1 > vb:
            self.ed_vscroll += y1 - vb
        elif y0 < vt:
            self.ed_vscroll -= vt - y0
        else:
            return
        self._ed_draw_timeline()

    def _ed_timeline_resized(self):
        if not self.ed:
            return
        g = self._ed_geo()
        if int(self.ed_tl.cget("height")) != g["h"]:
            self.ed_tl.configure(height=g["h"])
        if self.ed_info["has_video"] and not self.ed_tile_n:
            self.ed_tile_n = 48
            self.ed_tiles = {}
            self._ed_make_tiles(self.ed_info["path"], self.ed_info["duration"], 48)
        self._ed_draw_timeline()

    def _ed_make_tiles(self, path, dur, n):
        """Small frames along a video, for drawing its clips on the timeline."""
        tok = self.ed_token
        height = int(54 * ctk.ScalingTracker.get_widget_scaling(self)) * 2

        def one(i):
            img = editor_engine.grab_frame(path, (i + 0.5) * dur / n, height=height)
            self.events.put(("ed_tile", tok, path, i, img))

        for i in range(n):
            self.thumb_pool.submit(one, i)

    def _ed_tiles_for(self, path):
        """(tiles, count, duration) for a video file used on the timeline."""
        if path == self.ed_info["path"]:
            return self.ed_tiles, self.ed_tile_n, self.ed_info["duration"]
        x = self.ed_xtiles.get(path)
        return (x["tiles"], x["n"], x["dur"]) if x else ({}, 0, 1.0)

    def _ed_icon_photo(self, name, px, color):
        key = ("tl", name, px, color)
        if key not in self._icons:
            img = _draw_icon(name, _hex_rgba(color), px).resize((px, px), Image.LANCZOS)
            self._icons[key] = ImageTk.PhotoImage(img)
        return self._icons[key]

    def _ed_round(self, img, radius, bg):
        w, h = img.size
        mask = Image.new("L", (w * 2, h * 2), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), radius=radius * 2, fill=255)
        mask = mask.resize((w, h), Image.LANCZOS)
        out = Image.new("RGB", (w, h), _hex_rgba(bg)[:3])
        out.paste(img, (0, 0), mask)
        return out

    def _ed_clip_image(self, t, c, w, h):
        """Picture for one clip: film frames for video, a waveform for sound."""
        info = self.ed_info
        if t == "t":
            img = Image.new("RGB", (w, h), _hex_rgba(self._ed_color(VIOLET_SOFT))[:3])
            ImageDraw.Draw(img).rectangle((0, 0, max(2, int(3 * ctk.ScalingTracker.get_widget_scaling(self))) - 1,
                                           h), fill=_hex_rgba(self._ed_color(VIOLET))[:3])
            return self._ed_sheen(img)
        if t[0] == "v" and info["has_video"]:
            img = Image.new("RGB", (w, h), _hex_rgba(self._ed_color(INPUT))[:3])
            tiles, n, dur = self._ed_tiles_for(c.get("path", info["path"]))
            slot = max(int(h * info["width"] / max(info["height"], 1)), 12)
            if n:
                for sx in range(0, w, slot):
                    src = c["a"] + (sx + slot / 2) / max(w, 1) * (c["b"] - c["a"])
                    tile = tiles.get(min(n - 1, max(0, int(src / dur * n))))
                    if tile is None:
                        continue
                    sc = max(slot / tile.width, h / tile.height)
                    t2 = tile.resize((max(1, int(tile.width * sc)), max(1, int(tile.height * sc))), Image.BILINEAR)
                    left = (t2.width - slot) // 2
                    img.paste(t2.crop((left, (t2.height - h) // 2, left + slot, (t2.height - h) // 2 + h)), (sx, 0))
            return self._ed_sheen(img)
        # sound: soft teal block with the real waveform as fine bars, and a strip on top for the name
        soft = _hex_rgba(self._ed_color(AUDIO_SOFT))[:3]
        img = Image.new("RGB", (w, h), soft)
        peaks = self.ed_waves.get(c.get("path") or info["path"]) or []
        d = ImageDraw.Draw(img)
        col = _hex_rgba(self._ed_color(AUDIO))[:3]
        top = int(15 * ctk.ScalingTracker.get_widget_scaling(self)) if t[0] == "a" else 0
        if top:  # a slightly lighter strip carries the clip's name
            d.rectangle((0, 0, w, top), fill=_mix(soft, col, 0.16))
        mid = top + (h - top) // 2
        span = c["b"] - c["a"]
        for x in range(0, w, 3):
            if peaks:
                s0 = (c["a"] + x / w * span) * 50
                s1 = (c["a"] + (x + 3) / w * span) * 50
                seg = peaks[int(s0):max(int(s1), int(s0) + 1)]
                v = max(seg) if seg else 0
            else:
                v = 0.15
            amp = max(1, v * ((h - top) * 0.42))
            d.rectangle((x, mid - amp, x + 1, mid + amp), fill=col)
        return self._ed_sheen(img)

    def _ed_sheen(self, img):
        """Light falling on a clip from above: a bright hairline on its top edge fading down into it."""
        w, h = img.size
        key = ("sheen", w, h)
        ov = self.__dict__.setdefault("_sheens", {}).get(key)
        if ov is None:
            col = Image.new("L", (1, h))
            col.putdata([70 if y == 0 else int(34 * max(0.0, 1 - y / (h * 0.5))) for y in range(h)])
            if len(self._sheens) > 60:
                self._sheens.clear()
            ov = self._sheens[key] = col.resize((w, h))
        out = img.convert("RGB")
        out.paste((255, 255, 255), (0, 0, w, h), ov)
        return out

    def _ed_disc(self, r, fill, icon=None, icon_px=0, ink=None, ring=None):
        """A smooth round button face for the timeline (cached): fill colour, optional ring and icon."""
        key = ("disc", r, fill, icon, icon_px, ink, ring)
        if key not in self._icons:
            S = int(r * 2)
            im = Image.new("RGBA", (S * 4, S * 4), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            if ring:
                d.ellipse((0, 0, S * 4 - 1, S * 4 - 1), fill=_hex_rgba(ring))
                d.ellipse((8, 8, S * 4 - 9, S * 4 - 9), fill=_hex_rgba(fill))
            else:
                d.ellipse((0, 0, S * 4 - 1, S * 4 - 1), fill=_hex_rgba(fill))
            im = im.resize((S, S), Image.LANCZOS)
            if icon:
                ic = _draw_icon(icon, _hex_rgba(ink), icon_px).resize((icon_px, icon_px), Image.LANCZOS)
                im.alpha_composite(ic, ((S - icon_px) // 2, (S - icon_px) // 2))
            self._icons[key] = ImageTk.PhotoImage(im)
        return self._icons[key]

    def _ed_pin(self, sf, col, bg):
        """The playhead's handle: a rounded pin with a soft glow of its own colour (cached)."""
        key = ("pin", round(sf, 3), col, bg)
        if key not in self._icons:
            w, h = round(26 * sf), round(30 * sf)
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            c = _rgb(col)
            g = _glow(w, h, (w / 2 - 5 * sf, 4 * sf, w / 2 + 5 * sf, 20 * sf), 4 * sf, 4 * sf, 150, c, c, q=1)
            img.alpha_composite(g)
            S = 4
            pin = Image.new("L", (w * S, h * S), 0)
            pd = ImageDraw.Draw(pin)
            cx, hw = w * S / 2, 5.5 * sf * S
            top, low = 4 * sf * S, 15 * sf * S
            pd.rounded_rectangle((cx - hw, top, cx + hw, low), radius=3 * sf * S, fill=255)
            pd.polygon([(cx - hw, low - 2 * sf * S), (cx + hw, low - 2 * sf * S), (cx, low + 6 * sf * S)], fill=255)
            pin = pin.resize((w, h), Image.LANCZOS)
            img.paste(Image.new("RGBA", (w, h), c + (255,)), (0, 0), pin)
            self._icons[key] = ImageTk.PhotoImage(img)
        return self._icons[key]

    def _ed_header_buttons(self, k, g):
        """{name: (x, y)} of the round buttons in track k's header, right to left: add, mute, remove."""
        sf = g["sf"]
        y0, y1 = g["rows"][k]
        mid = (y0 + y1) // 2
        r = 11 * sf
        x = g["hw"] - 12 * sf
        if k == "s":
            return {"remove": (x + 3 * sf, mid)}
        if k == "t":
            return {"add": (x, mid)}
        out = {}
        if k[0] == "a" or self.ed_info["has_video"]:
            out["add"] = (x, mid)
            x -= 2 * r + 4 * sf
        if k != "v" or self.ed_info["has_audio"]:
            out["mute"] = (x, mid)
            x -= 2 * r + 4 * sf
        if k != "v" and not (k[0] == "a" and len(self.ed["audio"]) <= 1):
            out["remove"] = (x + 3 * sf, mid)
        return out

    def _ed_draw_timeline(self):
        self._vl_frozen = self._geo_frozen = None
        if self.ed:
            self._vl_frozen = self._ed_view_len()  # the same all through this redraw
            self._geo_frozen = self._ed_geo()
        try:
            self._ed_draw_timeline_now()
        finally:
            self._vl_frozen = self._geo_frozen = None

    def _ed_clip_photo(self, k, c, part, cw, h, sf, lane_col):
        """Rounded picture of (the visible part of) a clip, kept for reuse while nothing about it changes."""
        cache = self.__dict__.setdefault("_clip_photos", {})
        path = c.get("path") or self.ed_info["path"]
        if k[0] == "v":
            tiles = self._ed_tiles_for(path)[0]
            extra = len(tiles)
        elif k == "t":
            extra = 0
        else:
            extra = bool(self.ed_waves.get(path))
        key = (k[0] if k != "t" else "t", path, round(part["a"], 3), round(part["b"], 3), cw, h, lane_col, extra,
               self._ed_color(VIOLET), self._ed_color(AUDIO))
        ph = cache.get(key)
        if ph is None:
            if len(cache) > 400:
                cache.clear()
            ph = ImageTk.PhotoImage(self._ed_round(self._ed_clip_image(k, part, cw, h), int(6 * sf), lane_col))
            cache[key] = ph
        return ph

    def _ed_lane_photo(self, w, h, lane_col, card, sf):
        cache = self.__dict__.setdefault("_lane_photos", {})
        key = (w, h, lane_col, card)
        if key not in cache:
            cache[key] = ImageTk.PhotoImage(self._ed_round(Image.new("RGB", (w, h), _hex_rgba(lane_col)[:3]),
                                                           int(8 * sf), card))
        return cache[key]

    def _ed_draw_timeline_now(self):
        cv = self.ed_tl
        card = self._ed_color(CARD)
        cv.configure(bg=card)
        cv.delete("all")
        if not self.ed:
            return
        g = self._ed_geo()
        if int(cv.cget("height")) != g["h"]:
            cv.configure(height=g["h"])
        if cv.winfo_width() < g["x0"] + 20:
            return
        E, sf = editor_engine, g["sf"]
        muted, faint, acc = self._ed_color(MUTED), self._ed_color(FAINT), self._ed_color(ACCENT)
        lane_col = self._ed_color(INPUT)
        font, fsemi = (self.fonts["text"], 9), (self.fonts["semi"], 10)
        # ruler
        self._ed_clamp_scroll()
        span = self._ed_span()
        step = next((s for s in (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200)
                     if (g["x1"] - g["x0"]) * s / span >= 70 * sf), 1200)
        t = -(-self.ed_scroll // step) * step  # first tick inside the view
        minor = self._ed_color(BORDER_STRONG)
        tm = t - step
        while tm <= self.ed_scroll + span:  # four quiet minor ticks between labelled ones
            for q in (0.2, 0.4, 0.6, 0.8):
                xm = self._ed_x(tm + step * q)
                if g["x0"] <= xm <= g["x1"]:
                    cv.create_line(xm, g["rh"] - 3 * sf, xm, g["rh"], fill=minor, tags=("ruler",))
            tm += step
        while t <= self.ed_scroll + span:
            x = self._ed_x(t)
            cv.create_line(x, g["rh"] - 7 * sf, x, g["rh"], fill=faint, tags=("ruler",))
            cv.create_text(x + 3 * sf, g["rh"] - 8 * sf, text=fmt_clock(t, step < 1), anchor="sw", fill=faint,
                           font=font, tags=("ruler",))
            t += step
        # tracks: lane, name and the header buttons
        self.ed_strip_photos = []
        r = 11 * sf
        for k, (y0, y1) in g["rows"].items():
            ph = self._ed_lane_photo(int(g["x1"] - g["x0"] + 8 * sf), y1 - y0, lane_col, card, sf)
            self.ed_strip_photos.append(ph)
            cv.create_image(g["x0"] - 4 * sf, y0, image=ph, anchor="nw")
            mid = (y0 + y1) // 2
            is_v = k[0] == "v"
            tint = self._ed_color(VIOLET_TEXT if k == "t" else AMBER if k == "s" else ACCENT_TEXT if is_v else AUDIO)
            cv.create_image(8 * sf, mid, image=self._ed_icon_photo(
                "video" if is_v else "cc" if k == "s" else "text" if k == "t" else "music", int(13 * sf), tint),
                anchor="w")
            cv.create_text(26 * sf, mid, anchor="w", fill=self._ed_color(TEXT2), font=fsemi,
                           text=self._ed_track_name(k))
            if k == "s":
                bx, by = self._ed_header_buttons(k, g)["remove"]
                cv.create_image(bx, by, image=self._ed_disc(8 * sf, self._ed_color(HOVER), "close", int(9 * sf), muted))
                fill, ink = self._ed_color(AMBER_SOFT), self._ed_color(AMBER)
                for a, b, text in getattr(self, "ed_cues", []):
                    xa, xb = self._ed_x(a) + 1, self._ed_x(b) - 1
                    if xb < g["x0"] or xa > g["x1"]:
                        continue
                    xa, xb = max(xa, g["x0"] - 2 * sf), min(xb, g["x1"] + 2 * sf)
                    if xb - xa < 2:
                        xb = xa + 2
                    cv.create_rectangle(xa, y0 + 3 * sf, xb, y1 - 3 * sf, fill=fill, outline=ink, width=1)
                    room = int((xb - xa - 8 * sf) / (6.2 * sf))
                    if room >= 4:
                        first = text.split("\n")[0]
                        cv.create_text(xa + 4 * sf, mid, anchor="w", fill=ink, font=font,
                                       text=first if len(first) <= room else first[:room - 1] + "…")
                continue
            off = self.ed["mute"] if k == "v" else False if k == "t" else E.lane(self.ed, k)["mute"]
            for name, (bx, by) in self._ed_header_buttons(k, g).items():
                if name == "add":
                    cv.create_image(bx, by, image=self._ed_disc(r, self._ed_color(ACCENT_SOFT), "plus", int(11 * sf),
                                                                self._ed_color(ACCENT_TEXT)))
                elif name == "mute":
                    cv.create_image(bx, by, image=self._ed_disc(
                        r, self._ed_color(RED_SOFT if off else HOVER), "speaker_off" if off else "speaker",
                        int(12 * sf), self._ed_color(RED if off else TEXT2)))
                else:
                    cv.create_image(bx, by, image=self._ed_disc(8 * sf, self._ed_color(HOVER), "close", int(9 * sf),
                                                                muted))
            if not E.track(self.ed, k):
                tip = ("Click + to add a title or any text on the picture" if k == "t" else
                       "Empty track. Click + to add music or a sound" if not is_v else
                       "Empty video track. Click + to add a video, or drag a clip here. Higher tracks play on top")
                cv.create_text(g["x0"] + 10 * sf, mid, anchor="w", fill=faint, font=font, text=tip)
            if off and k != "v":
                cv.create_text(g["x1"] - 6 * sf, y0 + 3 * sf, anchor="ne", fill=self._ed_color(RED), font=font,
                               text="Muted")
        ay0, ay1 = g["add"]
        self.ed_add_links = []
        x = 8 * sf
        links = ([("video", "+  Add video track")] if self.ed_info["has_video"] else []) + [
            ("audio", "+  Add audio track")]
        for kind, text in links:
            cv.create_text(x, (ay0 + ay1) // 2, anchor="w", fill=self._ed_color(ACCENT_TEXT), font=fsemi, text=text,
                           tags=("bottom",))
            mk = (fsemi, text)
            wtxt = self.__dict__.setdefault("_measures", {}).get(mk)
            if wtxt is None:
                wtxt = self._measures[mk] = tkfont.Font(font=fsemi).measure(text)
            self.ed_add_links.append((kind, x, x + wtxt))
            x += wtxt + 22 * sf
        # clips (the one being dragged is drawn last, on top)
        order = [(k, i) for k in self._ed_row_order() if k != "s" for i in range(len(E.track(self.ed, k)))]
        if self.ed_drag and self.ed_drag[0] == "move" and (self.ed_drag[1], self.ed_drag[2]) in order:
            order.remove((self.ed_drag[1], self.ed_drag[2]))
            order.append((self.ed_drag[1], self.ed_drag[2]))
        for k, i in order:
            c = E.track(self.ed, k)[i]
            y0, y1 = g["rows"][k]
            end = E.clip_end(self.ed, c, k)
            lo, hi = self._ed_T_at(g["x0"] - 4 * sf) if self.ed_scroll > 0 else -1.0, self._ed_T_at(g["x1"] + 4 * sf)
            if end <= lo or c["at"] >= hi:
                continue
            va, vb = max(c["at"], lo), min(end, hi)
            sp = E.clip_speed(self.ed, c, k)
            part = dict(c, a=c["a"] + (va - c["at"]) * sp, b=c["a"] + (vb - c["at"]) * sp)
            cut_l, cut_r = va > c["at"], vb < end
            xa = int(self._ed_x(va)) + (0 if cut_l else 1)
            xb = int(self._ed_x(vb)) - (0 if cut_r else 1)
            cw = max(xb - xa, 3)
            ph = self._ed_clip_photo(k, c, part, cw, y1 - y0, sf, lane_col)
            self.ed_strip_photos.append(ph)
            cv.create_image(xa, y0, image=ph, anchor="nw")
            if k[0] == "a":
                aud_ink = self._ed_color(AUDIO_TEXT)
                cv.create_text(xa + 6 * sf, y0 + 2 * sf, anchor="nw", text=shorten(c.get("name", ""), 40),
                               fill=aud_ink, font=font)
                fin, fout = c.get("fin", 0), c.get("fout", 0)
                aud = self._ed_color(AUDIO)
                if fin and not cut_l:
                    cv.create_line(xa, y1 - 2, self._ed_x(c["at"] + fin), y0 + 15 * sf, fill=aud, width=2)
                if fout and not cut_r:
                    cv.create_line(self._ed_x(end - fout), y0 + 15 * sf, xa + cw, y1 - 2, fill=aud, width=2)
                if c.get("vol", 1.0) != 1.0 and cw > 70 * sf:
                    cv.create_text(xa + cw - 6 * sf, y0 + 2 * sf, anchor="ne", text=f"{c['vol'] * 100:.0f}%",
                                   fill=aud_ink, font=font)
            elif k == "t":
                room = int((cw - 10 * sf) / (6.2 * sf))
                if room >= 2:
                    first = (c.get("text") or "").strip().split("\n")[0] or "(empty)"
                    cv.create_text(xa + 9 * sf, (y0 + y1) / 2, anchor="w", fill=self._ed_color(VIOLET_TEXT), font=fsemi,
                                   text=first if len(first) <= room else first[:max(room - 1, 1)] + "…")
            elif c.get("muted") and cw > 26 * sf:
                cv.create_oval(xa + 4 * sf, y0 + 4 * sf, xa + 22 * sf, y0 + 22 * sf, fill="#0E1116", outline="")
                cv.create_image(xa + 13 * sf, y0 + 13 * sf,
                                image=self._ed_icon_photo("speaker_off", int(11 * sf), "#FFFFFF"))
            if self.ed_sel == (k, i):
                cv.create_rectangle(xa, y0 - 1, xa + cw, y1 + 1, outline=acc, width=max(2, int(2.5 * sf)))
                for x in [x for x, cut in ((xa, cut_l), (xa + cw, cut_r)) if not cut]:
                    cv.create_rectangle(x - 4 * sf, y0 - 1, x + 4 * sf, y1 + 1, fill=acc, outline="")
                    cv.create_line(x, (y0 + y1) / 2 - 7 * sf, x, (y0 + y1) / 2 + 7 * sf, fill="#FFFFFF", width=2)
        # transitions: a badge on every cut between touching clips on Video 1
        self.ed_cut_badges = []
        if "v" in g["rows"] and not (self.ed_drag and self.ed_drag[0] in ("move", "left", "right")):
            have = E.cut_transitions(self.ed)
            vy0, _ = g["rows"]["v"]
            by, rb = vy0 + 12 * sf, 9 * sf
            for T, q in E.cuts(self.ed):
                bx = self._ed_x(T)
                if not g["x0"] <= bx <= g["x1"]:
                    continue
                on = id(self.ed["clips"][q]) in have
                cv.create_image(bx, by, image=self._ed_disc(
                    rb, acc if on else card, "transition", int(10 * sf), self._ed_color(ON_ACCENT) if on else muted,
                    ring=card if on else self._ed_color(BORDER_STRONG)))
                self.ed_cut_badges.append((bx, by, q))
        # snapping guide while dragging
        if self.ed_snap is not None and self.ed_drag:
            xs = self._ed_x(self.ed_snap)
            if g["x0"] <= xs <= g["x1"]:
                last = min(list(g["rows"].values())[-1][1], g["view"][1])
                cv.create_line(xs, g["rh"] - 4, xs, last + 4, fill=self._ed_color(AMBER), width=2, dash=(4, 3))
        # scrollbar, when zoomed in
        sy0, sy1 = g["sb"]
        if self.ed_zoom > 1.001:
            w = g["x1"] - g["x0"]
            view = self._ed_view_len()
            ta = g["x0"] + w * self.ed_scroll / view
            tb = max(ta + 24 * sf, g["x0"] + w * (self.ed_scroll + self._ed_span()) / view)
            cv.create_line(g["x0"], (sy0 + sy1) / 2, g["x1"], (sy0 + sy1) / 2, fill=self._ed_color(HOVER),
                           width=int(sy1 - sy0), capstyle="round", tags=("bottom",))
            cv.create_line(ta, (sy0 + sy1) / 2, tb, (sy0 + sy1) / 2, fill=self._ed_color(BORDER_STRONG),
                           width=int(sy1 - sy0), capstyle="round", tags=("bottom",))
            self.ed_sb_thumb = (ta, tb)
        if g["vmax"]:  # tracks scrolled up or down: hide what's outside the track area, show where we are
            vt, vb = g["view"]
            w = cv.winfo_width()
            cv.create_rectangle(0, 0, w, vt - 1, fill=card, outline="", tags=("cover",))
            cv.create_rectangle(0, vb, w, g["h"] + 2, fill=card, outline="", tags=("cover",))
            cv.tag_raise("cover")
            cv.tag_raise("ruler")
            cv.tag_raise("bottom")
            full = (vb - vt) + g["vmax"]
            ya = vt + (vb - vt) * self.ed_vscroll / full
            yb = vt + (vb - vt) * (self.ed_vscroll + vb - vt) / full
            xv = w - 5 * sf
            cv.create_line(xv, vt + 2, xv, vb - 2, fill=self._ed_color(HOVER), width=int(5 * sf), capstyle="round")
            cv.create_line(xv, ya + 2, xv, max(yb - 2, ya + 18 * sf), fill=self._ed_color(BORDER_STRONG),
                           width=int(5 * sf), capstyle="round")
            self.ed_vsb = (xv, ya, yb)
        self._ed_draw_playhead()

    def _ed_draw_playhead(self):
        """Move only the playhead (cheap: used while playing and scrubbing)."""
        cv = self.ed_tl
        cv.delete("ph")
        if not self.ed:
            return
        if self._ed_follow():
            self._ed_draw_timeline()  # draws the playhead again
            return
        g = self._ed_geo()
        sf, col = g["sf"], self._ed_color(PLAYHEAD)
        last = min(list(g["rows"].values())[-1][1], g["view"][1])
        xp = self._ed_x(self.ed_t)
        if not g["x0"] - 2 <= xp <= g["x1"] + 2:
            return
        card = self._ed_color(CARD)
        halo = "#%02x%02x%02x" % _mix(_rgb(card), _rgb(col), 0.28)  # a faint glow either side of the line
        cv.create_line(xp, g["rh"], xp, last + 2, fill=halo, width=max(5, round(5 * sf)), tags=("ph",))
        cv.create_line(xp, g["rh"] - 2, xp, last + 2, fill=col, width=2, tags=("ph",))
        cv.create_image(round(xp), g["rh"] + round(3 * sf), image=self._ed_pin(sf, col, card), anchor="s", tags=("ph",))

    def _ed_row(self, y):
        g = self._ed_geo()
        if g["vmax"] and not g["view"][0] <= y < g["view"][1]:
            return "add" if g["add"][0] <= y <= g["add"][1] else None
        for k, (y0, y1) in g["rows"].items():
            if y0 <= y <= y1:
                return k
        if g["add"][0] <= y <= g["add"][1]:
            return "add"
        return None

    def _ed_tl_press(self, e):
        if not self.ed:
            return
        self.ed_tl.focus_set()
        self.ed_resume = self.ed_playing
        if self.ed_playing:
            self._ed_stop_playback(show_frame=False)
        g = self._ed_geo()
        self.ed_snap_ph = self.ed_t
        if g["vmax"] and e.x >= self.ed_tl.winfo_width() - 12 * g["sf"] and g["view"][0] <= e.y <= g["view"][1]:
            self.ed_drag = ("vsb", e.y, self.ed_vscroll)
            return
        if self.ed_zoom > 1.001 and g["sb"][0] - 3 <= e.y <= g["sb"][1] + 3 and e.x >= g["x0"]:
            ta, tb = getattr(self, "ed_sb_thumb", (0, 0))
            if not ta <= e.x <= tb:  # jump there, then drag
                self.ed_scroll += (e.x - (ta + tb) / 2) * self._ed_view_len() / max(g["x1"] - g["x0"], 1)
                self._ed_clamp_scroll()
                self._ed_draw_timeline()
            self.ed_drag = ("sb", e.x, self.ed_scroll)
            return
        row = self._ed_row(e.y)
        if row == "add":
            for kind, xa, xb in getattr(self, "ed_add_links", []):
                if xa - 4 <= e.x <= xb + 4:
                    self.ed_new_track(kind)
            return
        if e.x < g["hw"]:
            if row:
                self._ed_header_click(row, e.x, e.y, g)
            return
        for bx, by, q in getattr(self, "ed_cut_badges", []):
            if (e.x - bx) ** 2 + (e.y - by) ** 2 <= (11 * g["sf"]) ** 2:
                self.ed_resume = False
                self.ed_transition_menu(q, e.x_root, e.y_root)
                return
        if row == "s":
            row = None  # the subtitles lane only moves the playhead
        view = self._ed_view_len()
        pps = (g["x1"] - g["x0"]) / self._ed_span()
        E = editor_engine
        if row and self.ed_sel and self.ed_sel[0] == row and self.ed_sel[1] < len(E.track(self.ed, row)):
            i = self.ed_sel[1]
            c = E.track(self.ed, row)[i]
            for side, x in (("left", self._ed_x(c["at"])), ("right", self._ed_x(E.clip_end(self.ed, c, row)))):
                if abs(e.x - x) <= 8 * g["sf"]:
                    self._ed_push(None)
                    self.ed_drag = (side, row, i, dict(c), e.x, pps, view)
                    return
        T = self._ed_T_at(e.x)
        i = E.clip_at(self.ed, T, row) if row else None
        if i is not None:
            self.ed_sel = (row, i)
            self.ed_drag = ("press", row, i, e.x, E.track(self.ed, row)[i]["at"], pps, view)
        else:
            if row:
                self.ed_sel = None
            self.ed_drag = ("seek",)
        self._ed_seek(T)

    def _ed_header_click(self, row, x, y, g):
        for name, (bx, by) in self._ed_header_buttons(row, g).items():
            if abs(x - bx) <= 12 * g["sf"] and abs(y - by) <= 12 * g["sf"]:
                if name == "add":
                    if row == "t":
                        self.ed_add_text()
                    elif row[0] == "v":
                        self.ed_add_video(row)
                    else:
                        self.ed_add_audio(row)
                elif name == "mute":
                    if row == "v":
                        self.ed_toggle_video_sound()
                    else:
                        self._ed_push(None)
                        ln = editor_engine.lane(self.ed, row)
                        ln["mute"] = not ln["mute"]
                        self._ed_changed()
                elif row == "s":
                    self.ed_remove_subs()
                else:
                    self.ed_remove_track(row)
                return

    def _ed_tl_move(self, e):
        if not self.ed or not self.ed_drag:
            return
        kind = self.ed_drag[0]
        E = editor_engine
        if kind == "vsb":
            g = self._ed_geo()
            vt, vb = g["view"]
            full = (vb - vt) + g["vmax"]
            self.ed_vscroll = min(max(self.ed_drag[2] + (e.y - self.ed_drag[1]) * full / max(vb - vt, 1), 0),
                                  g["vmax"])
            self._ed_draw_timeline()
            return
        if kind == "sb":
            g = self._ed_geo()
            self.ed_scroll = self.ed_drag[2] + (e.x - self.ed_drag[1]) * self._ed_view_len() / max(g["x1"] - g["x0"], 1)
            self._ed_clamp_scroll()
            self._ed_draw_timeline()
            return
        free = bool(e.state & 0x20000) or bool(e.state & 0x0008)  # hold Alt to place freely
        if kind == "seek":
            self._ed_seek(self._ed_T_at(e.x), light=True)
            return
        if kind == "press":
            _, row, i, x0, at0, pps, view = self.ed_drag
            if abs(e.x - x0) < 5 and self._ed_row(e.y) == row:
                return
            self._ed_push(None)
            self.ed_drag = ("move", row, i, x0, at0, pps, view)
            kind = "move"
        if kind == "move":
            _, row, i, x0, at0, pps, view = self.ed_drag
            target = self._ed_row(e.y)
            if target and target != "add" and target != row and target[0] == row[0]:
                c = E.track(self.ed, row).pop(i)  # clips can move to another track of the same kind
                E.track(self.ed, target).append(c)
                row, i = target, len(E.track(self.ed, target)) - 1
                self.ed_drag = ("move", row, i, x0, at0, pps, view)
                self.ed_sel = (row, i)
            c = E.track(self.ed, row)[i]
            at = max(0.0, at0 + (e.x - x0) / pps)
            L = E.clip_end(self.ed, c, row) - c["at"]
            self.ed_snap = None
            if not free:
                best = None
                for p in self._ed_snap_points(row, i):
                    for d in (p - at, p - (at + L)):
                        if abs(d) * pps <= 9 * self._ed_geo()["sf"] and (best is None or abs(d) < abs(best[0])):
                            best = (d, p)
                if best and at + best[0] >= 0:
                    at, self.ed_snap = at + best[0], best[1]
            c["at"] = round(max(0.0, at), 3)
            self._ed_draw_timeline()
            return
        side, row, i, c0, x0, pps, _ = self.ed_drag
        c = E.track(self.ed, row)[i]
        sp = E.clip_speed(self.ed, c, row)
        before, after = E.neighbours(self.ed, i, row)
        dT = (e.x - x0) / pps
        self.ed_snap = None
        if not free:
            edge = c0["at"] if side == "left" else E.clip_end(self.ed, c0, row)
            best = min(((p - (edge + dT), p) for p in self._ed_snap_points(row, i)), key=lambda q: abs(q[0]),
                       default=None)
            if best and abs(best[0]) * pps <= 9 * self._ed_geo()["sf"]:
                dT += best[0]
                self.ed_snap = best[1]
        if row == "t":  # text has no source to run out of: it can grow either way
            if side == "left":
                dT = min(max(dT, before - c0["at"], -c0["at"]), c0["b"] - c0["a"] - E.MIN_CLIP)
                c["at"], c["b"] = round(c0["at"] + dT, 3), round(c0["b"] - dT, 3)
                self.ed_t = c["at"]
            else:
                c["b"] = round(max(min(c0["b"] + dT, c0["a"] + after - c0["at"]), c0["a"] + E.MIN_CLIP), 3)
                self.ed_t = E.clip_end(self.ed, c, row) - 0.02
            self._ed_update_info()
            self._ed_draw_timeline()
            self._ed_draw_preview()
            return
        if side == "left":
            dT = min(max(dT, before - c0["at"], -c0["a"] / sp), (c0["b"] - c0["a"] - E.MIN_CLIP) / sp)
            c["a"], c["at"] = round(c0["a"] + dT * sp, 3), round(c0["at"] + dT, 3)
            self.ed_t, show = c["at"], c["a"]
        else:
            src_max = c0.get("src_dur", self.ed_info["duration"] if row[0] == "v" else c0["b"])
            b = min(c0["b"] + dT * sp, src_max, c0["a"] + (after - c0["at"]) * sp)
            c["b"] = round(max(b, c0["a"] + E.MIN_CLIP), 3)
            self.ed_t, show = E.clip_end(self.ed, c, row) - 0.02, c["b"] - 0.05
        if row[0] == "v":
            self._ed_request_frame(max(show, 0), c.get("path"))
        self._ed_update_info()
        self._ed_draw_timeline()

    def _ed_snap_points(self, row, i):
        """Times a dragged clip or edge clicks to: the start, the playhead and every other clip's ends."""
        E = editor_engine
        pts = {0.0, round(getattr(self, "ed_snap_ph", self.ed_t), 3)}
        for k in E.track_keys(self.ed) + ["t"]:
            for j, c in enumerate(E.track(self.ed, k)):
                if (k, j) != (row, i):
                    pts.add(c["at"])
                    pts.add(E.clip_end(self.ed, c, k))
        return pts

    def _ed_tl_release(self, e):
        drag = self.ed_drag
        self.ed_drag = None
        self.ed_snap = None
        if drag and drag[0] == "sb":
            return
        if drag and self.ed:
            if drag[0] == "move":
                row = drag[1]
                self.ed_sel = (row, editor_engine.place(self.ed, drag[2], row, pointer=self._ed_T_at(e.x)))
                self._ed_seek(self.ed_t)
                self._ed_changed()
            elif drag[0] in ("left", "right"):
                self._ed_changed()
            else:
                self._ed_draw_timeline()
        if getattr(self, "ed_resume", False):
            self.ed_resume = False
            self._ed_start_playback()

    def _ed_seek(self, T, changed=False, light=False):
        E = editor_engine
        self.ed_t = min(max(T, 0.0), max(E.timeline_end(self.ed), 0.0))
        at = E.frame_at(self.ed_info, self.ed, self.ed_t) if self.ed_info["has_video"] else None
        self.ed_in_gap = self.ed_info["has_video"] and at is None
        if at is not None:
            self._ed_request_frame(at[1], at[0])
        else:
            self._ed_draw_preview()
        self._ed_update_info()
        if light:
            self._ed_draw_playhead()
        else:
            self._ed_draw_timeline()

    def _ed_step(self, n):
        if self.ed:
            if self.ed_playing:
                self._ed_stop_playback(show_frame=False)
            self._ed_seek(self.ed_t + n / max(self.ed_info["fps"], 1))

    def _ed_key(self, fn):
        if self.current_page != "editor" or not self.ed:
            return
        if isinstance(self.focus_get(), (tk.Entry, tk.Text)):
            return
        fn()

    # ---- right-click menu on clips
    def _ed_tl_menu(self, e):
        if not self.ed:
            return
        E = editor_engine
        g = self._ed_geo()
        row = self._ed_row(e.y)
        if not row or row in ("add", "s") or e.x < g["hw"]:
            return
        i = E.clip_at(self.ed, self._ed_T_at(e.x), row)
        if i is None:
            return
        if self.ed_playing:
            self._ed_stop_playback(show_frame=False)
        self.ed_sel = (row, i)
        self._ed_draw_timeline()
        self._ed_update_info()
        c = E.track(self.ed, row)[i]
        inside = c["at"] < self.ed_t < E.clip_end(self.ed, c, row)
        items = []
        if row == "t":
            self._ed_sync_text()
            items = [{"label": "Edit text", "icon": "text", "command": self.ed_focus_text},
                     {"label": "Duplicate", "icon": "copy", "hint": "Right after it",
                      "command": lambda: self.ed_duplicate_text(i)},
                     {"label": "Split at playhead", "icon": "split", "hint": "S" if inside else "Move playhead here",
                      "enabled": inside, "command": self.ed_split},
                     None,
                     {"label": "Delete text", "icon": "trash", "hint": "Del", "danger": True,
                      "command": self.ed_delete_clip}]
            self.popup.show(e.x_root, e.y_root, items)
            return
        if row[0] == "v":
            has = c.get("has_audio", self.ed_info["has_audio"])
            if c.get("muted"):
                items.append({"label": "Turn sound back on", "icon": "speaker",
                              "command": lambda: self.ed_clip_sound(row, i)})
            else:
                items.append({"label": "Separate audio", "icon": "music", "enabled": bool(has),
                              "hint": "" if has else "No sound",
                              "command": lambda: self.ed_separate_audio([(row, i)])})
            if row != "v":
                pip = c.get("pip")
                items.append({"label": "Full size" if pip else "Picture in picture", "icon": "video",
                              "hint": "" if pip else "Small, in a corner",
                              "command": lambda: self.ed_set_pip(row, i, None if pip else E.new_pip())})
                if pip:
                    for name, sc in E.PIP_SIZES.items():
                        items.append({"label": f"{name} size", "hint": "✓" if abs(pip["scale"] - sc) < 0.01 else "",
                                      "command": lambda sc=sc: self.ed_set_pip(row, i, dict(pip, scale=sc))})
                    for name, (x, y) in E.PIP_SPOTS.items():
                        items.append({"label": name, "hint": "✓" if (pip["x"], pip["y"]) == (x, y) else "",
                                      "command": lambda x=x, y=y: self.ed_set_pip(row, i, dict(pip, x=x, y=y))})
            if row == "v" and any(q == i for _, q in E.cuts(self.ed)):
                cur = (c.get("tin") or {}).get("type")
                items.append({"label": "Transition from the clip before", "icon": "transition",
                              "hint": cur or "None", "command": lambda: self.ed_transition_menu(i, e.x_root, e.y_root)})
            items.append(None)
        items += [
            {"label": "Split at playhead", "icon": "split", "hint": "S" if inside else "Move playhead here",
             "enabled": inside, "command": self.ed_split},
            {"label": "Copy to a new track", "icon": "copy", "command": lambda: self.ed_copy_to_track(row, i)},
            None,
            {"label": "Delete clip", "icon": "trash", "hint": "Del", "danger": True, "command": self.ed_delete_clip},
        ]
        self.popup.show(e.x_root, e.y_root, items)

    def ed_clip_sound(self, row, i):
        self._ed_push(None)
        editor_engine.track(self.ed, row)[i]["muted"] = False
        self._ed_changed()
        self.show_toast("Its sound is back on. Delete the separated sound clip if you don't need it.", 4000)

    def ed_copy_to_track(self, row, i):
        E = editor_engine
        if (row[0] == "v" and len(self.ed["vtracks"]) >= 5) or (row[0] == "a" and len(self.ed["audio"]) >= 6):
            self.show_toast("There are already as many tracks as the editor allows")
            return
        self._ed_push(None)
        c = dict(E.track(self.ed, row)[i])
        key = E.add_video_track(self.ed) if row[0] == "v" else E.add_audio_track(self.ed)
        if row == "v" and "path" not in c:
            c.update(path=self.ed_info["path"], name=os.path.basename(self.ed_info["path"]),
                     src_dur=self.ed_info["duration"])
        E.track(self.ed, key).append(c)
        self.ed_sel = (key, 0)
        self._ed_timeline_resized()
        self._ed_changed()
        self.show_toast(f"Copied to {self._ed_track_name(key)}")

    # ---- subtitles
    LANGS = {"en": "English", "eng": "English", "hi": "Hindi", "hin": "Hindi", "es": "Spanish", "spa": "Spanish",
             "fr": "French", "fre": "French", "fra": "French", "de": "German", "ger": "German", "deu": "German",
             "pt": "Portuguese", "por": "Portuguese", "ja": "Japanese", "jpn": "Japanese", "ko": "Korean",
             "kor": "Korean", "ar": "Arabic", "ara": "Arabic", "ru": "Russian", "rus": "Russian"}

    def _sub_label(self, st):
        lang = self.LANGS.get((st.get("lang") or "").lower(), st.get("lang") or "")
        return st.get("title") or (f"{lang} subtitles in the video" if lang else "Subtitles in the video")

    def _ed_sync_subs(self):
        e, info = self.ed, self.ed_info
        sub = e.get("subs")
        on = info["has_video"]
        if not on:
            self.ed_sub_status.configure(text="This file has no picture, so it can't show subtitles.",
                                         text_color=MUTED)
        elif sub:
            self.ed_sub_status.configure(text=f"{shorten(sub['name'], 34)}   ·   {len(sub['cues'])} lines",
                                         text_color=TEXT2)
        else:
            self.ed_sub_status.configure(text="No subtitles yet. Add an .srt, .vtt or .ass file.", text_color=MUTED)
        self.ed_sub_add.configure(state="normal" if on else "disabled")
        if on and info.get("subs"):
            self.ed_sub_video.grid()
        else:
            self.ed_sub_video.grid_remove()
        if sub:
            self.ed_sub_remove.grid()
        else:
            self.ed_sub_remove.grid_remove()
        self.ed_sub_mode.set(sub.get("mode", editor_engine.SUB_MODES[0]) if sub else "")
        self.ed_sub_mode.configure(state="normal" if sub else "disabled")
        burn = bool(sub) and (sub.get("mode") == editor_engine.SUB_MODES[0] or e["format"] == "GIF")
        self.ed_sub_size.set(sub.get("size", "Medium") if sub else "")
        self.ed_sub_size.configure(state="normal" if burn else "disabled")

    def _ed_sub_set(self, key, value):
        if not self.ed or self.ed_syncing or not self.ed.get("subs"):
            return
        self._ed_push(None)
        self.ed["subs"][key] = value
        self._ed_sync_subs()
        self._ed_changed()

    def ed_add_subs(self):
        if not self.ed or not self.ed_info["has_video"]:
            return
        path = filedialog.askopenfilename(
            title="Add subtitles", initialdir=os.path.dirname(self.ed_info["path"]),
            filetypes=[("Subtitle files", "*.srt *.vtt *.ass *.ssa"), ("All files", "*.*")])
        if path:
            self._ed_read_sub_file(os.path.normpath(path))

    def _ed_read_sub_file(self, path):
        tok = self.ed_token

        def work():
            try:
                cues = editor_engine.read_subtitles(path)
            except ValueError as e:
                self.events.put(("ed_audio_error", tok, str(e)))
                return
            self.events.put(("ed_subs", tok, cues, os.path.basename(path), "", None, True))

        threading.Thread(target=work, daemon=True).start()

    def ed_use_video_subs(self):
        streams = (self.ed_info or {}).get("subs") or []
        if not streams:
            return
        if len(streams) == 1:
            self._ed_load_video_subs(streams[0])
            return
        b = self.ed_sub_video
        self.popup.show(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height(), [
            {"label": self._sub_label(st), "icon": "cc", "command": lambda st=st: self._ed_load_video_subs(st)}
            for st in streams])

    def _ed_load_video_subs(self, st, auto=False):
        tok, path = self.ed_token, self.ed_info["path"]
        label = self._sub_label(st)

        def work():
            try:
                cues = editor_engine.read_subtitles(path, st["index"])
            except ValueError as e:
                if not auto:
                    self.events.put(("ed_audio_error", tok, str(e)))
                return
            # subtitles that were already in the video stay a track, as they were; ones you add get burned in
            self.events.put(("ed_subs", tok, cues, label, st.get("lang") or "",
                             editor_engine.SUB_MODES[1] if auto else None, not auto))

        threading.Thread(target=work, daemon=True).start()

    def _ed_subs_added(self, cues, name, lang, mode, undoable):
        if undoable:
            self._ed_push(None)
        old = self.ed.get("subs") or {}
        self.ed["subs"] = {"name": name, "cues": cues, "lang": lang, "offset": 0.0,
                           "mode": mode or old.get("mode") or editor_engine.SUB_MODES[0],
                           "size": old.get("size") or "Medium"}
        self._ed_sync_controls()
        self._ed_timeline_resized()
        if undoable:
            self.ed_acc_toggle("subs", force=True)
            self.show_toast(f"Subtitles added: {len(cues)} lines. They follow your cuts and moves.", 4000)

    def ed_remove_subs(self):
        if not self.ed or not self.ed.get("subs"):
            return
        self._ed_push(None)
        self.ed["subs"] = None
        self._ed_sync_controls()
        self._ed_timeline_resized()
        self.show_toast("Subtitles removed. Ctrl+Z brings them back.")

    # ---- the selected clip's own sound
    def _ed_sound_clip(self):
        """The selected clip if it has sound of its own, else None."""
        sel = self.ed_sel
        E = editor_engine
        if not self.ed or not sel or sel[0] in ("t", "s") or sel[1] >= len(E.track(self.ed, sel[0])):
            return None
        c = E.track(self.ed, sel[0])[sel[1]]
        return c if sel[0][0] == "a" or E.clip_has_sound(self.ed_info, c) else None

    # ---- the tool sections on the right fold open one at a time
    def _ed_acc_section(self, tools, key, title, icon):
        card = self.card(tools, corner_radius=16)
        card.pack(fill="x", pady=(0, 8), padx=(0, 6))
        card.grid_columnconfigure(0, weight=1)
        head = ctk.CTkFrame(card, fg_color="transparent", corner_radius=12, height=50, border_width=0,
                            border_color=ACCENT)
        head.grid(row=0, column=0, sticky="we", padx=4, pady=4)
        head.grid_propagate(False)
        head.grid_columnconfigure(2, weight=1)
        head.grid_rowconfigure(0, weight=1)
        ic = ctk.CTkLabel(head, text="", image=self.orb(icon, 30, "violet" if key in ("text", "look") else "cyan"),
                          width=30)
        ic.grid(row=0, column=0, padx=(10, 12))
        name = ctk.CTkLabel(head, text=title, font=self.F["body_semi"], text_color=TEXT2, anchor="w")
        name.grid(row=0, column=1, sticky="w")
        summary = ctk.CTkLabel(head, text="", font=self.F["small"], text_color=MUTED, anchor="e")
        summary.grid(row=0, column=2, sticky="e", padx=(10, 6))
        chev = ctk.CTkLabel(head, text="", image=self.icon("chev_down", 12, MUTED), width=16)
        chev.grid(row=0, column=3, padx=(2, 12))
        body = ctk.CTkFrame(card, fg_color="transparent")
        body.grid_columnconfigure(0, weight=1)
        body.card = card
        self.ed_acc[key] = {"card": card, "head": head, "body": body, "name": name, "summary": summary,
                            "chev": chev, "text": None}
        tk.Frame.configure(head, takefocus=1)
        for w in (head, ic, name, summary, chev):
            w.bind("<Button-1>", lambda e, k=key: self.ed_acc_toggle(k))
            w.bind("<Enter>", lambda e, k=key: self._ed_acc_hover(k, True))
            w.bind("<Leave>", lambda e, k=key: self._ed_acc_hover(k, False))
            if w is head:
                tk.Frame.configure(head, cursor="hand2")
                head._canvas.configure(cursor="hand2")
            else:
                w.configure(cursor="hand2")
        head.bind("<Return>", lambda e, k=key: self.ed_acc_toggle(k) or "break")
        head.bind("<space>", lambda e, k=key: self.ed_acc_toggle(k) or "break")
        head.bind("<FocusIn>", lambda e: head.configure(border_width=2), add="+")
        head.bind("<FocusOut>", lambda e: head.configure(border_width=0), add="+")
        return body

    def _ed_acc_hover(self, key, on):
        s = self.ed_acc[key]
        if not on:  # still inside the header (moving between its parts)?
            x, y = self.winfo_pointerxy()
            w = self.winfo_containing(x, y)
            if w is not None and str(w).startswith(str(s["head"])):
                return
        s["head"].configure(fg_color=HOVER if on else "transparent")

    def ed_acc_toggle(self, key, force=False):
        """Open a tool section (closing the open one), or close it when it's open already.
        force: open it even if it's open (used when the app opens a section by itself)."""
        if not hasattr(self, "ed_acc"):
            return
        if key is not None and key not in self.ed_acc:
            return
        if key == self.ed_acc_open and not force:
            key = None
        if key == "clip" and self.ed_acc_open != "clip":
            self.ed_acc_before = self.ed_acc_open
        old = self.ed_acc_open
        if old == key:
            return
        if old in self.ed_acc:
            s = self.ed_acc[old]
            s["body"].grid_forget()
            s["card"].configure(border_color=BORDER)
            s["name"].configure(text_color=TEXT2)
            s["chev"].configure(image=self.icon("chev_down", 12, MUTED))
        self.ed_acc_open = key
        if key:
            s = self.ed_acc[key]
            s["body"].grid(row=1, column=0, sticky="we", pady=(0, 8))
            s["card"].configure(border_color=OPEN_EDGE)
            s["name"].configure(text_color=TEXT)
            s["chev"].configure(image=self.icon("chev_up", 12, ACCENT_TEXT))
            self.after(30, lambda: self._ed_acc_reveal(key))

    def _ed_acc_reveal(self, key):
        """Scroll the tools so the open section's header is in view."""
        try:
            if key != self.ed_acc_open:
                return
            self.ed_tools.update_idletasks()
            cv = self.ed_tools._parent_canvas
            card = self.ed_acc[key]["card"]
            if not card.winfo_ismapped():
                return
            total = max((cv.bbox("all") or (0, 0, 0, 1))[3], 1)
            top, bottom = cv.yview()
            y0 = card.winfo_y() / total
            y1 = (card.winfo_y() + card.winfo_height()) / total
            if y0 < top or y1 > bottom:
                cv.yview_moveto(max(0.0, y0))
        except (AttributeError, tk.TclError, KeyError):
            pass

    def _ed_acc_summaries(self):
        """The short line on each section header saying what's set (labels change only when the text does)."""
        if not getattr(self, "ed_acc", None) or not self.ed:
            return
        e, info, E = self.ed, self.ed_info, editor_engine
        texts = len(e.get("texts") or [])
        sub = e.get("subs")
        look = any(e.get(k) for k in ("brightness", "contrast", "saturation"))
        crop = e["aspect"] if e["aspect"] != "Original" else "Original"
        if e["rotate"] % 360:
            crop += f" · {e['rotate'] % 360}°"
        if e["mirror"]:
            crop += " · flipped"
        sound = "muted" if e.get("mute") else f"{e['volume'] * 100:.0f}%"
        out = {
            "text": "No picture" if not info["has_video"] else f"{texts} on the timeline" if texts else "None",
            "crop": crop if info["has_video"] else "No picture",
            "sound": f"{e['speed']:g}×  ·  {sound}",
            "subs": ("No picture" if not info["has_video"] else "None" if not sub else
                     f"{shorten(sub['name'], 14)} · {'burned in' if sub.get('mode') == E.SUB_MODES[0] else 'track'}"),
            "look": "Adjusted" if look else "Original",
        }
        c = self._ed_sound_clip() if self.ed_sel else None
        if c is not None:
            name = c.get("name") or os.path.basename(c.get("path") or info["path"])
            out["clip"] = f"{self._ed_track_name(self.ed_sel[0])} · {shorten(name, 12)}"
        for k, text in out.items():
            s = self.ed_acc.get(k)
            if s and s["text"] != text:
                s["text"] = text
                s["summary"].configure(text=text)

    def _ed_sync_clip(self):
        c = self._ed_sound_clip()
        card = self.ed_clip_card
        if c is None:
            if card.winfo_manager():
                card.pack_forget()
                if self.ed_acc_open == "clip":  # back to what was open before
                    self.ed_acc_toggle(self.ed_acc_before if self.ed_acc_before != "clip" else None, force=True)
            return
        if not card.winfo_ismapped():
            card.pack(fill="x", pady=(0, 8), padx=(0, 6), before=self.ed_text_card)
        sel = self.ed_sel
        name = c.get("name") or os.path.basename(c.get("path") or self.ed_info["path"])
        self.ed_clip_name.configure(text=f"{self._ed_track_name(sel[0])}  ·  {shorten(name, 30)}")
        self.ed_syncing = True
        try:
            for key, v in (("clip_vol", c.get("vol", 1.0) * 100), ("clip_fin", c.get("fin", 0.0)),
                           ("clip_fout", c.get("fout", 0.0))):
                sl, label, fmt = self.ed_sliders[key]
                sl.set(v)
                label.configure(text=fmt(v))
        finally:
            self.ed_syncing = False

    # ---- picture in picture
    def ed_set_pip(self, row, i, pip):
        self._ed_push(None)
        c = editor_engine.track(self.ed, row)[i]
        if pip:
            c["pip"] = pip
        else:
            c.pop("pip", None)
        self.ed_sel = (row, i)
        self._ed_seek(self.ed_t)
        self._ed_changed()
        if pip:
            self.show_toast("Picture in picture: drag it on the picture to move it, scroll on it to resize", 4000)

    def _ed_pip_frame(self, path, t):
        """A frame for a picture-in-picture clip, fetched in the background the first time."""
        cache = self.__dict__.setdefault("_pip_frames", {})
        key = (path, round(t, 1))
        if key in cache:
            return cache[key]
        cache[key] = None
        if len(cache) > 40:
            for old in list(cache)[:10]:
                cache.pop(old, None)
        tok = self.ed_token

        def work():
            img = editor_engine.grab_frame(path, key[1], height=360)
            self.events.put(("ed_pip", tok, key, img))

        self.thumb_pool.submit(work)
        return None

    def _ed_draw_pips(self, cv, x0, y0, w, h):
        """Picture-in-picture clips over the paused picture (playback gets them from ffmpeg)."""
        self.ed_pip_area = (x0, y0, w, h)
        self.ed_pip_photos = []
        if not self.ed or not self.ed_info["has_video"]:
            return
        E = editor_engine
        for k, i, path, t in E.pips_at(self.ed_info, self.ed, self.ed_t):
            c = E.track(self.ed, k)[i]
            img = self._ed_pip_frame(path, t)
            pip = c["pip"]
            bw, bh = w * pip["scale"], h * pip["scale"]
            if img is not None:
                s = min(bw / img.width, bh / img.height)
                pw, ph = max(2, int(img.width * s)), max(2, int(img.height * s))
            else:
                pw, ph = int(bw), int(bh)
            cx = min(max(x0 + w * pip["x"], x0 + pw / 2), x0 + w - pw / 2)
            cy = min(max(y0 + h * pip["y"], y0 + ph / 2), y0 + h - ph / 2)
            tag = ("pip", f"pip:{k}:{i}")
            if img is not None:
                ph_img = ImageTk.PhotoImage(img.resize((pw, ph), Image.BILINEAR))
                self.ed_pip_photos.append(ph_img)
                cv.create_image(cx, cy, image=ph_img, tags=tag)
            else:
                cv.create_rectangle(cx - pw / 2, cy - ph / 2, cx + pw / 2, cy + ph / 2, fill="#22262E", outline="",
                                    tags=tag)
            if self.ed_sel == (k, i):
                cv.create_rectangle(cx - pw / 2 - 2, cy - ph / 2 - 2, cx + pw / 2 + 2, cy + ph / 2 + 2,
                                    outline=self._ed_color(ACCENT), width=2, tags=tag)

    def _ed_pip_hit(self, e):
        for it in reversed(self.ed_canvas.find_overlapping(e.x - 1, e.y - 1, e.x + 1, e.y + 1)):
            for t in self.ed_canvas.gettags(it):
                if t.startswith("pip:"):
                    _, k, i = t.split(":")
                    return k, int(i)
        return None

    def _ed_preview_wheel(self, e):
        hit = self._ed_pip_hit(e) if self.ed and not self.ed_playing else None
        if not hit:
            return
        c = editor_engine.track(self.ed, hit[0])[hit[1]]
        self._ed_push(f"pip-size-{hit}")
        c["pip"]["scale"] = round(min(max(c["pip"]["scale"] * (1.1 if e.delta > 0 else 1 / 1.1), 0.1), 0.95), 3)
        self.ed_sel = hit
        self._ed_draw_preview()
        self._ed_update_info()

    # ---- transitions
    def ed_transition_menu(self, q, x_root, y_root):
        """Choose the transition at the cut before main-track clip q."""
        if self.ed_playing:
            self._ed_stop_playback(show_frame=False)
        E = editor_engine
        cur = self.ed["clips"][q].get("tin") or {}
        kind, dur = cur.get("type"), float(cur.get("dur", 1.0))
        tick = "✓"
        items = [{"label": "No transition", "icon": "close", "hint": tick if not kind else "",
                  "command": lambda: self._ed_set_transition(q, None, dur)}, None]
        for name in E.TRANSITIONS:
            items.append({"label": name, "icon": "transition", "hint": tick if kind == name else "",
                          "command": lambda n=name: self._ed_set_transition(q, n, dur)})
        items.append(None)
        for d in E.TRANSITION_LENGTHS:
            items.append({"label": f"Length {d:g} s", "hint": tick if kind and abs(dur - d) < 0.01 else "",
                          "enabled": bool(kind), "command": lambda d=d: self._ed_set_transition(q, kind, d)})
        items += [None, {"label": "Use on every cut", "icon": "copy", "enabled": bool(kind),
                         "hint": f"{len(E.cuts(self.ed))} cuts",
                         "command": lambda: self._ed_set_transition(q, kind, dur, everywhere=True)}]
        self.popup.show(x_root, y_root, items)

    def _ed_set_transition(self, q, kind, dur, everywhere=False):
        E = editor_engine
        self._ed_push(None)
        targets = [k for _, k in E.cuts(self.ed)] if everywhere else [q]
        for k in targets:
            if kind:
                self.ed["clips"][k]["tin"] = {"type": kind, "dur": dur}
            else:
                self.ed["clips"][k].pop("tin", None)
        self._ed_changed()
        if kind:
            got = E.cut_transitions(self.ed).get(id(self.ed["clips"][q]))
            short = got and got[1] < dur - 0.01
            self.show_toast(f"{kind} added{' on every cut' if everywhere else ''}"
                            + (f", shortened to {got[1]:g} s to fit the clips" if short else "")
                            + ". Press Play to see it.", 4000)

    # ---- text on the picture
    def _ed_text_sel(self):
        """(index, item) of the selected text, or (None, None)."""
        sel = self.ed_sel
        if self.ed and sel and sel[0] == "t" and sel[1] < len(editor_engine.track(self.ed, "t")):
            return sel[1], self.ed["texts"][sel[1]]
        return None, None

    def _ed_sync_text(self):
        if not self.ed:
            return
        i, item = self._ed_text_sel()
        on = self.ed_info["has_video"]
        self.ed_text_add.configure(state="normal" if on else "disabled")
        state = "normal" if item else "disabled"
        for w in (self.ed_text_size, self.ed_text_style, self.ed_text_pos, self.ed_text_fade_cb):
            w.configure(state=state)
        n = len(self.ed.get("texts") or [])
        if not on:
            self.ed_text_status.configure(text="Songs have no picture for text.")
        elif item:
            self.ed_text_status.configure(text=f"Text {i + 1} of {n}")
        else:
            self.ed_text_status.configure(text=f"{n} on the timeline" if n else "")
        box = self.ed_text_box
        box.configure(state="normal")
        if item:
            if self.focus_get() is not box._textbox and box.get("1.0", "end-1c") != item["text"]:
                box.delete("1.0", "end")
                box.insert("1.0", item["text"])
        else:
            box.delete("1.0", "end")
            box.configure(state="disabled")
        self.ed_text_size.set(item["size"] if item else "")
        self.ed_text_style.set(item["style"] if item else "")
        y = item["y"] if item else None
        self.ed_text_pos.set("" if y is None else "Top" if y <= 0.2 else "Bottom" if y >= 0.8 else
                             "Middle" if abs(y - 0.5) < 0.05 else "")
        self.ed_text_fade.set(item.get("fade", True) if item else True)
        for col, b in self.ed_text_swatches.items():
            chosen = bool(item) and item["color"].upper() == col.upper()
            b.configure(border_color=ACCENT if chosen else BORDER_STRONG, border_width=3 if chosen else 2,
                        state=state)
        self.ed_text_hint.configure(
            text="Type above, then drag the text on the picture to place it. Drag its ends on the timeline "
                 "to choose how long it shows." if item else
            "Click text on the timeline to change it." if n else "")

    def ed_add_text(self):
        if not self.ed or not self.ed_info["has_video"]:
            return
        E = editor_engine
        self._ed_push(None)
        at = self.ed_t if self.ed_t < max(E.timeline_end(self.ed) - 0.5, 0.0) else 0.0
        texts = E.track(self.ed, "t")
        texts.append(E.new_text(at))
        i = E.place(self.ed, len(texts) - 1, "t")
        self.ed_sel = ("t", i)
        self.ed_t = texts[i]["at"] + 0.01
        self._ed_seek(self.ed_t)
        self._ed_timeline_resized()
        self._ed_changed()
        self._ed_sync_text()
        self.ed_focus_text(select=True)

    def ed_focus_text(self, select=False):
        box = self.ed_text_box
        self.ed_acc_toggle("text", force=True)
        box.focus_set()
        if select:
            box.tag_add("sel", "1.0", "end-1c")
        box.mark_set("insert", "end-1c")

    def ed_duplicate_text(self, i):
        E = editor_engine
        self._ed_push(None)
        src = self.ed["texts"][i]
        new = dict(src, at=round(E.clip_end(self.ed, src, "t"), 3))
        self.ed["texts"].append(new)
        self.ed_sel = ("t", E.place(self.ed, len(self.ed["texts"]) - 1, "t"))
        self._ed_changed()
        self._ed_sync_text()

    def _ed_text_typed(self):
        i, item = self._ed_text_sel()
        if item is None:
            return
        text = self.ed_text_box.get("1.0", "end-1c")
        if text != item["text"]:
            self._ed_push(f"text-{i}")
            self.ed["texts"][i]["text"] = text
            self._ed_changed()
            self._ed_sync_text()

    def _ed_text_set(self, key, value):
        i, item = self._ed_text_sel()
        if item is None or self.ed_syncing:
            return
        self._ed_push(None)
        self.ed["texts"][i][key] = value
        self._ed_changed()
        self._ed_sync_text()

    def _ed_text_place(self, where):
        i, item = self._ed_text_sel()
        if item is None:
            return
        self._ed_push(None)
        item["x"], item["y"] = 0.5, {"Top": 0.12, "Middle": 0.5, "Bottom": 0.88}[where]
        self._ed_changed()
        self._ed_sync_text()

    def _ed_draw_texts(self, cv, x0, y0, w, h):
        """Text items showing at the playhead, drawn the way the export shows them."""
        if not self.ed or self.ed["format"] == "MP3":
            return
        self.ed_text_area = (x0, y0, w, h)
        E, T = editor_engine, self.ed_t
        sel_i, _ = self._ed_text_sel()
        for i, c in enumerate(self.ed.get("texts") or []):
            if not (c["at"] <= T < E.clip_end(self.ed, c, "t")) or not c["text"].strip():
                continue
            px = E.text_px(c, h)
            font = ("Segoe UI", -px, "bold")
            x, y = x0 + w * c["x"], y0 + h * c["y"]
            tag = ("txt", f"txt:{i}")
            item = cv.create_text(x, y, text=c["text"], font=font, fill=c["color"], justify="center", tags=tag)
            bx = cv.bbox(item)
            # keep it inside the picture, like the export does
            dx = max(x0 - bx[0], 0) + min(x0 + w - bx[2], 0)
            dy = max(y0 - bx[1], 0) + min(y0 + h - bx[3], 0)
            if dx or dy:
                cv.move(item, dx, dy)
                x, y = x + dx, y + dy
                bx = cv.bbox(item)
            style = c.get("style", "Outline")
            if style == "Box":
                pad = max(2, round(px * 0.3))
                r = cv.create_rectangle(bx[0] - pad, bx[1] - pad // 2, bx[2] + pad, bx[3] + pad // 2, fill="#000000",
                                        outline="", stipple="gray75", tags=tag)
                cv.tag_lower(r, item)
            elif style in ("Outline", "Shadow"):
                o = max(1, round(px / 14)) if style == "Outline" else max(1, round(px / 16))
                offs = ([(-o, -o), (0, -o), (o, -o), (-o, 0), (o, 0), (-o, o), (0, o), (o, o)] if style == "Outline"
                        else [(o, o)])
                for ox, oy in offs:
                    back = cv.create_text(x + ox, y + oy, text=c["text"], font=font, fill="#000000",
                                          justify="center", tags=tag)
                    cv.tag_lower(back, item)
            if i == sel_i and not self.ed_playing:
                cv.create_rectangle(bx[0] - 6, bx[1] - 4, bx[2] + 6, bx[3] + 4, outline=self._ed_color(ACCENT),
                                    width=2, dash=(5, 3), tags=tag)

    def _ed_text_hit(self, e):
        for it in reversed(self.ed_canvas.find_overlapping(e.x - 2, e.y - 2, e.x + 2, e.y + 2)):
            for t in self.ed_canvas.gettags(it):
                if t.startswith("txt:"):
                    return int(t[4:])
        return None

    # ---- clip actions
    def ed_split(self):
        if not self.ed:
            return
        E = editor_engine
        self._ed_push(None)
        done = None
        sel = self.ed_sel
        if sel and sel[1] < len(E.track(self.ed, sel[0])):
            c = E.track(self.ed, sel[0])[sel[1]]
            if c["at"] < self.ed_t < E.clip_end(self.ed, c, sel[0]):
                done = E.split_at(self.ed, self.ed_t, sel[0], sel[1])
        for k in E.track_keys(self.ed):
            if done is None and (not sel or k == "v" or sel[0] == k):
                done = E.split_at(self.ed, self.ed_t, k)
        if done is None:
            self.ed_undo.pop()
            self.show_toast("Move the playhead onto a clip, away from its edges, then click Split")
            return
        self.ed_sel = None
        self._ed_changed()

    def ed_delete_clip(self):
        if not self.ed:
            return
        sel = self.ed_sel
        if not sel or sel[1] >= len(editor_engine.track(self.ed, sel[0])):
            self.show_toast("Click a clip on the timeline to select it, then press Delete")
            return
        self._ed_push(None)
        editor_engine.delete_clip(self.ed, sel[1], sel[0])
        self.ed_sel = None
        self._ed_seek(self.ed_t)
        self._ed_changed()

    def ed_close_gaps(self):
        if not self.ed:
            return
        t = self.ed_sel[0] if self.ed_sel else "v"
        self._ed_push(None)
        editor_engine.close_gaps(self.ed, t)
        self.ed_sel = None
        self._ed_seek(self.ed_t)
        self._ed_changed()
        self.show_toast(f"Gaps closed on {self._ed_track_name(t)}")

    def ed_toggle_video_sound(self):
        if not self.ed or not self.ed_info["has_audio"]:
            return
        self._ed_push(None)
        self.ed["mute"] = not self.ed["mute"]
        self._ed_sync_controls()
        self.show_toast("Video 1 sound muted" if self.ed["mute"] else "Video 1 sound on")

    def ed_separate_audio(self, which=None):
        """Put the sound of video clips (all of them, or the ones given) on audio tracks."""
        if not self.ed:
            return
        E = editor_engine
        self._ed_push(None)
        made, keys = E.separate_audio(self.ed, self.ed_info, which)
        if not made:
            self.ed_undo.pop()
            self.show_toast("There's no sound left to separate" if which is None
                            else "This clip has no sound to separate")
            return
        for k in keys:
            for c in E.track(self.ed, k):
                path = c["path"]
                if c.get("video_sound") and path not in self.ed_waves:
                    self.ed_waves[path] = []
                    tok = self.ed_token

                    def work(p=path):
                        self.ed_waves[p] = E.waveform(p)
                        self.events.put(("ed_refresh", tok))

                    threading.Thread(target=work, daemon=True).start()
        self.ed_sel = None
        self._ed_sync_controls()
        self._ed_timeline_resized()
        names = " and ".join(self._ed_track_name(k) for k in keys)
        self.show_toast(f"Sound separated onto {names}. Move, trim or delete it on its own.", 4500)

    def ed_new_track(self, kind="audio"):
        if not self.ed:
            return
        E = editor_engine
        if kind == "video" and len(self.ed["vtracks"]) >= 5:
            self.show_toast("Up to 6 video tracks")
            return
        if kind == "audio" and len(self.ed["audio"]) >= 6:
            self.show_toast("Up to 6 audio tracks")
            return
        self._ed_push(None)
        key = E.add_video_track(self.ed) if kind == "video" else E.add_audio_track(self.ed)
        self._ed_timeline_resized()
        self._ed_reveal_row(key)
        if kind == "video":
            self.show_toast(f"Added {self._ed_track_name(key)}. Its clips play on top of the tracks below.")

    def ed_remove_track(self, key):
        E = editor_engine
        name = self._ed_track_name(key)
        had = len(E.track(self.ed, key))
        self._ed_push(None)
        if not E.remove_track(self.ed, key):
            self.ed_undo.pop()
            return
        self.ed_sel = None
        self._ed_seek(min(self.ed_t, E.timeline_end(self.ed)))
        self._ed_timeline_resized()
        self.show_toast(f"Removed {name}" + (" and its clips. Ctrl+Z brings it back." if had else ""), 4000)

    def ed_add_video(self, key="v"):
        if not self.ed:
            return
        path = filedialog.askopenfilename(
            title="Add a video", filetypes=[("Video files", "*.mp4 *.mkv *.webm *.mov *.avi *.m4v"),
                                            ("All files", "*.*")])
        if path:
            self._ed_add_video_path(os.path.normpath(path), self.ed_t, key)

    def _ed_drop_new_track(self, path):
        if len(self.ed["vtracks"]) >= 5:
            self.show_toast("Up to 6 video tracks")
            return
        self._ed_push(None)
        key = editor_engine.add_video_track(self.ed)
        self._ed_timeline_resized()
        self._ed_add_video_path(path, self.ed_t, key)

    def _ed_add_video_path(self, path, at, key):
        tok = self.ed_token

        def work():
            try:
                info = editor_engine.probe(path)
                if not info["has_video"]:
                    raise ValueError("That file has no picture. Add it on an audio track instead.")
            except Exception as e:  # noqa: BLE001
                self.events.put(("ed_audio_error", tok, clean_err(e)))
                return
            self.events.put(("ed_video", tok, path, info, at, key))

        threading.Thread(target=work, daemon=True).start()

    def _ed_video_added(self, path, finfo, at, key="v"):
        E = editor_engine
        self._ed_push(None)
        if key not in E.video_keys(self.ed):
            key = "v"
        E.track(self.ed, key).append(E.video_clip_from(path, finfo, at))
        i = E.place(self.ed, len(E.track(self.ed, key)) - 1, key)
        self.ed_sel = (key, i)
        if path != self.ed_info["path"] and path not in self.ed_xtiles:
            self.ed_xtiles[path] = {"tiles": {}, "n": 16, "dur": finfo["duration"]}
            self._ed_make_tiles(path, finfo["duration"], 16)
        self._ed_seek(self.ed_t)
        self._ed_changed()
        self.show_toast(f"Added {shorten(os.path.basename(path), 40)} to {self._ed_track_name(key)}")

    def ed_add_audio(self, key="a0"):
        if not self.ed:
            return
        path = filedialog.askopenfilename(
            title="Add music or another sound",
            filetypes=[("Sound and video files", "*.mp3 *.m4a *.aac *.wav *.flac *.opus *.ogg *.wma *.mp4 *.mkv "
                                                 "*.webm *.mov"), ("All files", "*.*")])
        if path:
            self._ed_add_audio_path(os.path.normpath(path), self.ed_t, key)

    def _ed_add_audio_path(self, path, at, key):
        tok = self.ed_token

        def work():
            try:
                info = editor_engine.probe(path)
                if not info["has_audio"]:
                    raise ValueError("That file has no sound.")
            except Exception as e:  # noqa: BLE001
                self.events.put(("ed_audio_error", tok, clean_err(e)))
                return
            self.events.put(("ed_audio", tok, path, info["duration"], at, key))
            if not self.ed_waves.get(path):
                self.ed_waves[path] = editor_engine.waveform(path)
                self.events.put(("ed_refresh", tok))

        threading.Thread(target=work, daemon=True).start()

    def _ed_audio_added(self, path, dur, at, key="a0"):
        self._ed_push(None)
        if int(key[1:]) >= len(self.ed["audio"]):
            key = "a0"
        editor_engine.track(self.ed, key).append({"path": path, "name": os.path.basename(path), "a": 0.0,
                                                  "b": round(dur, 3), "at": round(at, 3), "src_dur": dur})
        i = editor_engine.place(self.ed, len(editor_engine.track(self.ed, key)) - 1, key)
        self.ed_sel = (key, i)
        self._ed_changed()
        self.show_toast(f"Added {shorten(os.path.basename(path), 40)} to {self._ed_track_name(key)}")

    # ---- edits
    def _ed_push(self, key):
        import copy
        import time
        last_key, when = self.ed_last_push
        now = time.monotonic()
        if key and key == last_key and now - when < 1.2:
            self.ed_last_push = (key, now)
            return
        self.ed_last_push = (key, now)
        if self.ed_playing:
            self._ed_stop_playback(show_frame=False)
        self.ed_undo.append(copy.deepcopy(self.ed))
        del self.ed_undo[:-100]
        self.ed_redo = []

    def ed_undo_last(self):
        if not self.ed:
            return
        if not self.ed_undo:
            self.show_toast("Nothing to undo")
            return
        self.ed_redo.append(self.ed)
        self.ed = self.ed_undo.pop()
        self._ed_after_history()

    def ed_redo_last(self):
        if not self.ed:
            return
        if not self.ed_redo:
            self.show_toast("Nothing to redo")
            return
        if self.ed_playing:
            self._ed_stop_playback(show_frame=False)
        self.ed_undo.append(self.ed)
        self.ed = self.ed_redo.pop()
        self._ed_after_history()

    def _ed_after_history(self):
        self.ed_last_push = (None, 0.0)
        if self.ed_sel and self.ed_sel[1] >= len(editor_engine.track(self.ed, self.ed_sel[0])):
            self.ed_sel = None
        self.ed_t = min(self.ed_t, editor_engine.timeline_end(self.ed))
        self._ed_sync_controls()
        self._ed_seek(self.ed_t)

    def ed_rotate(self):
        if self.ed and self.ed_info["has_video"]:
            self._ed_push(None)
            self.ed["rotate"] = (self.ed["rotate"] + 90) % 360
            self.ed["cx"] = self.ed["cy"] = 0.5
            self._ed_changed()

    def ed_flip(self):
        if self.ed and self.ed_info["has_video"]:
            self._ed_push(None)
            self.ed["mirror"] = not self.ed["mirror"]
            self._ed_changed()

    def ed_reset_look(self):
        if self.ed:
            self._ed_push(None)
            self.ed.update(brightness=0, contrast=0, saturation=0)
            self._ed_sync_controls()

    def _ed_set_aspect(self, value):
        if self.ed and not self.ed_syncing:
            self._ed_push(None)
            self.ed["aspect"] = value
            self.ed["cx"] = self.ed["cy"] = 0.5
            self._ed_changed()

    def _ed_slider(self, key, v, label, fmt):
        if not self.ed or self.ed_syncing:
            return
        if key == "sub_offset" and not self.ed.get("subs"):
            return
        if key.startswith("clip_"):
            c = self._ed_sound_clip()
            if c is None:
                return
            self._ed_push(f"{key}-{self.ed_sel}")
            c[key[5:]] = round(v) / 100 if key == "clip_vol" else round(v, 1)
            label.configure(text=fmt(v))
            self._ed_changed()
            return
        self._ed_push(key)
        if key == "speed":
            editor_engine.set_speed(self.ed, round(v * 4) / 4)
            self.ed_t = min(self.ed_t, editor_engine.timeline_end(self.ed))
        elif key in ("volume", "music_volume"):
            self.ed[key] = round(v) / 100
        elif key == "sub_offset":
            self.ed["subs"]["offset"] = round(v, 1)
        else:
            self.ed[key] = int(round(v))
        label.configure(text=fmt(v))
        self._ed_changed(redraw_timeline=key in ("speed", "sub_offset"))

    def _ed_check(self, key, var):
        if self.ed and not self.ed_syncing:
            self._ed_push(None)
            self.ed[key] = bool(var.get())
            self._ed_changed()

    def _ed_set_format(self, value):
        if self.ed and not self.ed_syncing:
            self._ed_push(None)
            self.ed["format"] = value
            self.ed["quality"] = editor_engine.QUALITY[value][0 if value != "GIF" else 1]
            self._ed_sync_controls()

    def ed_presets_menu(self):
        if not self.ed:
            return
        has_v = self.ed_info["has_video"]
        b = self.ed_preset_btn
        items = [
            {"label": "Shorts / Reels / TikTok", "icon": "video", "hint": "9:16, 1080p", "enabled": has_v,
             "command": lambda: self.ed_apply_preset("9:16", "MP4", "1080p")},
            {"label": "Square post", "icon": "video", "hint": "1:1, 1080p", "enabled": has_v,
             "command": lambda: self.ed_apply_preset("1:1", "MP4", "1080p")},
            {"label": "Widescreen", "icon": "video", "hint": "16:9, 1080p", "enabled": has_v,
             "command": lambda: self.ed_apply_preset("16:9", "MP4", "1080p")},
            None,
            {"label": "Small file to share", "icon": "download", "hint": "MP4 under 25 MB", "enabled": has_v,
             "command": lambda: self.ed_apply_preset(None, "MP4", "Under 25 MB")},
            {"label": "Tiny file", "icon": "download", "hint": "MP4 under 10 MB", "enabled": has_v,
             "command": lambda: self.ed_apply_preset(None, "MP4", "Under 10 MB")},
            {"label": "Sound only", "icon": "music", "hint": "MP3 192 kbps",
             "command": lambda: self.ed_apply_preset(None, "MP3", "192 kbps")},
        ]
        self.popup.show(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height() + 4, items)

    def ed_apply_preset(self, aspect, fmt, quality):
        self._ed_push(None)
        if aspect and self.ed_info["has_video"]:
            self.ed["aspect"] = aspect
            self.ed["cx"] = self.ed["cy"] = 0.5
        self.ed["format"], self.ed["quality"] = fmt, quality
        self._ed_sync_controls()
        L = editor_engine.output_duration(self.ed)
        note = ""
        if aspect == "9:16" and L > 180:
            note = f". It's {fmt_clock(L, False)} long: Shorts and Reels allow up to 3 minutes, so trim it"
        elif aspect:
            note = ". Drag the picture to choose what stays in the frame"
        self.show_toast(f"Set to {aspect + ', ' if aspect else ''}{fmt}, {quality}{note}", 5000)

    def _ed_set_quality(self, value):
        if self.ed and not self.ed_syncing:
            self._ed_push(None)
            self.ed["quality"] = value
            self._ed_update_info()

    def _ed_changed(self, redraw_timeline=True):
        self._ed_update_info()
        self._ed_draw_preview()
        if redraw_timeline:
            self._ed_draw_timeline()

    def _ed_sync_controls(self):
        """Set every control from the edit (after opening a file or Undo)."""
        e, info = self.ed, self.ed_info
        self.ed_syncing = True
        try:
            self.ed_aspect.set(e["aspect"])
            for w in (self.ed_aspect, self.ed_rot_btn, self.ed_flip_btn):
                w.configure(state="normal" if info["has_video"] else "disabled")
            for key, (s, label, fmt) in self.ed_sliders.items():
                if key.startswith("clip_"):
                    continue
                v = {"speed": e["speed"], "volume": e["volume"] * 100, "music_volume": e["music_volume"] * 100,
                     "sub_offset": (e.get("subs") or {}).get("offset", 0.0)}.get(key, e.get(key, 0))
                s.set(v)
                label.configure(text=fmt(v))
                look = key in ("brightness", "contrast", "saturation")
                off = (look and not info["has_video"]) or (key == "sub_offset" and not e.get("subs"))
                s.configure(state="disabled" if off else "normal")
            for key, var in self.ed_checks.items():
                var.set(e.get(key, False))
            self.ed_sep_btn.configure(state="normal" if info["has_video"] and info["has_audio"] else "disabled")
            self._ed_sync_subs()
            self._ed_sync_text()
            self._ed_sync_clip()
            self.ed_format.set(e["format"])
            self.ed_quality.configure(values=editor_engine.QUALITY[e["format"]])
            self.ed_quality_var.set(e["quality"])
        finally:
            self.ed_syncing = False
        self._ed_changed()

    def _ed_update_info(self):
        e, info = self.ed, self.ed_info
        if not e:
            return
        self._ed_acc_summaries()
        E = editor_engine
        L = E.timeline_end(e)
        self.ed_cues = E.timed_cues(info, e) if info["has_video"] else []
        sub = e.get("subs")
        if sub and info["has_video"]:
            mode = sub.get("mode")
            self.ed_sub_hint.configure(text=(
                "MP3 has no picture, so subtitles are left out." if e["format"] == "MP3" else
                "GIFs can't hold a subtitle track, so they're burned in." if e["format"] == "GIF"
                and mode != E.SUB_MODES[0] else
                "Always shown, in any player or app." if mode == E.SUB_MODES[0] else
                "Viewers can turn them on or off in their player.")
                + " Lines follow your cuts and moves.")
        else:
            self.ed_sub_hint.configure(text="")
        self.ed_time.configure(text=f"{fmt_clock(self.ed_t)} / {fmt_clock(L)}")
        nv, na = len(e["clips"]), len(E.all_sound_clips(e))
        parts = [f"{nv} video clip{'s' if nv != 1 else ''}"] + ([f"{na} audio clip{'s' if na != 1 else ''}"] if na else [])
        if self.ed_in_gap and L:
            parts.append("gap: black")
        self.ed_keep.configure(text="   ·   ".join(parts))
        key = (self.ed_sel, len(e.get("texts") or []), id(e))
        if key != getattr(self, "ed_text_key", None):  # the selection changed: show it in the Text card
            sel_changed = key[0] != getattr(self, "ed_acc_sel", None) and key[2] == getattr(self, "ed_acc_eid", None)
            self.ed_acc_sel, self.ed_acc_eid = key[0], key[2]
            self._ed_sync_text()
            self._ed_sync_clip()
            if sel_changed and self.ed_sel:  # a clip was picked: show its tools
                if self.ed_sel[0] == "t":
                    self.ed_acc_toggle("text", force=True)
                elif self.ed_clip_card.winfo_manager():
                    self.ed_acc_toggle("clip", force=True)
        sel = self.ed_sel
        if sel and sel[1] < len(E.track(e, sel[0])):
            c = E.track(e, sel[0])[sel[1]]
            kind = f"{self._ed_track_name(sel[0])}, clip"
            self.ed_cuts.configure(text=f"{kind} {sel[1] + 1} selected   ·   "
                                        f"{fmt_clock(E.clip_len(e, c, sel[0]))} long")
        else:
            self.ed_cuts.configure(text="")
        out = editor_engine.output_duration(e)
        self.ed_len.configure(text=f"Length {fmt_clock(out, False)}")
        if info["has_video"]:
            self.ed_crop_hint.configure(
                text="Drag the box on the preview to choose what's kept." if e["aspect"] != "Original"
                else "Pick a shape to crop, for example 9:16 for Shorts and Reels.")
        else:
            self.ed_crop_hint.configure(text="This file has no picture.")
        p = editor_engine.problem(info, e)
        if p:
            self.ed_estimate.configure(text=p, text_color=RED)
            self.ed_hint.configure(text="")
            return
        self.ed_estimate.configure(
            text=f"About {fmt_bytes(editor_engine.estimate_size(info, e))}   ·   {fmt_clock(out, False)} long",
            text_color=MUTED)
        if editor_engine.is_fast(info, e):
            self.ed_hint.configure(
                text="Saves in seconds at full quality: picture and sound are copied as they are"
                     + (", with the subtitle track added." if e.get("subs") else "."), text_color=GREEN)
        elif e.get("subs") and e["subs"].get("mode") == editor_engine.SUB_MODES[0] and editor_engine.is_fast(
                info, dict(e, subs=dict(e["subs"], mode=editor_engine.SUB_MODES[1]))):
            self.ed_hint.configure(text="Burning in redraws every frame, so this takes a while. "
                                        "Choose Subtitle track to save in seconds.", text_color=AMBER)
        elif e["format"] != "MP3" and out > 600:
            self.ed_hint.configure(text="Long video: exporting can take a while. It runs in the Queue.",
                                   text_color=MUTED)
        else:
            self.ed_hint.configure(text="Saved as a new file next to the original.", text_color=MUTED)

    # ---- play inside the editor
    def _ed_stop_player(self):
        self._ed_stop_playback(show_frame=False)

    def ed_play(self):
        """Play / Pause. The picture plays in the editor's preview and the playhead follows it."""
        if not self.ed:
            return
        if self.ed_playing:
            self._ed_stop_playback()
            return
        if self.ed_t >= editor_engine.timeline_end(self.ed) - 0.05:
            self.ed_t = 0.0
        self._ed_start_playback()

    def _ed_start_playback(self):
        import queue as _q
        import time
        E = editor_engine
        self._ed_kill_procs()
        cv = self.ed_canvas
        box = (min(max(cv.winfo_width(), 160), 1280), min(max(cv.winfo_height(), 90), 800))
        st = E.preview_streams(self.ed_info, self.ed, self.ed_t, box)
        if not st or st["length"] <= 0.05:
            self.show_toast("Nothing to play from here. Move the playhead onto a clip.")
            return
        flags = E.NO_WINDOW
        procs = []
        frames = _q.Queue(maxsize=12)
        try:
            if st["video"]:
                cmd, w, h = st["video"]
                v = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=flags, bufsize=w * h * 3 * 2)
                procs.append(v)

                def reader(p=v, size=w * h * 3):
                    n = 0
                    while True:
                        buf = p.stdout.read(size)
                        if len(buf) < size:
                            break
                        try:
                            frames.put((n, buf), timeout=5)
                        except _q.Full:
                            break
                        n += 1
                    frames.put(None)

                threading.Thread(target=reader, daemon=True).start()
            if st["audio"]:
                rcmd, pcmd = st["audio"]
                r = subprocess.Popen(rcmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=flags)
                p = subprocess.Popen(pcmd, stdin=r.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=flags)
                r.stdout.close()
                procs += [r, p]
        except OSError as e:
            for p in procs:
                p.kill()
            self.show_toast(f"Couldn't play: {e}")
            return
        self.ed_procs = procs
        self.ed_playing = True
        self.ed_sel_keep = self.ed_sel
        self.ed_play_state = {"start_T": self.ed_t, "len": st["length"], "frames": frames,
                              "size": st["video"][1:] if st["video"] else None, "clock": None,
                              "began": time.monotonic(), "ended": not st["video"], "shown": -1}
        self.ed_play_btn.configure(text="Pause", image=self.icon("pause", 14, VIOLET_TEXT, nudge=1))
        self.ed_in_gap = False
        self._ed_play_tick()

    def _ed_play_tick(self):
        import queue as _q
        import time
        if not self.ed_playing:
            return
        s = self.ed_play_state
        now = time.monotonic()
        if s["clock"] is None:
            # start the clock when the first picture is ready (or straight away for sound only)
            if s["size"] is None or not s["frames"].empty() or now - s["began"] > 3:
                s["clock"] = now
            else:
                self.ed_play_job = self.after(10, self._ed_play_tick)
                return
        elapsed = now - s["clock"]
        want = int(elapsed * editor_engine.PREVIEW_FPS)
        frame = None
        while s["size"] is not None and not (s["ended"] and s.get("next") is None):
            item = s.get("next")  # a frame that was decoded early waits here for its time
            if item is None:
                try:
                    item = s["frames"].get_nowait()
                except _q.Empty:
                    break
                if item is None:
                    s["ended"] = True
                    break
            if item[0] > want:
                s["next"] = item
                break
            s["next"] = None
            frame = item
        if frame is not None:
            w, h = s["size"]
            s["shown"] = frame[0]
            self.ed_play_img = Image.frombytes("RGB", (w, h), frame[1])
            self._ed_draw_playing()
        self.ed_t = min(s["start_T"] + elapsed, editor_engine.timeline_end(self.ed))
        self.ed_time.configure(text=f"{fmt_clock(self.ed_t)} / {fmt_clock(editor_engine.timeline_end(self.ed))}")
        self._ed_draw_playhead()
        if elapsed >= s["len"] or (s["ended"] and s["frames"].empty() and elapsed >= s["len"] - 0.2):
            self.ed_t = min(s["start_T"] + s["len"], editor_engine.timeline_end(self.ed))
            self._ed_stop_playback()
            return
        self.ed_play_job = self.after(15, self._ed_play_tick)

    def _ed_draw_playing(self):
        cv = self.ed_canvas
        cw, ch = cv.winfo_width(), cv.winfo_height()
        img = self.ed_play_img
        s = min(cw / img.width, ch / img.height)
        if abs(s - 1) > 0.02:
            img = img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))), Image.BILINEAR)
        self.ed_photo = ImageTk.PhotoImage(img)
        cv.delete("all")
        cv.create_image(cw // 2, ch // 2, image=self.ed_photo)
        area = ((cw - img.width) // 2, (ch - img.height) // 2, img.width, img.height)
        self._ed_draw_cue(cv, *area)
        self._ed_draw_texts(cv, *area)

    def _ed_kill_procs(self):
        for p in self.ed_procs:
            if p.poll() is None:
                try:
                    p.kill()
                except OSError:
                    pass
        self.ed_procs = []

    def _ed_stop_playback(self, show_frame=True):
        """Stop playing and leave the playhead where it got to."""
        was = self.ed_playing
        self.ed_playing = False
        if getattr(self, "ed_play_job", None):
            try:
                self.after_cancel(self.ed_play_job)
            except Exception:  # noqa: BLE001
                pass
            self.ed_play_job = None
        self._ed_kill_procs()
        if was:
            self.ed_play_btn.configure(text="Play", image=self.icon("play", 14, VIOLET_TEXT, nudge=1))
            if show_frame and self.ed:
                self._ed_seek(self.ed_t)

    def ed_export(self):
        before = len(self.jobs)
        self._ed_export()
        if len(self.jobs) > before:  # exported: closing won't ask to save
            self.ed_saved_json = self._ed_snapshot_json()

    def _ed_export(self):
        if not self.ed:
            return
        p = editor_engine.problem(self.ed_info, self.ed)
        if p:
            self.show_toast(p, 5000)
            return
        import copy
        out = editor_engine.output_path(self.ed_info, self.ed, self.ed_reserved)
        self.ed_reserved.add(out)
        job = ExportJob(self.ed_info, copy.deepcopy(self.ed), out)
        self._enqueue([job])
        if self.ed_frame is not None and self.ed_info["has_video"]:
            img = self._ed_look_image(self.ed_frame)
            c = editor_engine.crop_rect(self.ed_info, self.ed)
            if c:
                W, _ = editor_engine.display_size(self.ed_info, self.ed)
                k = img.width / W
                img = img.crop((int(c[0] * k), int(c[1] * k), int((c[0] + c[2]) * k), int((c[1] + c[3]) * k)))
            self.events.put(("job_thumb", job, img))

    def _run_export(self, job):
        import time
        started = time.monotonic()

        def progress(f):
            job.progress = f
            el = time.monotonic() - started
            left = el / f - el if f > 0.02 else None
            job.detail = f"Exporting   ·   {f * 100:.0f}%" + (f"   ·   about {fmt_duration(left)} left"
                                                              if left is not None else "")
            job.dirty = True

        try:
            cmd, out_dur = editor_engine.build_command(job.info, job.edit, job.out)
            editor_engine.run_export(cmd, out_dur, progress, job.cancel)
            job.filepath = job.out
            job.status, job.progress = "done", 1.0
            job.detail = f"{fmt_bytes(os.path.getsize(job.out))}   ·   {os.path.basename(job.out)}"
        except editor_engine.ExportStopped:
            job.status, job.detail = "cancelled", ""
        except Exception as e:  # noqa: BLE001
            job.status, job.detail = "error", clean_err(e)
        job.dirty = True
        self.events.put(("job_done", job))

    # ---------------------------------------------------------- history page
    def copy_link(self, url):
        self.clipboard_clear()
        self.clipboard_append(url)
        self.last_clip = url.strip()  # our own copy must not be picked up again as a new link
        self.show_toast("Link copied")

    def _build_history_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        self.history_count, actions = self._header(page, "History", "")
        fld, search = self.field(actions, "search", width=240, height=32, font=self.F["body"],
                                 placeholder_text="Search downloads")
        search.bind("<KeyRelease>", lambda e: self.history_search.set(search.get()))
        fld.pack(side="left")
        self.ghost(actions, "Clear history", self.clear_history, "close", height=38).pack(side="left", padx=(10, 0))
        self.history_list = ctk.CTkScrollableFrame(page, fg_color="transparent")
        self.history_list.grid(row=1, column=0, sticky="nsew")

    def render_history(self):
        if not hasattr(self, "history_list"):
            return
        self.history_dirty = False
        for w in self.history_list.winfo_children():
            w.destroy()
        q = self.history_search.get().strip().lower()
        items = [h for h in self.history if not q or q in (h.get("title") or "").lower()
                 or q in (h.get("url") or "").lower()]
        total = sum(h.get("size") or 0 for h in self.history)
        self.history_count.configure(
            text=f"{len(self.history)} download{'s' if len(self.history) != 1 else ''}   ·   {fmt_bytes(total)} "
                 "in total" if self.history else "Everything you download is listed here.")
        if not items:
            self.empty_state(self.history_list, "history", "No downloads yet" if not q else "No matches",
                             "Finished downloads will appear here." if not q else "Try a different search."
                             ).pack(pady=(110, 0))
            return
        for i, h in enumerate(items[:150]):
            exists = bool(h.get("path")) and os.path.exists(h["path"])
            row = self.card(self.history_list, corner_radius=16)
            row.pack(fill="x", padx=(0, 10), pady=(0, 8))
            row.grid_columnconfigure(1, weight=1)
            summ = h.get("summary") or ""
            kind_icon = "music" if summ.startswith("Audio") else "scissors" if summ.startswith("Edit") else "video"
            ctk.CTkLabel(row, text="", image=self.orb(kind_icon, 44, "violet" if kind_icon == "music" else "cyan")
                         ).grid(row=0, column=0, rowspan=2, padx=(14, 14), pady=12)
            ctk.CTkLabel(row, text=shorten(h.get("title"), 80), font=self.F["h3"], anchor="w", height=20).grid(
                row=0, column=1, sticky="we", pady=(14, 0))
            meta = ctk.CTkFrame(row, fg_color="transparent")
            meta.grid(row=1, column=1, sticky="w", pady=(3, 14))
            ctk.CTkLabel(meta, text=f"{h.get('date', '')}   ·   {fmt_bytes(h.get('size'))}   ·   "
                                    f"{h.get('summary', '')}", font=self.F["small"], text_color=MUTED,
                         height=18).pack(side="left")
            if not exists:
                ctk.CTkLabel(meta, text="FILE MISSING", font=self.F["caption"], text_color=RED, fg_color=RED_SOFT,
                             corner_radius=9, height=20).pack(side="left", padx=10, ipadx=6)
            bf = ctk.CTkFrame(row, fg_color="transparent")
            bf.grid(row=0, column=2, rowspan=2, padx=(10, 14))
            play = self.soft(bf, "Play", lambda p=h.get("path"): open_path(p), "play", height=34, corner_radius=17)
            if not exists:
                play.configure(state="disabled")
            play.pack(side="left", padx=(0, 6))
            row_btns = []
            if exists and editor_engine.available():
                row_btns.append(("scissors", "Edit in the Editor", lambda p=h.get("path"): self.ed_load(p)))
            row_btns.append(("folder", "Show in folder", lambda p=h.get("path"): reveal(p)))
            if h.get("url"):
                row_btns += [("link", "Open the original page", lambda u=h.get("url"): webbrowser.open(u)),
                             ("copy", "Copy link", lambda u=h.get("url"): self.copy_link(u)),
                             ("retry", "Download again", lambda u=h.get("url"): self._redownload(u))]
            row_btns.append(("close", "Remove from history", lambda e=h: self._delete_history(e)))
            for ic, tip, cmd in row_btns:
                self.ghost(bf, "", cmd, ic, color=MUTED, height=34, width=34, border=False, tip=tip,
                           corner_radius=17).pack(side="left", padx=1)

    def _redownload(self, url):
        self.url_entry.delete(0, "end")
        self.url_entry.insert(0, url)
        self.show_page("download")
        self.fetch()

    def _delete_history(self, entry):
        if entry in self.history:
            self.history.remove(entry)
            save_json(HISTORY_FILE, self.history)
            self.render_history()

    def clear_history(self):
        if self.history and messagebox.askyesno("Clear history",
                                                "Remove all entries from the history list?\n(Downloaded files are kept.)"):
            self.history = []
            save_json(HISTORY_FILE, self.history)
            self.render_history()

    # --------------------------------------------------------- settings page
    def show_sign_in(self):
        """Settings, scrolled to the Sign-in card."""
        self.show_page("settings")

        def scroll():
            self.update_idletasks()
            height = max(1, self.settings_body.winfo_height())  # everything the list scrolls through
            self.settings_body._parent_canvas.yview_moveto(max(0, self.signin_card.winfo_y() - 8) / height)

        self.after(60, scroll)

    def _build_settings_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        self._header(page, "Settings", "Choose how the app looks and how it downloads.")
        body = ctk.CTkScrollableFrame(page, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=1)
        sections = []

        icons = {"Appearance": "sparkle", "Downloads": "download", "Browser": "globe", "Behaviour": "settings", "Sign-in": "key",
                 "Download engine": "bolt", "Privacy": "shield", "About": "info"}

        def section(title, desc):
            c = self.card(body)
            c.grid(row=len(sections), column=0, sticky="we", pady=(0, 16), padx=(0, 10))
            c.grid_columnconfigure(0, weight=1)
            head = ctk.CTkFrame(c, fg_color="transparent")
            head.grid(row=0, column=0, columnspan=2, sticky="we", padx=22, pady=(20, 12))
            ctk.CTkLabel(head, text="", image=self.orb(icons.get(title, "settings"), 40,
                                                       "violet" if len(sections) % 2 else "cyan")).pack(side="left")
            names = ctk.CTkFrame(head, fg_color="transparent")
            names.pack(side="left", padx=(14, 0))
            ctk.CTkLabel(names, text=title, font=self.F["title"], anchor="w", height=22).pack(anchor="w")
            ctk.CTkLabel(names, text=desc, font=self.F["small"], text_color=MUTED, anchor="w", height=18).pack(
                anchor="w")
            c.next_row = 2
            sections.append(c)
            return c

        def row(c, title, hint, factory):
            r = c.next_row
            ctk.CTkFrame(c, height=1, fg_color=BORDER, corner_radius=0).grid(row=r, column=0, columnspan=2,
                                                                             sticky="we", padx=24)
            txt = ctk.CTkFrame(c, fg_color="transparent")
            txt.grid(row=r + 1, column=0, sticky="we", padx=24, pady=14)
            ctk.CTkLabel(txt, text=title, font=self.F["body_semi"], anchor="w", height=18).pack(anchor="w")
            hint_lbl = None
            if hint:
                hint_lbl = ctk.CTkLabel(txt, text=hint, font=self.F["small"], text_color=MUTED, anchor="w",
                                        justify="left", height=16)
                hint_lbl.pack(anchor="w", pady=(3, 0))
            w = factory(c)
            w.grid(row=r + 1, column=1, sticky="e", padx=24)
            c.next_row = r + 2
            return w, hint_lbl

        def finish(c):
            ctk.CTkFrame(c, height=8, width=1, fg_color="transparent").grid(row=c.next_row, column=0)

        def switch(v):
            return lambda m: self.switch(m, v)

        def menu(var, values, width=180):
            return lambda m: ctk.CTkOptionMenu(m, variable=var, values=values, width=width, height=34,
                                               font=self.F["body"], dropdown_font=self.F["body"],
                                               command=self.save_settings)

        c = section("Appearance", "Pick a theme. System follows your Windows setting.")
        row(c, "Theme", "", lambda m: ctk.CTkSegmentedButton(m, values=["Dark", "Light", "System"], height=36,
                                                             font=self.F["body_semi"],
                                                             variable=self.appearance_var,
                                                             command=self._set_appearance))
        finish(c)

        c = section("Downloads", "Where files go and how they're named.")

        def folder_widget(m):
            f = ctk.CTkFrame(m, fg_color="transparent")
            fld, _ = self.field(f, "folder", textvariable=self.folder_var, width=300, height=32,
                                font=self.F["small"])
            fld.pack(side="left")
            self.ghost(f, "Browse", self.browse_folder, height=38).pack(side="left", padx=(8, 0))
            return f

        row(c, "Default folder", "New downloads are saved here.", folder_widget)
        row(c, "File names", "How downloaded files are named.", menu(self.template_var, list(TEMPLATES)))
        row(c, "Parallel downloads", "How many items download at the same time.",
            menu(self.concurrent_var, ["1", "2", "3", "4", "5"], 90))

        def speed_widget(m):
            f = ctk.CTkFrame(m, fg_color="transparent")
            e = ctk.CTkEntry(f, textvariable=self.speed_var, width=90, height=34, font=self.F["body"],
                             justify="right")
            e.pack(side="left")
            e.bind("<FocusOut>", self.save_settings)
            e.bind("<Return>", self.save_settings)
            ctk.CTkLabel(f, text="KB/s", font=self.F["small"], text_color=MUTED).pack(side="left", padx=(8, 0))
            return f

        row(c, "Speed limit", "Total for all downloads together. 0 means unlimited.", speed_widget)
        self.connections_var = tk.StringVar(value=self.settings.get("connections", "8"))
        row(c, "Connections per download", "More can be faster for files and streamed videos. Lower it if a site "
                                           "refuses.",
            lambda m: ctk.CTkOptionMenu(m, variable=self.connections_var, values=["1", "4", "8", "16"], width=90,
                                        height=34, font=self.F["body"], dropdown_font=self.F["body"],
                                        command=self._connections_picked))
        finish(c)

        c = section("Behaviour", "Small conveniences.")
        row(c, "Watch clipboard", "Fill in YouTube links you copy anywhere.", switch(self.clip_var))
        row(c, "Auto-fetch detected links", "Load the preview straight away.", switch(self.autofetch_var))
        self.watch_hours_var = tk.StringVar(value=self.settings.get("watch_hours", "6"))
        row(c, "Look for new videos every", "Hours. For the playlists and channels on the Watching page, while Clipcub is open.",
            lambda m: ctk.CTkOptionMenu(m, variable=self.watch_hours_var, values=extras_ui.WATCH_HOURS, width=90,
                                        height=34, font=self.F["body"], dropdown_font=self.F["body"],
                                        command=self._watch_hours_picked))
        row(c, "Sound when the queue finishes", "", switch(self.sound_var))
        row(c, "Show the file when the queue finishes", "Opens Explorer on the last file.",
            switch(self.openwhendone_var))
        finish(c)

        c = section("Browser", "Send videos and downloads from Chrome or Edge straight to Clipcub.")
        self.browser_var = tk.BooleanVar(value=self.settings.get("browser_link", False))
        row(c, "Accept links from the browser extension", "Off by default. Works only on this PC, while "
                                                          "Clipcub is open.", switch(self.browser_var))
        self.browser_var.trace_add("write", lambda *a: self._browser_picked())
        row(c, "Install the extension", "In Chrome or Edge open the Extensions page, turn on Developer mode,\n"
                                        "choose Load unpacked and pick this folder.",
            lambda m: self.ghost(m, "Extension folder",
                                 lambda: self._open_folder(os.path.join(PROJECT_DIR, "extension")), "folder",
                                 height=36))
        finish(c)

        c = section("Sign-in", "Only needed for videos that require an account.")
        self.settings_body, self.signin_card = body, c
        row(c, "Use cookies from", "Off when set to None. Borrows your browser's sign-in for age-restricted\n"
                                   "or members-only videos. Sign in on that site in the browser first, then\n"
                                   "close the browser before downloading. See Privacy below.",
            menu(self.cookies_var, BROWSERS, 140))
        finish(c)

        def pill(m, ok, text):
            return ctk.CTkLabel(m, text=text, font=self.F["caption"], text_color=GREEN if ok else RED,
                                fg_color=GREEN_SOFT if ok else RED_SOFT, corner_radius=6, height=24, width=76)

        def ytdlp_controls(m):
            f = ctk.CTkFrame(m, fg_color="transparent", width=1, height=1)
            pill(f, True, "READY").pack(side="left", padx=(0, 12))
            self.update_btn = self.primary(f, "Update yt-dlp", self.update_ytdlp, "retry", height=36, width=150)
            self.update_btn.pack(side="left")
            return f

        c = section("Download engine", "The tools that do the downloading. Both are free and open source.")
        _, self.update_label = row(
            c, f"yt-dlp  ·  version {ytdlp_version()}",
            "Downloads from YouTube and about 1,600 other sites.\n"
            "Update it when downloads start failing. Websites change often.", ytdlp_controls)
        row(c, "ffmpeg",
            "Joins video and sound for HD quality, converts audio, embeds cover art and subtitles."
            if HAS_FFMPEG else
            "Not found, so quality is limited to about 720p and MP3 conversion is off.\n"
            "Install it by running Install.bat again, or:  winget install Gyan.FFmpeg",
            lambda m: pill(m, HAS_FFMPEG, "READY" if HAS_FFMPEG else "MISSING"))
        finish(c)

        c = section("Privacy", "Your activity stays on this PC.")
        points = (
            ("check", "No account, no ads, no analytics or tracking. The app never sends anything about you "
                      "to us or anyone else."),
            ("globe", "It only connects to the website you download from (and its thumbnail images), "
                      "just as your browser would. That site can see your IP address, as usual."),
            ("history", "History, settings and unfinished downloads are saved only on this PC. Clear history "
                        "any time on the History page."),
            ("scissors", "The Editor works entirely on this PC. Nothing you open or export is uploaded."),
            ("paste", "Clipboard watching reads copied text on this PC to spot YouTube links. Nothing is sent "
                      "anywhere. Turn it off under Behaviour."),
            ("settings", "Use cookies from (off by default): some videos (age-restricted, members-only, "
                         "private ones shared with you) need you to be signed in. The app never asks for your "
                         "password; instead it can borrow your browser's sign-in while downloading. Cookies are "
                         "sent only to the site they belong to and are never saved. Turn it on or off above "
                         "under Sign-in (None = off)."),
            ("link", "Other optional extras: Skip sponsor segments asks SponsorBlock about a video using only a "
                     "short, anonymous code. Update yt-dlp contacts the Python package site (PyPI)."),
        )
        for name, text in points:
            r = c.next_row
            ctk.CTkLabel(c, text="", image=self.icon(name, 15, ACCENT_TEXT), width=28, height=28).grid(
                row=r, column=0, sticky="nw", padx=(30, 0), pady=6)
            ctk.CTkLabel(c, text=text, font=self.F["body"], text_color=TEXT2, anchor="w", justify="left",
                         wraplength=760).grid(row=r, column=0, columnspan=2, sticky="w", padx=(66, 24), pady=6)
            c.next_row = r + 1
        finish(c)

        c = section("About", "Version, project page and where your data is kept.")
        row(c, f"Clipcub {__version__}", "github.com/vipinkmz1997/youtube_downloader",
            lambda m: self.ghost(m, "Project page", lambda: webbrowser.open(PROJECT_URL), "link", height=36))
        row(c, "App data", "Settings, history and unfinished downloads.",
            lambda m: self.ghost(m, "Open folder", lambda: self._open_folder(DATA_DIR), "folder", height=36))
        finish(c)

        ctk.CTkLabel(body, text="Please only download videos you own or have permission to download.",
                     text_color=FAINT, font=self.F["small"]).grid(row=len(sections), column=0, sticky="w",
                                                                  padx=4, pady=(0, 12))

    def _connections_picked(self, value):
        self.settings["connections"] = value
        self.save_settings()

    def _browser_picked(self):
        self.settings["browser_link"] = self.browser_var.get()
        self.save_settings()
        self.browser_link_apply()

    def _watch_hours_picked(self, value):
        self.settings["watch_hours"] = value
        self.save_settings()
        self.watch_render()

    def _set_appearance(self, value):
        ctk.set_appearance_mode(value)
        self.save_settings()
        if getattr(self, "ed_splitter_paint", None):
            self.after(50, self.ed_splitter_paint)
        if self.ed:
            self.after(50, self._ed_changed)

    def update_ytdlp(self):
        self.update_btn.configure(state="disabled", text="Updating…")

        def work():
            try:
                exe = sys.executable.replace("pythonw.exe", "python.exe")
                r = subprocess.run([exe, "-m", "pip", "install", "-U", "yt-dlp"], capture_output=True, text=True,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=300)
                ok = r.returncode == 0
                out = r.stdout + r.stderr
                if "Successfully installed" in out:
                    msg = "Updated! Restart the app to use the new version."
                elif ok:
                    msg = "Already up to date."
                else:
                    msg = "Update failed: " + shorten(out.strip().splitlines()[-1] if out.strip() else "unknown error", 120)
            except Exception as e:
                msg = f"Update failed: {e}"
            self.events.put(("update_done", msg))

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------- main loop
    def poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "info" and ev[1] == self.fetch_token:
                    self.fetch_btn.configure(state="normal")
                    self._label_fetch()
                    self.set_status("Ready. Choose your options, then press Download.", "ok")
                    self._show_info(ev[2], ev[3], ev[4])
                elif kind == "search" and ev[1] == self.fetch_token:
                    self.fetch_btn.configure(state="normal")
                    self.set_status("Pick a video." if ev[3] else "Nothing found.", "ok")
                    self._show_results(ev[2], ev[3])
                elif kind == "search_error" and ev[1] == self.fetch_token:
                    self.fetch_btn.configure(state="normal")
                    self.set_status("Couldn't search: " + shorten(ev[2].split('. ')[0], 80), "error")
                elif kind == "search_thumb":
                    if ev[1].winfo_exists():
                        ev[1].configure(image=ctk.CTkImage(rounded_image(ev[2], 128, 72, 8), size=(128, 72)))
                elif kind == "cover":
                    self.set_status(ev[1], ev[2])
                elif kind == "fetch_error" and ev[1] == self.fetch_token:
                    self.fetch_btn.configure(state="normal")
                    self._label_fetch()
                    self.set_status(f"Couldn't load this link: {shorten(ev[2].split('. ')[0], 80)}", "error")
                    self._fetch_failed(ev[2])
                elif kind == "job_done":
                    self._on_job_done(ev[1])
                elif kind == "browser":
                    self.browser_add(ev[1])
                elif kind == "watch_done":
                    self.watch_done(*ev[1:])
                elif kind.startswith("ed_") and ev[1] == self.ed_token:
                    if kind == "ed_loaded":
                        self._ed_loaded(ev[2])
                    elif kind == "ed_error":
                        self.ed_sub.configure(text="Open a video to trim, crop and adjust it.")
                        self.show_toast(f"Couldn't open that file: {ev[2]}", 5000)
                    elif kind == "ed_refresh" and self.ed:
                        self._ed_update_info()
                        self._ed_draw_timeline()
                    elif kind == "ed_audio" and self.ed:
                        self._ed_audio_added(*ev[2:])
                    elif kind == "ed_audio_error":
                        self.show_toast(f"Couldn't add that file: {ev[2]}", 5000)
                    elif kind == "ed_frame":
                        self._ed_frame_arrived(ev[2], ev[3])
                    elif kind == "ed_tile":
                        tiles, _, _ = self._ed_tiles_for(ev[2]) if self.ed else ({}, 0, 0)
                        tiles[ev[3]] = ev[4]
                        self.ed_tiles_dirty = True
                    elif kind == "ed_video" and self.ed:
                        self._ed_video_added(*ev[2:])
                    elif kind == "ed_subs" and self.ed:
                        self._ed_subs_added(*ev[2:])
                    elif kind == "ed_pip":
                        self.__dict__.setdefault("_pip_frames", {})[ev[2]] = ev[3]
                        if self.ed and not self.ed_playing:
                            self._ed_draw_preview()
                    elif kind == "ed_snap":
                        if ev[3]:
                            self.show_toast(f"Couldn't save the frame: {ev[3]}", 5000)
                        else:
                            self.show_toast(f"Frame saved  ·  {shorten(os.path.basename(ev[2]), 60)}", 4000)
                elif kind == "job_thumb":
                    job, img = ev[1], ev[2]
                    if job.widgets and job.widgets["thumb"].winfo_exists():
                        job.thumb_img = ctk.CTkImage(rounded_image(img, 176, 99, 12), size=(176, 99))
                        job.widgets["thumb"].configure(image=job.thumb_img)
                elif kind == "update_done":
                    self.update_btn.configure(state="normal", text="Update yt-dlp")
                    if self.update_label:
                        self.update_label.configure(text=ev[1])
                    self.show_toast(ev[1], 5000)
        except queue.Empty:
            pass

        if getattr(self, "ed_tiles_dirty", False):  # redraw the filmstrip once per tick, not per tile
            self.ed_tiles_dirty = False
            self._ed_draw_timeline()
        try:
            # scheduler
            limit = int(self.concurrent_var.get() or 2)
            running = sum(j.active for j in self.jobs)
            for j in self.jobs:
                if j.status == "scheduled" and time.time() >= j.start_at:
                    self.start_now(j)
            self.watch_tick()
            for j in self.jobs:
                if running >= limit:
                    break
                if j.status == "queued":
                    self._start_job(j)
                    running += 1
            changed = False
            for j in self.jobs:
                if j.dirty:
                    self._render_job(j)
                    changed = True
            if changed:
                self._refresh_queue_empty()
                self._update_nav_badge()

            # clipboard watcher (about once a second)
            self.tick += 1
            if self.tick % 8 == 0 and self.clip_var.get():
                try:
                    clip = self.clipboard_get().strip()
                except tk.TclError:
                    clip = ""
                if clip != self.last_clip:
                    self.last_clip = clip
                    m = YT_RE.search(clip) if len(clip) < 2000 else None
                    if m and m.group(0) != self.url_entry.get().strip():
                        link = m.group(0)
                        if not link.startswith("http"):
                            link = "https://" + link
                        self.url_entry.delete(0, "end")
                        self.url_entry.insert(0, link)
                        self.show_toast("YouTube link picked up from the clipboard")
                        if self.autofetch_var.get():
                            self.fetch()
        finally:
            self.after(120, self.poll)

    def on_close(self):
        if not self._ed_may_discard("quit"):
            return
        self._ensure_page("editor")  # (already built unless the app is closed straight away)
        pending = [j for j in self.jobs if j.active or j.status in ("queued", "paused", "scheduled")]
        exports = [j for j in pending if isinstance(j, ExportJob)]
        unfinished = [j for j in pending if not isinstance(j, ExportJob)]
        msg = []
        if unfinished:
            msg.append(f"{len(unfinished)} download(s) aren't finished (scheduled ones only start while the app is open). They'll be paused and kept. Press Resume "
                       "next time you open the app to continue where they left off.")
        if exports:
            msg.append(f"{len(exports)} export(s) aren't finished. They'll be stopped, and you can export "
                       "again later.")
        if msg and not messagebox.askyesno("Unfinished work", "\n\n".join(msg) + "\n\nQuit now?"):
            return
        if self.bridge:
            self.bridge.shutdown()
            self.bridge.server_close()
        self._ed_stop_player()
        for j in self.jobs:
            if isinstance(j, ExportJob):
                if j.active or j.status in ("queued", "paused"):
                    j.cancel.set()
                    j.status = j.status if j.active else "cancelled"
            elif j.active:
                j.pause.set()
        # give running downloads a moment to stop cleanly
        deadline = datetime.now().timestamp() + 4
        while any(j.status == "downloading" or (isinstance(j, ExportJob) and j.active) for j in self.jobs) \
                and datetime.now().timestamp() < deadline:
            self.update()
            self.after(50)
        self.save_unfinished()
        editor_engine.cleanup()  # temporary subtitle files made for exports
        self.save_settings()
        self.thumb_pool.shutdown(wait=False, cancel_futures=True)
        self.destroy()

    def save_unfinished(self):
        keep = [j.to_dict() for j in self.jobs
                if not isinstance(j, ExportJob) and (j.active or j.status in ("queued", "paused", "scheduled"))]
        try:
            save_json(QUEUE_FILE, keep)
        except OSError:
            pass

    def restore_unfinished(self):
        saved = load_json(QUEUE_FILE, [])
        restored = []
        for d in saved:
            try:
                if d.get("file"):
                    f = d["file"]
                    j = FileJob(d["url"], d["choices"]["folder"], f["name"], f["headers"], f["path"], d["title"])
                else:
                    j = Job(d["url"], d["title"], d["choices"], d.get("title_is_url", False), d.get("thumb_url"))
            except (KeyError, TypeError):
                continue
            j.status, j.progress = "paused", d.get("progress", 0.0)
            j.detail = "Saved from last time. Press Resume to continue."
            if d.get("start_at"):
                j.schedule(d["start_at"])  # if the time has passed, it starts straight away
            restored.append(j)
        if restored:
            for j in restored:
                self.jobs.append(j)
                self._make_job_widget(j)
            self._refresh_queue_empty()
            self._update_nav_badge()
            self.show_toast(f"{len(restored)} unfinished download(s) restored. See Queue.", 5000)


extras_ui.m = sys.modules[__name__]


def main():
    if sys.platform == "win32":
        try:  # own taskbar button and icon instead of Python's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Clipcub.App")
        except Exception:
            pass
    _migrate_old_data()
    App().mainloop()


if __name__ == "__main__":
    main()
