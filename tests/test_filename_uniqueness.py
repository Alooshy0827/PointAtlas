"""§12.2 修复回归：pinyin_/qa_ 毫秒级文件名撞名。

两个生成点原先只用 int(time.time()*1000) 做文件名，同一毫秒内的并发/快速连发
会写出互相覆盖的文件。修复后追加 6 位 uuid 后缀，保证唯一。本测试冻结 time.time
使两次调用的毫秒戳完全相同，从而验证"唯一性来自 uuid 后缀"而非时间戳。
"""
import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class TestFilenameUniqueness(unittest.TestCase):
    def test_qa_filename_unique_within_same_ms(self):
        import backend.scheduler as sch
        frozen = 1700000000000.0
        with mock.patch.object(sch.time, "time", return_value=frozen), \
             mock.patch("backend.agents.speech.speak_to_file") as msp:
            msp.return_value = None
            sched = sch.Scheduler()

            async def run():
                a = await sched._speak_answer("你好")
                b = await sched._speak_answer("世界")
                return a[0], b[0]

            pa, pb = asyncio.run(run())
            self.assertIsNotNone(pa)
            self.assertIsNotNone(pb)
            na, nb = Path(pa).name, Path(pb).name
            self.assertNotEqual(na, nb, "同一毫秒内两次 qa 生成应得到不同文件名")
            self.assertTrue(na.startswith("qa_"))
            self.assertIn("_", na, "qa 文件名应含 uuid 后缀")
            self.assertIn("_", nb, "qa 文件名应含 uuid 后缀")

    def test_pinyin_filename_unique_within_same_ms(self):
        import backend.main as m
        from fastapi.testclient import TestClient

        fake_ann = mock.MagicMock()
        fake_ann.size = (10, 10)
        fake_ann.to_dict.return_value = {}
        captured = []

        def fake_save(img, out, *a, **k):
            captured.append(Path(out))

        frozen = 1700000000.0
        import backend.agents.pinyin_label as pl
        with mock.patch.object(m.time, "time", return_value=frozen), \
             mock.patch.object(pl, "annotate", return_value=fake_ann), \
             mock.patch.object(pl, "annotate_inplace",
                               return_value=fake_ann), \
             mock.patch.object(pl, "compose",
                               return_value=mock.MagicMock()), \
             mock.patch.object(pl, "save", side_effect=fake_save):
            client = TestClient(m.app)
            r1 = client.post("/api/pinyin", data={"text": "你好"})
            r2 = client.post("/api/pinyin", data={"text": "世界"})

        self.assertEqual(len(captured), 2, "应捕获两次 save 的目标路径")
        n1, n2 = captured[0].name, captured[1].name
        self.assertNotEqual(n1, n2, "同一毫秒内两次 pinyin 生成应得到不同文件名")
        self.assertTrue(n1.startswith("pinyin_"))
        self.assertIn("_", n1, "pinyin 文件名应含 uuid 后缀")
        self.assertIn("_", n2, "pinyin 文件名应含 uuid 后缀")

    def test_say_filename_unique_within_same_ms(self):
        """say_{ms}.wav 曾只有毫秒戳：快速连发互覆。修复后应带 uuid 后缀。"""
        import backend.scheduler as sch
        frozen = 1700000000000.0
        with mock.patch.object(sch.time, "time", return_value=frozen), \
             mock.patch("backend.agents.speech.speak_to_file") as msp:
            msp.return_value = None
            sched = sch.Scheduler()

            async def run():
                a = await sched.say("第一句")
                b = await sched.say("第二句")
                return a, b

            pa, pb = asyncio.run(run())
            na, nb = Path(pa).name, Path(pb).name
            self.assertNotEqual(na, nb, "同一毫秒内两次 say 应得到不同文件名")
            self.assertTrue(na.startswith("say_"))
            self.assertGreater(na.count("_"), 1, "say 文件名应含 uuid 后缀")
            self.assertGreater(nb.count("_"), 1, "say 文件名应含 uuid 后缀")

    def test_touch_filename_unique_within_same_ms(self):
        """touch_{ms}.wav 曾只有毫秒戳：孩子快速连点两个物件会互覆音频。"""
        import types
        import backend.scheduler as sch
        from backend.agents import retrieval

        content = types.SimpleNamespace(
            scene="草地上有一只兔子", text="小兔子在草地上。",
            objects=[], characters=[], video_index=[], image_path="")
        captured = []

        async def run(sched):
            await sched.touch_recognize("p1", 0.5, 0.5)
            await sched.touch_recognize("p1", 0.6, 0.6)

        frozen = 1700000000000.0
        with mock.patch.object(sch.cache, "get", return_value=content), \
             mock.patch.object(retrieval, "recognize_touch",
                               return_value={"matched": False,
                                             "description": "一只兔子"}), \
             mock.patch.object(sch.time, "time", return_value=frozen), \
             mock.patch("backend.agents.speech.speak_to_file",
                        side_effect=lambda t, o: captured.append(Path(o))):
            asyncio.run(run(sch.Scheduler()))

        self.assertEqual(len(captured), 2, "应产生两次 touch 音频")
        n1, n2 = captured[0].name, captured[1].name
        self.assertNotEqual(n1, n2, "同一毫秒内两次 touch 应得到不同文件名")
        self.assertTrue(n1.startswith("touch_"))
        self.assertGreater(n1.count("_"), 1, "touch 文件名应含 uuid 后缀")


if __name__ == "__main__":
    unittest.main()
