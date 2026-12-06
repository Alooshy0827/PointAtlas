"""触控万物识别 + 内容检索缓存
降本策略：
- 翻页时VLM生成整页结构化描述并缓存
- 触控时根据坐标匹配缓存中的物体，无需额外调用
- 语音提问时先检索缓存，命中则直接回答，未命中才调LLM
"""
import json
import hashlib
import re
from pathlib import Path
from dataclasses import dataclass, field, asdict

from backend.config import CACHE_DIR

# 触控兜底半径（页面归一化）：0.2 在 A4 跨页面上约 84 mm，
# 孩子指 A 物体却命中 B 物体基本都是这个过宽半径造成的。
TOUCH_FALLBACK_RADIUS = 0.08


@dataclass
class PageContent:
    page_id: str
    text: str = ""
    scene: str = ""
    characters: list = field(default_factory=list)
    objects: list = field(default_factory=list)  # [{"name","desc","bbox":[x,y,w,h]}]
    action: str = ""
    emotion: str = ""
    story: str = ""
    parent_tip: str = ""       # 给家长的伴读小贴士（搭故事 LLM 产出）
    open_question: str = ""    # 读后开放小问题（讲述结束后轻声问一句）
    # 对话式阅读的 CROWD 五问（规则预生成，零 LLM 零延迟）。
    # 讲述结束后按轮次挑一句问，比固定一句 open_question 更接近循证共读法。
    crowd: list = field(default_factory=list)  # [{"kind","label","text"}]
    timestamp: float = 0.0
    image_path: str = ""   # 矫正后的书页图，/api/regen 重跑时用
    safety: dict = field(default_factory=dict)  # 规则层/LLM 审查结论（可追溯）
    # 页间连贯：同一本书的页共享 BookMemory；旧缓存没有这些字段也能读
    book_id: str = ""
    book_title: str = ""
    page_index: int = 0
    prev_page_id: str = ""
    summary: str = ""
    # 按需视频：提示词与时间轴索引（[{"t": 0.4, "caption": "...", "frame": "..."}]）
    video_prompt: str = ""
    video_index: list = field(default_factory=list)
    # 内容版本（F03）：每次 process_page 生成一个不可复用的标记；异步视频任务
    # 发布/回写缓存前必须核对，旧任务不能覆盖 regen 后的新故事（旧缓存无此字段）。
    content_revision: str = ""
    # 整书导入（C02）：全文与坐标、固定页序、来源摘要、语言。
    # text 仍作为短上下文（prompt 用），source_text_full 不截断。
    source_text_full: str = ""
    story_text: str = ""          # 清洗后的正文（去掉水印/教学栏目），朗读用
    text_spans: list = field(default_factory=list)
    pdf_page_number: int = 0
    printed_page_label: str = ""
    page_kind: str = ""
    image_sha256: str = ""
    language: str = ""
    # 画面类型（2026-11-16）：story=有角色在场景中活动；poster=画面主体是
    # 海报/画作/照片/屏幕等"画中画"；empty=纯环境静物、没有可动主体。
    # poster/empty 页只朗读正文，不生成 AI 动画（否则会把画里的形象当活人来动，
    # 实测把 Cars 海报写成"闪电麦昆双手放在驾驶座两侧"）。
    scene_type: str = ""
    # 成片身份（B01/C05）：同故事重渲染也换 render_id；索引绑定成片字节摘要。
    video_render_id: str = ""
    video_asset_sha256: str = ""
    video_index_version: str = ""


