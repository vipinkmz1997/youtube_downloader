"""Download an ordinary file over several connections at once, with pause and resume.

Servers that allow "range" requests are asked for separate pieces in parallel; others get one connection.
Unfinished files are kept as <name>.ccpart, with the progress of each piece in <name>.ccpart.json.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Clipcub"
CHUNK = 64 * 1024
MIN_PIECE = 1024 * 1024  # files are not split into pieces smaller than this


class Stopped(Exception):
    """Paused or cancelled by the user."""


def check_url(url):
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        raise ValueError("Only web links (http or https) can be downloaded.")


def _open(url, headers, start=None, end=None):
    check_url(url)
    h = {"User-Agent": AGENT, "Accept-Encoding": "identity", **headers}
    if start is not None:
        h["Range"] = f"bytes={start}-{'' if end is None else end}"
    return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30)


def safe_name(name):
    """A file name that Windows accepts and that cannot leave the download folder."""
    name = re.split(r"[\\/]", name or "")[-1]
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name).strip(" .")
    if re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", name):
        name = "_" + name
    stem, ext = os.path.splitext(name)
    return (stem[:150] + ext[:20]) or "download"


def _name_from(response, url):
    cd = response.headers.get("Content-Disposition") or ""
    m = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", cd, re.I)
    if m:
        return urllib.parse.unquote(m.group(1).strip().strip('"'))
    m = re.search(r'filename="?([^";]+)', cd, re.I)
    if m:
        return m.group(1)
    return urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(response.geturl() or url).path))


def inspect(url, headers):
    """(size or None, whether pieces can be requested, file name suggested by the server)."""
    try:
        r = _open(url, headers, 0, 0)
    except urllib.error.HTTPError as e:
        if e.code != 416:  # an empty file cannot satisfy any range
            raise
        r = _open(url, headers)
    with r:
        total = re.search(r"/(\d+)$", r.headers.get("Content-Range") or "")
        if r.status == 206 and total:
            return int(total.group(1)), True, _name_from(r, url)
        length = r.headers.get("Content-Length")
        return (int(length) if length else None), False, _name_from(r, url)


def can_fetch(url, headers):
    """Whether the app gets the file itself. A link that needs the browser's sign-in gives an error or a web page."""
    try:
        with _open(url, headers, 0, 0) as r:
            return r.headers.get_content_type() != "text/html"
    except Exception:  # noqa: BLE001
        return False


def unique_path(folder, name):
    stem, ext = os.path.splitext(name)
    path, n = os.path.join(folder, name), 2
    while os.path.exists(path) or os.path.exists(path + ".ccpart"):
        path = os.path.join(folder, f"{stem} ({n}){ext}")
        n += 1
    return path


def remove_partial(path):
    for p in (path + ".ccpart", path + ".ccpart.json"):
        try:
            os.remove(p)
        except OSError:
            pass


def download(url, path, size, ranged, connections, headers, stop, progress):
    """Save url to path. progress(done_bytes) is called as data arrives; stop() True raises Stopped."""
    part, state_file = path + ".ccpart", path + ".ccpart.json"
    ranged = ranged and bool(size)
    pieces = None
    if ranged:
        try:  # continue an unfinished download of the same file
            with open(state_file, encoding="utf-8") as f:
                saved = json.load(f)
            if saved["size"] == size and os.path.getsize(part) == size:
                pieces = saved["pieces"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if pieces is None:
        n = max(1, min(connections, size // MIN_PIECE)) if ranged else 1
        step = (size or 0) // n
        pieces = [[i * step, size - 1 if i == n - 1 else (i + 1) * step - 1, 0] for i in range(n)] \
            if ranged else [[0, None, 0]]  # [first byte, last byte, bytes done]
        with open(part, "wb") as f:
            if ranged:
                f.truncate(size)

    lock, errors, quit_all = threading.Lock(), [], threading.Event()

    def work(piece):
        fails = 0
        while not quit_all.is_set():
            start, end, done = piece
            if end is not None and start + done > end:
                return
            try:
                response = _open(url, headers, start + done if ranged else None, end if ranged else None)
                with response as r, open(part, "r+b") as f:
                    if ranged and r.status != 206:
                        raise OSError("The server stopped accepting pieces.")
                    f.seek(start + done)
                    while not quit_all.is_set():
                        data = r.read(CHUNK)
                        if not data:
                            break
                        if end is not None:
                            data = data[:end - start - piece[2] + 1]
                        f.write(data)
                        with lock:
                            piece[2] += len(data)
                            total = sum(p[2] for p in pieces)
                        progress(total)
                        if end is not None and start + piece[2] > end:
                            return
                if end is None:  # one connection, length unknown or given by the server
                    if size and piece[2] < size:
                        raise OSError("The connection ended early.")
                    return
                if start + piece[2] <= end:
                    raise OSError("The connection ended early.")
            except Exception as e:  # noqa: BLE001 - retry, then report
                if quit_all.is_set():
                    return
                fails = fails + 1 if piece[2] == done else 1
                if not ranged or fails > 4:
                    errors.append(e)
                    quit_all.set()
                    return
                quit_all.wait(fails)

    def save_state():
        if ranged:
            with lock:
                snapshot = json.dumps({"size": size, "pieces": pieces})
            with open(state_file, "w", encoding="utf-8") as f:
                f.write(snapshot)

    threads = [threading.Thread(target=work, args=(p,), daemon=True) for p in pieces]
    for t in threads:
        t.start()
    stopped, saved_at = False, time.monotonic()
    while any(t.is_alive() for t in threads):
        if stop():
            stopped = True
            quit_all.set()
        time.sleep(0.1)
        if time.monotonic() - saved_at > 2:
            save_state()
            saved_at = time.monotonic()
    save_state()
    if stopped or stop():
        raise Stopped()
    if errors:
        raise errors[0]
    os.replace(part, path)
    remove_partial(path)
    return path
