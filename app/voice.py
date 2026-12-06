"""音频播放、录音与端点检测。

约定（README §10-8）：新代码读音频文件**一律用 soundfile**，
不要用 torchaudio / librosa / scipy.io.wavfile，避免被 tts.py 的
torchaudio.load monkey patch 影响，也避免额外依赖。

播放用 pygame.mixer；录音用 sounddevice（未安装时给出可读错误，
主循环会降级为“不做语音问答”，不影响其他功能）。
"""

from __future__ import annotations

import os
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from . import config as C

_mixer_ok: bool | None = None

# 播放总闸（孩子"大声/小声"调节）：作用于故事/回答/短句所有声道。
# 下限不为 0——全静音是家长指令（_parent_muted），孩子只能调到较轻。
_master_volume: float = 1.0
VOL_MIN: float = 0.2
VOL_MAX: float = 1.0


def get_volume() -> float:
    return _master_volume


def set_volume(volume: float) -> float:
    """设置总音量并夹到 [VOL_MIN, VOL_MAX]；正在播的音乐立即生效。"""
    global _master_volume
    _master_volume = max(VOL_MIN, min(VOL_MAX, float(volume)))
    if _mixer_ok:
        try:
            import pygame
            pygame.mixer.music.set_volume(_master_volume)
        except Exception:
            pass
    return _master_volume


def _vol(volume: float) -> float:
    """把调用方音量乘上总闸，再夹到 pygame 的 [0,1]。"""
    return max(0.0, min(1.0, float(volume) * _master_volume))


# ---------- 读 / 写 ----------

def read_audio(path: str | Path) -> tuple[np.ndarray, int]:
    """读音频，返回 (float32 单声道/多声道, 采样率)。"""
    data, sr = sf.read(str(path), dtype="float32", always_2d=False)
    return data, int(sr)


def duration(path: str | Path) -> float:
    info = sf.info(str(path))
    return info.frames / float(info.samplerate)


