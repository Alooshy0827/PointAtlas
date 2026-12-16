"""HTTP policies for the single-worker public exploration app."""
from collections import OrderedDict, deque
from ipaddress import ip_address, IPv6Address, IPv6Network
from math import ceil
import re
import time

from fastapi import HTTPException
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


def client_network(request) -> str:
    """Use only the peer supplied by ASGI. Group IPv6 privacy addresses by /64."""
    host = request.client.host if request.client else ""
    if not isinstance(host, str):
        return ""
    try:
        address = ip_address(host)
    except ValueError:
        return host
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(IPv6Network((address, 64), strict=False))
    return str(address)


def _too_busy(seconds=1):
    return HTTPException(429, "请求有点多，请稍后再试。",
                         headers={"Retry-After": str(max(1, ceil(seconds)))})


class WorkBudget:
    """Single-worker, rolling limits shared by all authenticated expensive operations.

    Check every scope before reserving any units. Session entries disappear on
    release, but the network and application charges survive token rotation.
    Only admitted units create timestamps, bounding the sum of network queues.
    """
    def __init__(self, clock=time.monotonic, *, per_session=120, per_network=240, total=1200,
                 point_limit=32, network_points=12):
        self.clock = clock
        self.per_session = per_session
        self.per_network = per_network
        self.total = total
        self.point_limit = point_limit
        self.network_points = network_points
        self.points = {}
        self.networks = OrderedDict()
        self.all_work = deque()

    def charge(self, session, units=1, *, point=False):
        if units <= 0:
            return
        peer = session.network
        if point and (len(self.points) >= self.point_limit or
                      sum(owner == peer for owner in self.points.values()) >= self.network_points):
            raise _too_busy()
        now = self.clock()
        while self.networks and next(iter(self.networks.values()))[-1] <= now - 60:
            self.networks.popitem(last=False)
        network = self.networks.get(peer)
        if network is None:
            network = deque()
        windows = ((session.usage, self.per_session), (network, self.per_network), (self.all_work, self.total))
        wait = 0
        for window, limit in windows:
            while window and window[0] <= now - 60:
                window.popleft()
            excess = len(window) + units - limit
            if excess > 0:
                wait = max(wait, window[excess - 1] + 60 - now if units <= limit else 60)
        if wait:
            raise _too_busy(wait)
        for window, _ in windows:
            window.extend([now] * units)
        self.networks[peer] = network
        self.networks.move_to_end(peer)

    def track_point(self, session, task):
        # SSE headers can be sent long before the actual model call finishes.
        self.points[task] = session.network
        task.add_done_callback(self.points.pop)


class RequestBudget:
    def __init__(self):
        self.windows = OrderedDict()

    def retry_after(self, request) -> int:
        group = _BUCKETS.get((request.method, request.url.path))
        if not group:
            return 0
        category, limit = group
        key = (client_network(request), category)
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
    if response.status_code == 429:
        response.headers.setdefault("Retry-After", "1")
    response.headers["Cache-Control"] = cache
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = _CSP
