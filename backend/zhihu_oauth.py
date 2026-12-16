"""Zhihu Hackathon OAuth 2.0 integration (Authorization Code Flow + profile + optional read-only favorites).

Follows the official Zhihu Hackathon OAuth specification:
- Authorize URL: GET https://openapi.zhihu.com/authorize?redirect_uri=...&app_id=...&response_type=code
- Callback parameter: `authorization_code` (primary, per live protocol) or `code` (fallback)
- Token exchange: POST https://openapi.zhihu.com/access_token (application/x-www-form-urlencoded)
- User profile: GET https://openapi.zhihu.com/user (Authorization: Bearer <access_token>)
- Optional user data: GET https://developer.zhihu.com/api/v1/user/favorites/recent
  (Authorization: Bearer <access_secret>, X-OAuth-Token: <access_token>, X-Request-Timestamp)

Security invariants:
- `app_key`, `access_secret`, and user `access_token` remain strictly server-side.
- Browser holds only an opaque random HttpOnly session cookie (`pa_zhihu_sid`).
- 64-bit `uid` is preserved losslessly as a string for JS clients.
- On expiry, logout, or auth failure, stop reading immediately (never fall back to Access Secret account).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import os
import secrets
import time
from urllib.parse import urlencode

import httpx

from backend.agents.zhihu_credentials import current as current_access_secret

AUTHORIZE_URL = "https://openapi.zhihu.com/authorize"
TOKEN_URL = "https://openapi.zhihu.com/access_token"
USER_PROFILE_URL = "https://openapi.zhihu.com/user"
USER_FAVORITES_URL = "https://developer.zhihu.com/api/v1/user/favorites/recent"

SESSION_COOKIE = "pa_zhihu_sid"
PENDING_COOKIE = "pa_zhihu_oauth_pending"
PENDING_TTL_SECONDS = 600
DEFAULT_TOKEN_TTL_SECONDS = 3600
MAX_OAUTH_SESSIONS = 256


@dataclass(frozen=True)
class OAuthConfig:
    app_id: str
    app_key: str
    redirect_uri: str
    access_secret: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.app_id and self.app_key and self.redirect_uri)


def load_oauth_config() -> OAuthConfig:
    return OAuthConfig(
        app_id=os.getenv("ZHIHU_OAUTH_APP_ID", "").strip(),
        app_key=os.getenv("ZHIHU_OAUTH_APP_KEY", "").strip(),
        redirect_uri=os.getenv("ZHIHU_OAUTH_REDIRECT_URI", "").strip(),
        access_secret=current_access_secret(),
    )


def build_authorize_url(config: OAuthConfig, state: str = "") -> str:
    params = [
        ("redirect_uri", config.redirect_uri),
        ("app_id", config.app_id),
        ("response_type", "code"),
    ]
    if state:
        params.append(("state", state))
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def _extract_payload(body: object) -> dict | None:
    """Handle both direct JSON object and Zhihu's `{code: 20000, data: {...}}` envelope."""
    if not isinstance(body, dict):
        return None
    if isinstance(body.get("data"), dict):
        code = body.get("code")
        if code not in (None, 0, 200, 20000):
            return None
        return body["data"]
    code = body.get("code")
    if code not in (None, 0, 200, 20000):
        return None
    return body


def _parse_user_profile(body: object) -> dict | None:
    data = _extract_payload(body)
    if not isinstance(data, dict):
        return None
    raw_uid = data.get("uid")
    uid = "" if raw_uid is None or isinstance(raw_uid, bool) else str(raw_uid).strip()
    hash_id = str(data.get("hash_id") or "").strip()
    if not uid and not hash_id:
        return None
    fullname = str(data.get("fullname") or data.get("name") or "").strip() or "知乎用户"
    avatar = str(data.get("avatar_path") or data.get("avatar_url") or "").strip()
    if avatar and not avatar.startswith(("https://", "http://")):
        avatar = ""
    headline = str(data.get("headline") or "").strip()[:80]
    url = str(data.get("url") or "").strip()
    if url and not url.startswith("https://"):
        url = ""
    return {
        "uid": uid,
        "hash_id": hash_id,
        "fullname": fullname[:40],
        "headline": headline,
        "avatar_path": avatar,
        "url": url,
    }


