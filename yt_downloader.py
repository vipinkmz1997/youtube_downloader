"""
YouTube Downloader — a modern desktop app built on yt-dlp + CustomTkinter.

Features: link preview with thumbnail, real quality list with size estimates,
playlist picker, audio extraction (MP3/M4A/OPUS/FLAC/WAV), subtitles,
thumbnail + metadata embedding, SponsorBlock, trimming, a download queue with
parallel downloads, history, clipboard detection, batch links, themes and more.

Only download videos you own or have permission to download.
"""

import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import urllib.request
import webbrowser
from datetime import datetime
from tkinter import filedialog, messagebox

try:
    import customtkinter as ctk
    from PIL import Image, ImageDraw
    import yt_dlp
    from yt_dlp.utils import download_range_func, parse_duration, sanitize_filename
except ImportError as exc:  # friendly message when launched by double-click
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror("Missing packages",
                         f"{exc}\n\nOpen a terminal in the app folder and run:\n"
                         "python -m pip install -U -r requirements.txt")
    sys.exit(1)

# ----------------------------------------------------------------- constants
APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(APP_DIR, "data")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
QUEUE_FILE = os.path.join(DATA_DIR, "unfinished.json")
HAS_FFMPEG = shutil.which("ffmpeg") is not None
try:  # number of websites yt-dlp can download from (excluding the generic fallback)
    SITE_COUNT = sum(1 for ie in yt_dlp.extractor.gen_extractor_classes()
                     if ie.ie_key() != "Generic" and getattr(ie, "_WORKING", True))
except Exception:
    SITE_COUNT = 1800
SUPPORTED_LIST_URL = "https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md"

DEFAULT_SETTINGS = {
    "folder": os.path.join(os.path.expanduser("~"), "Downloads", "YouTube"),
    "appearance": "Dark",
    "max_concurrent": "2",
    "speed_limit_kb": "0",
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

GREEN = ("#2FA572", "#2FA572")
RED = ("#D9363E", "#E5484D")
BLUE = ("#3B8ED0", "#1F6AA5")
BLUE_HEX = ("#1F6AA5", "#3B8ED0")  # for icons drawn on a transparent background
MUTED = ("gray40", "gray60")
ORANGE = ("#C77700", "#F5A623")
CARD = ("gray92", "gray17")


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


def fmt_date(d):
    return f"{d[:4]}-{d[4:6]}-{d[6:]}" if d and len(d) == 8 else ""


def shorten(text, n):
    text = text or ""
    return text if len(text) <= n else text[: n - 1] + "…"


def clean_err(e):
    msg = ANSI_RE.sub("", str(e)).strip()
    msg = re.sub(r"^ERROR:\s*", "", msg)
    msg = re.sub(r"^\[[^\]]+\]\s*[\w-]+:\s*", "", msg)
    return shorten(msg, 300) or e.__class__.__name__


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
    mask = mask.resize((px * 2, px * 2), Image.LANCZOS)
    img = Image.new("RGBA", mask.size, rgba)
    img.putalpha(mask)
    return img


def _hex_rgba(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) + (255,)


def make_logo(px):
    S = 4 * px
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, S, S), radius=S * 0.24, fill=(31, 106, 165, 255))
    img = img.resize((px * 2, px * 2), Image.LANCZOS)
    arrow = _draw_icon("download", (255, 255, 255, 255), int(px * 0.6))
    off = (img.width - arrow.width) // 2
    img.alpha_composite(arrow, (off, off))
    return img


