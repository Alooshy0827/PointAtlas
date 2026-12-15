"""交互音效板：Kenney UI Audio（CC0）本地短音效，独立声道。

设计口径：
- 绝不占用 voice 的短句声道与故事/回答 music，避免把短音效误判成 TTS；
- TTS 出声时自动压低音量（duck），不抢孩子正在听的内容；
- 素材缺失/混音器不可用/静音时全部静默返回 False；
- 单一回滚开关：POINTATLAS_SFX=0。
"""
from __future__ import annotations

import time
from pathlib import Path

from . import config as C

SOUND_DIR = Path(__file__).resolve().parent.parent / "assets" / "sfx"

# 语义名 → 文件；文件名对应 Kenney UI Audio 原包，均 CC0。
FILES = {
    "tap": "tap.ogg",          # 捏合/轻点确认
    "release": "release.ogg",  # 松开/收回
    "hover": "hover.ogg",      # 手指进入可点区域
    "page": "page.ogg",        # 翻页/发现新书
    "success": "success.ogg",  # 讲完/答对/完成
    "soft": "soft.ogg",        # 一般提示/进入探索
    "click": "click.ogg",      # 轻反馈
}


class SoundBoard:
    def __init__(self, enabled: bool | None = None, volume: float | None = None):
        self.enabled = C.SFX_ENABLED if enabled is None else bool(enabled)
        self.volume = C.SFX_VOLUME if volume is None else float(volume)
        self._sounds: dict[str, object] = {}
        self._channels: list = []
        self._next_ch = 0
        self._last: dict[str, float] = {}
        self._ready = False

    def preload(self) -> bool:
        if not self.enabled or self._ready:
            return self._ready
        try:
            from . import voice
            if not voice._ensure_mixer():        # noqa: SLF001 同包内复用
                return False
            import pygame
            pygame.mixer.set_num_channels(max(12, pygame.mixer.get_num_channels()))
            self._channels = [pygame.mixer.Channel(i) for i in range(8, 12)]
            for name, fname in FILES.items():
                path = SOUND_DIR / fname
                if path.exists():
                    self._sounds[name] = pygame.mixer.Sound(str(path))
            self._ready = bool(self._sounds)
        except Exception as exc:                 # noqa: BLE001
            print(f"[sfx] 音效初始化失败，静默降级：{exc}")
            self._ready = False
        return self._ready

    def play(self, name: str, volume: float = 1.0,
             cooldown: float = 0.06) -> bool:
        """播放语义音效；同名音效有最小间隔，防止捏合抖动连响。"""
        if not self.enabled:
            return False
        if not self._ready and not self.preload():
            return False
        snd = self._sounds.get(name)
        if snd is None or not self._channels:
            return False
        now = time.perf_counter()
        if now - self._last.get(name, 0.0) < cooldown:
            return False
        self._last[name] = now
        gain = self.volume * max(0.0, min(1.0, volume))
        try:
            from . import voice
            if voice.is_playing():               # TTS 优先，音效让路
                gain *= C.SFX_DUCK
        except Exception:                        # noqa: BLE001
            pass
        try:
            ch = self._channels[self._next_ch % len(self._channels)]
            self._next_ch += 1
            snd.set_volume(max(0.0, min(1.0, gain)))
            ch.play(snd)
            return True
        except Exception:                        # noqa: BLE001
            return False
