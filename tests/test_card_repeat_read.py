"""点字朗读：一句“这是…的…”话术 + 一句字典解释。

不再单字连读三遍（现场反馈单独读拼音很怪）；话术由 pinyin_label.lesson_sentence
生成，解释来自本地字典，异步回来只认当前点中的字。
"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app import main as main_mod
from app import state
from backend.agents import char_dict, pinyin_label, vocab


def _stub(**kw):
    said, queue, submitted = [], [], []
    stub = SimpleNamespace(
        card_hit=None,
        page_id="p1", page_text="", story="",
        _voice_hint=lambda *a, **k: None,
        _say_async=lambda text: said.append(text),
        _say_inflight=0,
        _say_queue=queue,
        _say_wait_t=None,
        _char_expl={},
        _dict_char="",
        _dict_pending=set(),
        _submit=lambda kind, fn, *a, **k: submitted.append((kind, fn)),
        machine=SimpleNamespace(state=state.State.S10, last_active=0.0),
        backend=SimpleNamespace(dict_explain=lambda ch: f"{ch}的解释"),
    )
    stub.said, stub.submitted = said, submitted
    for k, v in kw.items():
        setattr(stub, k, v)
    return stub


class TestCardRepeatRead(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_vocab = vocab.VOCAB_PATH
        vocab.VOCAB_PATH = Path(self.tmp.name) / "vocab.json"

    def tearDown(self):
        vocab.VOCAB_PATH = self._old_vocab
        self.tmp.cleanup()

    def _glyph(self):
        return pinyin_label.Glyph(char="布", pinyin="bù", box=(0, 0, 10, 10))

    def test_sentence_spoken_once_then_fetch_explain(self):
        stub = _stub()
        main_mod.App._read_card_glyph(stub, self._glyph(), 100.0)
        # 点字只念一句完整话术，不再单字重复
        self.assertEqual(stub.said, ["这是布字，读音叫做布。"])
        self.assertEqual(stub._say_queue, [])
        # 字典未命中：后台去取解释，不阻塞话术
        self.assertEqual(stub.submitted[0][0], "dict")

    def test_cached_explain_follows_sentence_without_fetch(self):
        stub = _stub()
        stub._char_expl["布"] = "布能做衣服。"
        main_mod.App._read_card_glyph(stub, self._glyph(), 100.0)
        self.assertEqual(stub.said, ["这是布字，读音叫做布。"])
        self.assertEqual([t for t, _ in stub._say_queue], ["布能做衣服。"])
        self.assertEqual(stub.submitted, [])

    def test_explain_only_queued_for_current_char(self):
        stub = _stub()
        stub._dict_char = "布"
        main_mod.App._on_explain(stub, ("猫", "猫会抓老鼠。"))
        self.assertEqual(stub._char_expl["猫"], "猫会抓老鼠。")
        self.assertEqual(stub._say_queue, [])
        main_mod.App._on_explain(stub, ("布", "布能做衣服。"))
        self.assertEqual(len(stub._say_queue), 1)
        self.assertEqual(stub._say_queue[0][0], "布能做衣服。")

    def test_same_explain_not_queued_twice(self):
        stub = _stub()
        stub._dict_char = "布"
        main_mod.App._on_explain(stub, ("布", "布能做衣服。"))
        main_mod.App._on_explain(stub, ("布", "布能做衣服。"))
        self.assertEqual(len(stub._say_queue), 1)

    def test_late_second_explanation_not_queued(self):
        """同一个字两次请求回来不同措辞：只念第一次，不连念两段解释。"""
        stub = _stub()
        stub._dict_char = "布"
        main_mod.App._on_explain(stub, ("布", "布能做衣服。"))
        main_mod.App._on_explain(stub, ("布", "布是织出来的。"))
        self.assertEqual([t for t, _ in stub._say_queue], ["布能做衣服。"])

    def test_request_explain_dedupes_inflight(self):
        stub = _stub()
        main_mod.App._request_explain(stub, "布")
        main_mod.App._request_explain(stub, "布")
        self.assertEqual(len(stub.submitted), 1)
        main_mod.App._on_explain(stub, ("布", "布能做衣服。"))
        self.assertNotIn("布", stub._dict_pending)

    def test_explain_cached_but_not_spoken_outside_card(self):
        stub = _stub(machine=SimpleNamespace(state=state.State.S4))
        stub._dict_char = "布"
        main_mod.App._on_explain(stub, ("布", "布能做衣服。"))
        self.assertEqual(stub._char_expl["布"], "布能做衣服。")
        self.assertEqual(stub._say_queue, [])

    def test_say_queue_pauses_between_repeats(self):
        stub = _stub()
        stub._say_queue = [("布", 0.7), ("布", 0.7)]
        with mock.patch.object(main_mod.voice, "short_playing",
                               return_value=False):
            main_mod.App._drain_say_queue(stub, 10.0)   # 上一条刚播完
            self.assertEqual(stub.said, [])
            self.assertAlmostEqual(stub._say_wait_t, 10.7)
            main_mod.App._drain_say_queue(stub, 10.3)   # 停顿未到
            self.assertEqual(stub.said, [])
            main_mod.App._drain_say_queue(stub, 10.75)  # 停顿结束
            self.assertEqual(stub.said, ["布"])
            self.assertEqual(len(stub._say_queue), 1)

    def test_say_queue_waits_while_previous_audio_plays(self):
        stub = _stub()
        stub._say_queue = [("布", 0.0)]
        with mock.patch.object(main_mod.voice, "short_playing",
                               return_value=True):
            main_mod.App._drain_say_queue(stub, 1.0)
        self.assertEqual(stub.said, [])
        with mock.patch.object(main_mod.voice, "short_playing",
                               return_value=False):
            main_mod.App._drain_say_queue(stub, 1.1)
        self.assertEqual(stub.said, ["布"])


class TestLocalCharDict(unittest.TestCase):
    """本地字典：写一次、读多次；读不到不猜。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_path = char_dict.PATH
        char_dict.PATH = Path(self.tmp.name) / "char_dict.json"
        char_dict._CACHE = None

    def tearDown(self):
        char_dict.PATH = self._old_path
        char_dict._CACHE = None
        self.tmp.cleanup()

    def test_put_then_get_persists(self):
        self.assertEqual(char_dict.get("布"), "")
        char_dict.put("布", "布能做衣服。")
        char_dict._CACHE = None          # 模拟重启：重新从磁盘读
        self.assertEqual(char_dict.get("布"), "布能做衣服。")

    def test_fallback_never_empty(self):
        char_dict.put("布", "")
        self.assertTrue(char_dict.fallback("布"))


class TestSchedulerExplain(unittest.TestCase):
    """解释来源：字典命中零延迟；LLM 不可用时给兜底句、不落盘。"""

    def _sched(self):
        import asyncio
        from backend import scheduler as sched_mod
        return asyncio, sched_mod.Scheduler()

    def test_dict_hit_skips_llm(self):
        asyncio, sched = self._sched()
        with mock.patch.object(char_dict, "get", return_value="布能做衣服。"), \
                mock.patch("backend.agents.vlm_story.explain_char") as gen:
            res = asyncio.run(sched.explain_char("布"))
        self.assertEqual(res["source"], "dict")
        self.assertEqual(res["explanation"], "布能做衣服。")
        gen.assert_not_called()

    def test_llm_failure_falls_back_without_caching(self):
        asyncio, sched = self._sched()
        with mock.patch.object(char_dict, "get", return_value=""), \
                mock.patch.object(char_dict, "put") as put, \
                mock.patch("backend.agents.vlm_story.explain_char",
                           side_effect=RuntimeError("offline")):
            res = asyncio.run(sched.explain_char("布"))
        self.assertEqual(res["source"], "fallback")
        self.assertTrue(res["explanation"])
        put.assert_not_called()


if __name__ == "__main__":
    unittest.main()
