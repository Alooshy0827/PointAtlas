"""Concurrent public searches, with all upstream calls replaced by local fixtures."""
import asyncio
from collections import OrderedDict
import unittest
from unittest.mock import patch

from backend.agents import zhihu_search as search


class SearchCoalescingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cache = self.enterContext(patch.object(search, "_post_cache", OrderedDict()))
        self.fetch = self.enterContext(patch.object(search, "_fetch_posts"))

    def tearDown(self):
        self.assertFalse(search._pending_searches)

    async def test_one_fetch_for_eight_concurrent_cold_reads_and_no_mutable_aliases(self):
        async def fetch(query):
            await asyncio.sleep(0)
            return [{"Title": query, "Author": {"Name": "测试"}}]

        self.fetch.side_effect = fetch
        results = await asyncio.gather(*(search.search_posts("松果") for _ in range(8)))
        results[0][0]["Author"]["Name"] = "改动"
        self.assertTrue(all(posts[0]["Author"]["Name"] == "测试" for posts in results[1:]))
        self.assertEqual((await search.search_posts("松果"))[0]["Author"]["Name"], "测试")
        self.fetch.assert_awaited_once_with("松果")

    async def test_cancelling_first_reader_does_not_cancel_second(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def fetch(query):
            started.set()
            await release.wait()
            return [{"Title": query}]

        self.fetch.side_effect = fetch
        first, second = [asyncio.create_task(search.search_posts("水杯")) for _ in range(2)]
        await asyncio.wait_for(started.wait(), 2)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        release.set()
        self.assertEqual(await second, [{"Title": "水杯"}])
        self.fetch.assert_awaited_once_with("水杯")

    async def test_last_reader_cancels_and_reaps_worker_before_returning(self):
        started, stopped = asyncio.Event(), asyncio.Event()
        loop = asyncio.get_running_loop()
        errors = []
        self.addCleanup(loop.set_exception_handler, loop.get_exception_handler())
        loop.set_exception_handler(lambda _, details: errors.append(details))

        async def fetch(query):
            started.set()
            try:
                await asyncio.Future()
            finally:
                await asyncio.sleep(0)
                stopped.set()
                raise search.SearchUnavailable("cleanup")

        self.fetch.side_effect = fetch
        readers = [asyncio.create_task(search.search_posts("树叶")) for _ in range(2)]
        await asyncio.wait_for(started.wait(), 2)
        for task in readers:
            task.cancel()
        results = await asyncio.gather(*readers, return_exceptions=True)
        self.assertTrue(all(isinstance(exc, asyncio.CancelledError) for exc in results))
        self.assertTrue(stopped.is_set())
        self.assertEqual(errors, [])
        self.assertFalse(self.cache)
        self.fetch.assert_awaited_once_with("树叶")
        self.fetch.side_effect = None
        self.fetch.return_value = [{"Title": "新结果"}]
        self.assertEqual(await search.search_posts("树叶"), [{"Title": "新结果"}])

    async def test_failures_empty_results_and_oversize_results_are_not_cached(self):
        for outcome in (search.SearchUnavailable(auth=True), [], [{"Title": "x" * 131072}]):
            with self.subTest(outcome=type(outcome).__name__):
                self.fetch.reset_mock()
                self.fetch.side_effect = [outcome, []]
                results = await asyncio.gather(*(search.search_posts("花朵") for _ in range(3)),
                                               return_exceptions=True)
                if isinstance(outcome, search.SearchUnavailable):
                    self.assertTrue(all(isinstance(exc, search.SearchUnavailable) and exc.auth for exc in results))
                else:
                    self.assertEqual(results, [outcome] * 3)
                self.fetch.assert_awaited_once_with("花朵")
                self.assertFalse(self.cache)
                self.assertEqual(await search.search_posts("花朵"), [])
                self.assertEqual(self.fetch.await_count, 2)

    async def test_pending_work_is_scoped_to_exact_query_and_running_loop(self):
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), asyncio.Event()

        async def fetch(query):
            if asyncio.get_running_loop() is loop and query == "屋脊兽":
                started.set()
                await release.wait()
                return [{"Title": "主循环"}]
            return []

        self.fetch.side_effect = fetch
        first = asyncio.create_task(search.search_posts("屋脊兽"))
        await asyncio.wait_for(started.wait(), 2)
        try:
            self.assertEqual(await asyncio.wait_for(search.search_posts("屋脊兽 故宫"), 2), [])
            other = await asyncio.wait_for(asyncio.to_thread(asyncio.run, search.search_posts("屋脊兽")), 2)
            self.assertEqual(other, [])
        finally:
            release.set()
            self.assertEqual(await first, [{"Title": "主循环"}])
        self.assertEqual(self.fetch.await_count, 3)

    async def test_tracking_and_cache_stay_bounded_without_losing_distinct_queries(self):
        async def fetch(query):
            self.assertLessEqual(len(search._pending_searches), 2)
            await asyncio.sleep(0)
            return [{"Title": query}]

        self.fetch.side_effect = fetch
        with patch.object(search, "_POST_LIMIT", 2):
            words = ["花", "树", "叶", "花"]
            results = await asyncio.gather(*(search.search_posts(word) for word in words))
            self.assertEqual([posts[0]["Title"] for posts in results], words)
            self.assertEqual(len(self.cache), 2)
            self.assertEqual(self.fetch.await_count, 3)
