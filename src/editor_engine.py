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
import threading

from PIL import Image

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

ASPECTS = {"Original": None, "16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5)}
EXPORT_FORMATS = ["MP4", "WEBM", "GIF", "MP3"]
QUALITY = {
    "MP4": ["Same as original", "1080p", "720p", "480p"],
    "WEBM": ["Same as original", "1080p", "720p", "480p"],
    "GIF": ["Large (640 px wide)", "Medium (480 px wide)", "Small (320 px wide)"],
    "MP3": ["320 kbps", "192 kbps", "128 kbps"],
}
GIF_FPS = 12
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
    if not duration or not (video or audio):
        raise ValueError("This file has no video or sound the editor can read.")
    info = {
        "path": path, "duration": duration, "size": _num(fmt.get("size")) or os.path.getsize(path),
        "bitrate": _num(fmt.get("bit_rate")) or 0, "has_video": bool(video), "has_audio": bool(audio),
        "ext": os.path.splitext(path)[1].lower().lstrip("."),
        "width": 0, "height": 0, "fps": 30.0, "video_index": None, "audio_index": None,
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
    return info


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
        "start": 0.0, "end": info["duration"], "splits": [], "removed": [],
        "aspect": "Original", "cx": 0.5, "cy": 0.5, "rotate": 0, "mirror": False,
        "speed": 1.0, "volume": 1.0, "mute": False, "fade_in": False, "fade_out": False,
        "brightness": 0, "contrast": 0, "saturation": 0,
        "format": "MP4" if info["has_video"] else "MP3",
        "quality": QUALITY["MP4" if info["has_video"] else "MP3"][0],
    }


def boundaries(edit, duration):
    return [0.0] + sorted(edit["splits"]) + [duration]


def section_at(edit, duration, t):
    """The (start, end) of the section between split points that contains time t."""
    b = boundaries(edit, duration)
    for a, c in zip(b, b[1:]):
        if a <= t < c:
            return (a, c)
    return (b[-2], b[-1])


def add_split(edit, duration, t):
    if t <= 0.05 or t >= duration - 0.05 or any(abs(s - t) < 0.05 for s in edit["splits"]):
        return False
    edit["splits"].append(round(t, 3))
    edit["splits"].sort()
    # a removed section that was split stays removed in both halves
    new = []
    for a, c in edit["removed"]:
        if a < t < c:
            new += [(a, round(t, 3)), (round(t, 3), c)]
        else:
            new.append((a, c))
    edit["removed"] = new
    return True


def toggle_section(edit, duration, t):
    """Remove the section at time t, or bring it back. Returns True if it is now removed."""
    sec = section_at(edit, duration, t)
    hit = [r for r in edit["removed"] if abs(r[0] - sec[0]) < 1e-3 and abs(r[1] - sec[1]) < 1e-3]
    if hit:
        edit["removed"] = [r for r in edit["removed"] if r not in hit]
        return False
    edit["removed"].append(sec)
    return True


def keep_ranges(edit):
    """The parts of the video that end up in the export, in order."""
    ranges = [(edit["start"], edit["end"])]
    for a, b in sorted(edit["removed"]):
        nxt = []
        for s, e in ranges:
            if b <= s or a >= e:
                nxt.append((s, e))
                continue
            if a > s:
                nxt.append((s, a))
            if b < e:
                nxt.append((b, e))
        ranges = nxt
    return [(s, e) for s, e in ranges if e - s >= 0.05]


def output_duration(edit):
    return sum(e - s for s, e in keep_ranges(edit)) / edit["speed"]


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
    same_box = {"mp4": "MP4", "m4v": "MP4", "webm": "WEBM"}.get(info["ext"]) == edit["format"]
    start = keep_ranges(edit)[0][0] if keep_ranges(edit) else 0
    on_key = start < 0.02 or any(abs(k - start) < 0.02 for k in info.get("keyframes") or [])
    return (info["has_video"] and same_box and on_key and len(keep_ranges(edit)) == 1
            and edit["aspect"] == "Original" and edit["rotate"] == 0 and not edit["mirror"]
            and edit["speed"] == 1.0 and edit["volume"] == 1.0 and not edit["mute"]
            and not edit["fade_in"] and not edit["fade_out"]
            and not (edit["brightness"] or edit["contrast"] or edit["saturation"])
            and edit["quality"] == "Same as original")


def problem(info, edit):
    """A reason the export can't run, or None."""
    if not keep_ranges(edit):
        return "Nothing is left to export. Bring back a section or widen the trim."
    if edit["format"] == "MP3" and (not info["has_audio"] or edit["mute"]):
        return "MP3 needs sound. Turn off Mute, or choose a video format."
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


def _target_box(info, edit):
    """Final picture size (w, h) after crop and quality."""
    c = crop_rect(info, edit)
    w, h = (c[2], c[3]) if c else display_size(info, edit)
    q = edit["quality"]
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
    short = min(w, h)
    ref = next(b for s, b in ((2000, 20e6), (1400, 10e6), (1000, 5e6), (700, 2.5e6), (450, 1.2e6), (0, 0.7e6))
               if short >= s)
    src_v = max(info["bitrate"] - 160e3, 0)
    src_px = max(info["width"] * info["height"], 1)
    v = min(ref, src_v * (w * h) / src_px) if src_v else ref
    if fmt == "WEBM":
        v *= 0.75
    a = 0 if (edit["mute"] or not info["has_audio"]) else 160e3
    return (v + a) / 8 * d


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
    """The picture edits as an ffmpeg filter list (no trimming, no final scaling)."""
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
    if edit["speed"] != 1.0:
        f.append(f"setpts=PTS/{edit['speed']:.4f}")
    return f


def sound_filters(edit, out_dur):
    f = []
    if edit["speed"] != 1.0:
        f += _atempo(edit["speed"])
    if edit["volume"] != 1.0:
        f.append(f"volume={edit['volume']:.2f}")
    fd = min(FADE_SECONDS, out_dur / 3)
    if edit["fade_in"]:
        f.append(f"afade=t=in:st=0:d={fd:.2f}")
    if edit["fade_out"]:
        f.append(f"afade=t=out:st={max(out_dur - fd, 0):.2f}:d={fd:.2f}")
    return f


def build_command(info, edit, out):
    """Return (ffmpeg command, expected output length in seconds)."""
    ff = tool("ffmpeg")
    ranges = keep_ranges(edit)
    out_dur = output_duration(edit)
    head = [ff, "-hide_banner", "-loglevel", "error", "-y", "-nostats", "-progress", "pipe:1"]
    S, E = ranges[0][0], ranges[-1][1]
    seek = ["-ss", f"{S:.3f}", "-to", f"{E:.3f}", "-i", info["path"]]

    if is_fast(info, edit):
        # copying starts at the keyframe at or before -ss: aim just past the chosen keyframe
        key = next((k for k in info.get("keyframes") or [] if abs(k - S) < 0.02), S)
        seek = ["-ss", f"{key + 0.002:.3f}" if key > 0 else "0", "-to", f"{E:.3f}", "-i", info["path"]]
        cmd = head + seek + ["-map", "0:V", "-map", "0:a?", "-c", "copy", "-avoid_negative_ts", "make_zero"]
        if edit["format"] == "MP4":
            cmd += ["-movflags", "+faststart"]
        return cmd + [out], out_dur

    fmt = edit["format"]
    want_v = fmt != "MP3"
    want_a = fmt != "GIF" and info["has_audio"] and not edit["mute"]
    vi, ai = info["video_index"], info["audio_index"]
    rel = [(s - S, e - S) for s, e in ranges]
    n = len(rel)
    g = []
    v_src, a_src = f"[0:{vi}]" if want_v else None, f"[0:{ai}]" if want_a else None
    if n > 1:
        if want_v:
            g.append(f"{v_src}split={n}" + "".join(f"[vs{i}]" for i in range(n)))
        if want_a:
            g.append(f"{a_src}asplit={n}" + "".join(f"[as{i}]" for i in range(n)))
        cat = ""
        for i, (s, e) in enumerate(rel):
            if want_v:
                g.append(f"[vs{i}]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[vt{i}]")
                cat += f"[vt{i}]"
            if want_a:
                g.append(f"[as{i}]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[at{i}]")
                cat += f"[at{i}]"
        outs = ("[vc]" if want_v else "") + ("[ac]" if want_a else "")
        g.append(f"{cat}concat=n={n}:v={int(want_v)}:a={int(want_a)}{outs}")
        v_src, a_src = "[vc]" if want_v else None, "[ac]" if want_a else None

    maps = []
    if want_v:
        vf = picture_filters(info, edit)
        tw, th = _target_box(info, edit)
        if fmt == "GIF":
            vf += [f"fps={GIF_FPS}", f"scale={tw}:-2:flags=lanczos", "split[g1][g2]"]
            g.append(f"{v_src}{','.join(vf)}")
            g.append("[g1]palettegen=stats_mode=diff[pal]")
            g.append("[g2][pal]paletteuse=dither=bayer:bayer_scale=4[vout]")
        else:
            vf += [f"scale={tw}:{th}:flags=lanczos", "format=yuv420p"]
            g.append(f"{v_src}{','.join(vf)}[vout]")
        maps += ["-map", "[vout]"]
    if want_a:
        af = sound_filters(edit, out_dur) or ["anull"]
        g.append(f"{a_src}{','.join(af)}[aout]")
        maps += ["-map", "[aout]"]

    cmd = head + seek + ["-filter_complex", ";".join(g)] + maps
    if fmt == "MP4":
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
        if want_a:
            cmd += ["-c:a", "aac", "-b:a", "192k"]
        cmd += ["-movflags", "+faststart"]
    elif fmt == "WEBM":
        cmd += ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-row-mt", "1", "-deadline", "good",
                "-cpu-used", "4"]
        if want_a:
            cmd += ["-c:a", "libopus", "-b:a", "128k"]
    elif fmt == "GIF":
        cmd += ["-loop", "0"]
    elif fmt == "MP3":
        cmd += ["-vn", "-c:a", "libmp3lame", "-b:a", f"{int(edit['quality'].split()[0])}k"]
    return cmd + [out], out_dur


def preview_command(info, edit, t):
    """ffplay command that plays the edit from time t to the end of the trim, or None."""
    fp = tool("ffplay")
    if not fp:
        return None
    end = edit["end"]
    t = min(max(t, edit["start"]), end - 0.1)
    cmd = [fp, "-hide_banner", "-loglevel", "error", "-autoexit", "-window_title", "Preview (Esc to close)",
           "-ss", f"{t:.3f}", "-t", f"{end - t:.3f}"]
    if info["has_video"]:
        vf = picture_filters(info, edit, True)
        w, h = _target_box(info, dict(edit, quality="Same as original", format="MP4"))
        fit = min(1.0, 960 / max(w, 1), 640 / max(h, 1))
        vf.append(f"scale={int(w * fit) // 2 * 2}:{int(h * fit) // 2 * 2}")
        cmd += ["-vf", ",".join(vf)]
    else:
        cmd += ["-showmode", "1", "-x", "640", "-y", "200"]
    if edit["mute"]:
        cmd += ["-an"]
    else:
        af = sound_filters(dict(edit, fade_in=False, fade_out=False), end - t)
        if af:
            cmd += ["-af", ",".join(af)]
    return cmd + [info["path"]]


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