async def exchange_code_for_token(config: OAuthConfig, code: str) -> tuple[str, int]:
    """Exchange callback authorization_code for user OAuth access_token."""
    form = {
        "app_id": config.app_id,
        "app_key": config.app_key,
        "grant_type": "authorization_code",
        "redirect_uri": config.redirect_uri,
        "code": code,
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=4), trust_env=False) as client:
        response = await client.post(
            TOKEN_URL,
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    if response.status_code != 200:
        raise ValueError(f"token_http_{response.status_code}")
    payload = _extract_payload(response.json())
    if not isinstance(payload, dict):
        raise ValueError("token_invalid_payload")
    token = str(payload.get("access_token") or "").strip()
    if not token:
        raise ValueError("token_missing")
    try:
        expires_in = int(payload.get("expires_in") or DEFAULT_TOKEN_TTL_SECONDS)
    except (TypeError, ValueError):
        expires_in = DEFAULT_TOKEN_TTL_SECONDS
    expires_in = max(60, min(expires_in, 7 * 24 * 3600))
    return token, expires_in


async def fetch_user_profile(access_token: str) -> dict:
    """Fetch authorized user's basic profile using OAuth access_token only."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=4), trust_env=False) as client:
        response = await client.get(
            USER_PROFILE_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if response.status_code != 200:
        raise ValueError(f"profile_http_{response.status_code}")
    user = _parse_user_profile(response.json())
    if not user:
        raise ValueError("profile_invalid")
    return user


async def fetch_user_recent_favorites(config: OAuthConfig, access_token: str, limit: int = 3) -> list[dict]:
    """Optionally read recent public favorites for the authorized user (never falls back to Access Secret user)."""
    if not config.access_secret or not access_token:
        return []
    headers = {
        "Authorization": f"Bearer {config.access_secret}",
        "X-OAuth-Token": access_token,
        "X-Request-Timestamp": str(int(time.time())),
        "Content-Type": "application/json",
    }
    try:
        # Optional favorites must not hold the profile request open on a slow connection.
        async with asyncio.timeout(3), httpx.AsyncClient(timeout=3, trust_env=False) as client:
            response = await client.get(USER_FAVORITES_URL, params={"Limit": str(limit)}, headers=headers)
        if response.status_code != 200:
            return []
        body = response.json()
        data = body.get("Data") if isinstance(body, dict) and isinstance(body.get("Data"), dict) else _extract_payload(body)
        if not isinstance(data, dict):
            return []
        raw_items = data.get("Items") or data.get("items") or []
        out: list[dict] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            title = str(item.get("Title") or item.get("title") or "").strip()
            url = str(item.get("Url") or item.get("url") or "").strip()
            if title and url.startswith("https://"):
                out.append({"title": title[:60], "url": url})
            if len(out) >= limit:
                break
        return out
    except (httpx.HTTPError, TimeoutError, ValueError):
        return []


@dataclass
class OAuthSession:
    access_token: str
    expires_at: float
    user: dict
    favorites: list[dict] = field(default_factory=list)
    favorites_until: float = 0
    favorites_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)


class ZhihuOAuthStore:
    """In-memory server-side store for OAuth login intents and user sessions."""

    def __init__(self, clock=time.monotonic, limit: int = MAX_OAUTH_SESSIONS):
        self.clock = clock
        self.limit = limit
        self._pending: dict[str, float] = {}
        self._sessions: dict[str, OAuthSession] = {}

    def _prune(self):
        now = self.clock()
        for key, exp in list(self._pending.items()):
            if exp <= now:
                self._pending.pop(key, None)
        for key, entry in list(self._sessions.items()):
            if entry.expires_at <= now:
                self._sessions.pop(key, None)

    def create_pending(self) -> str:
        self._prune()
        if len(self._pending) >= self.limit:
            self._pending.pop(next(iter(self._pending)), None)
        state = secrets.token_urlsafe(24)
        self._pending[state] = self.clock() + PENDING_TTL_SECONDS
        return state

    def consume_pending(self, cookie_state: str, query_state: str = "") -> bool:
        """Verify login intent cookie (and query state when Zhihu echoes it)."""
        self._prune()
        if not cookie_state:
            return False
        exp = self._pending.pop(cookie_state, None)
        if exp is None or exp <= self.clock():
            return False
        if query_state and not secrets.compare_digest(cookie_state, query_state):
            return False
        return True

    def create_session(self, access_token: str, expires_in: int, user: dict) -> str:
        self._prune()
        if len(self._sessions) >= self.limit:
            self._sessions.pop(next(iter(self._sessions)), None)
        sid = secrets.token_urlsafe(32)
        self._sessions[sid] = OAuthSession(
            access_token=access_token,
            expires_at=self.clock() + expires_in,
            user=dict(user),
        )
        return sid

    def get_session(self, sid: str) -> OAuthSession | None:
        self._prune()
        if not sid:
            return None
        entry = self._sessions.get(sid)
        if entry is None or entry.expires_at <= self.clock():
            self._sessions.pop(sid, None)
            return None
        return entry

    def delete_session(self, sid: str) -> None:
        if sid:
            self._sessions.pop(sid, None)
