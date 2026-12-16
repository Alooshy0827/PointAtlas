"""HTTP policies for the single-worker public exploration app."""
from collections import OrderedDict, deque
from math import ceil
import re
import time

from starlette.middleware.gzip import GZipMiddleware

# Use the ASGI peer address resolved by the configured trusted proxy, never
# an arbitrary forwarding header. Session cleanup and stop must always work.
_BUCKETS = {
    ("POST", "/api/explore/session"): ("session", 90),
    ("POST", "/api/explore/image"): ("image", 60),
    ("POST", "/api/explore/point"): ("point", 60),
    ("POST", "/api/explore/point/stream"): ("point", 60),
    ("GET", "/api/explore/treasure-map"): ("map", 60),
    ("GET", "/api/explore/inspirations"): ("cards", 90),
    ("POST", "/api/safety/check"): ("safety", 90),
    ("GET", "/api/safety/rules"): ("rules", 90),
}
for endpoint in ("topic/classify", "journal/related", "treasure-map/discover",
                 "hotspots", "perspective", "quiz", "asr", "speech"):
    _BUCKETS["POST", "/api/explore/" + endpoint] = (endpoint, 180 if endpoint == "speech" else 60)


class RequestBudget:
    def __init__(self):
        self.windows = OrderedDict()

    def retry_after(self, request) -> int:
        group = _BUCKETS.get((request.method, request.url.path))
        if not group:
            return 0
        category, limit = group
        key = (request.client.host if request.client else "", category)
        now = time.monotonic()
        # Inactive peers and expired timestamps cannot grow this table forever.
        while self.windows and next(iter(self.windows.values()))[-1] <= now - 60:
            self.windows.popitem(last=False)
        if key not in self.windows and len(self.windows) >= 4096:
            self.windows.popitem(last=False)
        window = self.windows.setdefault(key, deque())
        while window and window[0] <= now - 60:
            window.popleft()
        if len(window) >= limit:
            return max(1, ceil(window[0] + 60 - now))
        self.windows.move_to_end(key)
        window.append(now)
        return 0


class PublicCompression:
    """Compress text files without buffering event streams or gzip-ing private responses."""
    def __init__(self, app):
        self.app = app
        self.compress = GZipMiddleware(app, minimum_size=1024, compresslevel=5)

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if (scope["type"] == "http" and scope["method"] == "GET"
                and (path in ("/", "/home/", "/home/index.html") or
                     (path.startswith(("/assets/", "/home/assets/"))
                      and path.endswith((".css", ".js", ".mjs", ".json", ".svg", ".ttf", ".txt"))))
                and not any(k == b"range" for k, _ in scope["headers"])):
            return await self.compress(scope, receive, send)
        return await self.app(scope, receive, send)


_HASHED = re.compile(r"/home/assets/[^/]+-[A-Za-z0-9_-]{8}\.(?:js|css|woff2?|ttf|png|svg|webp)$")
_CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob: https:; media-src 'self' blob:; worker-src 'self' blob:; "
        "connect-src 'self' blob:; object-src 'none'; base-uri 'self'; form-action 'self'")


def response_policy(request, response):
    path = request.url.path
    cache = "no-store"
    if (request.method in ("GET", "HEAD") and response.status_code in (200, 206, 304)
            and path.startswith(("/assets/", "/home/assets/"))):
        # Names without a build hash are updated in place. Keep ETag validation.
        cache = ("public, max-age=31536000, immutable" if _HASHED.fullmatch(path)
                 else "public, max-age=0, must-revalidate")
    response.headers["Cache-Control"] = cache
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = _CSP
