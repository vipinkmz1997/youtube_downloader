"""
Video editor engine: reads a video's details, grabs preview frames and builds and runs
the export. It has no interface code, so it can be tested on its own.

Every edit is described by a plain dict (see new_edit). Exports always write a new file;
the original is never changed.
"""

import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading

from PIL import Image

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

ASPECTS = {"Original": None, "16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5)}
EXPORT_FORMATS = ["MP4", "WEBM", "GIF", "MP3"]
QUALITY = {
    "MP4": ["Same as original", "1080p", "720p", "480p", "Under 10 MB", "Under 25 MB", "Under 50 MB", "Under 100 MB"],
    "WEBM": ["Same as original", "1080p", "720p", "480p", "Under 10 MB", "Under 25 MB", "Under 50 MB",
             "Under 100 MB"],
    "GIF": ["Large (640 px wide)", "Medium (480 px wide)", "Small (320 px wide)"],
    "MP3": ["320 kbps", "192 kbps", "128 kbps"],
}
GIF_FPS = 12
TEXT_SUBS = {"subrip", "srt", "mov_text", "webvtt", "ass", "ssa", "text"}
SUB_SIZES = {"Small": 15, "Medium": 19, "Large": 25}   # font size on libass's 288-line canvas
SUB_MODES = ("Burn into picture", "Subtitle track")
FADE_SECONDS = 1.5


class ExportStopped(Exception):
    pass


def tool(name):
    return shutil.which(name)


def available():
    return bool(tool("ffmpeg") and tool("ffprobe"))


# ------------------------------------------------------------------ reading a file
def probe(path):
    """Return the details the editor needs, or raise ValueError if it isn't a media file."""
    cmd = [tool("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", path]
    r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=30)
    try:
        data = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
    except json.JSONDecodeError:
        data = {}
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = _num(fmt.get("duration")) or _num((video or {}).get("duration")) or _num((audio or {}).get("duration"))
    if not duration and (video or audio):
        duration = _measure_duration(path)  # some recordings and cut-off downloads don't store their length
    if not duration or not (video or audio):
        raise ValueError("This file has no video or sound the editor can read.")
    info = {
        "path": path, "duration": duration, "size": _num(fmt.get("size")) or os.path.getsize(path),
        "bitrate": _num(fmt.get("bit_rate")) or 0, "has_video": bool(video), "has_audio": bool(audio),
        "ext": os.path.splitext(path)[1].lower().lstrip("."),
        "width": 0, "height": 0, "fps": 30.0, "video_index": None, "audio_index": None,
        "vcodec": (video or {}).get("codec_name"), "acodec": (audio or {}).get("codec_name"),
    }
    if video:
        w, h = int(video.get("width") or 0), int(video.get("height") or 0)
        rot = _rotation(video)
        if rot % 180 == 90:
            w, h = h, w
        info.update(width=w, height=h, video_index=video.get("index"),
                    fps=_rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate")) or 30.0)
    if audio:
        info["audio_index"] = audio.get("index")
    info["subs"] = [{"index": st.get("index"), "lang": (st.get("tags") or {}).get("language") or "",
                     "title": (st.get("tags") or {}).get("title") or ""}
                    for st in streams if st.get("codec_type") == "subtitle" and st.get("codec_name") in TEXT_SUBS]
    return info


def _measure_duration(path):
    """Length of a file whose header doesn't say, found by reading through it (no decoding)."""
    cmd = [tool("ffmpeg"), "-hide_banner", "-v", "error", "-i", path, "-map", "0:V?", "-map", "0:a?", "-c", "copy",
           "-f", "null", "-", "-progress", "pipe:1", "-nostats"]
    try:
        r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return 0.0
    times = re.findall(rb"out_time_us=(\d+)", r.stdout)
    return int(times[-1]) / 1e6 if times else 0.0


# what each export format can hold as it is (for saving without re-encoding)
COPY_OK = {"MP4": ({"h264", "hevc", "av1", "vp9", "mpeg4"}, {"aac", "mp3", "opus", "ac3", "eac3", "alac", "flac"}),
           "WEBM": ({"vp8", "vp9", "av1"}, {"opus", "vorbis"})}


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _rate(v):
    try:
        a, b = str(v).split("/")
        return float(a) / float(b) if float(b) else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0


def _rotation(stream):
    for sd in stream.get("side_data_list") or []:
        if "rotation" in sd:
            return int(round(_num(sd["rotation"]))) % 360
    return int(round(_num((stream.get("tags") or {}).get("rotate")))) % 360


def keyframes(info):
    """Times of the video's keyframes. Copying without re-encoding can only start at one."""
    if not info["has_video"]:
        return []
    cmd = [tool("ffprobe"), "-v", "error", "-select_streams", str(info["video_index"]),
           "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", info["path"]]
    try:
        r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for line in r.stdout.decode("ascii", "replace").splitlines():
        t, _, flags = line.partition(",")
        if "K" in flags:
            try:
                out.append(float(t))
            except ValueError:
                pass
    return sorted(out)


def grab_frame(path, t, height=None, width=None):
    """A still frame at time t (seconds), as a PIL image, or None."""
    if height:
        scale = f"scale=-2:'min({int(height)},ih)'"
    else:
        scale = f"scale='min({int(width or 960)},iw)':-2"
    for tt in (t, max(0.0, t - 0.5), 0.0):
        cmd = [tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-ss", f"{max(tt, 0):.3f}", "-i", path,
               "-frames:v", "1", "-vf", scale, "-f", "image2pipe", "-c:v", "png", "-"]
        try:
            r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if r.stdout:
            try:
                return Image.open(io.BytesIO(r.stdout)).convert("RGB")
            except OSError:
                pass
    return None


# ------------------------------------------------------------------ the edit
def new_edit(info):
    return {
        # video track: pieces of the original file, each placed on the timeline at "at" seconds
        "clips": [{"a": 0.0, "b": info["duration"], "at": 0.0}],
        # more video tracks, drawn on top of the main one (clips may come from other video files)
        "vtracks": [],
        # audio tracks: each holds pieces of sound files (music, or a video's separated sound)
        "audio": [{"mute": False, "clips": []}],
        "aspect": "Original", "cx": 0.5, "cy": 0.5, "rotate": 0, "mirror": False,
        "speed": 1.0, "volume": 1.0, "mute": False, "music_volume": 1.0, "fade_in": False, "fade_out": False,
        "duck": False,  # lower added music while the video's own sound plays
        "brightness": 0, "contrast": 0, "saturation": 0,
        # subtitles: None, or {"name", "cues": [[start, end, text], ...] in the original file's time,
        # "mode": one of SUB_MODES, "size": one of SUB_SIZES, "offset": seconds}
        "subs": None,
        # text on the picture: clips on the "t" lane, each {"a": 0, "b": seconds shown, "at", "text", "size",
        # "color", "style", "x", "y" (centre, 0-1 of the picture), "fade"}
        "texts": [],
        "format": "MP4" if info["has_video"] else "MP3",
        "quality": QUALITY["MP4" if info["has_video"] else "MP3"][0],
    }


MIN_CLIP = 0.1
AUDIO_RATE, AUDIO_LAYOUT = 48000, "stereo"


def clip_speed(edit, c, t):
    """Video clips follow the speed setting; a sound clip keeps the speed it was made with."""
    return edit["speed"] if t[0] == "v" else c.get("speed", 1.0)


def clip_len(edit, c, track="v"):
    """How long a clip lasts on the timeline."""
    return (c["b"] - c["a"]) / clip_speed(edit, c, track)


def clip_end(edit, c, track="v"):
    return c["at"] + clip_len(edit, c, track)


def track(edit, t):
    """The clip list of track t: "v" is the main video track, "v1", "v2"... the video tracks above it,
    "a0", "a1"... the audio tracks."""
    if t == "v":
        return edit["clips"]
    if t == "t":
        return edit.setdefault("texts", [])
    if t[0] == "v":
        return edit["vtracks"][int(t[1:]) - 1]["clips"]
    return edit["audio"][int(t[1:])]["clips"]


def lane(edit, t):
    """The settings of track t ({"mute", "clips"}); None for the main video track."""
    if t == "v":
        return None
    return edit["vtracks"][int(t[1:]) - 1] if t[0] == "v" else edit["audio"][int(t[1:])]


def video_keys(edit):
    return ["v"] + [f"v{i + 1}" for i in range(len(edit.get("vtracks", [])))]


def track_keys(edit):
    return video_keys(edit) + [f"a{i}" for i in range(len(edit["audio"]))]


def all_sound_clips(edit, audible_only=False):
    """[(track key, clip)] for every clip on the audio tracks."""
    return [(f"a{i}", c) for i, ln in enumerate(edit["audio"]) if not (audible_only and ln["mute"])
            for c in ln["clips"]]


def is_empty(edit):
    return not any(track(edit, t) for t in track_keys(edit))


def timeline_end(edit):
    ends = [clip_end(edit, c, t) for t in track_keys(edit) + ["t"] for c in track(edit, t)]
    return max(ends, default=0.0)


def add_audio_track(edit):
    edit["audio"].append({"mute": False, "clips": []})
    return f"a{len(edit['audio']) - 1}"


def add_video_track(edit):
    edit["vtracks"].append({"mute": False, "clips": []})
    return f"v{len(edit['vtracks'])}"


def remove_track(edit, t):
    """Remove a whole track (not the main video track, and not the last audio track)."""
    if t == "v":
        return False
    if t[0] == "v":
        del edit["vtracks"][int(t[1:]) - 1]
        return True
    if len(edit["audio"]) <= 1:
        return False
    del edit["audio"][int(t[1:])]
    return True


def _clip_afades(c, start, length):
    """Fade filters for a clip's own fade in / fade out (seconds on the timeline)."""
    f = []
    fin, fout = min(float(c.get("fin", 0)), length / 2), min(float(c.get("fout", 0)), length / 2)
    if fin > 0.01:
        f.append(f"afade=t=in:st={start:.3f}:d={fin:.3f}")
    if fout > 0.01:
        f.append(f"afade=t=out:st={start + length - fout:.3f}:d={fout:.3f}")
    return "".join("," + x for x in f)


def clip_has_sound(info, c):
    return c.get("has_audio", info["has_audio"]) and not c.get("muted")


def video_clip_from(path, finfo, at):
    """A clip for a video track from another video file."""
    return {"path": path, "name": os.path.basename(path), "a": 0.0, "b": round(finfo["duration"], 3),
            "at": round(at, 3), "src_dur": finfo["duration"], "vi": finfo["video_index"],
            "ai": finfo["audio_index"], "has_audio": finfo["has_audio"]}


def separate_audio(edit, info, which=None):
    """Move the sound of video clips onto audio tracks: each clip's sound becomes a sound clip right below
    it, and the video clip itself goes quiet. which: [(track, index)], or None for every video clip.
    Returns (number of clips separated, audio track keys used)."""
    if which is None:
        which = [(k, i) for k in video_keys(edit) for i in range(len(track(edit, k)))]
    made, used = 0, []
    for k, i in which:
        c = track(edit, k)[i]
        if not clip_has_sound(info, c):
            continue
        start, end = c["at"], clip_end(edit, c, k)
        key = next((f"a{n}" for n, ln in enumerate(edit["audio"])
                    if all(clip_end(edit, o, f"a{n}") <= start + 1e-6 or o["at"] >= end - 1e-6
                           for o in ln["clips"])), None) or add_audio_track(edit)
        name = c.get("name") or os.path.basename(info["path"])
        track(edit, key).append({"path": c.get("path", info["path"]), "name": f"Sound of {name}", "a": c["a"],
                                 "b": c["b"], "at": c["at"], "src_dur": c.get("src_dur", info["duration"]),
                                 "speed": edit["speed"], "ai": c.get("ai", info["audio_index"]),
                                 "video_sound": True})
        track(edit, key).sort(key=lambda o: o["at"])
        c["muted"] = True
        made += 1
        if key not in used:
            used.append(key)
    return made, used


def clip_at(edit, T, t="v"):
    """Index of the clip on track t that covers timeline time T, or None (a gap)."""
    for i, c in enumerate(track(edit, t)):
        if c["at"] <= T < clip_end(edit, c, t):
            return i
    return None


PIP_SIZES = {"Small": 0.25, "Medium": 0.35, "Large": 0.5}
PIP_SPOTS = {"Top left": (0.2, 0.2), "Top right": (0.8, 0.2), "Bottom left": (0.2, 0.8), "Bottom right": (0.8, 0.8)}


def new_pip():
    return {"scale": PIP_SIZES["Medium"], "x": 0.78, "y": 0.75}


def frame_at(info, edit, T):
    """(file, time in that file) of the full-size picture showing at timeline time T: the clip on the highest
    video track there that isn't a picture-in-picture. None when there is only a gap."""
    for k in reversed(video_keys(edit)):
        i = clip_at(edit, T, k)
        if i is not None and not track(edit, k)[i].get("pip"):
            c = track(edit, k)[i]
            return c.get("path", info["path"]), min(c["a"] + (T - c["at"]) * edit["speed"], c["b"])
    return None


def pips_at(info, edit, T):
    """[(track, clip index, file, time in that file)] of picture-in-picture clips showing at T, bottom first
    (only those above the full-size picture)."""
    out = []
    for k in reversed(video_keys(edit)):
        i = clip_at(edit, T, k)
        if i is None:
            continue
        c = track(edit, k)[i]
        if not c.get("pip"):
            break
        out.append((k, i, c.get("path", info["path"]), min(c["a"] + (T - c["at"]) * edit["speed"], c["b"])))
    return out[::-1]


def source_time(edit, T):
    """(time in the original file at timeline time T) or None when T is in a gap."""
    i = clip_at(edit, T)
    if i is None:
        return None
    c = edit["clips"][i]
    return min(c["a"] + (T - c["at"]) * edit["speed"], c["b"])


def split_at(edit, T, t="v", i=None):
    """Split the clip at timeline time T in two. Returns the index of the right half, or None."""
    i = clip_at(edit, T, t) if i is None else i
    if i is None:
        return None
    c = track(edit, t)[i]
    sp = clip_speed(edit, c, t)
    s = round(c["a"] + (T - c["at"]) * sp, 3)
    if s - c["a"] < MIN_CLIP or c["b"] - s < MIN_CLIP:
        return None
    right = dict(c, a=s, at=round(c["at"] + (s - c["a"]) / sp, 3))
    right.pop("tin", None)  # a transition belongs to the cut before the left half
    c["b"] = s
    track(edit, t).insert(i + 1, right)
    return i + 1


def delete_clip(edit, i, t="v"):
    """Remove a clip. Its place stays empty (a gap)."""
    clips = track(edit, t)
    if 0 <= i < len(clips):
        del clips[i]


def close_gaps(edit, t="v"):
    pos = 0.0
    clips = track(edit, t)
    clips.sort(key=lambda c: c["at"])
    for c in clips:
        c["at"] = round(pos, 3)
        pos += clip_len(edit, c, t)


def neighbours(edit, i, t="v"):
    """(end of the clip before clip i, start of the clip after it) on its track."""
    me = track(edit, t)[i]
    before, after = 0.0, float("inf")
    for j, c in enumerate(track(edit, t)):
        if j == i:
            continue
        if c["at"] < me["at"] or (c["at"] == me["at"] and j < i):
            before = max(before, clip_end(edit, c, t))
        else:
            after = min(after, c["at"])
    return before, after


def place(edit, i, t="v", pointer=None):
    """Settle clip i after it was dragged. If it lands on another clip it slots in before or after
    that clip (whichever half the pointer is over), and the clips from there on move right to
    make room (their gaps are kept). Returns the clip's new index."""
    clips = track(edit, t)
    me = clips[i]
    me["at"] = round(max(me["at"], 0.0), 3)
    others = sorted((c for j, c in enumerate(clips) if j != i), key=lambda c: c["at"])
    length = clip_len(edit, me, t)
    hit = next((o for o in others if o["at"] < me["at"] + length - 1e-6 and clip_end(edit, o, t) > me["at"] + 1e-6),
               None)
    if hit is not None:
        if pointer is None or not (hit["at"] <= pointer < clip_end(edit, hit, t)):
            pointer = me["at"] + length / 2
        if pointer < hit["at"] + clip_len(edit, hit, t) / 2:
            me["at"] = hit["at"]
            pivot = others.index(hit)
        else:
            me["at"] = round(clip_end(edit, hit, t), 3)
            pivot = others.index(hit) + 1
        later = others[pivot:]
        if later:
            shift = max(0.0, me["at"] + length - later[0]["at"])
            for o in later:
                o["at"] = round(o["at"] + shift, 3)
    clips.sort(key=lambda c: c["at"])
    return clips.index(me)


def set_speed(edit, new):
    """Change speed, keeping each video clip's place in proportion so nothing overlaps."""
    old = edit["speed"]
    if new == old:
        return
    for k in video_keys(edit):
        for c in track(edit, k):
            c["at"] = round(c["at"] * old / new, 3)
    edit["speed"] = new


def keep_ranges(edit):
    """The parts of the original file used, in timeline order."""
    return [(c["a"], c["b"]) for c in sorted(edit["clips"], key=lambda c: c["at"]) if c["b"] - c["a"] >= 0.05]


def output_duration(edit):
    return timeline_end(edit)


def video_sound(info, edit):
    return info["has_audio"] and not edit["mute"]


def has_sound(info, edit):
    """True when anything on the timeline can be heard."""
    if not edit["mute"] and any(clip_has_sound(info, c) for c in edit["clips"]):
        return True
    if any(not ln["mute"] and clip_has_sound(info, c) for ln in edit.get("vtracks", []) for c in ln["clips"]):
        return True
    return bool(all_sound_clips(edit, True))


def display_size(info, edit):
    w, h = info["width"], info["height"]
    if edit["rotate"] % 180 == 90:
        w, h = h, w
    return w, h


def crop_rect(info, edit):
    """(x, y, w, h) of the crop in the rotated picture, or None for no crop."""
    ratio = ASPECTS.get(edit["aspect"])
    W, H = display_size(info, edit)
    if not ratio or not W or not H:
        return None
    r = ratio[0] / ratio[1]
    if W / H > r:
        ch, cw = H, H * r
    else:
        cw, ch = W, W / r
    cw, ch = int(cw) // 2 * 2, int(ch) // 2 * 2
    x = min(max(edit["cx"] * W - cw / 2, 0), W - cw)
    y = min(max(edit["cy"] * H - ch / 2, 0), H - ch)
    return int(x) // 2 * 2, int(y) // 2 * 2, cw, ch


def is_fast(info, edit):
    """True when the export is only a trim that can copy the original data unchanged."""
    vok, aok = COPY_OK.get(edit["format"], (set(), set()))
    same_box = ({"mp4": "MP4", "m4v": "MP4", "webm": "WEBM"}.get(info["ext"]) == edit["format"]
                and info.get("vcodec") in vok and (not info["has_audio"] or info.get("acodec") in aok))
    ranges = keep_ranges(edit)
    if len(ranges) != 1 or len(edit["clips"]) != 1 or edit["clips"][0]["at"] > 0.001 or all_sound_clips(edit):
        return False
    c = edit["clips"][0]
    burned = edit.get("subs") and edit["subs"].get("mode") != SUB_MODES[1]  # a subtitle track can be added as is
    if burned or edit.get("texts") or c.get("muted") or c.get("vol", 1.0) != 1.0 or c.get("fin") or c.get("fout") \
            or c.get("muted") or c.get("path", info["path"]) != info["path"] \
            or any(ln["clips"] for ln in edit.get("vtracks", [])):
        return False
    start = ranges[0][0]
    on_key = start < 0.02 or any(abs(k - start) < 0.02 for k in info.get("keyframes") or [])
    return (info["has_video"] and same_box and on_key
            and edit["aspect"] == "Original" and edit["rotate"] == 0 and not edit["mirror"]
            and edit["speed"] == 1.0 and edit["volume"] == 1.0 and not edit["mute"]
            and not edit["fade_in"] and not edit["fade_out"]
            and not (edit["brightness"] or edit["contrast"] or edit["saturation"])
            and edit["quality"] == "Same as original")


def problem(info, edit):
    """A reason the export can't run, or None."""
    if is_empty(edit):
        return "The timeline is empty. Press Undo (Ctrl+Z) to bring clips back."
    if edit["format"] == "MP3" and not has_sound(info, edit):
        return "MP3 needs sound. Unmute the video, add audio, or choose a video format."
    if edit["format"] != "MP3" and not info["has_video"]:
        return "This file has no picture. Export it as MP3."
    return None


def output_path(info, edit, taken=()):
    folder = os.path.dirname(info["path"])
    stem = os.path.splitext(os.path.basename(info["path"]))[0]
    ext = edit["format"].lower()
    path = os.path.join(folder, f"{stem} (edited).{ext}")
    n = 2
    while os.path.exists(path) or path in taken:
        path = os.path.join(folder, f"{stem} (edited {n}).{ext}")
        n += 1
    return path


def size_limit(edit):
    """Bytes the export must stay under ("Under 25 MB" quality), or None."""
    m = re.match(r"Under (\d+) MB", edit.get("quality", ""))
    return int(m.group(1)) * 1024 * 1024 if m and edit["format"] in ("MP4", "WEBM") else None


def _natural_vrate(info, w, h, fmt):
    """Video bits per second a normal export of this size would use."""
    short = min(w, h)
    ref = next(b for s, b in ((2000, 20e6), (1400, 10e6), (1000, 5e6), (700, 2.5e6), (450, 1.2e6), (0, 0.7e6))
               if short >= s)
    src_v = max(info["bitrate"] - 160e3, 0)
    src_px = max(info["width"] * info["height"], 1)
    v = min(ref, src_v * (w * h) / src_px) if src_v else ref
    return v * (0.75 if fmt == "WEBM" else 1.0)


def size_rates(info, edit):
    """(video bits/s, audio bits/s, short side to scale to or None) for a size-limited export."""
    limit = size_limit(edit)
    d = max(output_duration(edit), 0.5)
    a = (96e3 if edit["format"] == "WEBM" else 128e3) if has_sound(info, edit) else 0
    room = 0.92 if edit["format"] == "MP4" else 0.75  # the WEBM encoder overshoots more
    v = max(limit * 8 * room / d - a, 120e3)
    cap = next((s for rate, s in ((2.2e6, 1080), (1.1e6, 720), (0.5e6, 480), (0, 360)) if v >= rate), 360)
    return v, a, cap


def _target_box(info, edit):
    """Final picture size (w, h) after crop and quality."""
    c = crop_rect(info, edit)
    w, h = (c[2], c[3]) if c else display_size(info, edit)
    q = edit["quality"]
    if size_limit(edit):  # small enough to look sharp at the bit rate the size allows
        n = size_rates(info, edit)[2]
        short = min(w, h)
        if short > n:
            w, h = w * n / short, h * n / short
        return max(2, int(w) // 2 * 2), max(2, int(h) // 2 * 2)
    if edit["format"] == "GIF":
        tw = int(re.search(r"\d+", q).group())
        if w > tw:
            h, w = h * tw / w, tw
    elif q[0].isdigit():
        n = int(q.rstrip("p"))
        short = min(w, h)
        if short > n:
            w, h = w * n / short, h * n / short
    return max(2, int(w) // 2 * 2), max(2, int(h) // 2 * 2)


def estimate_size(info, edit):
    d = output_duration(edit)
    if is_fast(info, edit):
        return info["size"] * (d / info["duration"])
    fmt = edit["format"]
    if fmt == "MP3":
        return int(edit["quality"].split()[0]) * 1000 / 8 * d
    w, h = _target_box(info, edit)
    if fmt == "GIF":
        return w * h * GIF_FPS * d * 0.06
    v = _natural_vrate(info, w, h, fmt)
    a = 160e3 if has_sound(info, edit) else 0
    if size_limit(edit):
        sv, sa, _ = size_rates(info, edit)
        v, a = min(v, sv), sa
    return (v + a) / 8 * d


# ------------------------------------------------------------------ subtitles
_TAGS = re.compile(r"<[^>]+>|\{\\[^}]*\}")


def _parse_srt(text):
    cues = []
    for block in re.split(r"\r?\n\s*\r?\n", text.strip()):
        lines = [ln for ln in block.splitlines() if ln.strip()]
        for n, ln in enumerate(lines):
            m = re.match(r"\s*(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", ln)
            if m:
                v = [int(x) for x in m.groups()]
                a = v[0] * 3600 + v[1] * 60 + v[2] + v[3] / 10 ** len(m.group(4))
                b = v[4] * 3600 + v[5] * 60 + v[6] + v[7] / 10 ** len(m.group(8))
                body = "\n".join(_TAGS.sub("", x).strip() for x in lines[n + 1:]).strip()
                if body and b > a:
                    cues.append([round(a, 3), round(b, 3), body.replace("\\N", "\n")])
                break
    cues.sort(key=lambda c: c[0])
    return cues


def read_subtitles(path, stream=None):
    """Lines of a subtitle file (.srt, .vtt, .ass...) or of a subtitle stream inside a video, as
    [[start, end, text], ...]. Raises ValueError when there is nothing readable."""
    cmd = [tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-i", path]
    if stream is not None:
        cmd += ["-map", f"0:{stream}"]
    cmd += ["-f", "srt", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Couldn't read the subtitles.")
    cues = _parse_srt(r.stdout.decode("utf-8", "replace"))
    if not cues:
        raise ValueError("No subtitle lines found in that file.")
    return cues


def timed_cues(info, edit):
    """The subtitle lines placed on the edited timeline: each line follows the part of the original video
    it belongs to (through trims, splits, moves, gaps and speed). [(start, end, text)] in output time."""
    sub = edit.get("subs")
    if not sub:
        return []
    off, sp, out = sub.get("offset", 0.0), edit["speed"], []
    for c in edit["clips"]:
        if c.get("path", info["path"]) != info["path"]:
            continue
        for a, b, text in sub["cues"]:
            lo, hi = max(a + off, c["a"]), min(b + off, c["b"])
            if hi - lo >= 0.05:
                out.append((round(c["at"] + (lo - c["a"]) / sp, 3), round(c["at"] + (hi - c["a"]) / sp, 3), text))
    out.sort(key=lambda c: c[0])
    return out


def cue_at(cues, T):
    for a, b, text in cues:
        if a <= T < b:
            return text
        if a > T:
            break
    return None


_TEMP = []


def _srt_file(cues):
    """Write lines to a temporary .srt for ffmpeg (removed by cleanup())."""
    def stamp(t):
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    fd, path = tempfile.mkstemp(prefix="yt-editor-", suffix=".srt")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for n, (a, b, text) in enumerate(cues, 1):
            f.write(f"{n}\n{stamp(a)} --> {stamp(b)}\n{text}\n\n")
    _TEMP.append(path)
    return path


def cleanup():
    while _TEMP:
        _remove(_TEMP.pop())


TEXT_SIZES = {"Small": 0.05, "Medium": 0.075, "Large": 0.11, "Huge": 0.16}  # of the picture's height
TEXT_STYLES = ("Outline", "Box", "Shadow", "Plain")
TEXT_COLORS = ("#FFFFFF", "#FFD60A", "#FF453A", "#32D74B", "#0A84FF", "#BF5AF2", "#000000")
TEXT_FADE = 0.3


def new_text(at, text="Your text", dur=3.0):
    return {"a": 0.0, "b": dur, "at": round(at, 3), "text": text, "size": "Medium", "color": "#FFFFFF",
            "style": "Outline", "x": 0.5, "y": 0.5, "fade": True}


def text_font(text):
    """A bold font file that has the letters used (Indian scripts need Nirmala UI)."""
    fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    if any("\u0900" <= ch <= "\u0DFF" for ch in text):
        return os.path.join(fonts, "Nirmala.ttc")
    return os.path.join(fonts, "segoeuib.ttf")


def text_px(item, h):
    return max(8, int(h * TEXT_SIZES.get(item.get("size"), 0.075)))


def _esc(path):
    return path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _text_filters(edit, h):
    """drawtext filters for the text items, for a picture h pixels tall."""
    out = []
    for c in sorted(edit.get("texts") or [], key=lambda c: c["at"]):
        if not c.get("text", "").strip():
            continue
        a, b = c["at"], clip_end(edit, c, "t")
        fd, path = tempfile.mkstemp(prefix="yt-editor-", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:  # \r\n would show as two line breaks
            f.write(c["text"].replace("\r", ""))
        _TEMP.append(path)
        px = text_px(c, h)
        col = c.get("color", "#FFFFFF").lstrip("#")
        f = [f"fontfile='{_esc(text_font(c['text']))}'", f"textfile='{_esc(path)}'", "expansion=none",
             f"fontsize={px}", f"fontcolor=0x{col}", "text_align=C",
             f"x='clip(w*{c.get('x', 0.5):.4f}-text_w/2,0,w-text_w)'",
             f"y='clip(h*{c.get('y', 0.5):.4f}-text_h/2,0,h-text_h)'",
             f"enable='between(t,{a:.3f},{b:.3f})'"]
        style = c.get("style", "Outline")
        if style == "Outline":
            f += [f"borderw={max(1, round(px / 14))}", "bordercolor=black"]
        elif style == "Box":
            f += ["box=1", "boxcolor=black@0.6", f"boxborderw={max(2, round(px * 0.3))}"]
        elif style == "Shadow":
            f += ["shadowcolor=black@0.75", f"shadowx={max(1, round(px / 16))}", f"shadowy={max(1, round(px / 16))}"]
        start = a - c["a"]  # where the text really begins (earlier when the view starts part way, as when previewing)
        if c.get("fade", True) and b - start > 3 * TEXT_FADE:
            fd_ = TEXT_FADE
            f.append(f"alpha='if(lt(t,{start + fd_:.3f}),max(t-{start:.3f},0)/{fd_},"
                     f"if(gt(t,{b - fd_:.3f}),({b:.3f}-t)/{fd_},1))'")
        out.append("drawtext=" + ":".join(f))
    return out


def _burn_filter(path, size):
    p = path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    style = (f"FontName=Segoe UI,FontSize={SUB_SIZES.get(size, 19)},Bold=1,PrimaryColour=&H00FFFFFF,"
             f"OutlineColour=&H00000000,BorderStyle=1,Outline=1.4,Shadow=0,MarginV=14")
    return f"subtitles=filename='{p}':force_style='{style}'"


# ------------------------------------------------------------------ building ffmpeg's command
def _atempo(speed):
    parts, s = [], speed
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    parts.append(f"atempo={s:.4f}")
    return parts


def picture_filters(info, edit, for_preview=False):
    """The picture edits as an ffmpeg filter list (no trimming, speed or final scaling)."""
    f = []
    rot = edit["rotate"] % 360
    if rot == 90:
        f.append("transpose=1")
    elif rot == 180:
        f += ["hflip", "vflip"]
    elif rot == 270:
        f.append("transpose=2")
    if edit["mirror"]:
        f.append("hflip")
    c = crop_rect(info, edit)
    if c:
        f.append(f"crop={c[2]}:{c[3]}:{c[0]}:{c[1]}")
    b, ct, s = edit["brightness"], edit["contrast"], edit["saturation"]
    if b or ct or s:
        f.append(f"eq=brightness={b / 100 * 0.3:.3f}:contrast={1 + ct / 100 * 0.5:.3f}:saturation={1 + s / 100:.3f}")
    return f


def _fades(edit, out_dur):
    f = []
    fd = min(FADE_SECONDS, out_dur / 3)
    if edit["fade_in"]:
        f.append(f"afade=t=in:st=0:d={fd:.2f}")
    if edit["fade_out"]:
        f.append(f"afade=t=out:st={max(out_dur - fd, 0):.2f}:d={fd:.2f}")
    return f


# transitions at cuts between touching clips on the main video track: name -> ffmpeg xfade transition
TRANSITIONS = {"Crossfade": "fade", "Fade to black": "fadeblack", "Fade to white": "fadewhite",
               "Slide": "slideleft", "Wipe": "wipeleft", "Zoom": "zoomin", "Circle": "circleopen"}
TRANSITION_LENGTHS = (0.5, 1.0, 2.0)


def cut_transitions(edit):
    """{id(clip): (xfade name, seconds)} for each main-track clip that has a usable transition into it:
    the clip before it must touch it, and the length is cut down to fit both clips."""
    out = {}
    segs = segments(edit)
    for j in range(1, len(segs)):
        (k0, a), (k1, b) = segs[j - 1], segs[j]
        tr = b.get("tin") if k1 == "clip" else None
        if k0 != "clip" or not tr or tr.get("type") not in TRANSITIONS:
            continue
        d = min(float(tr.get("dur", 1.0)), clip_len(edit, a), clip_len(edit, b))
        if d >= 0.1:
            out[id(b)] = (TRANSITIONS[tr["type"]], round(d, 3))
    return out


def cuts(edit):
    """[(time, index of the clip after the cut in edit["clips"])] for every cut between touching clips."""
    clips = sorted(range(len(edit["clips"])), key=lambda i: edit["clips"][i]["at"])
    out = []
    for p, q in zip(clips, clips[1:]):
        end = clip_end(edit, edit["clips"][p])
        if abs(edit["clips"][q]["at"] - end) < 0.01:
            out.append((end, q))
    return out


def segments(edit):
    """The video track as a list of ("clip", clip) and ("gap", seconds), covering the whole timeline."""
    out, pos = [], 0.0
    total = timeline_end(edit)
    for c in sorted(edit["clips"], key=lambda c: c["at"]):
        if c["b"] - c["a"] < 0.05:
            continue
        if c["at"] - pos > 0.01:
            out.append(("gap", c["at"] - pos))
        out.append(("clip", c))
        pos = clip_end(edit, c)
    if total - pos > 0.01:
        out.append(("gap", total - pos))
    return out


def from_time(edit, T):
    """A copy of the edit that starts at timeline time T (for previewing from the playhead)."""
    import copy
    e = copy.deepcopy(edit)
    for t in track_keys(e) + ["t"]:
        keep = []
        for c in track(e, t):
            sp = clip_speed(e, c, t)
            if clip_end(e, c, t) <= T + 0.05:
                continue
            if c["at"] < T:
                c["a"] += (T - c["at"]) * sp
                c["at"] = 0.0
            else:
                c["at"] -= T
            keep.append(c)
        track(e, t)[:] = keep
    e["fade_in"] = False
    return e


AFMT = f"aformat=sample_fmts=fltp:sample_rates={AUDIO_RATE}:channel_layouts={AUDIO_LAYOUT}"


def build_command(info, edit, out, preview=None, box=(960, 640)):
    """Return (ffmpeg command, expected output length in seconds).
    preview="video" streams small raw RGB frames (fitting box) to stdout; preview="audio" streams the sound."""
    ff = tool("ffmpeg")
    out_dur = output_duration(edit)
    head = [ff, "-hide_banner", "-loglevel", "error", "-nostats"] + ([] if preview else
                                                                   ["-y", "-progress", "pipe:1"])
    ranges = keep_ranges(edit)

    if not preview and is_fast(info, edit):
        S, E = ranges[0]
        # copying starts at the keyframe at or before -ss: aim just past the chosen keyframe
        key = next((k for k in info.get("keyframes") or [] if abs(k - S) < 0.02), S)
        seek = ["-ss", f"{key + 0.002:.3f}" if key > 0 else "0", "-to", f"{E:.3f}", "-i", info["path"]]
        cmd = head + seek
        cues = timed_cues(info, edit)
        if cues:  # the picture and sound are copied untouched; only the subtitle track is new
            cmd += ["-i", _srt_file(cues)]
        cmd += ["-map", "0:V", "-map", "0:a?", "-c", "copy", "-avoid_negative_ts", "make_zero"]
        if cues:
            cmd += ["-map", "1:0", "-c:s", "mov_text" if edit["format"] == "MP4" else "webvtt",
                    "-disposition:s:0", "default"]
            if edit["subs"].get("lang"):
                cmd += ["-metadata:s:s:0", f"language={edit['subs']['lang']}"]
        if edit["format"] == "MP4":
            cmd += ["-movflags", "+faststart"]
        return cmd + [out], out_dur

    fmt = {"video": "PREVIEW_V", "audio": "PREVIEW_A"}.get(preview, edit["format"])
    want_v = fmt not in ("MP3", "PREVIEW_A") and info["has_video"]
    allow_a = fmt not in ("GIF", "PREVIEW_V", "PNG")
    W, H = info["width"] // 2 * 2 or 2, info["height"] // 2 * 2 or 2
    fps = f"{info['fps']:.3f}"
    sp = edit["speed"]
    fit = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    pts = "PTS-STARTPTS" if sp == 1.0 else f"(PTS-STARTPTS)/{sp:.4f}"
    inputs, g, sounds = [], [], []   # sounds: (input, stream, source seconds, at, speed, volume)

    def add_input(path, a, dur):
        inputs.extend(["-ss", f"{a:.3f}", "-t", f"{dur + 0.05:.3f}", "-i", path])
        return len(inputs) // 6 - 1

    def streams(c):
        if c.get("path", info["path"]) == info["path"]:
            return info["video_index"], info["audio_index"]
        return c.get("vi"), c.get("ai")

    # main video track: clips and black gaps joined end to end
    segs = segments(edit) if (want_v or allow_a) else []
    main_snd = allow_a and not edit["mute"] and any(clip_has_sound(info, v) for k, v in segs if k == "clip")
    if not want_v and not main_snd:
        segs = []
    trans = cut_transitions(edit) if segs else {}
    # a transition is centred on the cut: the clip before runs on by half of it and the clip after starts
    # half of it early (using more of the source where there is some, else holding the edge frame)
    ext_in = [trans[id(v)][1] / 2 if k == "clip" and id(v) in trans else 0.0 for k, v in segs]
    ext_out = ext_in[1:] + [0.0]
    lens = []
    for j, (kind, val) in enumerate(segs):
        if kind == "clip":
            c, src = val, val["b"] - val["a"]
            L = src / sp
            hb = min(ext_in[j] * sp, c["a"])  # source seconds available before the clip
            ha = min(ext_out[j] * sp, max(c.get("src_dur", info["duration"]) - c["b"], 0.0))
            pre, post = ext_in[j] - hb / sp, ext_out[j] - ha / sp  # held frames / silence still needed
            full = src + hb + ha
            Lx = L + ext_in[j] + ext_out[j]
            snd = main_snd and clip_has_sound(info, c)
            vi, ai = streams(c)
            if want_v or snd:
                idx = add_input(c.get("path", info["path"]), c["a"] - hb, full)
            if want_v:
                hold = (f",tpad=start_mode=clone:start_duration={pre:.3f}:stop_mode=clone:stop_duration={post:.3f}"
                        if pre > 0.001 or post > 0.001 else "")
                g.append(f"[{idx}:{vi}]trim=duration={full:.3f},setpts={pts},{fit},fps={fps},format=yuv420p{hold},"
                         f"settb=AVTB[v{j}]")
            if main_snd:
                if snd:
                    tempo = "," + ",".join(_atempo(sp)) if sp != 1.0 else ""
                    delay = f",adelay={int(round(pre * 1000))}:all=1" if pre > 0.001 else ""
                    own = (f",volume={float(c.get('vol', 1.0)):.2f}" if c.get("vol", 1.0) != 1.0 else "") + \
                        _clip_afades(c, ext_in[j], L)
                    g.append(f"[{idx}:{ai}]atrim=duration={full:.3f},asetpts=PTS-STARTPTS{tempo},{AFMT}{delay},"
                             f"apad=whole_dur={Lx:.3f},atrim=end={Lx:.3f}{own}[a{j}]")
                else:
                    g.append(f"anullsrc=r={AUDIO_RATE}:cl={AUDIO_LAYOUT},atrim=duration={Lx:.3f},{AFMT}[a{j}]")
            lens.append(Lx)
        else:
            if want_v:
                g.append(f"color=c=black:s={W}x{H}:r={fps}:d={val:.3f},setsar=1,format=yuv420p,settb=AVTB[v{j}]")
            if main_snd:
                g.append(f"anullsrc=r={AUDIO_RATE}:cl={AUDIO_LAYOUT},atrim=duration={val:.3f},{AFMT}[a{j}]")
            lens.append(val)
    if segs and not trans:
        cat = "".join((f"[v{j}]" if want_v else "") + (f"[a{j}]" if main_snd else "") for j in range(len(segs)))
        outs = ("[vc]" if want_v else "") + ("[vca]" if main_snd else "")
        g.append(f"{cat}concat=n={len(segs)}:v={int(want_v)}:a={int(main_snd)}{outs}")
    elif segs:  # join piece by piece: a transition where there is one, else a plain join
        vcur, acur, acc = "[v0]", "[a0]", lens[0]
        for j in range(1, len(segs)):
            last = j == len(segs) - 1
            vo, ao = ("[vc]", "[vca]") if last else (f"[vj{j}]", f"[aj{j}]")
            t = trans.get(id(segs[j][1])) if segs[j][0] == "clip" else None
            if t:
                name, d = t
                if want_v:
                    g.append(f"{vcur}[v{j}]xfade=transition={name}:duration={d:.3f}:offset={acc - d:.3f}{vo}")
                if main_snd:
                    g.append(f"{acur}[a{j}]acrossfade=d={d:.3f}:c1=tri:c2=tri{ao}")
                acc += lens[j] - d
            else:
                if want_v:
                    g.append(f"{vcur}[v{j}]concat=n=2:v=1:a=0{vo}")
                if main_snd:
                    g.append(f"{acur}[a{j}]concat=n=2:v=0:a=1{ao}")
                acc += lens[j]
            vcur, acur = vo, ao

    # higher video tracks: each clip is laid over the picture below while it plays
    base, n = "[vc]", 0
    for ln in edit.get("vtracks", []):
        for c in sorted(ln["clips"], key=lambda c: c["at"]):
            src = c["b"] - c["a"]
            if src < 0.05:
                continue
            snd = allow_a and not ln["mute"] and clip_has_sound(info, c)
            if not (want_v or snd):
                continue
            vi, ai = streams(c)
            idx = add_input(c.get("path", info["path"]), c["a"], src)
            if want_v:
                at, end = c["at"], c["at"] + src / sp
                pip = c.get("pip")
                if pip:  # a smaller picture placed over the one below
                    sc = float(pip.get("scale", 0.35))
                    size = (f"scale={max(2, int(W * sc) // 2 * 2)}:{max(2, int(H * sc) // 2 * 2)}"
                            f":force_original_aspect_ratio=decrease,setsar=1")
                    px, py = float(pip.get("x", 0.78)), float(pip.get("y", 0.75))
                    where = (f":x='min(max(main_w*{px:.4f}-overlay_w/2,0),main_w-overlay_w)'"
                             f":y='min(max(main_h*{py:.4f}-overlay_h/2,0),main_h-overlay_h)'")
                else:
                    size, where = fit, ""
                g.append(f"[{idx}:{vi}]trim=duration={src:.3f},setpts={pts}+{at:.3f}/TB,{size},format=yuv420p[o{n}]")
                g.append(f"{base}[o{n}]overlay=eof_action=pass{where}:enable='between(t,{at:.3f},{end:.3f})'[ov{n}]")
                base = f"[ov{n}]"
                n += 1
            if snd:
                sounds.append((idx, ai, src, c["at"], sp, edit["volume"] * float(c.get("vol", 1.0)), c, "voice"))

    # audio tracks
    for _, c in all_sound_clips(edit, True):
        src = c["b"] - c["a"]
        if not allow_a or src < 0.05:
            continue
        idx = add_input(c["path"], c["a"], src)
        vol = (edit["volume"] if c.get("video_sound") else edit["music_volume"]) * float(c.get("vol", 1.0))
        sounds.append((idx, c.get("ai"), src, c["at"], c.get("speed", 1.0), vol, c,
                       "voice" if c.get("video_sound") else "music"))
    want_a = main_snd or bool(sounds)

    maps = []
    cues = timed_cues(info, edit) if want_v and fmt != "PREVIEW_V" else []
    burn = bool(cues) and (fmt == "GIF" or edit["subs"].get("mode") == SUB_MODES[0])
    sub_input = None
    if cues and not burn:
        inputs += ["-i", _srt_file(cues)]
        sub_input = inputs.count("-i") - 1
    if want_v:
        vf = picture_filters(info, edit)
        if fmt == "PREVIEW_V":
            pw, ph = preview_size(info, edit, box)
            vf += [f"fps={PREVIEW_FPS}", f"scale={pw}:{ph}", "format=rgb24"]
            g.append(f"{base}{','.join(vf)}[vout]")
        elif fmt == "GIF":
            tw, th = _target_box(info, edit)
            vf += [f"fps={GIF_FPS}", f"scale={tw}:-2:flags=lanczos"]
            if burn:
                vf.append(_burn_filter(_srt_file(cues), edit["subs"].get("size")))
            vf += _text_filters(edit, th)
            vf.append("split[g1][g2]")
            g.append(f"{base}{','.join(vf)}")
            g.append("[g1]palettegen=stats_mode=diff[pal]")
            g.append("[g2][pal]paletteuse=dither=bayer:bayer_scale=4[vout]")
        else:
            tw, th = _target_box(info, edit)
            vf.append(f"scale={tw}:{th}:flags=lanczos")
            if burn:
                vf.append(_burn_filter(_srt_file(cues), edit["subs"].get("size")))
            vf += _text_filters(edit, th)
            vf.append("format=rgb24" if fmt == "PNG" else "format=yuv420p")
            g.append(f"{base}{','.join(vf)}[vout]")
        maps += ["-map", "[vout]"]
    if want_a:
        parts = []
        if main_snd:
            g.append(f"[vca]volume={edit['volume']:.2f}[vsnd]")
            parts.append("[vsnd]")
        music = []
        for j, (idx, ai, src, at, spd, vol, c, kind) in enumerate(sounds):
            stream = f"{idx}:{ai}" if ai is not None else f"{idx}:a:0"
            tempo = "".join("," + x for x in _atempo(spd)) if spd != 1.0 else ""
            fades = _clip_afades(c, 0.0, src / spd)
            g.append(f"[{stream}]atrim=duration={src:.3f},asetpts=PTS-STARTPTS{tempo},{AFMT},volume={vol:.2f}{fades},"
                     f"adelay={int(round(at * 1000))}:all=1[m{j}]")
            (music if kind == "music" else parts).append(f"[m{j}]")
        if music and parts and edit.get("duck"):
            # music gets quieter while the video's own sound (people talking) is playing
            vmix = "".join(parts) + (f"amix=inputs={len(parts)}:duration=longest:normalize=0" if len(parts) > 1
                                     else "anull")
            mmix = "".join(music) + (f"amix=inputs={len(music)}:duration=longest:normalize=0" if len(music) > 1
                                     else "anull")
            g.append(f"{vmix},asplit=2[voice][key]")
            g.append(f"{mmix}[mus]")
            g.append("[mus][key]sidechaincompress=threshold=0.02:ratio=6:attack=40:release=600:makeup=1[ducked]")
            parts = ["[voice]", "[ducked]"]
        else:
            parts += music
        mix = "".join(parts) + (f"amix=inputs={len(parts)}:duration=longest:normalize=0," if len(parts) > 1
                                else "anull,")
        tail = [f"apad=whole_dur={out_dur:.3f}", f"atrim=end={out_dur:.3f}"] + _fades(edit, out_dur)
        g.append(mix + ",".join(tail) + "[aout]")
        maps += ["-map", "[aout]"]

    if sub_input is not None:
        maps += ["-map", f"{sub_input}:0", "-c:s", "mov_text" if fmt == "MP4" else "webvtt",
                 "-disposition:s:0", "default"]
        lang = edit["subs"].get("lang")
        if lang:
            maps += ["-metadata:s:s:0", f"language={lang}"]
    cmd = head + inputs + ["-filter_complex", ";".join(g)] + maps
    if fmt == "PREVIEW_V":
        return cmd + ["-f", "rawvideo", "-"], out_dur
    if fmt == "PREVIEW_A":
        return cmd + ["-c:a", "pcm_s16le", "-f", "nut", "-"], out_dur
    if fmt == "PNG":
        return cmd + ["-frames:v", "1", "-update", "1", out], out_dur
    limit = size_limit(edit) if want_v else None
    if limit:  # aim at a bit rate that keeps the file under the size, without going above a normal export's
        sv, sa, _ = size_rates(info, edit)
        tw, th = _target_box(info, edit)
        vr = int(min(sv, _natural_vrate(info, tw, th, fmt) * 1.2))
        peak = 1.25 if fmt == "MP4" else 1.0
        rate = ["-b:v", str(vr), "-maxrate", str(int(vr * peak)), "-bufsize", str(int(vr * 2 * peak))]
    if fmt == "MP4":
        cmd += ["-c:v", "libx264", "-preset", "veryfast"] + (rate if limit else ["-crf", "20"])
        if want_a:
            cmd += ["-c:a", "aac", "-b:a", f"{int(sa / 1000)}k" if limit else "192k"]
        cmd += ["-movflags", "+faststart"]
    elif fmt == "WEBM":
        cmd += ["-c:v", "libvpx-vp9"] + (rate if limit else ["-crf", "32", "-b:v", "0"]) + \
            ["-row-mt", "1", "-deadline", "good", "-cpu-used", "4"]
        if want_a:
            cmd += ["-c:a", "libopus", "-b:a", f"{int(sa / 1000)}k" if limit else "128k"]
    elif fmt == "GIF":
        cmd += ["-loop", "0"]
    elif fmt == "MP3":
        cmd += ["-vn", "-c:a", "libmp3lame", "-b:a", f"{int(edit['quality'].split()[0])}k"]
    return cmd + [out], out_dur


PREVIEW_FPS = 25


def snapshot(info, edit, T, out):
    """Save the picture at timeline time T as a full-size PNG, exactly as the export would show it
    (crop, rotation, look, higher video tracks and burned-in subtitles). Returns an error text or None."""
    e = from_time(edit, T)
    e.update(format="PNG", quality="Same as original")
    cmd, _ = build_command(info, e, out)
    try:
        r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as ex:
        return str(ex)
    if r.returncode or not os.path.exists(out):
        return (r.stderr.decode("utf-8", "replace").strip().splitlines() or ["ffmpeg failed"])[-1]
    return None


# ------------------------------------------------------------------ projects
PROJECT_EXT = ".ytedit"


def save_project(path, info, edit):
    """Write the edit to a small text file that points at the media it uses (the media isn't copied)."""
    import json
    data = {"app": "YT Downloader editor", "version": 1, "media": info["path"], "edit": edit}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def read_project(path):
    """(media path, edit) from a project file. Raises ValueError with a readable reason."""
    import json
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as ex:
        raise ValueError("That project file can't be read.") from ex
    if not isinstance(data, dict) or "media" not in data or not isinstance(data.get("edit"), dict):
        raise ValueError("That isn't an editor project file.")
    edit = data["edit"]
    for key, val in new_edit({"duration": 1.0, "has_video": True}).items():
        edit.setdefault(key, val)  # projects saved by older versions
    return data["media"], edit


def project_files(edit, info):
    """Every other media file the edit uses: {path: "video" or "sound"}."""
    out = {}
    for k in track_keys(edit):
        for c in track(edit, k):
            p = c.get("path")
            if p and p != info["path"]:
                out.setdefault(p, "video" if k[0] == "v" else "sound")
    return out


def drop_missing(edit, missing):
    """Remove clips whose file is gone. Returns how many were removed."""
    n = 0
    for k in track_keys(edit):
        clips = track(edit, k)
        keep = [c for c in clips if c.get("path") not in missing]
        n += len(clips) - len(keep)
        clips[:] = keep
    return n


def preview_size(info, edit, box):
    w, h = _target_box(info, dict(edit, quality="Same as original", format="MP4"))
    fit = min(1.0, box[0] / max(w, 1), box[1] / max(h, 1))
    return max(2, int(w * fit) // 2 * 2), max(2, int(h * fit) // 2 * 2)


def preview_streams(info, edit, T, box):
    """Commands to play the timeline from time T inside the app:
    {"video": (ffmpeg cmd, width, height) or None, "audio": (ffmpeg cmd, ffplay cmd) or None, "length": s}.
    The picture arrives as raw RGB frames at PREVIEW_FPS; the sound plays through ffplay with no window."""
    e = from_time(edit, T)
    if is_empty(e):
        return None
    out = {"video": None, "audio": None, "length": timeline_end(e)}
    if info["has_video"]:
        cmd, _ = build_command(info, e, "-", preview="video", box=box)
        out["video"] = (cmd, *preview_size(info, e, box))
    fp = tool("ffplay")
    if fp and has_sound(info, e):
        cmd, _ = build_command(info, e, "-", preview="audio")
        out["audio"] = (cmd, [fp, "-hide_banner", "-loglevel", "error", "-nodisp", "-autoexit",
                              "-fflags", "nobuffer", "-i", "-"])
    return out


def waveform(path, per_second=50):
    """Loudness peaks of a sound file (0-1), per_second values per second, for drawing."""
    rate = 8000
    cmd = [tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-i", path, "-vn", "-ac", "1",
           "-ar", str(rate), "-f", "s16le", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return []
    import array
    a = array.array("h")
    a.frombytes(r.stdout[: len(r.stdout) // 2 * 2])
    step = rate // per_second
    peaks = [max(max(a[i:i + step], default=0), -min(a[i:i + step], default=0)) / 32768
             for i in range(0, len(a), step)]
    if not peaks:
        return []
    top = sorted(peaks)[int(len(peaks) * 0.98)] or max(peaks) or 1  # ignore the odd click
    return [min(p / top, 1.0) for p in peaks]


# ------------------------------------------------------------------ running an export
def run_export(cmd, out_dur, on_progress, stop_event):
    """Run ffmpeg, calling on_progress(fraction). Raises ExportStopped or RuntimeError."""
    out = cmd[-1]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                            creationflags=NO_WINDOW)
    err_lines = []

    def read_err():
        for raw in proc.stderr:
            err_lines.append(raw.decode("utf-8", "replace").strip())
            del err_lines[:-15]

    threading.Thread(target=read_err, daemon=True).start()
    watcher_done = threading.Event()

    def watch_stop():
        while not watcher_done.wait(0.2):
            if stop_event.is_set() and proc.poll() is None:
                proc.kill()
                return

    threading.Thread(target=watch_stop, daemon=True).start()
    try:
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    us = int(line.split("=", 1)[1])
                except ValueError:
                    continue
                if out_dur > 0:
                    on_progress(min(max(us / 1e6 / out_dur, 0.0), 1.0))
        code = proc.wait()
    finally:
        watcher_done.set()
    if stop_event.is_set():
        _remove(out)
        raise ExportStopped()
    if code != 0 or not os.path.exists(out) or os.path.getsize(out) == 0:
        _remove(out)
        msg = next((l for l in reversed(err_lines) if l), "") or f"ffmpeg stopped with code {code}"
        raise RuntimeError(msg)
    on_progress(1.0)
    return out


def _remove(path):
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
