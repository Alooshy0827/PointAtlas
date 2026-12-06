"""语音调节应用层：慢/快调语速（同步能力层），大声/小声调播放总闸，都有界。

不构造完整 App（pygame/相机太重），用桩对象驱动真实的 App._adjust_voice /
_on_asr 与 BackendClient.set_tts_speed。
"""
import unittest
from types import SimpleNamespace
from unittest import mock

from app import config as C
from app import intent, main as main_mod, state, voice


def _adjust_stub(speed=1.0):
    said, hints, synced = [], [], []
    stub = SimpleNamespace(
        _tts_speed=speed,
        backend=SimpleNamespace(set_tts_speed=lambda s: synced.append(s)),
        _say_async=lambda text: said.append(text),
        _voice_hint=lambda text, now=None: hints.append(text),
    )
    return stub, said, hints, synced


class TestAdjustVoiceSpeed(unittest.TestCase):
    def test_slower_decreases_and_syncs(self):
        stub, said, hints, synced = _adjust_stub(1.0)
        main_mod.App._adjust_voice(stub, intent.Intent.SLOWER)
        self.assertAlmostEqual(stub._tts_speed, 1.0 - C.VOICE_SPEED_STEP)
        self.assertEqual(synced, [stub._tts_speed])
        self.assertEqual(said, [C.VOICE_SLOWER_TEXT])
        self.assertEqual(hints, [C.VOICE_SLOWER_TEXT])

    def test_faster_increases_and_syncs(self):
        stub, said, _, synced = _adjust_stub(1.0)
        main_mod.App._adjust_voice(stub, intent.Intent.FASTER)
        self.assertAlmostEqual(stub._tts_speed, 1.0 + C.VOICE_SPEED_STEP)
        self.assertEqual(synced, [stub._tts_speed])
        self.assertEqual(said, [C.VOICE_FASTER_TEXT])

    def test_slower_clamped_at_min(self):
        stub, _, _, synced = _adjust_stub(C.VOICE_SPEED_MIN)
        main_mod.App._adjust_voice(stub, intent.Intent.SLOWER)
        self.assertAlmostEqual(stub._tts_speed, C.VOICE_SPEED_MIN)
        self.assertEqual(synced, [C.VOICE_SPEED_MIN])

    def test_faster_clamped_at_max(self):
        stub, _, _, _ = _adjust_stub(C.VOICE_SPEED_MAX)
        main_mod.App._adjust_voice(stub, intent.Intent.FASTER)
        self.assertAlmostEqual(stub._tts_speed, C.VOICE_SPEED_MAX)


class TestAdjustVoiceVolume(unittest.TestCase):
    def setUp(self):
        self._saved = voice.get_volume()

    def tearDown(self):
        voice.set_volume(self._saved)

    def test_louder_increases(self):
        voice.set_volume(0.6)
        stub, said, _, synced = _adjust_stub()
        main_mod.App._adjust_voice(stub, intent.Intent.LOUDER)
        self.assertAlmostEqual(voice.get_volume(), 0.6 + C.VOICE_VOL_STEP)
        self.assertEqual(said, [C.VOICE_LOUDER_TEXT])
        self.assertEqual(synced, [])      # 音量纯本地，不同步能力层

    def test_quieter_decreases(self):
        voice.set_volume(0.6)
        stub, said, _, _ = _adjust_stub()
        main_mod.App._adjust_voice(stub, intent.Intent.QUIETER)
        self.assertAlmostEqual(voice.get_volume(), 0.6 - C.VOICE_VOL_STEP)
        self.assertEqual(said, [C.VOICE_QUIETER_TEXT])

    def test_louder_clamped_at_max(self):
        voice.set_volume(C.VOICE_VOL_MAX)
        stub, _, _, _ = _adjust_stub()
        main_mod.App._adjust_voice(stub, intent.Intent.LOUDER)
        self.assertAlmostEqual(voice.get_volume(), C.VOICE_VOL_MAX)

    def test_quieter_clamped_at_min(self):
        voice.set_volume(C.VOICE_VOL_MIN)
        stub, _, _, _ = _adjust_stub()
        main_mod.App._adjust_voice(stub, intent.Intent.QUIETER)
        self.assertAlmostEqual(voice.get_volume(), C.VOICE_VOL_MIN)


def _asr_stub(text, muted=False):
    adjusted, dropped = [], []
    machine = SimpleNamespace(state=state.State.S3, command=mock.MagicMock())
    stub = SimpleNamespace(
        _asr_pending=True, voice_mode="ptt", machine=machine,
        _parent_muted=muted, parent_mode=False,
        _adjust_voice=lambda it: adjusted.append(it),
        _voice_hint=lambda text, now=None: None,
        _say_async=lambda text: None,
        _drop_audio=lambda p: dropped.append(p),
    )
    payload = {"path": "x.wav", "direct": True, "res": {"text": text}}
    return stub, payload, adjusted, dropped


