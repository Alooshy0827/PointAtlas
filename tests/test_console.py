"""控制台加固：重定向到 GBK 时打印 emoji/生僻字不再崩溃。

复现根因——Windows 下 stdout 接到真实控制台是 UTF-8，但被重定向到管道/文件
时退回 locale（简体中文 = GBK）。标定告警 ⚠️、干跑 ✅❌、后端启动 ⚠️ 以及
LLM/OCR 回来的生僻字在 GBK 下会抛 UnicodeEncodeError，打断正常流程。
harden_stdio() 把流重设为 UTF-8（能编码任意字符）从根上消除崩溃。
"""
import io
import sys
import unittest

from app._console import harden_stdio

# 运行时真的会被打印的字符（calib_auto/main/run_web 的告警与干跑汇总）。
EMOJI = "⚠️✅❌"
RARE = "𠮷龘㵘"  # GBK 无法编码的生僻字，模拟 LLM/OCR 回传内容


def _gbk_stream() -> io.TextIOWrapper:
    """一个严格 GBK 的文本流，等价于被重定向到 GBK 管道的 stdout。"""
    return io.TextIOWrapper(io.BytesIO(), encoding="gbk", errors="strict")


class TestHardenStdio(unittest.TestCase):
    def setUp(self):
        self._saved = (sys.stdout, sys.stderr)

    def tearDown(self):
        sys.stdout, sys.stderr = self._saved

    def test_gbk_stream_crashes_on_emoji(self):
        """先证明根因真实存在：严格 GBK 流打印 emoji 必崩。"""
        s = _gbk_stream()
        with self.assertRaises(UnicodeEncodeError):
            s.write(EMOJI)
            s.flush()

    def test_harden_makes_emoji_and_rare_printable(self):
        out, err = _gbk_stream(), _gbk_stream()
        sys.stdout, sys.stderr = out, err
        harden_stdio()
        # 加固后不应再抛；且底层字节确实是 UTF-8。
        print(EMOJI, RARE)
        print(EMOJI, file=sys.stderr)
        sys.stdout.flush()
        sys.stderr.flush()
        self.assertEqual(out.encoding.lower().replace("-", ""), "utf8")
        self.assertEqual(err.encoding.lower().replace("-", ""), "utf8")
        decoded = out.buffer.getvalue().decode("utf-8")
        self.assertIn("⚠️", decoded)
        self.assertIn("𠮷", decoded)

    def test_harden_tolerates_unreconfigurable_stream(self):
        """流被换成没有 reconfigure 的对象时，加固静默跳过、绝不自己崩。"""
        sys.stdout = io.StringIO()      # 无 reconfigure -> AttributeError
        sys.stderr = object()           # 连 write 都没有
        harden_stdio()                  # 不应抛
        self.assertIsInstance(sys.stdout, io.StringIO)

    def test_harden_is_idempotent(self):
        out = _gbk_stream()
        sys.stdout = out
        harden_stdio()
        harden_stdio()                  # 重复调用安全
        print(EMOJI)
        sys.stdout.flush()
        self.assertIn("✅", out.buffer.getvalue().decode("utf-8"))


if __name__ == "__main__":
    unittest.main()