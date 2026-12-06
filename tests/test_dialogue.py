"""多模态对话历史：持久化、截断、指代上下文与媒体复制。"""
import tempfile
import unittest
from pathlib import Path

from backend.agents import dialogue


class TestDialogue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_root = dialogue.SESSION_ROOT
        dialogue.SESSION_ROOT = Path(self.tmp.name)

    def tearDown(self):
        dialogue.SESSION_ROOT = self._old_root
        self.tmp.cleanup()

    def test_append_and_recent(self):
        dialogue.append("s1", kind="qa", query="他在干嘛", answer="在扶乌龟")
        dialogue.append("s1", kind="qa", query="然后呢", answer="一起回家了")
        turns = dialogue.recent("s1", 2)
        self.assertEqual([t["query"] for t in turns], ["他在干嘛", "然后呢"])
        self.assertTrue(all(t.get("turn_id") for t in turns))

    def test_keeps_only_recent_turns(self):
        for i in range(dialogue.MAX_TURNS + 5):
            dialogue.append("s1", kind="qa", query=f"q{i}", answer="a")
        turns = dialogue.recent("s1", 100)
        self.assertEqual(len(turns), dialogue.MAX_TURNS)
        self.assertEqual(turns[-1]["query"], f"q{dialogue.MAX_TURNS + 4}")

    def test_recent_qa_skips_page_events(self):
        dialogue.append("s1", kind="qa", query="第一问", answer="第一答")
        dialogue.append("s1", kind="page", answer="一整页故事")
        dialogue.append("s1", kind="page", answer="又一页故事")
        turns = dialogue.recent_qa("s1", 3)
        self.assertEqual([t["query"] for t in turns], ["第一问"])

    def test_history_text_ignores_page_events(self):
        turns = [
            {"kind": "page", "answer": "一整页故事"},
            {"kind": "qa", "query": "他在干嘛", "answer": "在扶乌龟"},
        ]
        text = dialogue.history_text(turns)
        self.assertIn("孩子：他在干嘛", text)
        self.assertIn("你：在扶乌龟", text)
        self.assertNotIn("一整页故事", text)

    def test_history_text_skips_blocked_turn(self):
        turns = [
            {"kind": "qa", "query": "我的手机号是13800138000",
             "answer": "不要告诉陌生人", "blocked": True,
             "history_eligible": False, "source": "blocked"},
            {"kind": "qa", "query": "他在干嘛", "answer": "在扶乌龟"},
        ]
        text = dialogue.history_text(turns)
        self.assertNotIn("13800138000", text)
        self.assertIn("他在干嘛", text)

    def test_history_text_skips_legacy_privacy_without_fields(self):
        # 旧格式没有 blocked/history_eligible/source，也必须靠全文复核拦住。
        turns = [{"kind": "qa", "query": "我住中山路88号，手机13800138000",
                  "answer": "记住啦"}]
        self.assertEqual(dialogue.history_text(turns), "")

    def test_history_text_checks_full_text_before_truncation(self):
        # 号码落在 max_chars 之后：先截断会漏检，必须先检查全文。
        turns = [{"kind": "qa", "query": "啊" * 100 + "手机13800138000",
                  "answer": "好的"}]
        self.assertEqual(dialogue.history_text(turns, max_chars=20), "")

    def test_blocked_turns_do_not_fill_slots(self):
        turns = [
            {"kind": "qa", "query": "第一问", "answer": "第一答"},
            {"kind": "qa", "query": "手机13800138000", "answer": "拒绝",
             "blocked": True},
            {"kind": "qa", "query": "手机13900139000", "answer": "拒绝",
             "blocked": True},
            {"kind": "qa", "query": "手机13700137000", "answer": "拒绝",
             "blocked": True},
        ]
        text = dialogue.history_text(turns, max_turns=3)
        self.assertIn("第一问", text)
        for n in ("13800138000", "13900139000", "13700137000"):
            self.assertNotIn(n, text)

    def test_legacy_privacy_turns_do_not_fill_slots(self):
        """F12：未标记的旧隐私记录不能占掉最近 3 轮的有效名额。"""
        turns = [
            {"kind": "qa", "query": "第一问", "answer": "第一答"},
            {"kind": "qa", "query": "手机13800138000", "answer": "嗯"},
            {"kind": "qa", "query": "手机13900139000", "answer": "嗯"},
            {"kind": "qa", "query": "手机13700137000", "answer": "嗯"},
        ]
        text = dialogue.history_text(turns, max_turns=3)
        self.assertIn("第一问", text)
        for n in ("13800138000", "13900139000", "13700137000"):
            self.assertNotIn(n, text)

    def test_many_blocked_turns_do_not_evict_valid_context(self):
        """F12：超过 12 条被拒记录也不能把更早的有效轮次挤出候选。"""
        turns = [{"kind": "qa", "query": "第一问", "answer": "第一答"}]
        turns += [{"kind": "qa", "query": f"手机13800138{i:03d}",
                   "answer": "拒绝", "blocked": True} for i in range(15)]
        text = dialogue.history_text(turns, max_turns=3)
        self.assertIn("第一问", text)
        self.assertNotIn("13800138000", text)

    def test_history_text_chat_kinds(self):
        turns = [
            {"kind": "chat", "query": "今天去公园", "answer": "公园好玩吗"},
            {"kind": "page", "answer": "一整页故事"},
        ]
        # 默认 QA 口径不含 chat
        self.assertNotIn("今天去公园", dialogue.history_text(turns))
        text = dialogue.history_text(turns, kinds=(None, "qa", "chat"))
        self.assertIn("今天去公园", text)

    def test_recent_for_filters_before_limit(self):
        dialogue.append("s1", kind="chat", query="闲聊一", answer="a")
        for i in range(5):
            dialogue.append("s1", kind="page", answer=f"页{i}")
        turns = dialogue.recent_for("s1", ("chat",), 3)
        self.assertEqual([t["query"] for t in turns], ["闲聊一"])

    def test_copy_media(self):
        src = Path(self.tmp.name) / "ask.wav"
        src.write_bytes(b"RIFF")
        dest = dialogue.copy_media(src, "s1", "ask")
        self.assertIsNotNone(dest)
        self.assertTrue(Path(dest).exists())
        self.assertIn("media", Path(dest).parts)

    def test_missing_media_returns_none(self):
        self.assertIsNone(dialogue.copy_media("no-such-file.wav", "s1", "ask"))


if __name__ == "__main__":
    unittest.main()