class TestVoiceAdjustDispatch(unittest.TestCase):
    def test_routes_to_adjust_not_state_machine(self):
        stub, payload, adjusted, dropped = _asr_stub("慢一点")
        main_mod.App._on_asr(stub, payload, 1000.0)
        self.assertEqual(adjusted, [intent.Intent.SLOWER])
        stub.machine.command.assert_not_called()
        self.assertEqual(dropped, ["x.wav"])
        self.assertFalse(stub._asr_pending)

    def test_parent_mute_blocks_voice_adjust(self):
        stub, payload, adjusted, _ = _asr_stub("大声一点", muted=True)
        main_mod.App._on_asr(stub, payload, 1000.0)
        self.assertEqual(adjusted, [])      # 家长静音期间孩子调节也被挡住
        stub.machine.command.assert_not_called()

    def test_stale_asr_result_is_dropped(self):
        # 超时/新一句已提交后，旧识别晚到不能执行，也不能清掉新任务的 pending
        stub, payload, adjusted, dropped = _asr_stub("下一页")
        stub._asr_seq = 2
        payload["seq"] = 1
        main_mod.App._on_asr(stub, payload, 1000.0)
        self.assertEqual(adjusted, [])
        self.assertEqual(dropped, ["x.wav"])
        self.assertTrue(stub._asr_pending)


class TestEchoGuard(unittest.TestCase):
    """设备自己的 TTS 不能灌回麦克风变成自问自答。

    收句要等 0.7 s 静音，TTS 结束时那句话往往还没切完；必须按**句子起点**
    判定回声，按切完时刻判会漏。
    """

    def _stub(self, caps):
        submitted, dropped = [], []
        stub = SimpleNamespace(
            listener=SimpleNamespace(drain=lambda: list(caps)),
            _asr_pending=False, _ptt=None, _ptt_active=False,
            calib_wizard=SimpleNamespace(active=False),
            drift=SimpleNamespace(active=False),
            _audio_last_t=100.0,
            _drop_audio=lambda p: dropped.append(p),
            _submit_voice=lambda p: submitted.append(p),
            _voice_hint=lambda *a, **k: None,
        )
        return stub, submitted, dropped

    def test_echo_started_during_tts_dropped_after_stop(self):
        # 句子 99.0 s 开口（TTS 还在播），101.0 s 才切完；TTS 100.0 s 已停
        caps = [voice.Captured("x.wav", 99.0, 101.0)]
        stub, submitted, dropped = self._stub(caps)
        with mock.patch.object(voice, "is_playing", return_value=False), \
                mock.patch.object(voice, "short_playing", return_value=False):
            main_mod.App._poll_listener(stub, 101.0)
        self.assertEqual(dropped, ["x.wav"])
        self.assertEqual(submitted, [])

    def test_reply_started_after_guard_is_kept(self):
        late = 100.0 + C.VOICE_ECHO_GUARD_S + 0.1
        caps = [voice.Captured("y.wav", late, late + 1.0)]
        stub, submitted, dropped = self._stub(caps)
        with mock.patch.object(voice, "is_playing", return_value=False), \
                mock.patch.object(voice, "short_playing", return_value=False):
            main_mod.App._poll_listener(stub, late + 1.0)
        self.assertEqual(dropped, [])
        self.assertEqual(submitted, ["y.wav"])

    def test_preroll_does_not_extend_echo_guard(self):
        # 带 0.3 s 预卷的 start 在回声窗内，但真正开口已经过窗：必须接住
        caps = [voice.Captured("z.wav", 100.1, 101.0, 100.4)]
        stub, submitted, dropped = self._stub(caps)
        with mock.patch.object(voice, "is_playing", return_value=False), \
                mock.patch.object(voice, "short_playing", return_value=False):
            main_mod.App._poll_listener(stub, 101.0)
        self.assertEqual(dropped, [])
        self.assertEqual(submitted, ["z.wav"])


class TestBackendSetTtsSpeed(unittest.TestCase):
    def test_off_returns_none(self):
        client = main_mod.BackendClient(mode="off")
        self.assertIsNone(client.set_tts_speed(0.8))

    def test_http_posts_speed(self):
        client = main_mod.BackendClient(mode="off")
        client.mode = "http"
        resp = mock.MagicMock()
        resp.json.return_value = {"speed": 0.8}
        client._post = mock.MagicMock(return_value=resp)
        self.assertEqual(client.set_tts_speed(0.8), 0.8)
        client._post.assert_called_once_with("/api/voice/speed",
                                             timeout=3.0,
                                             data={"speed": 0.8})
        resp.raise_for_status.assert_called_once()

    def test_http_failure_returns_none(self):
        client = main_mod.BackendClient(mode="off")
        client.mode = "http"
        client._post = mock.MagicMock(side_effect=RuntimeError("连不上"))
        self.assertIsNone(client.set_tts_speed(0.8))

    def test_direct_calls_speech_set_speed(self):
        client = main_mod.BackendClient(mode="off")
        client.mode = "direct"
        with mock.patch("backend.agents.speech.set_speed", return_value=0.8) as m:
            self.assertEqual(client.set_tts_speed(0.8), 0.8)
        m.assert_called_once_with(0.8)


if __name__ == "__main__":
    unittest.main()