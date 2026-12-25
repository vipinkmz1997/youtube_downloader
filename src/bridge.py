"""The door the browser extension knocks on: a tiny server that only this PC can reach.

Web pages cannot use it. A browser always labels a page's request with the page's own address
(the Origin header, which a page cannot fake), and only requests coming from an extension are accepted.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

PORT = 47823
EXTENSION_ORIGINS = ("chrome-extension://", "moz-extension://")
MAX_BODY = 64 * 1024


def parse_request(data):
    """The fields the app uses, checked. Raises ValueError for anything unexpected."""
    if not isinstance(data, dict) or data.get("type") not in ("video", "file"):
        raise ValueError("Unknown request")
    url = data.get("url")
    if not isinstance(url, str) or len(url) > 8000 or urlparse(url).scheme not in ("http", "https"):
        raise ValueError("Not a web link")

    def text(key, limit):
        value = data.get(key)
        return value[:limit].replace("\r", " ").replace("\n", " ") if isinstance(value, str) else ""

    return {"type": data["type"], "url": url, "title": text("title", 300), "referrer": text("referrer", 4000),
            "filename": text("filename", 300), "agent": text("agent", 400)}


def start(on_request, port=PORT, accepts=lambda request: True):
    """Serve in the background. Returns the server (call .shutdown()), or None if the port is taken."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _allowed(self):
            origin = self.headers.get("Origin", "")
            return origin.startswith(EXTENSION_ORIGINS) and self.headers.get("Host") == f"127.0.0.1:{port}"

        def _reply(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            if self._allowed():
                self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Clipcub")
                self.send_header("Access-Control-Allow-Methods", "POST")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):
            self._reply(200 if self._allowed() else 403, {})

        def do_POST(self):
            if not (self._allowed() and self.headers.get("X-Clipcub") == "1" and self.path in ("/add", "/ping")):
                self._reply(403, {})
                return
            if self.path == "/ping":
                self._reply(200, {"app": "Clipcub"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= MAX_BODY:
                    raise ValueError("Bad size")
                request = parse_request(json.loads(self.rfile.read(length)))
            except (ValueError, TypeError):
                self._reply(400, {})
                return
            if not accepts(request):  # the browser keeps the download
                self._reply(409, {})
                return
            on_request(request)
            self._reply(200, {"ok": True})

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = False  # on Windows, reuse would let two programs share the port

    try:
        server = Server(("127.0.0.1", port), Handler)
    except OSError:
        return None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
