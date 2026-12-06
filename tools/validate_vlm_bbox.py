"""用 Ollama 上的 qwen3-vl:8b 跑 15 页，验证 objects[].bbox 能不能当触控锚点。

为什么不算 IoU：仓库里没有人工标注的物体框，拿模型自己的框当基准是循环论证。
这里给三类可复现证据，最后由人眼判断：

  1. 客观项：JSON 合法性、bbox 是否齐全/越界、面积分布、单页耗时；
  2. 定位项：bbox 内的 Laplacian 能量（框到空白会明显偏低）；
  3. 可视项：把框画到页面上，生成叠加图和一张拼版。

用法：
    python tools/validate_vlm_bbox.py --pages 5
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import re
import sys
import time
from pathlib import Path

import cv2
import httpx
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OLLAMA = "http://127.0.0.1:11434"
MODEL = "qwen3-vl:8b"
OUT = ROOT / "data" / "output" / "vlm_eval"
REPORT = ROOT / "data" / "reports"

PROMPT = """只返回 JSON，不要任何解释。bbox 用 [x1,y1,x2,y2] 四个整数，
把整幅图看作宽 1000、高 1000 的坐标系，左上角是 (0,0)。

示例（正确）：{"objects":[{"name":"太阳","bbox":[80,100,280,250]}]}

