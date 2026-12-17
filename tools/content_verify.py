"""内容层 + TTS 真机量化自检（Ollama 本地模型已就绪时跑）。

用一张真实绘本页，量出：
  - 本地 VLM（qwen25vl3b）页理解：objects 数量/名字、耗时
  - 本地 LLM（qwen25-7b）故事生成：正文/家长贴士/开放问题、耗时
  - 本地 LLM 答问：耗时
  - TTS 两条引擎：CPU piper（平）vs GPU CosyVoice2（有表现力）各自耗时
  - 显存占用

不写任何项目配置，只读模型 + 落一份诊断 JSON。给"换本地模型/换音色"
的决策提供实测数字，而不是拍脑袋。

用法：
  python -m tools.content_verify [--image data/diag/ocr_book_你看起来好像很好吃_p22.png]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

from tools._console import harden_stdio

DEFAULT_IMAGE = "data/diag/ocr_book_你看起来好像很好吃_p22.png"


def _vram() -> str:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total",
             "--format=csv,noheader"], timeout=5, text=True)
        return out.strip()
    except Exception:
        return "n/a"


async def _content(image: str) -> dict:
    from backend.agents import vlm_story
    row: dict = {"image": image}

    t = time.perf_counter()
    try:
        page = await vlm_story.vlm_understand_page(image)
        row["vlm_ms"] = round((time.perf_counter() - t) * 1000)
        objs = page.get("objects") or []
        row["objects_n"] = len(objs)
        row["objects"] = [o.get("name") for o in objs][:8]
        row["text"] = (page.get("text") or "")[:60]
        row["scene"] = (page.get("scene") or "")[:60]
        row["characters"] = [c.get("name") for c in (page.get("characters") or [])][:6]
    except Exception as exc:
        row["vlm_error"] = str(exc)[:200]
        return row

    t = time.perf_counter()
    try:
        bundle = await vlm_story.generate_story(page)
        row["story_ms"] = round((time.perf_counter() - t) * 1000)
        row["story"] = bundle.get("story", "")
        row["parent_tip"] = bundle.get("parent_tip", "")
        row["open_question"] = bundle.get("open_question", "")
    except Exception as exc:
        row["story_error"] = str(exc)[:200]

    t = time.perf_counter()
    try:
        ctx = json.dumps(page, ensure_ascii=False)
        ans = await vlm_story.answer_question("这只恐龙在干什么？", ctx)
        row["qa_ms"] = round((time.perf_counter() - t) * 1000)
        row["qa"] = ans
    except Exception as exc:
        row["qa_error"] = str(exc)[:200]
    return row


def _tts() -> dict:
    from backend.agents import speech
    out = {}
    text = "你好呀，我们一起去看看这只小恐龙吧！"
    for engine in ("cpu", "gpu"):
        t = time.perf_counter()
        try:
            path = f"data/diag/voice_verify_{engine}.wav"
            p, used = speech.speak_to_file(text, path, engine=engine)
            out[engine] = {"ms": round((time.perf_counter() - t) * 1000),
                           "used": used, "path": p}
        except Exception as exc:
            out[engine] = {"error": str(exc)[:200]}
    return out


def main(argv=None) -> int:
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default=DEFAULT_IMAGE)
    ap.add_argument("--out", default="data/diag/content_verify.json")
    ap.add_argument("--skip-tts", action="store_true")
    args = ap.parse_args(argv)

    if not Path(args.image).exists():
        print(f"[verify] 图片不存在：{args.image}")
        return 2

    print(f"[verify] 显存（开始前）：{_vram()}")
    print(f"[verify] 页理解 + 故事 + 答问：{args.image}")
    row = asyncio.run(_content(args.image))
    print(f"  VLM objects={row.get('objects_n')} {row.get('objects')} "
          f"({row.get('vlm_ms')}ms)")
    print(f"  场景：{row.get('scene')}")
    print(f"  故事（{row.get('story_ms')}ms）：{row.get('story')}")
    print(f"  家长贴士：{row.get('parent_tip')}")
    print(f"  开放问题：{row.get('open_question')}")
    print(f"  答问（{row.get('qa_ms')}ms）：{row.get('qa')}")
    if row.get("vlm_error"):
        print(f"  ✗ VLM 失败：{row['vlm_error']}")

    tts = {} if args.skip_tts else _tts()
    for eng, r in tts.items():
        if "error" in r:
            print(f"  TTS {eng} ✗ {r['error']}")
        else:
            print(f"  TTS {eng}（{r['used']}）{r['ms']}ms → {r['path']}")
    print(f"[verify] 显存（结束后）：{_vram()}")

    result = {"content": row, "tts": tts, "vram_after": _vram()}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[verify] 明细 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())