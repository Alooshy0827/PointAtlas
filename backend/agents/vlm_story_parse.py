"""VLM/LLM 输出的防御解析与版面几何工具（2026-11-14 自 vlm_story.py 拆出）。

全部是**纯函数**：不碰网络、不碰模型、不碰 GPU，可离线单测。
vlm_story.py 保留模型调用与生成入口，并以门面方式再导出本模块全部名字，
既有 `vlm_story._parse_story_bundle` / `vlm_story.limit_story` 等引用不变。
"""
from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path

from PIL import Image

from backend.config import (
    VLM_BOX_MIN_AREA, VLM_BOX_MAX_AREA, VLM_TEXT_COVER_MAX, VLM_OCR_CHECK_AREA,
    VLM_DEDUP_IOU,
)


_TEXT_LIKE_NAMES = (
    "文字", "标题", "页码", "书脊", "封面", "封底", "版权", "出版",
    "二维码", "条形码", "作者", "译者", "logo", "Logo", "标志", "文字块",
)

_ENCODE_MAX_SIDE = 1536


def _encode_image(image_path: str | Path) -> str:
    """读图转 base64；长边超过 1536 的等比缩小后再编码。

    整页绘本照片约 2700×1360，原样喂 Qwen2.5-VL 约 4400 token，超过 Ollama
    默认 4096 上下文会直接 400 拒绝；缩到 1536 后约 1500 token。小图保持原样。
    """
    path = Path(image_path)
    try:
        with Image.open(path) as im:
            w, h = im.size
            if max(w, h) <= _ENCODE_MAX_SIDE:
                return base64.b64encode(path.read_bytes()).decode("utf-8")
            scale = _ENCODE_MAX_SIDE / float(max(w, h))
            small = im.convert("RGB").resize(
                (max(1, round(w * scale)), max(1, round(h * scale))),
                Image.LANCZOS)
            buf = io.BytesIO()
            small.save(buf, format="JPEG", quality=90)
            return base64.b64encode(buf.getvalue()).decode("utf-8")
    except Exception:
        with open(path, "rb") as f:
            return base64.b64encode(f.read()).decode("utf-8")

def _parse_json_loose(raw: str) -> dict:
    try:
        # strict=False：模型偶尔在字符串里塞裸换行
        return json.loads(raw, strict=False)
    except json.JSONDecodeError:
        # 3B 小模型常见毛病：尾逗号、中文引号
        fixed = re.sub(r",\s*([}\]])", r"\1", raw)
        fixed = fixed.replace("“", '"').replace("”", '"')
        return json.loads(fixed, strict=False)

def _salvage(raw: str) -> dict:
    """整段 JSON 坏掉时，按字段抢救 text 和 objects。"""
    text_m = re.search(r'"text"\s*:\s*"((?:[^"\\]|\\.)*)"', raw, re.S)
    objs = []
    for m in re.finditer(r"\{[^{}]*\"name\"[^{}]*\}", raw, re.S):
        chunk = m.group(0)
        try:
            objs.append(json.loads(chunk.replace("“", '"').replace("”", '"'), strict=False))
            continue
        except json.JSONDecodeError:
            pass
        name = re.search(r'"name"\s*:\s*"([^"]*)"', chunk)
        if not name:
            continue
        desc = re.search(r'"desc"\s*:\s*"([^"]*)"', chunk)
        bb = re.search(r'"bbox"\s*:\s*\[([^\]]*)\]', chunk)
        bbox = None
        if bb:
            try:
                vals = [float(v) for v in bb.group(1).split(",") if v.strip()]
                bbox = vals if len(vals) == 4 else None
            except ValueError:
                bbox = None
        objs.append({"name": name.group(1),
                     "desc": desc.group(1) if desc else "", "bbox": bbox})
    return {"text": text_m.group(1) if text_m else "", "scene": "",
            "characters": [], "objects": objs, "action": "", "emotion": ""}

def _image_size(path: str | Path) -> tuple[int, int]:
    from PIL import Image
    with Image.open(path) as im:
        return im.size

