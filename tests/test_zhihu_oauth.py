"""Mock tests for Zhihu Hackathon OAuth 2.0 integration."""
from __future__ import annotations

import os
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from backend import explore_web, zhihu_oauth


OAUTH_ENV = {
    "ZHIHU_OAUTH_APP_ID": "1652",
    "ZHIHU_OAUTH_APP_KEY": "test_secret_app_key_never_leak",
    "ZHIHU_OAUTH_REDIRECT_URI": "https://60.205.184.168/",
    "ZHIHU_ACCESS_SECRET": "",
}


class TestZhihuOAuth(unittest.TestCase):
    def test_unconfigured_hides_login_and_returns_503(self):
        env = {k: "" for k in OAUTH_ENV}
        with patch.dict(os.environ, env, clear=False):
            app = explore_web.create_app()
            with TestClient(app) as client:
                me = client.get("/api/oauth/zhihu/me")
                self.assertEqual(me.status_code, 200)
                self.assertEqual(me.json(), {"configured": False, "logged_in": False, "user": None, "favorites": []})
                login = client.get("/api/oauth/zhihu/login", follow_redirects=False)
                self.assertEqual(login.status_code, 503)

    def test_full_root_callback_flow_with_code_20000_and_64bit_uid(self):
        fake_token = "zhihu_user_access_token_never_expose"
        large_uid = 969570047710216209  # exceeds JS Number.MAX_SAFE_INTEGER
        parsed_profile = {
            "uid": str(large_uid),
            "hash_id": "0e4f7a99",
            "fullname": "知乎小探索家",
            "headline": "爱逛博物馆",
            "avatar_path": "https://picx.zhimg.com/avatar.jpg",
            "url": f"https://openapi.zhihu.com/users/{large_uid}",
        }
        with patch.dict(os.environ, OAUTH_ENV, clear=False):
            app = explore_web.create_app()
            with (
                patch.object(explore_web, "exchange_code_for_token", AsyncMock(return_value=(fake_token, 3600))) as ex_mock,
                patch.object(explore_web, "fetch_user_profile", AsyncMock(return_value=parsed_profile)),
                TestClient(app, base_url="https://60.205.184.168") as client,
            ):
                # 1. Initiate OAuth login (simulate HTTPS behind reverse proxy)
                r_login = client.get(
                    "/api/oauth/zhihu/login",
                    headers={"X-Forwarded-Proto": "https"},
                    follow_redirects=False,
                )
                self.assertEqual(r_login.status_code, 302)
                loc = r_login.headers["location"]
                parts = urlsplit(loc)
                self.assertEqual(f"{parts.scheme}://{parts.netloc}{parts.path}", zhihu_oauth.AUTHORIZE_URL)
                qs = parse_qs(parts.query)
                self.assertEqual(qs["app_id"], ["1652"])
                self.assertEqual(qs["redirect_uri"], ["https://60.205.184.168/"])
                self.assertEqual(qs["response_type"], ["code"])
                set_cookie = r_login.headers.get("set-cookie", "")
                self.assertIn(zhihu_oauth.PENDING_COOKIE, set_cookie)
                self.assertIn("HttpOnly", set_cookie)
                self.assertIn("Secure", set_cookie)

                # 2. Zhihu redirects back to root `/?authorization_code=...` (without state)
                probe = client.head("/?authorization_code=auth_code_xyz", follow_redirects=False)
                self.assertEqual(probe.status_code, 200)
                ex_mock.assert_not_awaited()
                r_cb = client.get("/?authorization_code=auth_code_xyz", follow_redirects=False)
                self.assertEqual(r_cb.status_code, 302)
                self.assertEqual(r_cb.headers["location"], "/")
                landing = client.get(r_cb.headers["location"], follow_redirects=True)
                self.assertEqual(landing.status_code, 200)
                self.assertEqual(str(landing.url), "https://60.205.184.168/home/")
                ex_mock.assert_awaited_once()
                cb_cookie = r_cb.headers.get("set-cookie", "")
                self.assertIn(zhihu_oauth.SESSION_COOKIE, cb_cookie)
                self.assertIn("HttpOnly", cb_cookie)
                self.assertNotIn(fake_token, cb_cookie)
                self.assertNotIn(OAUTH_ENV["ZHIHU_OAUTH_APP_KEY"], cb_cookie)

                # 3. Query /me: returns profile with lossless string uid, ZERO secrets/tokens
                r_me = client.get("/api/oauth/zhihu/me")
                self.assertEqual(r_me.status_code, 200)
                body = r_me.json()
                self.assertTrue(body["configured"])
                self.assertTrue(body["logged_in"])
                self.assertEqual(body["user"]["uid"], str(large_uid))
                self.assertEqual(body["user"]["fullname"], "知乎小探索家")
                self.assertNotIn(fake_token, r_me.text)
                self.assertNotIn(OAUTH_ENV["ZHIHU_OAUTH_APP_KEY"], r_me.text)

                # 4. Logout clears server session and cookie; never auto-re-logs in
                r_out = client.post("/api/oauth/zhihu/logout")
                self.assertEqual(r_out.status_code, 200)
                r_me_after = client.get("/api/oauth/zhihu/me")
                self.assertEqual(r_me_after.json()["logged_in"], False)
                self.assertIsNone(r_me_after.json()["user"])

    def test_callback_rejects_missing_pending_cookie(self):
        with patch.dict(os.environ, OAUTH_ENV, clear=False):
            app = explore_web.create_app()
            with TestClient(app) as client:
                r = client.get("/?authorization_code=forged_code", follow_redirects=False)
                self.assertEqual(r.status_code, 302)
                self.assertEqual(r.headers["location"], "/?oauth_error=invalid_state")
                landing = client.get(r.headers["location"], follow_redirects=True)
                self.assertEqual(landing.url.path, "/home/")
                self.assertEqual(dict(landing.url.params), {"oauth_error": "invalid_state"})

    def test_parse_user_profile_accepts_code_20000_and_rejects_404(self):
        ok = zhihu_oauth._parse_user_profile({
            "code": 20000,
            "data": {
                "uid": 969570047710216209,
                "hash_id": "abc",
                "fullname": "测试用户",
                "avatar_path": "https://picx.zhimg.com/a.jpg",
            },
        })
        self.assertIsNotNone(ok)
        self.assertEqual(ok["uid"], "969570047710216209")

        bad = zhihu_oauth._parse_user_profile({"code": 404, "data": "User don't exist"})
        self.assertIsNone(bad)

    def test_expired_oauth_session_stops_reading(self):
        now = [100.0]
        store = zhihu_oauth.ZhihuOAuthStore(clock=lambda: now[0])
        sid = store.create_session("tok", 60, {"uid": "123", "fullname": "用户"})
        self.assertIsNotNone(store.get_session(sid))
        now[0] += 61.0
        self.assertIsNone(store.get_session(sid))


if __name__ == "__main__":
    unittest.main()
