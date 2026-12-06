"""Kokoro 音色校准：枚举 sid → 检测有效性与性别（F0）。

voices.bin 没有公开的 name→sid 文档，社区也说法不一。与其猜，不如实测：
  - 合成太短 / 全静音 / 抛异常 → 无效 sid；
  - F0（基频）高的多为女声、低的为男声——中文男女声 F0 分布差距足够大。
"""
import numpy as np
import sherpa_onnx
import time

DIR = r"models/tts/kokoro-int8-multi-lang-v1_1"
TEXT = "你好呀，我们一起读绘本吧。"


def f0_est(x: np.ndarray, sr: int, fmin=70.0, fmax=450.0) -> float:
    x = x.astype(np.float64)
    x = x - x.mean()
    if np.abs(x).max() < 0.02:
        return 0.0
    corr = np.correlate(x, x, "full")[len(x) - 1:]
    lo, hi = int(sr / fmax), min(int(sr / fmin), len(corr) - 1)
    if hi <= lo:
        return 0.0
    seg = corr[lo:hi]
    if seg.max() <= 0:
        return 0.0
    return sr / (lo + int(seg.argmax()))


t0 = time.perf_counter()
tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
    model=sherpa_onnx.OfflineTtsModelConfig(
        kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
            model=DIR + "/model.int8.onnx",
            voices=DIR + "/voices.bin",
            tokens=DIR + "/tokens.txt",
            lexicon=DIR + "/lexicon-zh.txt",
            dict_dir=DIR + "/dict",
            data_dir=DIR + "/espeak-ng-data",
        ),
        num_threads=4, provider="cpu",
    ),
    rule_fsts=DIR + "/date-zh.fst," + DIR + "/number-zh.fst," + DIR + "/phone-zh.fst",
))
print(f"加载 {time.perf_counter()-t0:.1f}s  num_speakers={tts.num_speakers}")

n = min(int(tts.num_speakers), 260)
rows = []
for sid in range(n):
    try:
        t0 = time.perf_counter()
        a = tts.generate(TEXT, sid=sid, speed=1.0)
        dt = time.perf_counter() - t0
        x = np.asarray(a.samples, dtype=np.float32)
        sr = int(a.sample_rate)
        dur = x.shape[0] / sr if sr else 0.0
        rms = float(np.sqrt((x ** 2).mean())) if x.size else 0.0
        f0 = f0_est(x, sr) if rms > 0.01 else 0.0
        if dur < 0.3 or rms < 0.005:
            rows.append((sid, "INVALID", dur, rms, f0, dt))
        else:
            rows.append((sid, "ok", dur, rms, f0, dt))
    except Exception as exc:
        rows.append((sid, f"ERR:{str(exc)[:30]}", 0, 0, 0, 0))

ok = [r for r in rows if r[1] == "ok"]
female = sorted([r for r in ok if 170 <= r[4] <= 400], key=lambda r: -r[4])
male = sorted([r for r in ok if 70 <= r[4] < 170], key=lambda r: -r[4])
print(f"总 {n} | 有效 {len(ok)} | 女声候选 {len(female)} | 男声候选 {len(male)}")
print("--- 女声候选（F0 高→低，前 8）---")
for sid, _, dur, rms, f0, dt in female[:8]:
    print(f"  sid={sid:3d}  F0={f0:.0f}Hz  时长{dur:.2f}s  合成{dt*1000:.0f}ms")
print("--- 男声候选（F0 高→低，前 8）---")
for sid, _, dur, rms, f0, dt in male[:8]:
    print(f"  sid={sid:3d}  F0={f0:.0f}Hz  时长{dur:.2f}s  合成{dt*1000:.0f}ms")
invalid = [r for r in rows if r[1] != "ok"]
print(f"无效/异常 sid 数 {len(invalid)}（示例 {[r[0] for r in invalid[:10]]}）")