def _text_line_rects(path: str | Path, rows: list[dict] | None = None) -> list[tuple[float, float, float, float]]:
    """OCR 行框，归一化成 (x0, y0, x1, y1)。OCR 不可用时返回空。

    rows 给定时复用调用方已跑的 OCR（同一页最多一次，C12/O03）。
    """
    try:
        if rows is None:
            from backend.agents import ocr_text
            if not ocr_text.available():
                return []
            rows = ocr_text.lines(path)
        w, h = _image_size(path)
    except Exception:
        return []
    if not w or not h:
        return []
    rects = []
    for r in rows:
        xs = [p[0] for p in r["box"]]
        ys = [p[1] for p in r["box"]]
        rects.append((min(xs) / w, min(ys) / h, max(xs) / w, max(ys) / h))
    return rects

def _text_cover(bb, rects) -> float:
    """bbox 被文字行框覆盖的比例。"""
    x, y, w, h = bb
    area = w * h
    if area <= 0:
        return 0.0
    covered = 0.0
    for x0, y0, x1, y1 in rects:
        ix = min(x + w, x1) - max(x, x0)
        iy = min(y + h, y1) - max(y, y0)
        if ix > 0 and iy > 0:
            covered += ix * iy
    return min(1.0, covered / area)

def _iou(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = min(ax + aw, bx + bw) - max(ax, bx)
    iy = min(ay + ah, by + bh) - max(ay, by)
    if ix <= 0 or iy <= 0:
        return 0.0
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0

def _filter_objects(objects: list[dict], image_path: str | Path,
                    ocr_rows: list[dict] | None = None) -> list[dict]:
    """丢掉无效框：过小、过大（整页/背景）、压在大段文字上的、重复的。

    文字区归 OCR，VLM 只负责插画里的角色与物体。
    去重规则：两框 IoU ≥ VLM_DEDUP_IOU 视为同一区域被标了两次，保留更紧
    的小框、丢弃更糊的大框（与投影端 _object_near 同距取小框一致）；
    新框比任一重叠框更大时直接丢弃新框。
    """
    boxes = []
    kept = []
    for o in objects:
        name = o.get("name") or ""
        if any(k in name for k in _TEXT_LIKE_NAMES):
            continue                # 模型把排版元素当物体了
        bb = o.get("bbox")
        if not bb:
            kept.append(o)          # 无框的对象仍可喂给故事生成
            continue
        area = bb[2] * bb[3]
        if area < VLM_BOX_MIN_AREA or area > VLM_BOX_MAX_AREA:
            continue
        overlaps = [i for i, other in enumerate(boxes)
                    if _iou(bb, other) >= VLM_DEDUP_IOU]
        if overlaps:
            if any(boxes[i][2] * boxes[i][3] < area for i in overlaps):
                continue            # 新框更糊：丢弃新框，保住已收的紧框
            for i in reversed(overlaps):   # 新框更紧：替换掉重叠的旧框
                boxes.pop(i)
                kept.pop(i)
        boxes.append(bb)
        kept.append(o)

    # OCR 只在大框（可能其实是文字块/背景）出现时才跑，避免每页都付 0.7 s
    need_ocr = any(bb[2] * bb[3] >= VLM_OCR_CHECK_AREA for bb in boxes)
    if not need_ocr:
        return kept
    rects = _text_line_rects(image_path, ocr_rows)
    if not rects:
        return kept
    out = []
    for o in kept:
        bb = o.get("bbox")
        if bb and _text_cover(bb, rects) >= VLM_TEXT_COVER_MAX:
            continue
        out.append(o)
    return out

def _background_only(data: dict) -> bool:
    """无物体且场景极短＝模型只看到了背景，漏了前景主体。"""
    return not data.get("objects") and len(str(data.get("scene", "")).strip()) < 15

def _caption_from(data: dict) -> str:
    if not isinstance(data, dict):
        return ""
    for key in ("caption", "scene", "action", "text"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:60]
    return ""

def _normalize_vlm_result(data: dict) -> dict:
    """把 VLM 的自由输出收敛成固定 schema。

    旧提示词让模型返回 objects: ["小女孩","红气球"]，前端和触控却按
    {"name","desc","bbox"} 读取，导致 objects 全是 undefined、触控永不命中。
    """
    if not isinstance(data, dict):
        return {"text": "", "scene": "", "characters": [], "objects": [],
                "action": "", "emotion": "", "raw": str(data)}

    def norm_obj(obj) -> dict | None:
        if isinstance(obj, str):
            return {"name": obj.strip(), "desc": "", "bbox": None}
        if not isinstance(obj, dict):
            return None
        name = str(obj.get("name") or obj.get("label") or "").strip()
        if not name:
            return None
        bbox = obj.get("bbox")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            try:
                x1, y1, x2, y2 = [float(v) for v in bbox]
                # 兼容 0~1000 的千分坐标（Qwen2.5-VL 原生输出）
                if max(x1, y1, x2, y2) > 1.5:
                    x1, y1, x2, y2 = x1 / 1000.0, y1 / 1000.0, x2 / 1000.0, y2 / 1000.0
                # 提示词约定 xyxy；退化成 xywh 时按 xywh 兜底
                if x2 > x1 and y2 > y1:
                    w, h = x2 - x1, y2 - y1
                else:
                    w, h = x2, y2
                x = min(1.0, max(0.0, x1))
                y = min(1.0, max(0.0, y1))
                w = min(1.0 - x, max(0.0, w))
                h = min(1.0 - y, max(0.0, h))
                bbox = None if (w <= 0 or h <= 0) else [x, y, w, h]
            except (TypeError, ValueError):
                bbox = None
        else:
            bbox = None
        return {"name": name,
                "desc": str(obj.get("desc") or obj.get("description") or ""),
                "bbox": bbox}

    objects = [o for o in (norm_obj(x) for x in (data.get("objects") or [])) if o]
    # 角色也要带 bbox：孩子指着角色提问时，投影端要靠坐标定位才能描边/呼吸。
    # 早先这里只取 name/desc，模型即便给了坐标也会被丢掉，表现为"有角色名但
    # 画不出动画"。统一走 norm_obj，与 objects 同一套坐标容错（千分制/xywh）。
    characters = [c for c in (norm_obj(x) for x in (data.get("characters") or []))
                  if c]

    return {
        "text": str(data.get("text", "")),
        "scene": str(data.get("scene", "")),
        # 画面类型：story / poster / empty。只有这三个值可信，其余留空交给
        # vlm_story.classify_scene 的规则兜底。
        "scene_type": (str(data.get("scene_type", "") or "").strip().lower()
                       if str(data.get("scene_type", "") or "").strip().lower()
                       in ("story", "poster", "empty") else ""),
        "characters": characters,
        "objects": objects,
        "action": str(data.get("action", "")),
        "emotion": str(data.get("emotion", "")),
    }

def limit_story(text: str, max_chars: int = 200) -> str:
    """把故事压到一段的长度；优先在句号处收尾，避免半句话。"""
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    idx = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"))
    if idx >= max_chars // 2:
        return cut[:idx + 1]
    return cut.rstrip("，、；：,;:") + "。"

def _parse_story_bundle(raw: str) -> dict:
    """防御解析故事 JSON：拿不到就把整段当故事，搭车字段留空，故事永不丢。"""
    raw = (raw or "").strip()
    story, tip, question = raw, "", ""
    try:
        data = _json_from_text(raw)
    except Exception:
        data = None
    if isinstance(data, dict) and str(data.get("story") or "").strip():
        story = str(data["story"]).strip()
        tip = str(data.get("parent_tip") or "").strip()
        question = str(data.get("open_question") or "").strip()
    elif data is None:
        # JSON 坏掉/被截断：尽量抠出完整的 story 字段，抠不到才整段当故事
        m = re.search(r'"story"\s*:\s*"((?:[^"\\]|\\.)*)"', raw, re.S)
        if m:
            story = m.group(1).replace('\\"', '"').replace("\\n", "\n")
    return {"story": limit_story(story),
            "parent_tip": tip[:60],
            "open_question": question[:40]}

def _json_from_text(content: str) -> dict:
    """从模型输出里抠 JSON：兼容 ```json 代码块和前后废话。"""
    block = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.S)
    raw = block.group(1) if block else ""
    if not raw:
        m = re.search(r"\{.*\}", content, re.DOTALL)
        raw = m.group() if m else ""
    if not raw:
        raise json.JSONDecodeError("no json", content, 0)
    return _parse_json_loose(raw)
