"""显示器枚举：DPI 感知必须在 EnumDisplayMonitors 之前声明。"""
import unittest
from unittest import mock

from app import display


class TestDpiAwareness(unittest.TestCase):
    def test_dpi_set_before_monitor_enum(self):
        # 非 100% 缩放下，先枚举再设 DPI 会拿到逻辑分辨率（1920→1280），
        # 投影几何全偏。这里只验证调用顺序：SetProcessDpiAwareness 先于枚举。
        fake = mock.Mock()
        fake.user32.EnumDisplayMonitors.return_value = 0
        with mock.patch.object(display, "_dpi_done", False), \
                mock.patch.multiple(display.ctypes, create=True, windll=fake,
                                    WINFUNCTYPE=getattr(display.ctypes, "WINFUNCTYPE",
                                                        display.ctypes.CFUNCTYPE)):
            display.list_monitors()
        names = [c[0] for c in fake.mock_calls]
        self.assertIn("shcore.SetProcessDpiAwareness", names)
        self.assertIn("user32.EnumDisplayMonitors", names)
        self.assertLess(names.index("shcore.SetProcessDpiAwareness"),
                        names.index("user32.EnumDisplayMonitors"))

    def test_dpi_only_set_once(self):
        fake = mock.Mock()
        fake.user32.EnumDisplayMonitors.return_value = 0
        with mock.patch.object(display, "_dpi_done", False), \
                mock.patch.multiple(display.ctypes, create=True, windll=fake,
                                    WINFUNCTYPE=getattr(display.ctypes, "WINFUNCTYPE",
                                                        display.ctypes.CFUNCTYPE)):
            display.list_monitors()
            display.list_monitors()
        dpi_calls = [c for c in fake.mock_calls
                     if c[0] == "shcore.SetProcessDpiAwareness"]
        self.assertEqual(len(dpi_calls), 1)


if __name__ == "__main__":
    unittest.main()