"""Local-only startup checks. No inference, remote validation or credential repair."""
import asyncio
import json
import os
import subprocess
import time

from backend.agents import point_vision, zhihu_search


def vision_health() -> dict:
    provider = point_vision.point_name_provider()
    issue = None
    if provider == "local":
        # A requested cloud provider without a key falls back to local at runtime.
        requested = os.getenv("POINTATLAS_VISION_PROVIDER", "").strip().lower()
        state = "ready" if point_vision.available() else "degraded"
        if requested in {"qwen", "bailian", "deepseek"}:
            issue = "cloud_missing"
        elif requested and requested != "local":
            issue = "cloud_invalid"
        elif state == "degraded":
            issue = "local_unavailable"
    else:
        try:
            # Validate the same format and workspace as inference, without an HTTP call.
            point_vision._cloud_vision_config(provider)
            state = "configured"
        except (point_vision.PointNameUnavailable, ValueError):
            state, issue = "degraded", "cloud_invalid"
    return {"provider": provider, "vision": state, "vision_issue": issue}


def _cli_status() -> str:
    """The CLI may exit 0 with ok=true even when no credential is configured."""
    try:
        binary = zhihu_search.cli_path()
        if not binary.is_file() or not os.access(binary, os.X_OK):
            return "unavailable"
        # Plain auth status is local. Never use --verify, log output or cache the payload.
        result = subprocess.run(
            [str(binary), "auth", "status"], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=1.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        data = json.loads(result.stdout)
        zhihu_search._check_cli_auth(data)
    except (zhihu_search.SearchUnavailable, OSError):
        return "unavailable"
    except (subprocess.TimeoutExpired, TypeError, ValueError, RuntimeError):
        return "unknown"
    if result.returncode or not isinstance(data, dict) or data.get("ok") is not True:
        return "unknown"
    if data.get("verification") == "invalid":
        return "unavailable"
    env, keychain = data.get("environment_set"), data.get("keychain")
    if env is True or keychain in ("found", "present", "configured", "set"):
        return "configured"
    if env is False and keychain in ("not_found", "unavailable", "not_set", "empty"):
        return "unavailable"
    return "unknown"


class SearchHealth:
    """Coalesce page loads per app and cache only the CLI status, never API availability."""

    def __init__(self):
        self._lock = asyncio.Lock()
        self._expires = 0.0
        self._cached = "unknown"

    async def check(self) -> dict:
        state = "unavailable"
        if zhihu_search.cli_available():
            async with self._lock:
                if time.monotonic() >= self._expires:
                    try:
                        # Bound the full check too, including path lookup and process start.
                        self._cached = await asyncio.wait_for(asyncio.to_thread(_cli_status), 1.5)
                    except TimeoutError:
                        self._cached = "unknown"
                    self._expires = time.monotonic() + (5 if self._cached == "unknown" else 30)
                state = self._cached
        if state == "configured":
            channel = "cli"
        elif zhihu_search.api_available():
            channel, state = "api", "configured"
        else:
            channel = "none"
        return {"zhihu": channel, "zhihu_status": state}
