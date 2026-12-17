"""Launch the independent PointAtlas web demo with one in-memory session worker."""
import argparse
import os
from pathlib import Path

from backend.explore_limits import capacity


# Each of the 50 browsers may open several keep-alive sockets for the UI.
# The app limits uploads and model work separately from transport concurrency.
HTTP_CONCURRENCY = 1024


def http_concurrency():
    return capacity("POINTATLAS_HTTP_CONCURRENCY", HTTP_CONCURRENCY, 2048, minimum=64)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="指间万象 · 知乎探索网页")
    parser.add_argument("--host", default=os.getenv("POINTATLAS_EXPLORE_HOST", "").strip() or "127.0.0.1")
    parser.add_argument("--port", type=int, default=os.getenv("POINTATLAS_EXPLORE_PORT", "18765"))
    parser.add_argument("--proxy-headers", action="store_true", help="接受受信反向代理的转发头")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("端口须在 0 到 65535 之间")
    if not args.proxy_headers:
        value = os.getenv("POINTATLAS_PROXY_HEADERS", "false").strip().lower()
        if value not in ("1", "true", "yes", "on", "0", "false", "no", "off"):
            parser.error("POINTATLAS_PROXY_HEADERS 须为 true 或 false")
        args.proxy_headers = value in ("1", "true", "yes", "on")
    return args


def main(argv=None):
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().with_name(".env"))
    args = parse_args(argv)

    import uvicorn
    from backend.explore_web import app
    uvicorn.run(app, host=args.host, port=args.port,
                proxy_headers=args.proxy_headers, workers=1, limit_concurrency=http_concurrency(), access_log=False)


if __name__ == "__main__":
    main()
