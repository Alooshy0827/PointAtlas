"""交互音效板离线测试：素材齐全、回滚开关、无设备静默降级。"""
import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from app import sfx


class TestSoundBoard(unittest.TestCase):
    def test_assets_exist(self):
        for name, fname in sfx.FILES.items():
            path = sfx.SOUND_DIR / fname
            self.assertTrue(path.exists(), f"缺少音效 {name}: {path}")
            self.assertGreater(path.stat().st_size, 1000)
        self.assertTrue((sfx.SOUND_DIR / "LICENSE_kenney_ui_audio.txt").exists())

    def test_disabled_is_noop(self):
        board = sfx.SoundBoard(enabled=False)
        self.assertFalse(board.play("tap"))
        self.assertFalse(board.preload())

    def test_play_never_raises(self):
        board = sfx.SoundBoard(enabled=True, volume=0.0)
        # 没有混音设备/素材时也应返回 False，而不是抛异常。
        self.assertIn(board.play("tap"), (True, False))


if __name__ == "__main__":
    unittest.main()