desc 不超过 20 字，objects 最多 5 个，只挑孩子最可能指的。
按这个格式分析这张绘本页：
{"text":"页面文字","scene":"场景","characters":[{"name","desc"}],
 "objects":[{"name","desc","bbox":[x1,y1,x2,y2]}],"action":"动作","emotion":"情绪"}"""


def ask(page: Image.Image, num_predict: int = 2048, model: str = MODEL) -> tuple[str, float, dict]:
    buf = io.BytesIO()
    page.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    body = {
        "model": model,
        "messages": [{"role": "user", "content": PROMPT, "images": [b64]}],
        "stream": False,
        "think": False,
        "options": {"temperature": 0, "num_predict": num_predict},
    }
    t0 = time.perf_counter()
    d = httpx.post(f"{OLLAMA}/api/chat", json=body, timeout=600).json()
    dt = time.perf_counter() - t0
    return d.get("message", {}).get("content", ""), dt, d


def parse_json(raw: str) -> dict | None:
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def _to_xywh(bb: list[float]) -> list[float]:
    """把模型输出统一成归一化 [x,y,w,h]。

    模型给的是 0-1000 坐标系的 x1,y1,x2,y2；若 x2<=x1 或 y2<=y1 则当成 xywh。
    """
    x1, y1, x2, y2 = bb
    scale = 1000.0 if max(bb) > 1.5 else 1.0
    x1, y1, x2, y2 = x1 / scale, y1 / scale, x2 / scale, y2 / scale
    if x2 <= x1 or y2 <= y1:
        x, y, w, h = x1, y1, x2, y2
    else:
        x, y, w, h = x1, y1, x2 - x1, y2 - y1
    x, y = max(0.0, min(1.0, x)), max(0.0, min(1.0, y))
    w, h = max(0.0, min(1.0 - x, w)), max(0.0, min(1.0 - y, h))
    return [x, y, w, h]


def norm_objects(data: dict) -> list[dict]:
    out = []
    for o in (data.get("objects") or []):
        if isinstance(o, str):
            out.append({"name": o.strip(), "desc": "", "bbox": None})
            continue
        if not isinstance(o, dict):
            continue
        bb = o.get("bbox")
        if isinstance(bb, (list, tuple)) and len(bb) == 4:
            try:
                bb = _to_xywh([float(v) for v in bb])
            except (TypeError, ValueError):
                bb = None
        else:
            bb = None
        out.append({"name": str(o.get("name", "")).strip(),
                    "desc": str(o.get("desc", "")).strip(), "bbox": bb})
    return out


def box_energy(gray: np.ndarray, bb) -> float:
    H, W = gray.shape
    x, y, w, h = bb
    x0, y0 = int(max(0, x) * W), int(max(0, y) * H)
    x1, y1 = int(min(1, x + w) * W), int(min(1, y + h) * H)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return 0.0
    lap = cv2.Laplacian(gray[y0:y1, x0:x1], cv2.CV_64F).var()
    base = float(np.median(np.abs(cv2.Laplacian(gray, cv2.CV_64F))))
    return float(lap) / max(base, 1e-6) * 1e-3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=5, help="每本书取几页")
    ap.add_argument("--num-predict", type=int, default=2048)
    ap.add_argument("--model", default=MODEL)
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    REPORT.mkdir(parents=True, exist_ok=True)

    from app import config as C
    from tools.sim_books import find_content_pages, fit, open_pdfs, render
    import pypdfium2 as pdfium

    rows, tiles = [], []
    for name, path in open_pdfs():
        doc = pdfium.PdfDocument(path)
        picks = find_content_pages(doc, args.pages)[: args.pages]
        for i in picks:
            page = fit(render(doc, i, C.BOOK_PX_W_CAM), (672, 960))
            raw, dt, meta = ask(page, args.num_predict, args.model)
            data = parse_json(raw)
            objs = norm_objects(data) if data else []
            gray = cv2.cvtColor(np.asarray(page), cv2.COLOR_RGB2GRAY)

            valid = [o for o in objs if o["bbox"]]
            areas = [o["bbox"][2] * o["bbox"][3] for o in valid]
            inside = [o for o in valid
                      if o["bbox"][0] >= -0.02 and o["bbox"][1] >= -0.02
                      and o["bbox"][0] + o["bbox"][2] <= 1.02
                      and o["bbox"][1] + o["bbox"][3] <= 1.02]
            energies = [box_energy(gray, o["bbox"]) for o in valid]

            rec = {
                "book": name, "page": i,
                "json_ok": data is not None,
                "n_objects": len(objs),
                "n_with_bbox": len(valid),
                "n_inside": len(inside),
                "area_med": round(float(np.median(areas)), 3) if areas else None,
                "energy_med": round(float(np.median(energies)), 2) if energies else None,
                "seconds": round(dt, 2),
                "tokens": meta.get("eval_count"),
                "raw": raw[:1500],
            }
            rows.append(rec)

            im = page.copy()
            d = ImageDraw.Draw(im)
            W, H = im.size
            for k, o in enumerate(valid, 1):
                x, y, w, h = o["bbox"]
                d.rectangle([x * W, y * H, (x + w) * W, (y + h) * H],
                            outline=(255, 60, 60), width=3)
                d.text((x * W + 4, max(0, y * H - 13)), str(k), fill=(255, 220, 120))
            im.save(OUT / f"{name}_{i:03d}.png")
            tiles.append(im.resize((224, 320)))

            print(f"  {name[:6]:6} p{i:<3} JSON={'OK' if rec['json_ok'] else 'BAD'} "
                  f"obj={rec['n_objects']:2} bbox={rec['n_with_bbox']:2} "
                  f"越界={rec['n_objects']-rec['n_inside']:2} "
                  f"面积={rec['area_med']} 能量={rec['energy_med']} {dt:.1f}s")

    if tiles:
        cols = 5
        n = len(tiles)
        sheet = Image.new("RGB", (cols * 232, ((n + cols - 1) // cols) * 336), (20, 20, 22))
        for k, im in enumerate(tiles):
            sheet.paste(im, ((k % cols) * 232 + 4, (k // cols) * 336 + 4))
        sheet.save(OUT / "_contact_sheet.png")

    ok = [r for r in rows if r["json_ok"]]
    summary = {
        "pages": len(rows),
        "json_ok": len(ok),
        "objects": sum(r["n_objects"] for r in rows),
        "with_bbox": sum(r["n_with_bbox"] for r in rows),
        "inside_page": sum(r["n_inside"] for r in rows),
        "seconds_med": round(float(np.median([r["seconds"] for r in rows])), 2),
        "seconds_max": round(float(np.max([r["seconds"] for r in rows])), 2),
        "empty_content": sum(1 for r in rows if not r["json_ok"]),
    }
    print("\n汇总:", json.dumps(summary, ensure_ascii=False))
    (REPORT / f"vlm_bbox_{time.strftime('%Y%m%d_%H%M%S')}.json").write_text(
        json.dumps({"summary": summary, "pages": rows}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print("叠加图:", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
