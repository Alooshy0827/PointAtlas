"""离线契约测试。所有帖子均为测试桩，不查询或引用真实知乎用户。"""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient

from backend.agents import treasure_map as tm
from backend.agents.zhihu_search import SearchUnavailable
from backend.explore_web import create_app


CATALOG = {
    "city-engineering": ("城市隐藏工程", [
        ("eng-manhole", "圆形井盖", "井盖", "life", 1),
        ("eng-tactile-paving", "盲道地砖", "盲道", "life", 1),
        ("eng-road-stud", "反光道钉", "道钉", "life", 2),
        ("eng-expansion-joint", "桥梁伸缩缝", "伸缩缝", "build", 2),
    ]),
    "old-eaves": ("街角古建密码", [
        ("build-ridge-beast", "屋脊兽", "脊兽", "build", 2),
        ("build-dougong", "斗拱", "斗栱", "build", 2),
        ("build-drum-stone", "抱鼓石", "门墩", "build", 2),
        ("build-sundial", "日晷", "晷针", "life", 3),
    ]),
    "plant-mechanisms": ("植物隐形机关", [
        ("plant-ginkgo", "银杏叶", "银杏", "plant", 1),
        ("plant-lotus-leaf", "荷叶", "莲叶", "plant", 2),
        ("plant-sycamore-ball", "梧桐果球", "悬铃木", "plant", 1),
        ("plant-moss", "树干苔藓", "苔藓", "plant", 1),
    ]),
    "micro-nature": ("草木微观察", [
        ("micro-lenticel", "树皮皮孔", "皮孔", "plant", 1),
        ("micro-cicada-shell", "蝉蜕", "知了壳", "animal", 2),
        ("micro-spider-web", "蜘蛛网", "蛛网", "animal", 2),
        ("micro-snail-shell", "蜗牛壳", "蜗牛", "animal", 2),
    ]),
}
API = "/api/explore/treasure-map"


def post(name="井盖", **fields):
    return {
        "Title": f"<em>{name}</em>的原理 - 知乎",
        "AuthorName": " 测试桩作者 ",
        "Url": "https://www.zhihu.com/question/0/answer/1",
        "ContentText": f"<b>{name}</b>&nbsp;的结构可以这样观察。" * 12,
        **fields,
    }


class TreasureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="pointatlas-treasure-"))
        self.path = Path(tmp) / "data" / "treasure_map_cache.json"
        self.enterContext(patch.object(tm, "CACHE_PATH", self.path))
        tm.reset_cache()
        self.addCleanup(tm.reset_cache)
        self.addAsyncCleanup(tm.shutdown)
        self.search = self.enterContext(patch.object(tm, "search_posts", return_value=[]))

    def assert_empty_source(self, item):
        self.assertIs(item["zhihu_ready"], False)
        for field in ("title", "author", "url", "excerpt"):
            self.assertEqual(item[f"zhihu_{field}"], "")

    async def test_catalog_and_unavailable_search(self):
        self.search.side_effect = SearchUnavailable("private_upstream_error")
        result = await tm.get_treasure_map()
        self.assertFalse(result["zhihu_live"])
        self.assertIsInstance(result["cached_at"], int)
        self.assertEqual([r["id"] for r in result["routes"]], list(CATALOG))
        self.assertEqual(len(result["items"]), 16)
        for route in result["routes"]:
            name, expected = CATALOG[route["id"]]
            self.assertEqual(route["name"], name)
            self.assertTrue(route["scene"] and route["hint"])
            self.assertRegex(route["color"], r"^#[0-9a-f]{6}$")
            items = [it for it in result["items"] if it["route_id"] == route["id"]]
            for item, (key, target, alias, planet, difficulty) in zip(items, expected, strict=True):
                self.assertEqual((item["id"], item["target"], item["planet"], item["difficulty"]),
                                 (key, target, planet, difficulty))
                self.assertIn(alias, item["aliases"])
                for field in ("where_to_find", "spot_tip", "mission_prompt", "zhihu_query"):
                    self.assertTrue(item[field].strip())
                self.assertFalse(item["bounty"])
                self.assertFalse(item["custom"])
                self.assert_empty_source(item)
        self.assertCountEqual([call.args[0] for call in self.search.await_args_list],
                              [item["zhihu_query"] for item in result["items"]])
        self.assertFalse(self.path.exists())

    async def test_parallel_cold_load_memory_disk_and_refresh(self):
        active = peak = 0
        targets = {p["zhihu_query"]: p["target"] for p in tm.TREASURES}

        async def search(query):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0)
            active -= 1
            return [post(targets[query])]

        self.search.side_effect = search
        first, second = await asyncio.gather(tm.get_treasure_map(), tm.get_treasure_map())
        self.assertEqual(first, second)
        self.assertTrue(first["zhihu_live"])
        self.assertGreater(peak, 1)
        self.assertEqual(self.search.await_count, 16)
        for item in first["items"]:
            self.assertTrue(item["zhihu_ready"])
            self.assertEqual(item["zhihu_title"], item["target"] + "的原理")
            self.assertEqual(item["zhihu_author"], "测试桩作者")
            self.assertEqual(item["zhihu_url"], post()["Url"])
            self.assertEqual(item["zhihu_excerpt"], ((item["target"] + " 的结构可以这样观察。") * 12)[:90])
        first["items"][0]["aliases"].clear()
        self.assertEqual(await tm.get_treasure_map(), second)
        self.assertTrue(self.path.is_file())
        tm.reset_cache()
        self.assertEqual(await tm.get_treasure_map(), second)
        self.assertEqual(self.search.await_count, 16)
        await tm.get_treasure_map(refresh=True)
        self.assertEqual(self.search.await_count, 32)

    async def test_partial_success_and_six_hour_expiry(self):
        async def search(query):
            if "井盖" in query:
                return [post()]
            raise SearchUnavailable()

        self.search.side_effect = search
        with patch.object(tm, "time") as clock:
            clock.time.return_value = 1000
            first = await tm.get_treasure_map()
            self.assertTrue(first["zhihu_live"])
            self.assertEqual(sum(it["zhihu_ready"] for it in first["items"]), 1)
            tm.reset_cache()
            clock.time.return_value += 6 * 3600 - 1
            self.assertEqual(await tm.get_treasure_map(), first)
            self.assertEqual(self.search.await_count, 16)
            clock.time.return_value += 1
            await tm.get_treasure_map()
            self.assertEqual(self.search.await_count, 32)

    async def test_failure_keeps_good_disk_and_retries_after_one_minute(self):
        with patch.object(tm, "time") as clock:
            clock.time.return_value = 5000
            self.search.return_value = [post()]
            good = await tm.get_treasure_map()
            disk = self.path.read_bytes()
            self.search.return_value = []
            offline = await tm.get_treasure_map(refresh=True)
            self.assertFalse(offline["zhihu_live"])
            self.assertEqual(self.path.read_bytes(), disk)
            clock.time.return_value += 59
            self.assertEqual(await tm.get_treasure_map(), offline)
            self.assertEqual(self.search.await_count, 32)
            clock.time.return_value += 1
            self.search.side_effect = SearchUnavailable()
            self.assertFalse((await tm.get_treasure_map())["zhihu_live"])
            self.assertEqual(self.search.await_count, 48)
            tm.reset_cache()
            self.assertEqual(await tm.get_treasure_map(), good)
            self.assertEqual(self.search.await_count, 48)

    async def test_corrupt_disk_and_invalid_sources(self):
        self.path.parent.mkdir()
        self.path.write_text("{", encoding="utf-8")
        self.search.return_value = [
            post(Url=url) for url in (
                "http://www.zhihu.com/p/0", "https://zhihu.com.invalid/p/0",
                "https://www.zhihu.com@invalid.test/p/0", "https://invalid.test@zhihu.com/p/0",
                "https://link.zhihu.com/?target=invalid", "https://[", "",
            )
        ] + [
            post(AuthorName=""), post(AuthorName="匿名用户"), post(Title=""), post(ContentText=""),
            post(Title="明星井盖绯闻爆料"), post(ContentText="井盖的原理" + "细节" * 60 + "赌博"),
            post(AuthorName="加微信"), post(ContentText="井盖的原理和恐怖故事"), post("松果"),
        ]
        result = await tm.get_treasure_map()
        self.assertFalse(result["zhihu_live"])
        for item in result["items"]:
            self.assert_empty_source(item)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{")

    async def test_alias_in_title_beats_incidental_mention(self):
        self.search.return_value = [
            post(Title="道路的设计", ContentText="路边有井盖，设计可以有多种选择。"),
            post("窨井盖", AuthorName="测试桩乙"),
        ]
        first = (await tm.get_treasure_map())["items"][0]
        self.assertEqual(first["zhihu_author"], "测试桩乙")
        self.assertEqual(first["zhihu_title"], "窨井盖的原理")

    async def test_popularity_only_breaks_ties_between_relevant_safe_posts(self):
        self.search.return_value = [
            post(AuthorName="测试桩甲", VoteUpCount=1),
            post(AuthorName="测试桩乙", VoteUpCount=2),
            post(AuthorName="测试桩丙", VoteUpCount=1000, ContentText="井盖的赌博游戏"),
            post("松果", VoteUpCount=2000),
        ]
        item = await tm.discover_custom_treasure("井盖")
        self.assertEqual(item["zhihu_author"], "测试桩乙")

    async def test_keyword_question_and_scene(self):
        for query, scene, target, planet in (
            ("苔藓", "公园", "苔藓", "plant"), ("为什么树皮会裂开？", "校园", "树皮", "plant"),
            ("哪里有石狮子", "老街", "石狮子", "build"), ("公园", "", "树干苔藓", "plant"),
            ("为什么石狮子的嘴里有个球？", "老街", "石狮子", "build"),
            ("为什么向日葵总是朝着太阳？", "公园", "向日葵", "plant"),
            ("", "小区楼下", "圆形井盖", "life"), ("天桥", "", "桥梁伸缩缝", "build"),
        ):
            with self.subTest(query=query):
                self.search.return_value = [post(target)]
                item = await tm.discover_custom_treasure(query, scene)
                self.assertEqual(item["target"], target)
                self.assertIn(target, self.search.await_args.args[0])
                self.assertIn(scene or query, item["where_to_find"])
                self.assertEqual(item["planet"], planet)
                self.assertTrue(item["aliases"] and item["spot_tip"] and item["mission_prompt"])
                self.assertTrue(item["custom"] and item["zhihu_ready"])
                self.assertEqual(item["route_id"], "custom")
                self.assertFalse(item["bounty"])
        self.assertFalse(self.path.exists())

    async def test_share_uses_title_and_prefers_matching_answer(self):
        share = "「为什么下水道井盖都是圆的？ - 知乎 https://www.zhihu.com/question/0?share=private」"
        self.search.return_value = [post(Url="https://zhuanlan.zhihu.com/p/0"), post()]
        item = await tm.discover_custom_treasure(share)
        self.assertEqual(item["target"], "下水道井盖")
        self.assertIn("井盖", item["aliases"])
        self.assertEqual(item["zhihu_url"], post()["Url"])
        self.assertTrue(item["zhihu_ready"])
        self.assertNotIn("private", str(item))
        self.assertNotIn("知乎", self.search.await_args.args[0])
        self.assertIn("井盖", self.search.await_args.args[0])

    async def test_bare_link_needs_matching_source_and_never_invents_metadata(self):
        link = "https://zhuanlan.zhihu.com/p/1000000000000000000"
        self.search.return_value = [post()]
        missed = await tm.discover_custom_treasure(link)
        self.assertTrue(missed["bounty"])
        self.assert_empty_source(missed)
        self.search.return_value.append(post("荷叶", Url=link))
        found = await tm.discover_custom_treasure(link)
        self.assertEqual(found["zhihu_url"], link)
        self.assertEqual(found["target"], "荷叶")
        self.assertEqual(found["planet"], "plant")
        self.assertFalse(found["bounty"])

    async def test_shared_title_must_agree_with_result_and_short_answer_links_work(self):
        self.search.return_value = [post()]
        link = "https://www.zhihu.com/answer/1"
        conflict = await tm.discover_custom_treasure("为什么荷叶不沾水？ - 知乎 " + link)
        self.assertTrue(conflict["bounty"])
        self.assert_empty_source(conflict)
        matched = await tm.discover_custom_treasure("知乎链接：" + link)
        self.assertEqual(matched["zhihu_url"], post()["Url"])
        self.assertEqual(matched["target"], "井盖")

    async def test_no_match_and_unavailable_are_bounties(self):
        for failure in (None, SearchUnavailable()):
            self.search.side_effect = failure
            item = await tm.discover_custom_treasure("为什么这片紫色的奇特小叶子上有一圈圈的圆纹？")
            self.assertTrue(item["bounty"])
            self.assertIn("迷雾悬赏点", item["mission_prompt"])
            self.assertLessEqual(len(item["target"]), 14)
            self.assertNotIn("为什么", item["target"])
            self.assert_empty_source(item)

    async def test_unsafe_text_and_private_details_never_searched(self):
        for query, scene in (
            ("  ", ""), ("赌博", ""), ("井盖", "血腥"), ("我叫小明，想看树叶", ""),
            ("荷叶" * 12 + "色情", ""), ("我的电话是13800000000", ""),
            ("自残 - 知乎 https://www.zhihu.com/question/0", ""),
            ("https://zhihu.com.invalid/p/0", ""), ("http://www.zhihu.com/question/0", ""),
        ):
            with self.subTest(query=query), self.assertRaises(ValueError):
                await tm.discover_custom_treasure(query, scene)
        self.search.assert_not_awaited()

    async def test_anonymous_map_is_read_only_on_cold_start_disk_hit_and_expiry(self):
        with patch.object(tm, "time") as clock:
            clock.time.return_value = 1000
            cold = await tm.read_cached_treasure_map()
            self.assertEqual(cold["cached_at"], 0)
            self.assertEqual(len(cold["items"]), 16)
            self.assertFalse(cold["zhihu_live"])
            cold["items"][0]["aliases"].clear()
            self.assertTrue((await tm.read_cached_treasure_map())["items"][0]["aliases"])
            self.search.assert_not_awaited()

            self.search.return_value = [post()]
            live = await tm.get_treasure_map()
            tm.reset_cache()
            restored = await tm.read_cached_treasure_map()
            self.assertEqual(restored, live)
            restored["items"][0]["zhihu_title"] = "无关内容"
            self.assertEqual(await tm.read_cached_treasure_map(), live)
            clock.time.return_value += 6 * 3600
            expired = await tm.read_cached_treasure_map()
            self.assertEqual(expired["cached_at"], 0)
            self.assert_empty_source(expired["items"][0])
            self.assertEqual(self.search.await_count, 16)

    async def test_anonymous_reads_do_not_poll_disk_or_resurrect_superseded_results(self):
        with patch.object(tm, "time") as clock, patch.object(tm, "_read_disk", wraps=tm._read_disk) as read:
            clock.time.return_value = 1000
            for _ in range(5):
                self.assertEqual((await tm.read_cached_treasure_map())["cached_at"], 0)
            self.search.return_value = [post()]
            good = await tm.get_treasure_map(min_refresh_age=300)
            self.assertTrue(good["zhihu_live"])
            self.search.return_value = []
            clock.time.return_value += 300
            missing = await tm.get_treasure_map(refresh=True, min_refresh_age=300)
            self.assertFalse(missing["zhihu_live"])
            clock.time.return_value += 300
            for _ in range(5):
                self.assertEqual((await tm.read_cached_treasure_map())["cached_at"], 0)
            read.assert_called_once()
            self.assertEqual(self.search.await_count, 32)

    async def test_disconnect_does_not_restart_rebuild_or_block_anonymous_reads(self):
        started, resume = asyncio.Event(), asyncio.Event()

        async def slow(query):
            started.set()
            await resume.wait()
            return [post()]

        self.search.side_effect = slow
        first = asyncio.create_task(tm.get_treasure_map(min_refresh_age=300))
        await asyncio.wait_for(started.wait(), timeout=2)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        cold = await asyncio.wait_for(tm.read_cached_treasure_map(), timeout=2)
        self.assertEqual(cold["cached_at"], 0)
        resume.set()
        second = await tm.get_treasure_map(refresh=True, min_refresh_age=300)
        self.assertTrue(second["zhihu_live"])
        self.assertEqual(self.search.await_count, 16)

    async def test_shutdown_cancels_detached_build_and_drains_workers(self):
        started, stopped = asyncio.Event(), asyncio.Event()

        async def blocked(query):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        self.search.side_effect = blocked
        request = asyncio.create_task(tm.get_treasure_map())
        await asyncio.wait_for(started.wait(), timeout=2)
        request.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await request
        self.assertFalse(stopped.is_set())
        await asyncio.wait_for(tm.shutdown(), timeout=2)
        self.assertTrue(stopped.is_set())
        self.assertIsNone(tm._rebuild)
        self.assertEqual((await tm.read_cached_treasure_map())["cached_at"], 0)

    async def test_http_empty_map_cooldown_shared_across_sessions_and_refresh(self):
        app = create_app()
        self.addCleanup(app.state.sessions.close)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            users = [{"Authorization": "Bearer " + (await client.post("/api/explore/session")).json()["token"]}
                     for _ in range(2)]
            with patch.object(tm, "time") as clock:
                clock.time.return_value = 1000
                empty = (await client.get(API, headers=users[0])).json()
                self.assertFalse(empty["zhihu_live"])
                self.assertEqual(empty["cached_at"], 1000)
                self.assertEqual(self.search.await_count, 16)
                clock.time.return_value += 299
                self.assertEqual((await client.get(API)).json(), empty)
                self.assertEqual((await client.get(API, headers=users[1])).json(), empty)
                self.assertEqual((await client.get(API + "?refresh=1", headers=users[1])).json(), empty)
                clock.time.return_value += 1
                self.assertEqual((await client.get(API)).json()["cached_at"], 0)
                self.assertEqual(self.search.await_count, 16)
                self.search.return_value = [post()]
                results = await asyncio.gather(client.get(API, headers=users[0]),
                                               client.get(API + "?refresh=1", headers=users[1]))
                self.assertTrue(all(r.json()["zhihu_live"] for r in results))
                self.assertEqual(self.search.await_count, 32)

    async def test_http_routes_and_session_boundary(self):
        app = create_app()
        self.addCleanup(app.state.sessions.close)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            self.search.return_value = [post()]
            cold = await client.get(API)
            self.assertEqual(cold.status_code, 200)
            self.assertEqual(cold.json()["cached_at"], 0)
            self.assertEqual(len(cold.json()["items"]), 16)
            self.assert_empty_source(cold.json()["items"][0])
            self.assertEqual((await client.get(API + "?refresh=0")).json(), cold.json())
            self.assertEqual((await client.get(API, headers={"Authorization": "Bearer invalid"})).status_code, 401)
            self.assertEqual((await client.get(API + "?refresh=1")).status_code, 401)
            self.search.assert_not_awaited()
            token = (await client.post("/api/explore/session")).json()["token"]
            response = await client.get(API, headers={"Authorization": "Bearer " + token})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["items"][0]["zhihu_ready"])
            self.assertEqual((await client.get(API + "?refresh=0")).json(), response.json())
            self.assertEqual(self.search.await_count, 16)
            self.search.return_value = []
            self.assertEqual((await client.get(API + "?refresh=1")).status_code, 401)
            self.assertEqual(self.search.await_count, 16)
            discover = API + "/discover"
            body = {"query": "井盖", "scene": "小区楼下"}
            self.assertEqual((await client.post(discover, json=body)).status_code, 401)
            client.headers["Authorization"] = "Bearer " + token
            self.assertEqual((await client.get(API + "?refresh=1")).json(), response.json())
            self.assertEqual(self.search.await_count, 16)
            with patch.object(tm, "time") as clock:
                clock.time.return_value = response.json()["cached_at"] + 301
                refreshed = await asyncio.gather(*(client.get(API + "?refresh=1") for _ in range(2)))
            for result in refreshed:
                self.assertFalse(result.json()["zhihu_live"])
            self.assertEqual(self.search.await_count, 32)
            for invalid in ({"query": "赌博"}, {**body, "extra": True}, {}):
                rejected = await client.post(discover, json=invalid)
                self.assertEqual(rejected.status_code, 422)
                self.assertNotIn("赌博", rejected.text)
            self.assertEqual(self.search.await_count, 32)
            missed = (await client.post(discover, json=body)).json()
            self.assertTrue(missed["bounty"] and missed["item"]["bounty"])
            self.assert_empty_source(missed["item"])
            self.search.return_value = [post()]
            found = await client.post(discover, json={"query": "井盖"})
            self.assertEqual(found.status_code, 200)
            self.assertFalse(found.json()["bounty"])
            self.assertTrue(found.json()["item"]["zhihu_ready"])


if __name__ == "__main__":
    unittest.main()
