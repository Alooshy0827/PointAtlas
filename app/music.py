"""背景乐：程序化生成的五声音阶轻垫乐，温暖陪伴、低资源、阅读态不打扰。

为什么程序化合成而不是放素材：
  - 零外部音频文件、零版权风险、零新依赖（仅 numpy）；
  - 一次性合成落盘，之后由 pygame 独立声道循环播放，无逐帧 CPU 合成开销；
  - 所有频率分量都取循环基频的整数倍，整段信号以循环时长为周期，首尾无缝。

安全边界（见 config.MUSIC_* 与 voice.play_music）：
  - 走独立 pygame 声道，绝不占用故事/回答的 mixer.music（主循环靠它判结束）；
  - 只在非阅读氛围态播放，TTS 出声/家长静音即停；
  - 合成峰值压到 0.12，再乘音量 0.22，有效 RMS 远低于麦克风本底与 VAD 阈值，
    不会被常开麦克风当成孩子说话，始终保留"一直捕捉"。
  - 默认开启；POINTATLAS_MUSIC=0 是单一回滚开关，回到无背景乐。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import config as C
from . import voice

# 合成峰值：刻意压低，确保有效音量远低于麦克风本底（≈0.09 RMS）。
_PEAK = 0.12
# 五声音阶（A3 C4 E4 G4）：无半音冲突，怎么叠加都协和，适合儿童环境垫乐。
_NOTES = (220.0, 261.63, 329.63, 392.0)


def render_ambient(seconds: float = 16.0, sr: int = 24000) -> np.ndarray:
    """合成一段可无缝循环的轻垫乐，返回 float32 单声道、峰值 _PEAK。

    每个音的频率取循环基频 f0=1/seconds 的整数倍，慢速起伏（LFO）也取 f0 的
    整数倍：整段信号以 seconds 为周期，循环拼接处相位连续，无咔哒声。
    """
    seconds = max(1.0, float(seconds))
    sr = max(8000, int(sr))
    n = int(seconds * sr)
    t = np.arange(n, dtype=np.float64) / sr
    f0 = 1.0 / seconds
    sig = np.zeros(n, dtype=np.float64)
    for i, note in enumerate(_NOTES):
        k = max(1, int(round(note / f0)))
        fk = k * f0
        # 每个音不同次数的慢起伏（1~4 次/循环），首尾相位一致
        swell = 0.55 + 0.45 * np.cos(2 * np.pi * (i + 1) * f0 * t + i)
        tone = np.sin(2 * np.pi * fk * t) + 0.25 * np.sin(2 * np.pi * 2 * fk * t)
        sig += swell * tone
    sig /= len(_NOTES)
    # 整体一次/循环的轻呼吸，仍是周期函数，不破坏无缝
    sig *= 0.8 + 0.2 * np.cos(2 * np.pi * f0 * t)
    peak = float(np.max(np.abs(sig))) or 1.0
    return (sig / peak * _PEAK).astype(np.float32)


class Music:
    """状态驱动的背景乐控制器：每帧喂 (是否氛围态, TTS是否在播, 是否静音)。

    纯逻辑 + 受守卫的 pygame 调用；混音器不可用/生成失败时静默降级，
    绝不抛异常打断主循环。enabled=False 时永远不播（默认回滚态）。
    """

    def __init__(self, track_path: str | Path, enabled: bool | None = None,
                 volume: float | None = None, loop_s: float | None = None,
                 sr: int | None = None):
        self.track_path = Path(track_path)
        self.enabled = C.MUSIC_ENABLED if enabled is None else bool(enabled)
        self.volume = C.MUSIC_VOLUME if volume is None else float(volume)
        self.loop_s = C.MUSIC_LOOP_S if loop_s is None else float(loop_s)
        self.sr = C.PLAYBACK_SR if sr is None else int(sr)
        self._playing = False
        self._ready = False
        self._failed = False
        self._play_fails = 0

    def _ensure_track(self) -> bool:
        if self._failed:
            # 合成/落盘失败过就不再每帧重试：render_ambient 是 16 s×24 kHz 的
            # numpy 运算，每帧重跑会拖垮帧率。进程内静默降级，重启再试。
            return False
        if self._ready:
            return True
        try:
            if not self.track_path.exists():
                data = render_ambient(self.loop_s, self.sr)
                voice.write_audio(self.track_path, data, self.sr)
            self._ready = True
        except Exception as exc:
            print(f"[music] 背景乐生成失败：{exc}")
            self._failed = True
        return self._ready

    def update(self, ambient: bool, tts_playing: bool, muted: bool) -> None:
        if not self.enabled:
            if self._playing:
                self.stop()
            return
        want = bool(ambient) and not tts_playing and not muted
        if want:
            if not self._playing:
                if self._ensure_track():
                    if voice.play_music(self.track_path, self.volume, loops=-1):
                        self._playing = True
                        self._play_fails = 0
                    else:
                        # 轨道存在但播不出来（多为损坏/半截文件）：重试几次仍
                        # 失败就停，避免每帧重新加载 16 s wav 拖慢主循环。
                        self._play_fails += 1
                        if self._play_fails >= 3:
                            self._failed = True
            else:
                voice.set_music_volume(self.volume)
        elif self._playing:
            self.stop()

    def stop(self) -> None:
        voice.stop_music()
        self._playing = False

    @property
    def playing(self) -> bool:
        return self._playing