class ContentCache:
    """页面内容缓存（JSON持久化）。"""

    def __init__(self):
        self.cache_dir = CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        # 命中计数：给 /api/debug 用。只是两个整数自增，不参与任何判断。
        self.hits = 0
        self.misses = 0

    def _cache_path(self, page_id: str) -> Path:
        # 纵深防御：即便上游漏验，也不让 page_id 里的 ../ 把读写带出缓存目录。
        safe = re.sub(r"[^0-9A-Za-z_-]", "_", str(page_id))[:64] or "page"
        return self.cache_dir / f"{safe}.json"

    def stats(self) -> dict:
        """命中率统计（只读，给诊断面板）。"""
        total = self.hits + self.misses
        return {
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
            "pages": len(list(self.cache_dir.glob("*.json"))),
        }

    def get(self, page_id: str) -> PageContent | None:
        p = self._cache_path(page_id)
        if not p.exists():
            self.misses += 1
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            self.hits += 1
            # 旧缓存可能把参赛水印写进正文/文字锚点；读出来再清一遍，
            # 避免重启/换页后旧页继续污染故事与指读。
            from backend.agents import watermark
            for key in ("text", "scene", "source_text_full", "story",
                        "parent_tip", "open_question"):
                if key in data:
                    data[key] = watermark.clean_text(str(data.get(key) or ""))
            if isinstance(data.get("text_spans"), list):
                data["text_spans"] = [
                    s for s in data["text_spans"]
                    if isinstance(s, dict)
                    and not watermark.is_watermark(str(s.get("text") or ""))]
            if isinstance(data.get("objects"), list):
                data["objects"] = [
                    o for o in data["objects"]
                    if not (isinstance(o, dict)
                            and watermark.is_watermark(str(o.get("name") or "")))]
            return PageContent(**data)
        except (json.JSONDecodeError, OSError, TypeError):
            # 缓存损坏/旧格式时按未命中处理，不要让接口 500
            return None

    def put(self, content: PageContent):
        import os
        import threading
        import time
        p = self._cache_path(content.page_id)
        payload = json.dumps(asdict(content), ensure_ascii=False, indent=2)
        # 原子替换：并发读者永远看到完整 JSON；写者各用独立 tmp 避免互踩。
        # Windows 上目标恰好被读取时 os.replace 会抛 PermissionError，
        # 退避重试（总共约 0.2 s）；仍失败就放弃这次落盘——缓存只是加速层，
        # 旧缓存保持完整，主流程继续，下次处理会重新尝试。
        tmp = p.with_name(f".{p.name}.{threading.get_ident()}.tmp")
        last: OSError | None = None
        try:
            for attempt in range(8):
                try:
                    tmp.write_text(payload, encoding="utf-8")
                    os.replace(tmp, p)
                    return
                except OSError as exc:
                    last = exc
                    time.sleep(min(0.05, 0.002 * (2 ** attempt)))
            print(f"[cache] 写入 {p.name} 失败，本次跳过：{last}")
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def exists(self, page_id: str) -> bool:
        return self._cache_path(page_id).exists()

    def delete(self, page_id: str):
        self._cache_path(page_id).unlink(missing_ok=True)


def page_id_from_image(image_path: str | Path) -> str:
    """根据**页面内容**生成稳定 page_id（dHash）。

    不能用文件 MD5：同一页每次抓帧的 JPEG 字节都不同，会导致缓存永不命中、
    翻页判断永远为“新页”。dHash 对曝光/压缩的小变化不敏感，适合做页身份。
    """
    try:
        import cv2
        import numpy as np

        raw = np.fromfile(str(image_path), dtype=np.uint8)
        img = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
        if img is None:
            raise ValueError("decode failed")
        small = cv2.resize(img, (9, 8), interpolation=cv2.INTER_AREA)
        bits = (small[:, 1:] > small[:, :-1]).flatten()
        value = 0
        for bit in bits:
            value = (value << 1) | int(bit)
        return f"{value:016x}"
    except Exception:
        # 极端情况下退回字节哈希，至少保证不崩
        h = hashlib.md5()
        with open(image_path, "rb") as f:
            h.update(f.read())
        return h.hexdigest()[:16]


