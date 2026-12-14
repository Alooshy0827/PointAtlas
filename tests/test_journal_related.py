"""离线契约测试：探索手记知乎延伸阅读。所有帖子均为测试桩，绝不虚构真实用户。"""
import unittest
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient

from backend.agents import journal_related as jr
from backend.agents.zhihu_search import SearchUnavailable
from backend.explore_web import create_app


def _post(name="屋脊兽", idx=1, **fields):
    return {
        "Title": f"<em>{name}</em>的秘密第{idx}篇 - 知乎",
        "AuthorName": f"测试答主{idx}",
        "Url": f"https://www.zhihu.com/question/100{idx}/answer/200{idx}",
        "ContentText": f"<b>{name}</b>的结构和原理非常有趣，古人这样设计是为了防雨。" * 4,
        "VoteUpCount": 10 * idx,
        **fields,
    }


class JournalRelatedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        jr.reset_cache()
        self.addCleanup(jr.reset_cache)
        self.search = self.enterContext(patch.object(jr, "search_posts", return_value=[]))

    async def test_fetches_deduped_related_posts_and_caches(self):
        self.search.return_value = [
            _post("屋脊兽", 1),  # 与 exclude_url 相同，应排除
            _post("屋脊兽", 2),
            _post("屋脊兽", 3),
            _post("屋脊兽", 4),
            _post("屋脊兽", 5, AuthorName="匿名用户"),  # 匿名应过滤
            _post("松果", 6),  # 不相关应过滤
        ]
        first = await jr.fetch_related_posts(
            "屋脊兽",
            exclude_url="https://www.zhihu.com/question/1001/answer/2001?utm=abc",
            limit=3,
        )
        self.assertEqual(len(first), 3)
        self.assertEqual([item["author"] for item in first], ["测试答主4", "测试答主3", "测试答主2"])
        self.assertTrue(all("1001" not in item["url"] for item in first))
        self.assertEqual(self.search.await_count, 1)

        second = await jr.fetch_related_posts(
            "屋脊兽",
            exclude_url="https://www.zhihu.com/question/1001/answer/2001",
            limit=3,
        )
        self.assertEqual(first, second)
        self.assertEqual(self.search.await_count, 1)

    async def test_unavailable_returns_empty_without_fabrication(self):
        self.search.side_effect = SearchUnavailable()
        items = await jr.fetch_related_posts("银杏叶")
        self.assertEqual(items, [])

    async def test_unsafe_inputs_rejected(self):
        for label, question in (
            ("   ", ""),
            ("赌博", ""),
            ("银杏叶", "我的手机号是13800000000"),
            ("银杏叶", "血腥故事"),
        ):
            with self.subTest(label=label, question=question), self.assertRaises(ValueError):
                await jr.fetch_related_posts(label, question=question)
        self.search.assert_not_awaited()

    async def test_http_route_requires_session_and_returns_items(self):
        app = create_app()
        self.addCleanup(app.state.sessions.close)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            unauth = await client.post("/api/explore/journal/related", json={"label": "屋脊兽"})
            self.assertEqual(unauth.status_code, 401)
            token = (await client.post("/api/explore/session")).json()["token"]
            client.headers["Authorization"] = "Bearer " + token

            bad = await client.post("/api/explore/journal/related", json={"label": "赌博"})
            self.assertEqual(bad.status_code, 422)

            extra = await client.post("/api/explore/journal/related", json={"label": "屋脊兽", "extra": 1})
            self.assertEqual(extra.status_code, 422)

            self.search.return_value = [_post("屋脊兽", 2), _post("屋脊兽", 3)]
            ok = await client.post(
                "/api/explore/journal/related",
                json={"label": "屋脊兽", "exclude_url": "https://www.zhihu.com/question/1001/answer/2001"},
            )
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(len(ok.json()["items"]), 2)


if __name__ == "__main__":
    unittest.main()
