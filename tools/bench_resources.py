"""测量 OCR、注音、TTS 和 ASR 的常驻内存与耗时。"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def bench(fn, n=3):
    """返回 (单次墙钟 ms, 单次 CPU ms, CPU/墙钟 倍数)。"""
    p0, c0 = time.perf_counter(), time.process_time()
    for _ in range(n):
        fn()
    p1, c1 = time.perf_counter(), time.process_time()
    wall = (p1 - p0) / n * 1000
    cpu = (c1 - c0) / n * 1000
    return wall, cpu, (cpu / wall if wall else 0)


def main():
    import psutil
    proc = psutil.Process()
    print(f"[基线] 空进程 RSS {proc.memory_info().rss/1048576:.0f} MB")
    print("\n== 模型加载与常驻内存 ==")
    base = proc.memory_info().rss
    from backend.agents import pinyin_label, ocr_text
    pinyin_label.tokens("测试")
    print(f"  pypinyin            +{(proc.memory_info().rss-base)/1048576:6.0f} MB")

    t0 = time.perf_counter()
    ocr_text.engine()
    print(f"  RapidOCR 加载 {time.perf_counter()-t0:.2f}s  "
          f"+{(proc.memory_info().rss-base)/1048576:6.0f} MB")

    from tools.sim_books import build_spread, open_pdfs
    import pypdfium2 as pdfium
    name, path = open_pdfs()[0]
    spread = build_spread(pdfium.PdfDocument(path), 2, 3)

    wall, cpu, k = bench(lambda: ocr_text.lines(spread), 2)
    print(f"\n  每页 OCR           墙钟 {wall:6.0f} ms  CPU {cpu:6.0f} ms  ({k:.1f} 核)")
    wall, cpu, k = bench(lambda: pinyin_label.annotate_inplace(spread), 2)
    print(f"  每页 原位注音       墙钟 {wall:6.0f} ms  CPU {cpu:6.0f} ms  ({k:.1f} 核)")

    from backend.agents import tts_cpu
    txt = "小兔子在草地上跑来跑去"
    wav = ROOT / "data" / "output" / "_bench.wav"
    wav.parent.mkdir(parents=True, exist_ok=True)
    wall, cpu, k = bench(lambda: tts_cpu.synthesize_to_file(txt, wav), 2)
    import soundfile as sf
    dur = sf.info(str(wav)).duration
    print(f"  TTS {len(txt)} 字          墙钟 {wall:6.0f} ms  CPU {cpu:6.0f} ms  "
          f"({k:.1f} 核)  RTF {wall/1000/dur:.2f}")

    from backend.agents import asr_cpu
    wall, cpu, k = bench(lambda: asr_cpu.transcribe_text(wav), 1)
    print(f"  ASR               墙钟 {wall:6.0f} ms  CPU {cpu:6.0f} ms  ({k:.1f} 核)")

    total = (proc.memory_info().rss) / 1048576
    print(f"\n== 全部加载后进程 RSS {total:.0f} MB（净增 {(proc.memory_info().rss-base)/1048576:.0f} MB）")
    print(f"== 线程数 {proc.num_threads()}")


if __name__ == "__main__":
    main()