def recognize_touch(content: PageContent, x: float, y: float,
                    name: str | None = None) -> dict:
    """根据触控坐标(x,y为相对比例0~1)识别物体。

    name 是投影端已经选中的锚点物体名：命中时直接用它，避免后端用
    另一个 0.2 半径规则又选到隔壁物体。

    **角色也参与命中**（kind="character"）。真机实测（官方绘本第 2 页）：
    VLM 给「积木城堡」的框覆盖了整整左半页（面积 0.167），把两个主角都框了
    进去，而「小满」的精确框只存在于 `characters`（面积 0.061）。只看 objects
    时，孩子明明指着小满，系统却答"这是积木城堡"。
    角色框通常比粗物体框更具体，所以与 objects 放进**同一个"最小面积包含"
    竞争**：谁框得紧谁赢，而不是给某一方固定优先级。
    """
    if name:
        for obj in list(content.objects) + [
                c for c in (getattr(content, "characters", None) or [])
                if isinstance(c, dict)]:
            if obj.get("name") == name:
                return {
                    "matched": True,
                    "object": obj.get("name", ""),
                    "description": obj.get("desc", ""),
                    "kind": obj.get("kind", "object"),
                    "source": "anchor",
                }

    # 候选池：objects + characters（后者标 kind="character"，供投影端路由音色）
    pool = [(o, o.get("kind", "object")) for o in content.objects]
    for c in (getattr(content, "characters", None) or []):
        if isinstance(c, dict) and c.get("bbox"):
            pool.append((c, "character"))

    best = None
    best_dist = float("inf")
    inside = None
    inside_area = float("inf")
    inside_kind = "object"
    for obj, kind in pool:
        bbox = obj.get("bbox")
        if not bbox or len(bbox) != 4:
            continue
        bx, by, bw, bh = bbox
        cx, cy = bx + bw / 2, by + bh / 2
        dist = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
        # 命中 bbox 内部：多个框重叠时取面积最小的，避免先遍历到的大框抢走
        if bx <= x <= bx + bw and by <= y <= by + bh:
            area = bw * bh
            if area < inside_area:
                inside, inside_area, inside_kind = obj, area, kind
        if dist < best_dist:
            best_dist = dist
            best = obj

    if inside is not None:
        return {
            "matched": True,
            "object": inside.get("name", ""),
            "description": inside.get("desc", ""),
            "kind": inside_kind,
            "source": "cache",
        }

    if best and best_dist < TOUCH_FALLBACK_RADIUS:
        return {
            "matched": True,
            "object": best.get("name", ""),
            "description": best.get("desc", ""),
            "kind": best.get("kind", "object"),
            "source": "cache",
        }
    return {
        "matched": False,
        "object": "",
        "description": content.scene,
        "source": "cache",
    }


def retrieve_for_query(content: PageContent, query: str) -> str:
    """从缓存内容中检索与query相关的文本，作为LLM回答的上下文。
    简单关键词匹配 + 整页信息拼接。
    """
    parts = []
    if content.text:
        parts.append(f"页面文字：{content.text}")
    if content.scene:
        parts.append(f"场景：{content.scene}")
    if content.characters:
        chars = "、".join(
            c.get("name", "") if isinstance(c, dict) else str(c)
            for c in content.characters)
        parts.append(f"角色：{chars}")
    if content.objects:
        objs = "、".join(
            o.get("name", "") if isinstance(o, dict) else str(o)
            for o in content.objects)
        parts.append(f"物体：{objs}")
    if content.action:
        parts.append(f"动作：{content.action}")
    if content.story:
        parts.append(f"故事：{content.story}")
    if content.video_index:
        lines = []
        for item in content.video_index:
            caption = str(item.get("caption") or "").strip()
            if not caption:
                continue
            try:
                t = float(item.get("t") or 0.0)
            except (TypeError, ValueError):
                t = 0.0
            lines.append(f"{t:.1f}s：{caption}")
        if lines:
            parts.append("视频时间线（回答“视频/动画里”的问题时参考）：\n"
                         + "\n".join(lines))
    return "\n".join(parts)


# 问题落在“视频时间线”上时，本地书目/童谣/百科库不能抢答：
# “视频里最后谁笑了”被《小和尚》简介顶掉，就会答成作者和适读年龄。
_VIDEO_QUERY_RE = re.compile(
    r"视频|动画|动一动|刚才|刚刚|最后|结尾|一开始|开头|"
    r"第[一二三四五六七八九十\d]+秒|发生了什么|后来呢|然后呢")


def wants_video_timeline(query: str) -> bool:
    """这句话是否必须看视频时间线才能回答。"""
    return bool(_VIDEO_QUERY_RE.search(query or ""))