# ----------------------------------------------------------------------- job
class Job:
    _next_id = 1

    def __init__(self, url, title, choices, title_is_url=False):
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

    def to_dict(self):
        return {"url": self.url, "title": self.title, "title_is_url": self.title_is_url,
                "choices": self.choices, "progress": self.progress}

    def remove_partials(self):
        for p in list(self.partials):
            base = re.sub(r"(\.f[\w-]+)?\.\w+(\.part)?$", "", p)
            for ext in (".jpg", ".webp", ".png"):  # temporary thumbnail written before download
                try:
                    if os.path.exists(base + ext):
                        os.remove(base + ext)
                except OSError:
                    pass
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
        "concurrent_fragment_downloads": 4,
        "continuedl": True,  # resume from .part files after a pause
    }
    try:
        kb = int(settings.get("speed_limit_kb") or 0)
        if kb > 0:
            opts["ratelimit"] = kb * 1024
    except ValueError:
        pass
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
        sort = []
        if c.get("height"):
            sort.append(f"res:{c['height']}")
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
class App(ctk.CTk):
    def __init__(self):
        self.settings = {**DEFAULT_SETTINGS, **load_json(SETTINGS_FILE, {})}
        ctk.set_appearance_mode(self.settings["appearance"])
        ctk.set_default_color_theme("blue")
        super().__init__()
        self.title("YouTube Downloader")
        self.geometry("1240x820")
        self.minsize(1080, 720)

        self.events = queue.Queue()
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
        self._icons = {}
        try:
            self.last_clip = self.clipboard_get()
        except tk.TclError:
            self.last_clip = ""

        self.f_logo = ctk.CTkFont(size=19, weight="bold")
        self.f_h1 = ctk.CTkFont(size=26, weight="bold")
        self.f_h2 = ctk.CTkFont(size=16, weight="bold")
        self.f_bold = ctk.CTkFont(size=14, weight="bold")
        self.f_nav = ctk.CTkFont(size=14)
        self.f_small = ctk.CTkFont(size=12)

        self._init_vars()
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()

        container = ctk.CTkFrame(self, fg_color="transparent")
        container.grid(row=0, column=1, sticky="nsew", padx=24, pady=20)
        container.grid_rowconfigure(0, weight=1)
        container.grid_columnconfigure(0, weight=1)
        self.pages = {}
        for name, builder in (("download", self._build_download_page),
                              ("queue", self._build_queue_page),
                              ("history", self._build_history_page),
                              ("settings", self._build_settings_page)):
            frame = ctk.CTkFrame(container, fg_color="transparent")
            frame.grid(row=0, column=0, sticky="nsew")
            builder(frame)
            self.pages[name] = frame

        self.toast = ctk.CTkLabel(self, text="", corner_radius=10, fg_color=("gray20", "gray80"),
                                  text_color=("white", "black"), font=self.f_bold, height=40)

        self.bind("<Control-Return>", lambda e: self.add_current())
        self.bind("<Control-l>", lambda e: (self.url_entry.focus_set(), self.url_entry.select_range(0, "end")))
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.show_page("download")
        self.restore_unfinished()
        self.after(100, self.poll)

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

    # --------------------------------------------------------------- sidebar
    def _build_sidebar(self):
        sb = ctk.CTkFrame(self, width=210, corner_radius=0)
        sb.grid(row=0, column=0, sticky="nsw")
        sb.grid_propagate(False)
        logo = make_logo(26)
        self.logo_img = ctk.CTkImage(logo, logo, size=(26, 26))
        ctk.CTkLabel(sb, text="  YT Downloader", image=self.logo_img, compound="left", font=self.f_logo
                     ).pack(pady=(26, 2), padx=18, anchor="w")
        ctk.CTkLabel(sb, text="Videos · Shorts · Music · Playlists", font=self.f_small,
                     text_color=MUTED).pack(padx=20, anchor="w", pady=(0, 22))
        self.nav = {}
        for key, label, ic in (("download", "Download", "download"), ("queue", "Queue", "queue"),
                               ("history", "History", "history"), ("settings", "Settings", "settings")):
            b = ctk.CTkButton(sb, text="  " + label, image=self.icon(ic, 18), compound="left",
                              anchor="w", height=42, corner_radius=8,
                              fg_color="transparent", text_color=("gray10", "gray90"),
                              hover_color=("gray80", "gray25"), font=self.f_nav,
                              command=lambda k=key: self.show_page(k))
            b.pack(fill="x", padx=12, pady=3)
            self.nav[key] = b

        info = ctk.CTkFrame(sb, fg_color="transparent")
        info.pack(side="bottom", fill="x", padx=20, pady=18)
        ctk.CTkLabel(info, text=f"yt-dlp {yt_dlp.version.__version__}", font=self.f_small,
                     text_color=MUTED).pack(anchor="w")
        ctk.CTkLabel(info, text=" ffmpeg found" if HAS_FFMPEG else " ffmpeg missing (limited)",
                     image=self.icon("check" if HAS_FFMPEG else "cross", 12, "green" if HAS_FFMPEG else "red"),
                     compound="left", font=self.f_small,
                     text_color=GREEN if HAS_FFMPEG else RED).pack(anchor="w")

    def show_page(self, name):
        self.pages[name].tkraise()
        self.current_page = name
        for k, b in self.nav.items():
            b.configure(fg_color=("gray80", "gray25") if k == name else "transparent")
        if name == "history" and self.history_dirty:
            self.render_history()

    def _update_nav_badge(self):
        pending = sum(1 for j in self.jobs if j.status in ("queued", "paused") or j.active)
        self.nav["queue"].configure(text=f"  Queue   ({pending})" if pending else "  Queue")

    def show_toast(self, text, ms=3000):
        self.toast.configure(text=f"   {text}   ")
        self.toast.place(relx=1.0, rely=1.0, x=-24, y=-24, anchor="se")
        self.toast.lift()
        if self.toast_after:
            self.after_cancel(self.toast_after)
        self.toast_after = self.after(ms, self.toast.place_forget)

    def icon(self, name, size=18, color="auto"):
        """Drawn icon that follows the light/dark theme. color: auto | white | muted | (light, dark)."""
        key = (name, size, str(color))
        if key not in self._icons:
            pair = {"auto": ("#1F1F1F", "#E8E8E8"), "white": ("#FFFFFF", "#FFFFFF"),
                    "muted": ("#666666", "#9A9A9A"), "inverse": ("#FFFFFF", "#111111"),
                    "green": ("#2FA572", "#2FA572"), "red": ("#D9363E", "#E5484D")}.get(color, color)
            self._icons[key] = ctk.CTkImage(light_image=_draw_icon(name, _hex_rgba(pair[0]), size),
                                            dark_image=_draw_icon(name, _hex_rgba(pair[1]), size),
                                            size=(size, size))
        return self._icons[key]

    def _card(self, master, **kw):
        return ctk.CTkFrame(master, corner_radius=14, fg_color=CARD, **kw)

    # --------------------------------------------------------- download page
    def _build_download_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(page, fg_color="transparent")
        head.grid(row=0, column=0, columnspan=2, sticky="we")
        ctk.CTkLabel(head, text="Download", font=self.f_h1).pack(anchor="w")
        ctk.CTkLabel(head, text="Paste a link, preview it, pick your format — done.",
                     text_color=MUTED).pack(anchor="w")

        # URL bar
        bar = self._card(page)
        bar.grid(row=1, column=0, columnspan=2, sticky="we", pady=(14, 14))
        bar.grid_columnconfigure(0, weight=1)
        self.url_entry = ctk.CTkEntry(bar, height=44, font=ctk.CTkFont(size=14),
                                      placeholder_text="Paste a link from YouTube or any supported website…")
        self.url_entry.grid(row=0, column=0, sticky="we", padx=(16, 8), pady=(16, 4))
        self.url_entry.bind("<Return>", lambda e: self.fetch())
        sec = dict(fg_color="transparent", border_width=1, text_color=("gray10", "gray90"), compound="left")
        ctk.CTkButton(bar, text=" Paste", image=self.icon("paste", 16), width=90, height=44,
                      command=self.paste_url, **sec).grid(row=0, column=1, padx=4, pady=(16, 4))
        self.fetch_btn = ctk.CTkButton(bar, text=" Fetch", image=self.icon("search", 16, "white"), compound="left",
                                       width=110, height=44, font=self.f_bold, command=self.fetch)
        self.fetch_btn.grid(row=0, column=2, padx=4, pady=(16, 4))
        ctk.CTkButton(bar, text=" Batch…", image=self.icon("batch", 16), width=100, height=44,
                      command=self.open_batch, **sec).grid(row=0, column=3, padx=(4, 16), pady=(16, 4))
        self.fetch_status = ctk.CTkLabel(bar, text="Tip: copy a YouTube link anywhere and it appears here automatically.",
                                         text_color=MUTED, font=self.f_small, anchor="w")
        self.fetch_status.grid(row=1, column=0, columnspan=3, sticky="we", padx=18, pady=(0, 10))
        ctk.CTkButton(bar, text=" Supported sites", image=self.icon("globe", 14, BLUE_HEX), compound="left",
                      height=26, width=130, fg_color="transparent", text_color=BLUE, font=self.f_small,
                      hover_color=("gray85", "gray22"), command=self.open_sites).grid(
            row=1, column=3, sticky="e", padx=(4, 16), pady=(0, 10))

        # left column: preview + playlist/details
        left = ctk.CTkFrame(page, fg_color="transparent")
        left.grid(row=2, column=0, sticky="nsew", padx=(0, 14))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(1, weight=1)

        prev = self._card(left)
        prev.grid(row=0, column=0, sticky="we")
        prev.grid_columnconfigure(1, weight=1)
        self.blank_thumb = ctk.CTkImage(Image.new("RGB", (256, 144), (60, 60, 60)), size=(256, 144))
        self.thumb_label = ctk.CTkLabel(prev, text="", image=self.blank_thumb, corner_radius=10)
        self.thumb_label.grid(row=0, column=0, rowspan=4, padx=16, pady=16)
        self.title_label = ctk.CTkLabel(prev, text="Nothing loaded yet", font=self.f_h2, anchor="w",
                                        justify="left", wraplength=360)
        self.title_label.grid(row=0, column=1, sticky="we", padx=(0, 16), pady=(18, 4))
        self.channel_label = ctk.CTkLabel(prev, text="Paste a link above and press Fetch (or Enter).",
                                          text_color=MUTED, anchor="w", justify="left", wraplength=360)
        self.channel_label.grid(row=1, column=1, sticky="we", padx=(0, 16))
        self.stats_label = ctk.CTkLabel(prev, text="", text_color=MUTED, anchor="w", justify="left",
                                        wraplength=360)
        self.stats_label.grid(row=2, column=1, sticky="nwe", padx=(0, 16), pady=(4, 0))
        self.load_pl_btn = ctk.CTkButton(prev, text=" This link is part of a playlist — load it",
                                         image=self.icon("queue", 14), compound="left",
                                         height=30, fg_color="transparent", border_width=1,
                                         text_color=("gray10", "gray90"),
                                         command=lambda: self.fetch(self.info_url, playlist=True))

        # lower-left alternatives: tips / description / playlist list
        self.tips_card = self._card(left)
        ctk.CTkLabel(self.tips_card, text="Quick tips", font=self.f_h2).pack(anchor="w", padx=18, pady=(16, 6))
        for t in ("Copy a YouTube link anywhere — it's picked up from the clipboard automatically.",
                  "Enter fetches the link · Ctrl+Enter adds it to the queue · Ctrl+L jumps to the link box.",
                  "You can press Download without fetching first — the title fills in as it starts.",
                  "Playlists: choose exactly which videos to get. They're saved into their own folder.",
                  "Audio: save as MP3, M4A, OPUS, FLAC or WAV with cover art and tags.",
                  "Trim: save only part of a video, e.g. start 1:30, end 2:45.",
                  "Use Batch… to queue many links at once.",
                  f"Not just YouTube: about {SITE_COUNT:,} websites work, such as Vimeo, X/Twitter, TikTok, "
                  "Instagram, Facebook, Reddit, Twitch and SoundCloud. Click “Supported sites” for details."):
            ctk.CTkLabel(self.tips_card, text="•  " + t, anchor="w", justify="left", wraplength=560,
                         text_color=MUTED).pack(anchor="w", padx=22, pady=3)

        self.desc_card = self._card(left)
        self.desc_card.grid_columnconfigure(0, weight=1)
        self.desc_card.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(self.desc_card, text="Description", font=self.f_h2).grid(row=0, column=0, sticky="w", padx=18, pady=(14, 6))
        self.desc_box = ctk.CTkTextbox(self.desc_card, wrap="word", fg_color="transparent")
        self.desc_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))

        self.pl_card = self._card(left)
        self.pl_card.grid_columnconfigure(0, weight=1)
        self.pl_card.grid_rowconfigure(1, weight=1)
        plh = ctk.CTkFrame(self.pl_card, fg_color="transparent")
        plh.grid(row=0, column=0, sticky="we", padx=16, pady=(12, 4))
        ctk.CTkLabel(plh, text="Videos in playlist", font=self.f_h2).pack(side="left")
        self.pl_count = ctk.CTkLabel(plh, text="", text_color=MUTED)
        self.pl_count.pack(side="left", padx=10)
        ctk.CTkButton(plh, text="None", width=60, height=26, fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"), command=lambda: self.pl_select(False)).pack(side="right")
        ctk.CTkButton(plh, text="All", width=60, height=26, fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"), command=lambda: self.pl_select(True)).pack(side="right", padx=6)
        self.pl_list = ctk.CTkScrollableFrame(self.pl_card, fg_color="transparent")
        self.pl_list.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 10))
        self._show_lower(self.tips_card)

        # right column: options
        right = self._card(page, width=390)
        right.grid(row=2, column=1, sticky="ns")
        right.grid_propagate(False)
        right.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)
        opt = ctk.CTkScrollableFrame(right, fg_color="transparent")
        opt.grid(row=0, column=0, sticky="nsew", padx=4, pady=(8, 0))
        opt.grid_columnconfigure((0, 1), weight=1)

        def section(text, row):
            ctk.CTkLabel(opt, text=text, font=self.f_bold).grid(row=row, column=0, columnspan=2, sticky="w",
                                                               padx=10, pady=(14, 6))

        section("Format", 0)
        ctk.CTkSegmentedButton(opt, values=["Video", "Audio"], variable=self.kind_var, height=34,
                               command=lambda v: self._update_kind()).grid(row=1, column=0, columnspan=2,
                                                                           sticky="we", padx=10)
        self.video_frame = ctk.CTkFrame(opt, fg_color="transparent")
        self.video_frame.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkLabel(self.video_frame, text="Quality", text_color=MUTED, font=self.f_small).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(self.video_frame, text="Container", text_color=MUTED, font=self.f_small).grid(row=0, column=1, sticky="w", padx=(8, 0))
        self.quality_menu = ctk.CTkOptionMenu(self.video_frame, variable=self.quality_var, dynamic_resizing=False,
                                              values=self._standard_quality_labels(), command=self.save_settings)
        self.quality_menu.grid(row=1, column=0, sticky="we")
        ctk.CTkOptionMenu(self.video_frame, variable=self.container_var, values=CONTAINERS,
                          command=self.save_settings).grid(row=1, column=1, sticky="we", padx=(8, 0))
        self.audio_frame = ctk.CTkFrame(opt, fg_color="transparent")
        self.audio_frame.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkLabel(self.audio_frame, text="Audio format", text_color=MUTED, font=self.f_small).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(self.audio_frame, text="Bitrate (kbps)", text_color=MUTED, font=self.f_small).grid(row=0, column=1, sticky="w", padx=(8, 0))
        ctk.CTkOptionMenu(self.audio_frame, variable=self.afmt_var, values=AUDIO_FORMATS,
                          command=lambda v: (self._update_kind(), self.save_settings())).grid(row=1, column=0, sticky="we")
        self.abr_menu = ctk.CTkOptionMenu(self.audio_frame, variable=self.abr_var, values=BITRATES,
                                          command=self.save_settings)
        self.abr_menu.grid(row=1, column=1, sticky="we", padx=(8, 0))
        self.audio_size = ctk.CTkLabel(self.audio_frame, text="", text_color=MUTED, font=self.f_small)
        self.audio_size.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))

        section("Extras", 3)
        subrow = ctk.CTkFrame(opt, fg_color="transparent")
        subrow.grid(row=4, column=0, columnspan=2, sticky="we", padx=10, pady=3)
        self.subs_cb = ctk.CTkCheckBox(subrow, text="Subtitles", variable=self.subs_var, command=self.save_settings)
        self.subs_cb.pack(side="left")
        ctk.CTkLabel(subrow, text="language", text_color=MUTED, font=self.f_small).pack(side="left", padx=(12, 4))
        ctk.CTkEntry(subrow, textvariable=self.sublang_var, width=60).pack(side="left")
        for i, (text, var) in enumerate((("Embed thumbnail / cover art", self.thumb_var),
                                         ("Add metadata & chapters", self.meta_var),
                                         ("Skip sponsor segments (SponsorBlock)", self.sponsor_var))):
            ctk.CTkCheckBox(opt, text=text, variable=var, command=self.save_settings).grid(
                row=5 + i, column=0, columnspan=2, sticky="w", padx=10, pady=3)

        section("Trim (optional)", 8)
        ctk.CTkLabel(opt, text="Start", text_color=MUTED, font=self.f_small).grid(row=9, column=0, sticky="w", padx=10)
        ctk.CTkLabel(opt, text="End", text_color=MUTED, font=self.f_small).grid(row=9, column=1, sticky="w", padx=10)
        self.trim_start = ctk.CTkEntry(opt, placeholder_text="e.g. 0:45")
        self.trim_start.grid(row=10, column=0, sticky="we", padx=(10, 4))
        self.trim_end = ctk.CTkEntry(opt, placeholder_text="e.g. 2:10")
        self.trim_end.grid(row=10, column=1, sticky="we", padx=(4, 10))

        section("Save to", 11)
        frow = ctk.CTkFrame(opt, fg_color="transparent")
        frow.grid(row=12, column=0, columnspan=2, sticky="we", padx=10)
        frow.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(frow, textvariable=self.folder_var).grid(row=0, column=0, sticky="we")
        ctk.CTkButton(frow, text="", image=self.icon("folder", 18, "white"), width=40, command=self.browse_folder).grid(row=0, column=1, padx=(6, 0))
        ctk.CTkButton(opt, text="Open folder", height=26, fg_color="transparent", text_color=BLUE,
                      hover_color=("gray85", "gray22"), anchor="w",
                      command=lambda: self._open_folder(self.folder_var.get())).grid(row=13, column=0, sticky="w", padx=4)
        if not HAS_FFMPEG:
            ctk.CTkLabel(opt, text="ffmpeg not found: quality is limited and audio\nconversion / embedding are disabled.",
                         text_color=RED, font=self.f_small, justify="left").grid(row=14, column=0, columnspan=2,
                                                                                sticky="w", padx=10, pady=8)

        self.dl_btn = ctk.CTkButton(right, text="  Download", image=self.icon("download", 20, "white"), compound="left",
                                    height=50, corner_radius=10,
                                    font=ctk.CTkFont(size=16, weight="bold"), command=self.add_current)
        self.dl_btn.grid(row=1, column=0, sticky="we", padx=14, pady=14)
        self._update_kind()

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
            self.video_frame.grid(row=2, column=0, columnspan=2, sticky="we", padx=10, pady=(10, 0))
            self.subs_cb.configure(state="normal")
        else:
            self.video_frame.grid_forget()
            self.audio_frame.grid(row=2, column=0, columnspan=2, sticky="we", padx=10, pady=(10, 0))
            self.subs_cb.configure(state="disabled")
            lossless = self.afmt_var.get() in ("FLAC", "WAV")
            self.abr_menu.configure(state="disabled" if lossless else "normal")
        self.save_settings()

    def _show_lower(self, card):
        for c in (self.tips_card, self.desc_card, self.pl_card):
            c.grid_forget()
        card.grid(row=1, column=0, sticky="nsew", pady=(14, 0))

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
            self.fetch_status.configure(text="Paste a link first.", text_color=RED)
            return
        if url != self.url_entry.get().strip():
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, url)
        self.fetch_token += 1
        is_pl = playlist if playlist is not None else (
            "list=" in url and "watch?" not in url and "youtu.be/" not in url)
        self.fetch_status.configure(text="Fetching info…", text_color=MUTED)
        self.fetch_btn.configure(state="disabled", text="Fetching…")
        threading.Thread(target=self._fetch_worker, args=(url, is_pl, self.fetch_token), daemon=True).start()

    def _fetch_worker(self, url, is_pl, tok):
        opts = {"quiet": True, "no_warnings": True, "skip_download": True,
                "noplaylist": not is_pl, "extract_flat": "in_playlist"}
        if self.settings.get("cookies_browser", "None") != "None":
            opts["cookiesfrombrowser"] = (self.settings["cookies_browser"].lower(),)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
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
            if thumb:
                try:
                    img = load_image(thumb)
                except Exception:
                    img = None
            self.events.put(("info", tok, url, info, img))
        except Exception as e:
            self.events.put(("fetch_error", tok, clean_err(e)))

    def _show_info(self, url, info, img):
        self.info, self.info_url = info, url
        is_pl = info.get("_type") == "playlist"
        self.title_label.configure(text=shorten(info.get("title") or "Untitled", 140))
        channel = info.get("channel") or info.get("uploader") or ""
        if img:
            img.thumbnail((256, 256))
            w, h = img.size
            scale = min(256 / w, 144 / h)
            self.thumb_ref = ctk.CTkImage(img, size=(int(w * scale), int(h * scale)))
            self.thumb_label.configure(image=self.thumb_ref)
        else:
            self.thumb_label.configure(image=self.blank_thumb)

        if is_pl:
            entries = info["entries"]
            self.channel_label.configure(text=f"Playlist  ·  {channel}" if channel else "Playlist")
            total = sum(e.get("duration") or 0 for e in entries)
            self.stats_label.configure(text=f"{len(entries)} videos" + (f"  ·  {fmt_duration(total)} total" if total else ""))
            self.load_pl_btn.grid_forget()
            for w in self.pl_list.winfo_children():
                w.destroy()
            self.pl_vars = []
            for i, e in enumerate(entries, 1):
                var = tk.BooleanVar(value=True)
                dur = fmt_duration(e.get("duration"))
                text = f"{i:>3}.   {shorten(e.get('title') or e.get('id') or '?', 80)}" + (f"   ·   {dur}" if dur else "")
                ctk.CTkCheckBox(self.pl_list, text=text, variable=var, command=self._update_dl_button).pack(
                    anchor="w", pady=2, padx=6)
                self.pl_vars.append((var, i, e))
            self._show_lower(self.pl_card)
            self.quality_menu.configure(values=self._standard_quality_labels())
            self.audio_size.configure(text="")
        else:
            bits = [f"Length {fmt_duration(info.get('duration'))}" if info.get("duration") else "",
                    f"{info['view_count']:,} views" if info.get("view_count") else "",
                    f"{info['like_count']:,} likes" if info.get("like_count") else "",
                    f"Uploaded {fmt_date(info.get('upload_date'))}" if info.get("upload_date") else "",
                    f"from {info.get('extractor_key')}" if info.get("extractor_key", "Youtube") != "Youtube" else ""]
            self.channel_label.configure(text=channel)
            self.stats_label.configure(text="   ·   ".join(b for b in bits if b))
            if "list=" in url:
                self.load_pl_btn.grid(row=3, column=1, sticky="w", pady=(6, 12))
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
            self.pl_count.configure(text=f"{n} of {len(self.pl_vars)} selected")
            self.dl_btn.configure(text=f"  Download {n} video{'s' if n != 1 else ''}")
        else:
            self.dl_btn.configure(text="  Download")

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
        url = self.url_entry.get().strip()
        if not url:
            self.fetch_status.configure(text="Paste a link first.", text_color=RED)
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
                new.append(Job(eurl, e.get("title") or eurl, c, title_is_url=not e.get("title")))
            if not new:
                messagebox.showinfo("Nothing selected", "Tick at least one video in the playlist.")
                return
        elif self.info and self.info_url == url:
            new.append(Job(self.info.get("webpage_url") or url, self.info.get("title") or url, choices))
        else:
            new.append(Job(url, url, choices, title_is_url=True))
        self._enqueue(new)
        self.trim_start.delete(0, "end")
        self.trim_end.delete(0, "end")

    def _enqueue(self, jobs):
        for j in jobs:
            self.jobs.append(j)
            self._make_job_widget(j)
        self._refresh_queue_empty()
        self._update_nav_badge()
        self.show_toast(f"Added {len(jobs)} item{'s' if len(jobs) != 1 else ''} to the queue")
        self.show_page("queue")

    def open_batch(self):
        top = ctk.CTkToplevel(self)
        top.title("Batch download")
        top.geometry("620x460")
        top.transient(self)
        top.after(150, top.lift)
        ctk.CTkLabel(top, text="Batch download", font=self.f_h2).pack(anchor="w", padx=18, pady=(16, 2))
        ctk.CTkLabel(top, text="Paste one link per line. Current format options are used for all of them.",
                     text_color=MUTED).pack(anchor="w", padx=18)
        box = ctk.CTkTextbox(top, wrap="none")
        box.pack(fill="both", expand=True, padx=18, pady=12)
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

        ctk.CTkButton(top, text="Add all to queue", height=40, font=self.f_bold, command=add).pack(
            fill="x", padx=18, pady=(0, 16))

    def open_sites(self):
        top = ctk.CTkToplevel(self)
        top.title("Supported websites")
        top.geometry("680x640")
        top.transient(self)
        top.after(150, top.lift)
        body = ctk.CTkScrollableFrame(top, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=8, pady=8)

        def h(text):
            ctk.CTkLabel(body, text=text, font=self.f_h2, anchor="w").pack(anchor="w", padx=12, pady=(14, 4))

        def p(text, color=MUTED):
            ctk.CTkLabel(body, text=text, anchor="w", justify="left", wraplength=600,
                         text_color=color).pack(anchor="w", padx=16, pady=2)

        ctk.CTkLabel(body, text="Supported websites", font=self.f_h1).pack(anchor="w", padx=12, pady=(6, 2))
        p(f"This app downloads with yt-dlp, which works with about {SITE_COUNT:,} websites.")

        h("YouTube: fully supported")
        for t in ("Videos and Shorts, in any available quality up to 4K/8K",
                  "YouTube Music: save songs as MP3, M4A, OPUS, FLAC or WAV",
                  "Playlists and channels: pick which videos to download",
                  "Live streams once they've ended, plus subtitles, chapters and thumbnails"):
            p("•  " + t, ("gray10", "gray90"))

        h("Popular other sites")
        p("Vimeo  ·  Dailymotion  ·  X (Twitter)  ·  Facebook  ·  Instagram  ·  TikTok  ·  Reddit  ·  "
          "Twitch (videos & clips)  ·  SoundCloud  ·  Bandcamp  ·  Mixcloud  ·  Bilibili  ·  Rumble  ·  "
          "TED  ·  Streamable  ·  Pinterest  ·  Archive.org  …and many news, sports and education sites.",
          ("gray10", "gray90"))

        h("Good to know")
        for t in ("Some sites (Instagram, Facebook, private or age-restricted videos) need you to be signed in. "
                  "Sign in on that site in your browser, then choose it under Settings → Use cookies from.",
                  "Copy-protected (DRM) services can't be downloaded: Netflix, Prime Video, Disney+, Hulu, "
                  "Spotify, Apple Music and similar.",
                  "Websites change often. If a site stops working, use Settings → Update yt-dlp.",
                  "The clipboard pickup only watches for YouTube links. For other sites, paste the link yourself.",
                  "Only download videos you own or have permission to download."):
            p("•  " + t)

        h("Check a link")
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=4)
        entry = ctk.CTkEntry(row, placeholder_text="Paste any video link to see if it's supported")
        entry.pack(side="left", fill="x", expand=True)
        result = ctk.CTkLabel(body, text="", anchor="w", justify="left", wraplength=600)
        result.pack(anchor="w", padx=16, pady=(4, 8))

        def check(*_):
            url = entry.get().strip()
            if not url:
                return
            hits = [ie for ie in yt_dlp.extractor.gen_extractor_classes()
                    if ie.ie_key() != "Generic" and ie.suitable(url)]
            if hits and hits[0].ie_key() == "KnownDRM":
                result.configure(text="This site uses copy protection (DRM), so it can't be downloaded.",
                                 text_color=RED)
            elif hits:
                result.configure(text=f"Supported: handled by yt-dlp's “{hits[0].IE_NAME}” module.",
                                 text_color=GREEN)
            else:
                result.configure(text="No dedicated support for this site. The app will still try "
                                      "(it can often find a video on an ordinary web page), but it may not work.",
                                 text_color=ORANGE)

        ctk.CTkButton(row, text="Check", width=80, command=check).pack(side="left", padx=(8, 0))
        entry.bind("<Return>", check)

        foot = ctk.CTkFrame(top, fg_color="transparent")
        foot.pack(fill="x", padx=16, pady=(0, 14))
        ctk.CTkButton(foot, text=" See the full list online", image=self.icon("link", 14, "white"),
                      compound="left", command=lambda: webbrowser.open(SUPPORTED_LIST_URL)).pack(side="left")
        ctk.CTkButton(foot, text="Close", width=90, fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"), command=top.destroy).pack(side="right")

    # ------------------------------------------------------------ queue page
    def _build_queue_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(page, fg_color="transparent")
        head.grid(row=0, column=0, sticky="we")
        ctk.CTkLabel(head, text="Queue", font=self.f_h1).pack(side="left")
        self.queue_stats = ctk.CTkLabel(head, text="", text_color=MUTED)
        self.queue_stats.pack(side="left", padx=16, pady=(8, 0))
        ctk.CTkButton(head, text="Clear finished", width=120, fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"), command=self.clear_finished).pack(side="right")
        ctk.CTkButton(head, text="Cancel all", width=100, fg_color=RED, hover_color=("#B32D33", "#C23A3F"),
                      command=self.cancel_all).pack(side="right", padx=8)
        ctk.CTkButton(head, text="Retry failed", width=110, fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"), command=self.retry_failed).pack(side="right")
        ctk.CTkButton(head, text=" Resume all", image=self.icon("play", 14, "white"), compound="left", width=120,
                      command=self.resume_all).pack(side="right", padx=8)
        ctk.CTkButton(head, text=" Pause all", image=self.icon("pause", 14, "inverse"), compound="left", width=110,
                      fg_color=ORANGE, hover_color=("#A86400", "#D48E1C"),
                      text_color=("white", "black"), command=self.pause_all).pack(side="right")
        self.queue_list = ctk.CTkScrollableFrame(page, fg_color="transparent")
        self.queue_list.grid(row=1, column=0, sticky="nsew", pady=(14, 0))
        self.queue_empty = ctk.CTkLabel(self.queue_list, text="\n\nThe queue is empty.\nAdd something from the Download page.",
                                        text_color=MUTED, font=self.f_h2)
        self._refresh_queue_empty()

    def _refresh_queue_empty(self):
        if self.jobs:
            self.queue_empty.pack_forget()
        else:
            self.queue_empty.pack(pady=40)
        done = sum(j.status == "done" for j in self.jobs)
        act = sum(j.active for j in self.jobs)
        waiting = sum(j.status == "queued" for j in self.jobs)
        failed = sum(j.status == "error" for j in self.jobs)
        paused = sum(j.status == "paused" for j in self.jobs)
        parts = [f"{act} downloading" if act else "", f"{waiting} waiting" if waiting else "",
                 f"{paused} paused" if paused else "",
                 f"{done} done" if done else "", f"{failed} failed" if failed else ""]
        self.queue_stats.configure(text="  ·  ".join(p for p in parts if p))

    def _make_job_widget(self, job):
        card = self._card(self.queue_list)
        card.pack(fill="x", pady=5, padx=2)
        card.grid_columnconfigure(0, weight=1)
        title = ctk.CTkLabel(card, text="", font=self.f_bold, anchor="w")
        title.grid(row=0, column=0, sticky="we", padx=16, pady=(12, 0))
        meta = ctk.CTkLabel(card, text=job.summary(), text_color=MUTED, font=self.f_small, anchor="w")
        meta.grid(row=1, column=0, sticky="we", padx=16)
        bar = ctk.CTkProgressBar(card, height=8)
        bar.set(0)
        bar.grid(row=2, column=0, sticky="we", padx=16, pady=(8, 4))
        status = ctk.CTkLabel(card, text="", font=self.f_small, anchor="w", justify="left", wraplength=640)
        status.grid(row=3, column=0, sticky="we", padx=16, pady=(0, 12))
        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.grid(row=0, column=1, rowspan=4, padx=14)
        job.widgets = {"card": card, "title": title, "bar": bar, "status": status, "btns": btns}
        job.rendered_status = None
        job.dirty = True

    def _render_job(self, job):
        w = job.widgets
        if not w:
            return
        w["title"].configure(text=shorten(job.title, 95))
        w["bar"].set(job.progress)
        label = {"queued": "Queued", "downloading": job.phase, "processing": "Processing",
                 "paused": "Paused", "done": "Done", "error": "Failed",
                 "cancelled": "Cancelled"}[job.status]
        color = {"done": GREEN, "error": RED, "cancelled": MUTED, "queued": MUTED,
                 "paused": ORANGE}.get(job.status, ("gray10", "gray90"))
        w["status"].configure(text=f"{label}   ·   {job.detail}" if job.detail else label, text_color=color)
        w["bar"].configure(progress_color={"done": GREEN, "error": RED, "paused": ORANGE}.get(job.status, BLUE))
        if job.rendered_status != job.status:
            job.rendered_status = job.status
            for b in w["btns"].winfo_children():
                b.destroy()

            def btn(text, cmd, primary=False, icon=None):
                kw = {} if primary else dict(fg_color="transparent", border_width=1, text_color=("gray10", "gray90"))
                if icon:
                    kw.update(image=self.icon(icon, 13, "white" if primary else "auto"), compound="left")
                    text = " " + text
                ctk.CTkButton(w["btns"], text=text, width=88, height=30, command=cmd, **kw).pack(side="left", padx=3)

            if job.status in ("queued", "downloading"):
                btn("Pause", lambda: self.pause_job(job), icon="pause")
                btn("Cancel", lambda: self.cancel_job(job), icon="close")
            elif job.status == "processing":
                btn("Cancel", lambda: self.cancel_job(job))
            elif job.status == "paused":
                btn("Resume", lambda: self.resume_job(job), primary=True, icon="play")
                btn("Cancel", lambda: self.cancel_job(job))
            elif job.status == "done":
                btn("Open", lambda: open_path(job.filepath) if job.filepath else None, primary=True, icon="play")
                btn("Folder", lambda: reveal(job.filepath or os.path.join(job.choices["folder"], "x")), icon="folder")
                btn("Remove", lambda: self.remove_job(job))
            else:
                btn("Retry", lambda: self.retry_job(job), primary=True, icon="retry")
                btn("Remove", lambda: self.remove_job(job))
        job.dirty = False

    def cancel_job(self, job):
        if job.status in ("queued", "paused"):
            job.status, job.detail = "cancelled", ""
            job.remove_partials()
        elif job.active:
            job.cancel.set()
            job.detail = "Cancelling…"
        job.dirty = True

    def pause_job(self, job):
        if job.status == "queued":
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
        job.status, job.phase, job.detail = "downloading", "Starting", "Connecting…"
        job.dirty = True
        settings = dict(self.settings)
        threading.Thread(target=self._run_job, args=(job, settings), daemon=True).start()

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
            if d["status"] == "downloading":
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
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(job.url, download=True)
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
                job.detail = f"{job.progress * 100:.0f}% of current part saved — Resume continues from there"
            else:
                job.status, job.detail = "error", clean_err(e)
        job.dirty = True
        self.events.put(("job_done", job))

    def _on_job_done(self, job):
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
            self.show_toast(f"Downloaded: {shorten(job.title, 50)}")
        elif job.status == "error":
            self.show_toast(f"Failed: {shorten(job.title, 50)}")
        if job.status in ("done", "error") and not any(j.active or j.status == "queued" for j in self.jobs):
            if self.sound_var.get():
                self.bell()
            if self.openwhendone_var.get() and job.status == "done":
                reveal(job.filepath)

    # ---------------------------------------------------------- history page
    def _build_history_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(page, fg_color="transparent")
        head.grid(row=0, column=0, sticky="we")
        ctk.CTkLabel(head, text="History", font=self.f_h1).pack(side="left")
        self.history_count = ctk.CTkLabel(head, text="", text_color=MUTED)
        self.history_count.pack(side="left", padx=16, pady=(8, 0))
        ctk.CTkButton(head, text="Clear history", width=110, fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"), command=self.clear_history).pack(side="right")
        ctk.CTkEntry(head, textvariable=self.history_search, width=280,
                     placeholder_text="Search downloads…").pack(side="right", padx=8)
        self.history_list = ctk.CTkScrollableFrame(page, fg_color="transparent")
        self.history_list.grid(row=1, column=0, sticky="nsew", pady=(14, 0))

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
        self.history_count.configure(text=f"{len(self.history)} downloads  ·  {fmt_bytes(total)}" if self.history else "")
        if not items:
            ctk.CTkLabel(self.history_list, text="\n\nNo downloads yet." if not q else "\n\nNo matches.",
                         text_color=MUTED, font=self.f_h2).pack(pady=40)
            return
        for h in items[:150]:
            exists = bool(h.get("path")) and os.path.exists(h["path"])
            card = self._card(self.history_list)
            card.pack(fill="x", pady=4, padx=2)
            card.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(card, text=shorten(h.get("title"), 95), font=self.f_bold, anchor="w").grid(
                row=0, column=0, sticky="we", padx=16, pady=(10, 0))
            meta = f"{h.get('date', '')}   ·   {fmt_bytes(h.get('size'))}   ·   {h.get('summary', '')}"
            if not exists:
                meta += "   ·   file moved or deleted"
            ctk.CTkLabel(card, text=meta, text_color=MUTED, font=self.f_small, anchor="w").grid(
                row=1, column=0, sticky="we", padx=16, pady=(0, 10))
            bf = ctk.CTkFrame(card, fg_color="transparent")
            bf.grid(row=0, column=1, rowspan=2, padx=12)
            sec = dict(fg_color="transparent", border_width=1, text_color=("gray10", "gray90"), width=70, height=30)
            ctk.CTkButton(bf, text=" Play", image=self.icon("play", 12, "white"), compound="left", width=74, height=30, state="normal" if exists else "disabled",
                          command=lambda p=h.get("path"): open_path(p)).pack(side="left", padx=3)
            ctk.CTkButton(bf, text="Folder", command=lambda p=h.get("path"): reveal(p), **sec).pack(side="left", padx=3)
            ctk.CTkButton(bf, text="Link", command=lambda u=h.get("url"): webbrowser.open(u), **sec).pack(side="left", padx=3)
            ctk.CTkButton(bf, text="Again", command=lambda u=h.get("url"): self._redownload(u), **sec).pack(side="left", padx=3)
            ctk.CTkButton(bf, text="", image=self.icon("close", 12, "muted"), width=34, height=30, fg_color="transparent", text_color=MUTED,
                          hover_color=("gray80", "gray25"),
                          command=lambda e=h: self._delete_history(e)).pack(side="left", padx=3)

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
    def _build_settings_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(page, text="Settings", font=self.f_h1).grid(row=0, column=0, sticky="w")
        body = ctk.CTkScrollableFrame(page, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", pady=(14, 0))
        body.grid_columnconfigure(0, weight=1)

        def group(title, row):
            card = self._card(body)
            card.grid(row=row, column=0, sticky="we", pady=6, padx=2)
            card.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(card, text=title, font=self.f_h2).grid(row=0, column=0, columnspan=3, sticky="w",
                                                                padx=18, pady=(14, 6))
            return card

        def line(card, row, label, widget_factory, hint=""):
            ctk.CTkLabel(card, text=label, anchor="w").grid(row=row, column=0, sticky="w", padx=18, pady=6)
            w = widget_factory(card)
            w.grid(row=row, column=1, sticky="w", padx=8, pady=6)
            if hint:
                ctk.CTkLabel(card, text=hint, text_color=MUTED, font=self.f_small, anchor="w", justify="left").grid(
                    row=row, column=2, sticky="w", padx=(4, 18))
            return w

        g = group("Downloads", 0)

        def folder_widget(m):
            f = ctk.CTkFrame(m, fg_color="transparent")
            ctk.CTkEntry(f, textvariable=self.folder_var, width=420).pack(side="left")
            ctk.CTkButton(f, text="Browse…", width=90, command=self.browse_folder).pack(side="left", padx=6)
            return f

        line(g, 1, "Default folder", folder_widget)
        line(g, 2, "File names", lambda m: ctk.CTkOptionMenu(m, variable=self.template_var, values=list(TEMPLATES),
                                                            command=self.save_settings), "How downloaded files are named")
        line(g, 3, "Parallel downloads", lambda m: ctk.CTkOptionMenu(m, variable=self.concurrent_var, width=80,
                                                                    values=["1", "2", "3", "4", "5"],
                                                                    command=self.save_settings),
             "How many items download at the same time")
        speed = line(g, 4, "Speed limit (KB/s)", lambda m: ctk.CTkEntry(m, textvariable=self.speed_var, width=100),
                     "0 = unlimited. Applies to downloads started afterwards.")
        speed.bind("<FocusOut>", self.save_settings)
        speed.bind("<Return>", self.save_settings)
        ctk.CTkFrame(g, height=8, fg_color="transparent").grid(row=5, column=0)

        g = group("Appearance & behaviour", 1)
        line(g, 1, "Theme", lambda m: ctk.CTkSegmentedButton(m, values=["Dark", "Light", "System"],
                                                             variable=self.appearance_var,
                                                             command=self._set_appearance))
        for i, (text, var, hint) in enumerate((
                ("Watch clipboard", self.clip_var, "Fill in YouTube links you copy"),
                ("Auto-fetch detected links", self.autofetch_var, "Load the preview straight away"),
                ("Sound when queue finishes", self.sound_var, ""),
                ("Show file when queue finishes", self.openwhendone_var, "Opens Explorer on the last file"))):
            line(g, 2 + i, text, lambda m, v=var: ctk.CTkSwitch(m, text="", variable=v, command=self.save_settings), hint)
        ctk.CTkFrame(g, height=8, fg_color="transparent").grid(row=9, column=0)

        g = group("Sign-in (advanced)", 2)
        line(g, 1, "Use cookies from", lambda m: ctk.CTkOptionMenu(m, variable=self.cookies_var, values=BROWSERS,
                                                                  command=self.save_settings),
             "Only for videos that need you to be signed in\n(age-restricted, members-only). Close that browser first.")
        ctk.CTkFrame(g, height=8, fg_color="transparent").grid(row=2, column=0)

        g = group("Maintenance", 3)
        self.update_label = ctk.CTkLabel(g, text=f"yt-dlp version {yt_dlp.version.__version__}", anchor="w")
        self.update_label.grid(row=1, column=0, sticky="w", padx=18, pady=6)
        self.update_btn = ctk.CTkButton(g, text="Update yt-dlp", width=140, command=self.update_ytdlp)
        self.update_btn.grid(row=1, column=1, sticky="w", padx=8)
        ctk.CTkLabel(g, text="Update when downloads start failing — YouTube changes often.",
                     text_color=MUTED, font=self.f_small).grid(row=1, column=2, sticky="w", padx=(4, 18))
        ctk.CTkLabel(g, text="ffmpeg", anchor="w").grid(row=2, column=0, sticky="w", padx=18, pady=6)
        ctk.CTkLabel(g, text=shutil.which("ffmpeg") or "Not found — install ffmpeg for HD and audio conversion",
                     text_color=GREEN if HAS_FFMPEG else RED, anchor="w").grid(row=2, column=1, columnspan=2,
                                                                               sticky="w", padx=8)
        ctk.CTkButton(g, text="Open app data folder", width=170, fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"), command=lambda: self._open_folder(DATA_DIR)).grid(
            row=3, column=0, sticky="w", padx=18, pady=(6, 16))

        ctk.CTkLabel(body, text="Please only download videos you own or have permission to download.",
                     text_color=MUTED, font=self.f_small).grid(row=4, column=0, sticky="w", padx=6, pady=10)

    def _set_appearance(self, value):
        ctk.set_appearance_mode(value)
        self.save_settings()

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
                    self.fetch_btn.configure(state="normal", text=" Fetch")
                    self.fetch_status.configure(text="Ready — choose your options and press Download.",
                                                text_color=GREEN)
                    self._show_info(ev[2], ev[3], ev[4])
                elif kind == "fetch_error" and ev[1] == self.fetch_token:
                    self.fetch_btn.configure(state="normal", text=" Fetch")
                    self.fetch_status.configure(text=f"Couldn't load this link: {ev[2]}", text_color=RED)
                elif kind == "job_done":
                    self._on_job_done(ev[1])
                elif kind == "update_done":
                    self.update_btn.configure(state="normal", text="Update yt-dlp")
                    self.update_label.configure(text=ev[1])
                    self.show_toast(ev[1], 5000)
        except queue.Empty:
            pass

        try:
            # scheduler
            limit = int(self.concurrent_var.get() or 2)
            running = sum(j.active for j in self.jobs)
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
                        self.show_toast("YouTube link picked up from clipboard")
                        if self.autofetch_var.get():
                            self.fetch()
        finally:
            self.after(120, self.poll)

    def on_close(self):
        unfinished = [j for j in self.jobs if j.active or j.status in ("queued", "paused")]
        if unfinished and not messagebox.askyesno(
                "Unfinished downloads",
                f"{len(unfinished)} download(s) aren't finished.\n\n"
                "They'll be paused and kept — press Resume next time you open the app "
                "to continue where they left off.\n\nQuit now?"):
            return
        for j in self.jobs:
            if j.active:
                j.pause.set()
        # give running downloads a moment to stop cleanly
        deadline = datetime.now().timestamp() + 4
        while any(j.status == "downloading" for j in self.jobs) and datetime.now().timestamp() < deadline:
            self.update()
            self.after(50)
        self.save_unfinished()
        self.save_settings()
        self.destroy()

    def save_unfinished(self):
        keep = [j.to_dict() for j in self.jobs
                if j.active or j.status in ("queued", "paused")]
        try:
            save_json(QUEUE_FILE, keep)
        except OSError:
            pass

    def restore_unfinished(self):
        saved = load_json(QUEUE_FILE, [])
        restored = []
        for d in saved:
            try:
                j = Job(d["url"], d["title"], d["choices"], d.get("title_is_url", False))
            except (KeyError, TypeError):
                continue
            j.status, j.progress = "paused", d.get("progress", 0.0)
            j.detail = "Saved from last time — press Resume to continue"
            restored.append(j)
        if restored:
            for j in restored:
                self.jobs.append(j)
                self._make_job_widget(j)
            self._refresh_queue_empty()
            self._update_nav_badge()
            self.show_toast(f"{len(restored)} unfinished download(s) restored — see Queue", 5000)


if __name__ == "__main__":
    App().mainloop()