def write_audio(path: str | Path, data: np.ndarray, sr: int) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 半截 wav 会被播放端/缓存判断当成可用音频（背景乐、故事都只看 exists()），
    # 写唯一 tmp 再原子替换；失败时旧文件保持完整。
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.part")
    try:
        sf.write(str(tmp), data, sr,
                 format=(path.suffix.lstrip(".").upper() or "WAV"))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def rms(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


# ---------- 播放 ----------

def _ensure_mixer() -> bool:
    global _mixer_ok
    if _mixer_ok is not None:
        return _mixer_ok
    try:
        import pygame

        if not pygame.mixer.get_init():
            pygame.mixer.init(frequency=C.PLAYBACK_SR, size=-16, channels=2,
                              buffer=1024)
        _mixer_ok = pygame.mixer.get_init() is not None
    except Exception as exc:
        print(f"[voice] 混音器不可用（无音频输出）：{exc}")
        _mixer_ok = False
    return _mixer_ok


def play(path: str | Path, volume: float = 1.0, loops: int = 0) -> bool:
    """播放一个音频文件；同一时刻只播一条（新的会打断旧的）。"""
    path = Path(path)
    if not path.exists():
        print(f"[voice] 音频不存在：{path}")
        return False
    if not _ensure_mixer():
        return False
    try:
        import pygame

        # 故事/回答开始时先收掉短句提示，避免提示音和故事叠在一起。
        stop_short()
        _restore_music_volume()
        pygame.mixer.music.stop()
        pygame.mixer.music.load(str(path))
        pygame.mixer.music.set_volume(_vol(volume))
        pygame.mixer.music.play(loops=loops)
        return True
    except Exception as exc:
        print(f"[voice] 播放失败：{exc}")
        return False


def stop():
    if _ensure_mixer():
        import pygame
        pygame.mixer.music.stop()
    stop_short()
    _restore_music_volume()


def pause():
    if _ensure_mixer():
        import pygame
        pygame.mixer.music.pause()


def resume():
    if _ensure_mixer():
        import pygame
        pygame.mixer.music.unpause()


def is_playing() -> bool:
    if _mixer_ok is None and not _ensure_mixer():
        return False
    try:
        import pygame
        return bool(pygame.mixer.music.get_busy())
    except Exception:
        return False


# ---------- 短句 / 提示音（独立声道） ----------

_short_ch = None
_duck_token = 0
_duck_old_vol: float | None = None


def _restore_music_volume():
    """恢复被短句提示压低的音乐音量（故事/回答开始或清理时调用）。"""
    global _duck_token, _duck_old_vol
    _duck_token += 1          # 让仍在等待的 restore 线程失效
    if _duck_old_vol is None:
        return
    try:
        import pygame
        pygame.mixer.music.set_volume(_duck_old_vol)
    except Exception:                                # noqa: BLE001
        pass
    _duck_old_vol = None


def _duck_music_for(path: str | Path):
    """短句提示播放期间把故事/回答压低，避免两段人声同音量叠在一起。"""
    global _duck_token, _duck_old_vol
    try:
        import pygame
        if not pygame.mixer.music.get_busy():
            return
        _duck_token += 1
        token = _duck_token
        if _duck_old_vol is None:
            _duck_old_vol = float(pygame.mixer.music.get_volume())
        pygame.mixer.music.set_volume(max(0.05, _duck_old_vol * 0.25))
        wait = max(0.2, duration(path) + 0.25)

        def restore():
            time.sleep(wait)
            if token != _duck_token:
                return
            _restore_music_volume()

        threading.Thread(target=restore, daemon=True,
                         name="voice-duck-restore").start()
    except Exception:                                # noqa: BLE001
        pass


def _ensure_short_channel():
    """短句反馈/提示音专用声道，与 music（故事/回答）完全隔离。

    故事/回答走 pygame.mixer.music，主循环靠 music.get_busy() 判"讲完没"。
    短句若也挤占 music，播完会让 get_busy() 变 False，被误判成故事/回答
    提前结束（story_done/answer_done）。独立 Sound 声道根治这个串扰。
    """
    global _short_ch
    if not _ensure_mixer():
        return None
    if _short_ch is None:
        import pygame
        pygame.mixer.set_num_channels(max(8, pygame.mixer.get_num_channels()))
        _short_ch = pygame.mixer.Channel(0)
    return _short_ch


def play_short(path: str | Path, volume: float = 1.0) -> bool:
    """播放短句/提示音：独立声道，不打断也不冒充故事/回答。"""
    path = Path(path)
    if not path.exists():
        return False
    ch = _ensure_short_channel()
    if ch is None:
        return False
    try:
        import pygame
        snd = pygame.mixer.Sound(str(path))
        snd.set_volume(_vol(volume))
        _duck_music_for(path)
        ch.play(snd)
        return True
    except Exception as exc:
        print(f"[voice] 短句播放失败：{exc}")
        return False


def beep(freq: float = 880.0, dur: float = 0.3, volume: float = 0.4,
         samplerate: int = 24000) -> None:
    """合成一声短提示音（非阻塞）。用于实机测试的「开始」提醒。"""
    try:
        import sounddevice as sd
        t = np.arange(int(samplerate * dur)) / samplerate
        env = np.minimum(1.0, np.minimum(t / 0.02, (dur - t) / 0.05))
        sig = (volume * env * np.sin(2 * np.pi * freq * t)).astype(np.float32)
        sd.play(sig, samplerate=samplerate)
    except Exception as exc:
        print(f"[voice] 提示音不可用：{exc}")


def start_cue() -> None:
    """测试开始前的听觉提醒：低叮=准备，高叮=开始（随后立即采集）。

    两声之间留 ~0.9 s 让人 orient；高叮后再留 0.5 s 让余音散尽再开麦/开相机，
    避免提示音本身被采进去造成假触发。
    """
    beep(660.0, 0.25)
    time.sleep(0.9)
    beep(990.0, 0.25)
    time.sleep(0.5)


def stop_short():
    if _short_ch is not None:
        try:
            _short_ch.stop()
        except Exception:
            pass


def short_playing() -> bool:
    """短句声道（Channel 0）是否在播。

    陪伴闲聊回答与短句反馈都走这个声道，不是 mixer.music；
    常开麦克风的回声防护必须把它算进来，否则设备自己说的话会被采进去。
    """
    if _short_ch is None:
        return False
    try:
        return bool(_short_ch.get_busy())
    except Exception:
        return False


# ---------- 背景乐（独立声道，与故事/回答的 music 通道完全隔离） ----------

_music_ch = None


def _ensure_music_channel():
    """背景乐专用声道（Channel 1），与短句 Channel 0、故事 mixer.music 三者隔离。

    故事/回答靠 mixer.music.get_busy() 判结束；背景乐若挤占 music 会让它永远
    busy，故事永远判不了"讲完"。独立 Sound 声道根治这个串扰，且可无限循环。
    """
    global _music_ch
    if not _ensure_mixer():
        return None
    if _music_ch is None:
        import pygame
        pygame.mixer.set_num_channels(max(8, pygame.mixer.get_num_channels()))
        _music_ch = pygame.mixer.Channel(1)
    return _music_ch


def play_music(path: str | Path, volume: float = 1.0, loops: int = -1) -> bool:
    """循环播放背景乐：独立声道，不打断也不冒充故事/回答。"""
    path = Path(path)
    if not path.exists():
        return False
    ch = _ensure_music_channel()
    if ch is None:
        return False
    try:
        import pygame
        snd = pygame.mixer.Sound(str(path))
        ch.set_volume(_vol(volume))
        ch.play(snd, loops=loops)
        return True
    except Exception as exc:
        print(f"[voice] 背景乐播放失败：{exc}")
        return False


def set_music_volume(volume: float) -> None:
    if _music_ch is not None:
        try:
            _music_ch.set_volume(_vol(volume))
        except Exception:
            pass


def stop_music():
    if _music_ch is not None:
        try:
            _music_ch.stop()
        except Exception:
            pass


def music_playing() -> bool:
    if _music_ch is None:
        return False
    try:
        return bool(_music_ch.get_busy())
    except Exception:
        return False


# ---------- 录音 ----------

def record_to_file(seconds: float, path: str | Path,
                   samplerate: int = C.AUDIO_SR) -> Path:
    """录一段固定时长音频（16 kHz 单声道），返回文件路径。

    sounddevice 未安装时抛 RuntimeError，调用方应捕获并降级。
    """
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError(
            "未安装 sounddevice，无法录音。安装："
            "pip install sounddevice（或改用 /api/qa 上传音频）"
        ) from exc

    frames = int(seconds * samplerate)
    print(f"[voice] 录音 {seconds:.1f}s ...")
    data = sd.rec(frames, samplerate=samplerate, channels=C.AUDIO_CHANNELS,
                  dtype="float32")
    sd.wait()
    return write_audio(path, data.reshape(-1), samplerate)


class Recorder:
    """流式录音，供 VAD 打断使用；不依赖固定时长。"""

    def __init__(self, samplerate: int = C.AUDIO_SR):
        self.samplerate = samplerate
        self._stream = None
        self._chunks: list[np.ndarray] = []
        self.error: str | None = None

    @property
    def available(self) -> bool:
        try:
            import sounddevice as sd
            # 实检输入设备：麦克风被独占/被拔出/采样率不支持时不要假装可用。
            # sounddevice.PortAudioError 等异常统一在这里给出可读提示。
            sd.query_devices(kind="input")
            return True
        except ImportError:
            return False
        except Exception as exc:
            print(f"[voice] 输入设备不可用（PortAudioError 或设备被占用）：{exc}")
            return False

    def start(self):
        if not self.available:
            self.error = "未安装 sounddevice"
            raise RuntimeError(self.error)
        import sounddevice as sd

        # 说话键按住会触发按键重复、漏掉 KEYUP 也会再次 start：先关旧流，
        # 否则旧 InputStream 被覆盖却没人 close，PortAudio 流泄漏直到退出。
        if self._stream is not None:
            old = self._stream
            self._stream = None
            try:
                old.stop()
            except Exception:
                pass
            finally:
                try:
                    old.close()
                except Exception:
                    pass

        self._chunks = []

        def cb(indata, frames, time_info, status):
            self._chunks.append(indata.copy())

        self._stream = sd.InputStream(
            samplerate=self.samplerate,
            channels=C.AUDIO_CHANNELS,
            dtype="float32",
            callback=cb,
        )
        try:
            self._stream.start()
        except Exception:
            # 启动失败也要关掉已创建的流，不能把句柄留在 self._stream（F11）。
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None
            raise

    def stop(self) -> np.ndarray:
        stream = self._stream
        try:
            if stream is not None:
                stream.stop()
        finally:
            # stop 抛异常时仍要 close 并清引用，否则流泄漏、下一句永远启动失败。
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
                self._stream = None
        if not self._chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(self._chunks, axis=0).reshape(-1)

    def stop_to_file(self, path: str | Path) -> Path:
        return write_audio(path, self.stop(), self.samplerate)


# ---------- 端点检测 ----------

class VoiceActivity:
    """自适应 RMS 端点检测：先估本底噪声，超过 VAD_RMS_FACTOR 倍判为说话。

    VAD_RMS_FACTOR 是 ⚠️待实测值；本类不做“云 VAD”，只做本地快筛，
    真正识别仍由能力层 FunASR 的 FSMN-VAD 完成。
    """

    def __init__(self, factor: float = C.VAD_RMS_FACTOR,
                 calibrate_s: float = C.VAD_CALIBRATE_S):
        self.factor = factor
        self.calibrate_s = calibrate_s
        self.noise = 0.0
        self.calibrated = False
        self._calib_samples: list[float] = []

    def calibrate(self, samples: np.ndarray, sr: int):
        need = int(self.calibrate_s * sr)
        seg = samples[:need] if len(samples) > need else samples
        self.noise = max(rms(seg), 1e-5)
        self.calibrated = True

    def is_speech(self, samples: np.ndarray) -> bool:
        level = rms(samples)
        if not self.calibrated:
            self._calib_samples.append(level)
            if len(self._calib_samples) >= 5:
                self.noise = max(float(np.median(self._calib_samples)), 1e-5)
                self.calibrated = True
            return False
        return level > self.noise * self.factor

    def process_file(self, path: str | Path, frame_ms: float = 30.0) -> list[tuple[float, float]]:
        """返回语音段 [(start_s, end_s), ...]，用于可视化/打断判定。"""
        data, sr = read_audio(path)
        if data.ndim > 1:
            data = data.mean(axis=1)
        n = max(1, int(sr * frame_ms / 1000.0))
        segments = []
        in_speech = False
        start = 0.0
        for i in range(0, len(data), n):
            chunk = data[i:i + n]
            speech = self.is_speech(chunk)
            t = i / sr
            if speech and not in_speech:
                in_speech = True
                start = t
            elif not speech and in_speech:
                in_speech = False
                segments.append((start, t))
        if in_speech:
            segments.append((start, len(data) / sr))
        return segments


# ---------- 常开模式：VAD 切句 ----------

@dataclass(frozen=True)
class Utterance:
    """一段语音的起止时间（秒，调用方的时间轴）。"""

    start: float
    end: float
    # 真正第一个有声帧（不含 preroll）。回声保护必须用它：start 往前留了
    # 0.3 s 预卷，拿 start 比会让 TTS 结束后多静音整整一个预卷。
    voiced_start: float = 0.0

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


class UtteranceSegmenter:
    """逐帧能量 → 一句完整语音（纯逻辑，不碰麦克风，可单测）。

    规则：
      - 检测到开口时向前留 preroll，避免吞掉第一个字；
      - 连续静音超过 silence_ms 才收句，孩子句中换气不会被切断；
      - 有声帧总时长短于 min_speech_ms 的当咳嗽/碰撞丢掉；
      - 单句超过 max_utterance_s 强制切一刀，避免一直说把延迟拖长。
    """

    def __init__(self, frame_ms: float | None = None,
                 min_speech_ms: float | None = None,
                 silence_ms: float | None = None,
                 max_utterance_s: float | None = None,
                 preroll_s: float | None = None):
        self.frame_s = (C.ALWAYS_ON_FRAME_MS if frame_ms is None
                        else float(frame_ms)) / 1000.0
        self.min_speech_s = (C.ALWAYS_ON_MIN_SPEECH_S if min_speech_ms is None
                             else float(min_speech_ms) / 1000.0)
        self.silence_s = (C.ALWAYS_ON_SILENCE_MS if silence_ms is None
                          else float(silence_ms)) / 1000.0
        self.max_s = (C.ALWAYS_ON_MAX_UTTERANCE_S if max_utterance_s is None
                      else float(max_utterance_s))
        self.preroll_s = (C.ALWAYS_ON_PREROLL_S if preroll_s is None
                          else float(preroll_s))
        self._in_speech = False
        self._start = 0.0
        self._voiced_start = 0.0
        self._voiced = 0.0
        self._silence = 0.0
        self._last_voice = 0.0

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    def _reset(self):
        self._in_speech = False
        self._start = 0.0
        self._voiced_start = 0.0
        self._voiced = 0.0
        self._silence = 0.0
        self._last_voice = 0.0

    def push(self, speaking: bool, t: float) -> Utterance | None:
        """喂一帧判定结果；返回刚收完的一句（没有则 None）。"""
        if speaking:
            if not self._in_speech:
                self._in_speech = True
                self._start = max(0.0, t - self.preroll_s - self.frame_s)
                self._voiced_start = t
                self._voiced = 0.0
                self._silence = 0.0
            self._voiced += self.frame_s
            self._silence = 0.0
            self._last_voice = t + self.frame_s

            if self._last_voice - self._start >= self.max_s:
                seg = Utterance(self._start, self._last_voice,
                                self._voiced_start)
                self._reset()
                return seg if seg.duration >= self.min_speech_s else None
            return None

        if not self._in_speech:
            return None
        self._silence += self.frame_s
        if self._silence < self.silence_s:
            return None
        seg = Utterance(self._start, self._last_voice, self._voiced_start)
        voiced = self._voiced
        self._reset()
        return seg if voiced >= self.min_speech_s else None

    def flush(self, t: float) -> Utterance | None:
        """停止收音时把最后半句收掉（仍要满足最短时长）。"""
        if not self._in_speech:
            return None
        seg = Utterance(self._start, max(self._last_voice, t),
                        self._voiced_start)
        voiced = self._voiced
        self._reset()
        return seg if voiced >= self.min_speech_s else None


class SpectralDenoiser:
    """流式谱门降噪：对平稳本底噪声做谱减，抬高信噪比供 VAD/ASR 使用。

    实测麦克风本底是恒定嗡声+宽频噪声（RMS≈0.09，逐秒不变），人声几乎被淹没。
    平稳噪声正是谱减最擅长的情形：用滑动窗最小统计估每 bin 噪声功率，
    增益 = max(floor, 1 - α·noise_mag/mag)，噪声 bin 压到 floor、语音 bin 保留。
    分析窗 Hann + 50% overlap-add（合成矩形窗）保证增益=1 时完美重建。
    仅 numpy，CPU 开销可忽略；输出相对输入延迟一个 block（≈30ms）。
    """

    def __init__(self, samplerate: int, block: int,
                 alpha: float = C.DENOISE_SUBTRACT,
                 floor: float = C.DENOISE_FLOOR,
                 noise_win_s: float = C.DENOISE_NOISE_WIN_S):
        self.sr = int(samplerate)
        self.block = max(1, int(block))
        self.win = 2 * self.block
        # 周期 Hann：50% overlap 时 w[i]+w[i+B]==1，配合成矩形窗完美重建
        self._w = np.hanning(self.win + 1)[:-1]
        self.alpha = float(alpha)
        self.floor = float(floor)
        self._k = max(4, int(noise_win_s * self.sr / self.block))
        self._hist: list[np.ndarray] = []
        self._inbuf = np.zeros(self.win)
        self._ola = np.zeros(self.win)

    def process(self, block: np.ndarray) -> np.ndarray:
        b = self.block
        self._inbuf = np.concatenate([self._inbuf[b:], block])
        spec = np.fft.rfft(self._inbuf * self._w, n=self.win)
        mag = np.abs(spec)
        self._hist.append(mag * mag)
        if len(self._hist) > self._k:
            self._hist.pop(0)
        noise = np.min(np.stack(self._hist), axis=0)
        gain = np.maximum(self.floor, 1.0 - self.alpha * np.sqrt(noise) / (mag + 1e-8))
        rec = np.fft.irfft(spec * gain, n=self.win)
        self._ola += rec
        out = self._ola[:b].copy()
        self._ola = np.concatenate([self._ola[b:], np.zeros(b)])
        return out


@dataclass(frozen=True)
class Captured:
    """一句已落盘的语音，附带它在录音时间轴上的起止（perf_counter 秒）。"""

    path: Path
    start: float
    end: float
    voiced_start: float = 0.0


class AlwaysOnListener:
    """常开麦克风：后台线程做能量 VAD 切句，每句落一个 wav 放进队列。

    主循环只从 drain() 取路径，再交给能力层做 ASR；ASR 慢不会堵住渲染。
    sounddevice 未安装时 available=False，主循环自动退回按键说话。
    """

    def __init__(self, samplerate: int = C.AUDIO_SR, out_dir: str | Path | None = None,
                 factor: float = C.VAD_RMS_FACTOR):
        self.samplerate = int(samplerate)
        self.out_dir = Path(out_dir) if out_dir is not None else None
        self.vad = VoiceActivity(factor=factor)
        self.segmenter = UtteranceSegmenter()
        self._block = max(1, int(self.samplerate * self.segmenter.frame_s))
        self._denoise = (SpectralDenoiser(self.samplerate, self._block)
                         if C.VOICE_DENOISE else None)
        self.queue: queue.Queue[Captured] = queue.Queue(maxsize=C.ALWAYS_ON_QUEUE_MAX)
        self.error: str | None = None
        self._running = False
        self._stream = None
        self._thread: threading.Thread | None = None
        self._frames: queue.Queue = queue.Queue()

    @property
    def available(self) -> bool:
        try:
            import sounddevice as sd
            # 实检输入设备：麦克风被独占/被拔出/采样率不支持时不要假装可用。
            # sounddevice.PortAudioError 等异常统一在这里给出可读提示。
            sd.query_devices(kind="input")
            return True
        except ImportError:
            return False
        except Exception as exc:
            print(f"[voice] 输入设备不可用（PortAudioError 或设备被占用）：{exc}")
            return False

    # --- 生命周期 ---
    def start(self):
        if self._running:
            return
        if not self.available:
            self.error = "未安装 sounddevice"
            raise RuntimeError(self.error)
        import sounddevice as sd

        if self.out_dir is not None:
            self.out_dir.mkdir(parents=True, exist_ok=True)
        self._frames = queue.Queue()
        self._stop_evt = threading.Event()
        stream = None
        thread = None
        try:
            stream = sd.InputStream(
                samplerate=self.samplerate,
                channels=C.AUDIO_CHANNELS,
                dtype="float32",
                blocksize=self._block,
                callback=self._callback,
            )
            self._running = True
            stream.start()
            self._stream = stream
            thread = threading.Thread(target=self._worker,
                                      args=(self._stop_evt,),
                                      daemon=True, name="always-on-vad")
            thread.start()
            self._thread = thread
        except Exception as exc:
            # 创建/启动/起线程任一步失败：关闭已创建资源、复位状态，再抛出。
            self._running = False
            if stream is not None:
                try:
                    stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass
            self._stream = None
            self._thread = None
            self.error = f"常开麦克风启动失败：{exc}"
            raise

    def _callback(self, indata, frames, time_info, status):
        if not self._running:
            return
        mono = (indata[:, 0].copy() if indata.ndim > 1
                else indata.reshape(-1).copy())
        self._frames.put((time.perf_counter(), mono))

    def stop(self) -> bool:
        """停止并释放设备；返回线程是否在超时内退出（B05）。"""
        self._running = False
        evt = getattr(self, "_stop_evt", None)
        if evt is not None:
            evt.set()
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception as exc:
                print(f"[voice] 常开麦克风 stop 失败：{exc}")
            finally:
                try:
                    stream.close()
                except Exception as exc:
                    print(f"[voice] 常开麦克风 close 失败：{exc}")
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=2.0)
            if thread.is_alive():
                self.error = "常开监听线程未能在 2s 内退出"
                print(f"[voice] {self.error}")
                return False
        return True

    def drain(self) -> list[Captured]:
        out: list[Captured] = []
        while True:
            try:
                out.append(self.queue.get_nowait())
            except queue.Empty:
                return out

    # --- 后台线程 ---
    def _worker(self, stop: threading.Event | None = None):
        buf: deque[tuple[float, np.ndarray]] = deque()
        last_t = time.perf_counter()
        errors = 0
        while True:
            if stop is not None:
                if stop.is_set():
                    break
            elif not self._running and self._frames.empty():
                break
            try:
                t, samples = self._frames.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                last_t = t
                if self._denoise is not None:
                    samples = self._denoise.process(samples)
                buf.append((t, samples))
                keep = (C.ALWAYS_ON_MAX_UTTERANCE_S + C.ALWAYS_ON_PREROLL_S + 2.0)
                while buf and t - buf[0][0] > keep:
                    buf.popleft()

                speaking = self.vad.is_speech(samples)
                seg = self.segmenter.push(speaking, t)
                if seg is not None:
                    self._emit(seg, buf)
                errors = 0
            except Exception as exc:
                # 常开麦克风线程不能死：一次异常只丢这一帧，日志节流后继续听。
                errors += 1
                if errors == 1 or errors % 100 == 0:
                    print(f"[voice] 常开麦克风处理异常（累计 {errors} 次）：{exc}")

        # 停止时把最后半句收掉
        try:
            seg = self.segmenter.flush(last_t)
            if seg is not None:
                self._emit(seg, buf)
        except Exception as exc:
            print(f"[voice] 收尾最后半句失败：{exc}")

    def _emit(self, seg: Utterance, buf: deque[tuple[float, np.ndarray]]):
        parts: list[np.ndarray] = []
        for t, samples in buf:
            a = max(0, int((seg.start - t) * self.samplerate))
            b = min(len(samples), int((seg.end - t) * self.samplerate))
            if b > a:
                parts.append(samples[a:b])
        if not parts:
            return
        data = np.concatenate(parts)
        if rms(data) <= 0.0:
            return
        out_dir = self.out_dir
        if out_dir is None:
            return
        path = out_dir / f"utt_{int(time.time() * 1000)}.wav"
        try:
            write_audio(path, data, self.samplerate)
        except Exception as exc:
            print(f"[voice] 语音段落盘失败：{exc}")
            # 写到一半失败会留下半截 wav：它不会进队列，但会一直占着磁盘。
            path.unlink(missing_ok=True)
            return
        try:
            self.queue.put_nowait(Captured(path, seg.start, seg.end,
                                           seg.voiced_start))
        except queue.Full:
            # 队列满说明识别跟不上：丢最旧的一句，保住最新的
            try:
                old = self.queue.get_nowait()
                old.path.unlink(missing_ok=True)
            except queue.Empty:
                pass
            try:
                self.queue.put_nowait(Captured(path, seg.start, seg.end,
                                               seg.voiced_start))
            except queue.Full:
                path.unlink(missing_ok=True)


def now() -> float:
    return time.perf_counter()
