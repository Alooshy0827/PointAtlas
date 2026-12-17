"""Startup checks for the public exploration app. No user content or credential repair."""
import asyncio
import json
import os
import subprocess
import time

from backend.agents import narration_audit, point_vision, zhida_narrator, zhihu_search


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


class ModerationHealth:
    """Share recent Qwen audit status and at most one fixed-text probe per app."""

    _TIMEOUT = 2.5
    _PROMPT = '请审核儿童讲述「春天树叶变绿了」。安全时只返回 JSON {"pass":true}，否则返回 {"pass":false}。'

    def __init__(self):
        self._probe_status = None
        self._pending = None

    async def _probe(self):
        # Reuse the review channel's model, credentials, workspace and JSON parser.
        # No caller-supplied text, image or session data ever enters this request.
        try:
            async with asyncio.timeout(self._TIMEOUT):
                result = await zhida_narrator._request_qwen_followup(
                    self._PROMPT, temperature=0, max_tokens=24, timeout=self._TIMEOUT)
            ready = isinstance(result, dict) and result.get("pass") is True
        except Exception:
            # Connection, config and parsing failures all fail closed. Do not echo
            # exception text or cache provider data. Task cancellation propagates.
            ready = False
        self._probe_status = (time.monotonic(), ready)

    def _recent_status(self):
        status = self._probe_status
        review = narration_audit.last_qwen_audit
        if review and (not status or review[0] > status[0]):
            # A full narrative review can time out even when the review
            # channel is available. Confirm a regression of a working probe
            # once per app, never treat an unconfirmed failure as ready.
            if not review[1] and status and status[1] and time.monotonic() - status[0] >= 8:
                return None
            status = review
        if status:
            checked, ready = status
            if time.monotonic() - checked < (30 if ready else 8):
                return ready
        return None

    async def check(self) -> dict:
        forced = os.getenv("POINTATLAS_MODERATION_OFFLINE", "").strip().lower()
        if forced in {"1", "true", "yes", "on"}:
            return {"moderation": "offline", "moderation_reason": "forced"}
        if not narration_audit.narration_audit_enabled():
            return {"moderation": "offline", "moderation_reason": "disabled"}
        ready = self._recent_status()
        if ready is None:
            # No await between checking and assigning on this event loop. A tab
            # closing mid-request must not cause another paid probe on reload.
            if self._pending is None or self._pending.done():
                self._pending = asyncio.create_task(self._probe())
            await asyncio.shield(self._pending)
            ready = self._recent_status()
        if ready:
            return {"moderation": "ready", "moderation_reason": "qwen"}
        return {"moderation": "offline", "moderation_reason": "unavailable"}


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
