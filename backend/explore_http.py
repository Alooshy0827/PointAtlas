"""HTTP policies for the single-worker public exploration app."""
from collections import OrderedDict, deque
from math import ceil
import re
import time

from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware

from backend.explore_limits import capacity

# Use the ASGI peer address resolved by the configured trusted proxy, never
# an arbitrary forwarding header. Session cleanup and stop must always work.
# Public endpoints use an IP window. Private endpoints keep their original
# limits per live session, plus a larger ceiling for everyone behind one NAT.
_BUCKETS = {
    ("POST", "/api/explore/session"): ("session", 240),
    ("POST", "/api/explore/image"): ("image", 60),
    ("POST", "/api/explore/point"): ("point", 60),
    ("POST", "/api/explore/point/stream"): ("point", 60),
    ("GET", "/api/explore/treasure-map"): ("map", 120),
    ("GET", "/api/explore/inspirations"): ("cards", 120),
    ("POST", "/api/safety/check"): ("safety", 90),
    ("GET", "/api/safety/rules"): ("rules", 90),
}
for endpoint in ("topic/classify", "topic/explain", "journal/related", "treasure-map/discover",
                 "hotspots", "perspective", "quiz", "asr", "speech"):
    _BUCKETS["POST", "/api/explore/" + endpoint] = (endpoint, 180 if endpoint == "speech" else 60)


def _wait(window, limit, now):
    while window and window[0] <= now - 60:
        window.popleft()
    if len(window) < limit:
        return 0
    return max(1, ceil(window[0] + 60 - now))


class RequestBudget:
    def __init__(self, clock=time.monotonic):
        self.windows = OrderedDict()
        self.clock = clock
        self.point_ip_factor = capacity("POINTATLAS_POINT_IP_FACTOR", 6, 12)

    def retry_after(self, request, sessions=None) -> int:
        path = request.url.path
        group = _BUCKETS.get((request.method, path))
        if not group:
            return 0
        category, limit = group
        session = None
        if (sessions is not None and request.method == "POST"
                and path.startswith("/api/explore/") and category != "session"):
            try:
                session = sessions.lookup(request.headers.get("authorization", ""), touch=False)
            except HTTPException as exc:
                if exc.status_code != 401:
                    raise
                # A restart can invalidate a whole venue at once. Allow the
                # client to see 401 and renew, still bounded separately by IP.
                if request.headers.get("authorization", "").lower().startswith("bearer "):
                    limit = 240

        now = self.clock()
        personal = None
        if session is not None:
            # A same-tab reload can carry these counters into a new session.
            # The shared IP ceiling is independent of the bearer and page key.
            personal = session.request_windows.setdefault(category, deque())
            wait = _wait(personal, limit, now)
            if wait:
                return wait
            limit *= self.point_ip_factor if category == "point" else 4
        key = (request.client.host if request.client else "", category, session is not None)
        while self.windows and next(iter(self.windows.values()))[-1] <= now - 60:
            self.windows.popitem(last=False)
        if key not in self.windows and len(self.windows) >= 4096:
            self.windows.popitem(last=False)
        window = self.windows.setdefault(key, deque())
        wait = _wait(window, limit, now)
        if wait:
            return wait
        # No await between checking both scopes and committing either charge.
        self.windows.move_to_end(key)
        window.append(now)
        if personal is not None:
            personal.append(now)
        return 0


class PublicCompression:
    """Compress text files without buffering event streams or gzip-ing private responses."""
    def __init__(self, app):
        self.app = app
        self.compress = GZipMiddleware(app, minimum_size=1024, compresslevel=5)

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if (scope["type"] == "http" and scope["method"] == "GET"
                and (path in ("/", "/explore-page", "/home/", "/home/index.html") or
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
