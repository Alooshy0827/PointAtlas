"""C05：最终成片的动态语义索引（场景 / 对象 / 画面文字）。

与旧 video_index 的“4 帧 caption”不同，这里索引的是**最终成片时间轴**：
- 场景：每个镜头的 start/end、来源页、旁白摘要；
- 对象：稳定 entity_id、别名、可见区间、归一化 bbox（来源页坐标，最终帧可复检）；
- 文字：真实画面文字（OCR spans），绑定镜头可见区间与框；
- 顶层绑定 render_id + asset_sha256 + index_version，旧渲染索引不能串新片。

没有目标检测模型时，bbox 用页面结构化结果（VLM objects/OCR）映射到镜头；
生产环境可在 build(..., detect=fn) 中接入最终帧检测/跟踪，替换 source_bbox。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

INDEX_VERSION = "v3"

# 官方脚本会中英混问（中文书问 “Where is Xiaoman?”，英文书问 “熊猫在哪”）。
# 常用角色/动物/物品先给一张小别名表，命中就不必为一个定位问句再调 LLM。
_COMMON_ALIASES = {
    "panda": ["熊猫"], "pandas": ["熊猫"],
    "bat": ["蝙蝠"], "bats": ["蝙蝠"],
    "camel": ["骆驼"], "camels": ["骆驼"],
    "octopus": ["章鱼"], "frog": ["青蛙"], "frogs": ["青蛙"],
    "butterfly": ["蝴蝶"], "butterflies": ["蝴蝶"],
    "dinosaur": ["恐龙"], "dinosaurs": ["恐龙"],
    "dog": ["狗", "小狗"], "rabbit": ["兔子", "小兔子"],
    "elephant": ["大象"], "hippo": ["河马"], "penguin": ["企鹅"],
    "monkey": ["猴子"], "swan": ["天鹅"], "bear": ["熊", "大熊"],
    "castle": ["城堡", "积木城堡"], "card": ["卡片", "生日卡片"],
    "tomato": ["番茄", "西红柿"], "cucumber": ["黄瓜"],
    "pepper": ["辣椒"], "potato": ["土豆"], "pumpkin": ["南瓜"],
    "eggplant": ["茄子"], "carrot": ["胡萝卜"],
    "robot": ["机器人"], "arcade": ["街机", "游戏机", "视频游戏机"],
    "game machine": ["游戏机", "街机", "视频游戏机"],
    "视频游戏机": ["街机", "游戏机", "arcade", "game machine"],
    "popcorn": ["爆米花"],
    "car": ["汽车", "小汽车"], "poster": ["海报", "电影海报"],
    "film poster": ["电影海报"], "cinema": ["电影院"],
    "audience": ["观众"], "seat": ["座位"], "snack": ["零食"],
    "money": ["钱", "零钱"], "ticket": ["票"], "projector": ["放映机"],
}


_AUX_TEXT = ("汉字源流", "阅读指导", "写给家长", "亲子阅读", "阅读建议",
             "学习单", "课后活动", "导读", "reading guide",
             "学生”", "第品", "创新大赛", "人工智能", "仅供", "外传")


_PUNCT_RE = re.compile(
    r"[\s“”\"'‘’《》〈〉…—，。！？、,.!?;；:：()（）\[\]【】{}]")


def _norm_name(name: str) -> str:
    """匹配用归一化：去空白/引号/标点，避免“查找‘我又不是故意的’”因句号失败。"""
    return _PUNCT_RE.sub("", str(name or "")).lower()


def _aliases(name: str) -> list[str]:
    name = str(name or "").strip()
    out = [name]
    low = name.lower()
    out += list(_COMMON_ALIASES.get(low, []))
    # 反向别名：VLM 给中文名“机器人”，英文问句问 “robot”也要能命中。
    for en, zh_list in _COMMON_ALIASES.items():
        if any(name == z or (len(name) >= 2 and name in z) for z in zh_list):
            out.append(en)
    # 只给短名字生成拼音别名；整句 OCR 行的拼音会把 “Xiaoman” 误命中整段。
    if len(name) <= 8:
        try:
            from pypinyin import lazy_pinyin
            py = "".join(lazy_pinyin(name)).strip().lower()
            if py and py not in out:
                out.append(py)
        except Exception:
            pass
    return [x for x in dict.fromkeys(out) if x]


def _to_video_box(bbox, rect) -> list[float]:
    """页图归一化坐标 → 成片归一化坐标（含 16:9 缩放/黑边）。"""
    try:
        x, y, w, h = [float(v) for v in (bbox or [])[:4]]
        cx, cy, cw, ch = [float(v) for v in (rect or [0, 0, 1, 1])[:4]]
    except (TypeError, ValueError):
        return []
    if w <= 0 or h <= 0 or cw <= 0 or ch <= 0:
        return []
    vx = min(1.0, max(0.0, cx + x * cw))
    vy = min(1.0, max(0.0, cy + y * ch))
    vw = min(1.0 - vx, max(0.0, w * cw))
    vh = min(1.0 - vy, max(0.0, h * ch))
    return [round(vx, 6), round(vy, 6), round(vw, 6), round(vh, 6)]


def build(book_id: str, plan: dict, contents: dict, timeline: list[dict],
          *, render_id: str, asset_sha256: str,
          detect=None) -> dict:
    scenes = []
    entities: dict[str, dict] = {}
    texts: list[dict] = []
    for seg in timeline or []:
        pid = seg.get("page_id") or ""
        content = contents.get(pid)
        start = int(seg.get("start_ms") or 0)
        end = int(seg.get("end_ms") or 0)
        rect = seg.get("content_rect") or [0, 0, 1, 1]
        scene_text = str(seg.get("narration") or "")
        page_text = str(getattr(content, "story_text", "") or "")
        scenes.append({
            "scene_id": seg.get("shot_id"),
            "page_ids": list(seg.get("source_page_ids") or [pid]),
            "start_ms": start, "end_ms": end,
            "caption": scene_text[:160],
            "keywords": list(seg.get("keywords") or []),
            "page_text": page_text[:1200],
            "kind": seg.get("kind") or "body",
        })
        objects = list(getattr(content, "objects", []) or []) if content else []
        for obj in objects:
            name = str(obj.get("name") or "").strip()
            if not name:
                continue
            # OCR 行框（kind=text/text_line）不进实体表：它们已经由下面的
            # texts 分支索引，可被“查找文字”命中。混进实体表的后果是整句
            # 正文被当成可点击对象——实测一本书 116 个实体全部是 text，
            # 其中 68 个带句末标点，点角色会命中“小满、花花只好在家里玩。”。
            if str(obj.get("kind") or "") in ("text", "text_line"):
                continue
            # 跨页同一角色合并为一个稳定 entity（别名表），否则“小兔子”
            # 会在每页各生成一个 id，跨镜头定位/高亮无法连续（C05/C06）。
            eid = f"ent:{_norm_name(name)}"
            rec = entities.setdefault(eid, {
                "entity_id": eid, "name": name,
                "aliases": _aliases(name), "desc": str(obj.get("desc") or ""),
                "page_id": pid, "visible": [],
                "source_bbox": obj.get("bbox") or [],
                "kind": obj.get("kind") or "object",
            })
            if not rec.get("desc") and obj.get("desc"):
                rec["desc"] = str(obj.get("desc"))
            for alias in list(obj.get("aliases") or []) + _aliases(name):
                alias = str(alias or "").strip()
                if alias and alias not in rec["aliases"]:
                    rec["aliases"].append(alias)
            if seg.get("shot_id") not in [v["shot_id"] for v in rec["visible"]]:
                rec["visible"].append({
                    "shot_id": seg.get("shot_id"),
                    "start_ms": start, "end_ms": end,
                    "bbox_xywh_norm": _to_video_box(obj.get("bbox"), rect),
                    "source_bbox": obj.get("bbox") or [],
                })
        # 封面/版权页的文字是书名、出版社、ISBN，不属于故事正文（U04 要求
        # 与故事文字区分）。实测《中文绘本01》封面 9 条文字全被索引成可查文字，
        # 含“学而思内容中心著”“中网文酸士版社”，查字会跳到封面。
        if str(seg.get("kind") or "body") == "body":
            for txt in (seg.get("texts") or []):
                span = _find_span(content, txt)
                if span is None or span.get("aux"):
                    continue
                # 保留脚本/页面的原短语，而不是被 _find_span 选中的更短词；
                # 否则“积木城堡”会被索引成“城堡”，回答和框都缩小。
                real_text = str(txt or span.get("text") or "").strip()
                if any(m in real_text for m in _AUX_TEXT):
                    continue
                texts.append({
                    "text": real_text,
                    "bbox_xywh_norm": _to_video_box(span.get("bbox"), rect),
                    "source_bbox": span.get("bbox") or [],
                    "start_ms": start, "end_ms": end,
                    "scene_id": seg.get("shot_id"), "page_id": pid,
                    "source": span.get("source") or "ocr",
                })
        if detect is not None:
            try:
                detect(scenes[-1], objects, entities)
            except Exception as exc:                 # noqa: BLE001
                print(f"[VideoTargets] 检测挂接失败（保留页坐标）：{exc}")

    payload = {
        "index_version": INDEX_VERSION,
        "book_id": book_id,
        "render_id": render_id,
        "asset_sha256": asset_sha256,
        "scenes": scenes,
        "entities": list(entities.values()),
        "texts": texts,
    }
    payload["index_id"] = hashlib.sha256(
        f"{book_id}|{render_id}|{asset_sha256}|{INDEX_VERSION}".encode()
    ).hexdigest()[:16]
    return payload


def _find_span(content, text: str) -> dict | None:
    """优先紧框：同一句可能在行框与词框里各出现一次，选面积更小的。"""
    target = _norm_name(text)
    if not target or content is None:
        return None
    best = None
    for span in (getattr(content, "text_spans", []) or []):
        if span.get("aux"):
            continue
        s = _norm_name(span.get("text"))
        if not s:
            continue
        hit = (s == target or s in target or target in s)
        if not hit:
            continue
        bbox = span.get("bbox") or []
        area = (float(bbox[2]) * float(bbox[3])) if len(bbox) >= 4 else 1e9
        if best is None or area < best[0]:
            best = (area, span)
    return best[1] if best else None


def save(index: dict, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(index, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return p


def load(path: str | Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def visible_at(index: dict, time_ms: int) -> list[dict]:
    out = []
    for ent in index.get("entities", []):
        for v in ent.get("visible", []):
            if int(v.get("start_ms") or 0) <= time_ms < int(v.get("end_ms") or 0):
                out.append({**ent, "visible": v})
                break
    return out


_DIGIT_CN = {"0": "零", "1": "一", "2": "二", "3": "三", "4": "四",
             "5": "五", "6": "六", "7": "七", "8": "八", "9": "九"}


def _cn_numbers(text: str) -> str:
    """ASR 常把“九块”识别成“9块”；场景原文是中文数字，匹配前统一。"""
    def repl(m):
        n = m.group(1)
        if n == "10":
            return "十块"
        if len(n) == 1:
            return _DIGIT_CN.get(n, n) + "块"
        return n + "块"
    return re.sub(r"(\d+)块", repl, str(text or ""))


def _strip_query(query: str) -> str:
    """去掉“找到/查找/高亮/where is”等动词与引号，留下目标词。"""
    q = str(query or "").strip()
    # 官方的点击条目是“点击黄瓜 | 暂停并展示黄瓜信息”，只取竖线前的目标。
    q = q.split("|")[0]
    q = re.sub(r"[“”\"'‘’《》]", "", q)
    q = re.sub(
        r"^(请|帮我|帮忙|找到|查找|寻找|高亮|标出|圈出|点击|点一下|"
        r"框一下|框出|框住|圈一下|圈出来|指一下|看一下|带我去|"
        r"where\s+is|where's|find|locate|highlight|click|show\s+me)\s*",
        "", q, flags=re.I)
    q = re.sub(r"^(文字|单词|句子|text|word)\s*", "", q, flags=re.I)
    q = re.sub(r"\s*(暂停|并展示|展示).*$", "", q)
    q = q.strip(" ，。！？,.!?;；:：")
    q = re.sub(r"(的画面|画面|在哪里|在哪儿|在哪|的位置|位置|"
               r"这几个字|几个字|两个字|这个字|这个词|单词|"
               # “找到小狗并框出来”去掉尾部动词，否则实体会被叫成
               # “小狗并框出来”（实测 answer 里真出现过）。
               r"并框出来|并框一下|并框出|框出来|框一下|并圈出|"
               r"\s+scene|\s+frame)\s*$", "", q, flags=re.I)
    return q.strip(" ，。！？,.!?;；:：")


_ENTITY_SYNONYMS = {
    "黄瓜": ["黄瓜", "cucumber"],
    "番茄": ["番茄", "tomato"], "西红柿": ["番茄", "tomato"],
    "辣椒": ["辣椒", "pepper", "chili"],
    "刺猬": ["刺猬", "hedgehog"],
    "茄子": ["茄子", "eggplant"],
    "南瓜": ["南瓜", "pumpkin"],
    "豆角": ["豆角", "bean", "beans"],
    "兔子": ["兔子", "rabbit", "bunny"],
    "大象": ["大象", "elephant"],
    "河马": ["河马", "hippo", "hippopotamus"],
    "企鹅": ["企鹅", "penguin"],
    "青蛙": ["青蛙", "frog"],
    "恐龙": ["恐龙", "dinosaur"],
    "丝带": ["丝带", "ribbon"],
    "鸭子": ["鸭子", "duck"],
    "旧书": ["旧书", "old book", "book"],
    "河流": ["河流", "river", "water"],
    "垃圾": ["垃圾", "garbage", "trash", "rubbish"],
    "垃圾桶": ["垃圾桶", "trash can", "bin", "garbage can"],
    "地球": ["地球", "earth", "globe"],
    "汽车": ["汽车", "car", "cars"],
    "小鸟": ["小鸟", "bird", "birds"],
    "户外": ["户外", "outside", "outdoors"],
    "太空": ["太空", "space"],
}


def _variants(q: str) -> list[str]:
    """查询变体：去掉中文后缀 + 中英同义词，解决“黄瓜地/兔子妈妈/tomato”。"""
    base = [q]
    for suf in ("地", "妈妈", "的画面", "装扮", "几个字"):
        if q.endswith(suf) and len(q) > len(suf) + 1:
            base.append(q[:-len(suf)])
    out = []
    for v in base:
        if not v:
            continue
        out.append(v)
        for key, vals in _ENTITY_SYNONYMS.items():
            if key in v or v.lower() in [x.lower() for x in vals]:
                out.extend(vals)
    seen, uniq = set(), []
    for v in out:
        n = _norm_name(v)
        if n and n not in seen:
            seen.add(n)
            uniq.append(v)
    return uniq


def find_entity(index: dict, query: str, language: str = "") -> dict | None:
    raw = str(query or "")
    q = _norm_name(_strip_query(raw))
    if not q:
        return None
    variants = [_norm_name(v) for v in _variants(_strip_query(raw))]
    best = None
    for ent in index.get("entities", []):
        names = ([ent.get("name", "")]
                 + list(ent.get("aliases") or [])
                 + _aliases(ent.get("name", "")))
        desc = _norm_name(ent.get("desc"))
        for name in names:
            n = _norm_name(name)
            if len(n) < 2:
                continue
            for qv in variants:
                if len(qv) < 2:
                    continue
                # 双向包含 + 英文复数/简单词形；完全相等 > 包含，越长越可信。
                hit = n == qv or n in qv or qv in n
                if not hit and len(n) >= 3:
                    hit = n.rstrip("s") in qv or qv in n.rstrip("s")
                if hit:
                    # 复合目标（男孩喂鸟）里，名字+描述覆盖的 2-gram 越多越可信；
                    # 否则“男孩”会先命中另一页，跳到错误画面。
                    grams = [qv[i:i + 2] for i in range(max(1, len(qv) - 1))]
                    cover = sum(1 for g in grams if g in n or g in desc)
                    score = (cover * 10 + len(n) + (100 if n == qv else 0))
                    if best is None or score > best[0]:
                        best = (score, ent)
    return best[1] if best else None


def find_entity_candidates(index: dict, query: str, top_k: int = 3) -> list[dict]:
    """实体候选 + 置信度（0~1）；用于“第一个/第二个”澄清。"""
    q = _norm_name(_strip_query(query))
    if not q:
        return []
    scored: dict[str, dict] = {}
    for ent in index.get("entities", []):
        names = ([ent.get("name", "")]
                 + list(ent.get("aliases") or [])
                 + _aliases(ent.get("name", "")))
        conf = 0.0
        for name in names:
            n = _norm_name(name)
            if len(n) < 2:
                continue
            if n == q:
                conf = 1.0
            elif n in q:
                conf = max(conf, 0.78)
            elif q in n:
                conf = max(conf, 0.58)
            elif len(n) >= 3 and n.rstrip("s") in q:
                conf = max(conf, 0.66)
        if conf <= 0:
            continue
        key = str(ent.get("entity_id") or ent.get("name") or "")
        if key and (key not in scored or conf > scored[key]["confidence"]):
            scored[key] = {"kind": "entity", "confidence": round(conf, 3),
                           "item": ent, "label": str(ent.get("name") or "")}
    return sorted(scored.values(), key=lambda x: -x["confidence"])[:top_k]


def find_text(index: dict, query: str) -> dict | None:
    raw = str(query or "")
    q = _norm_name(_strip_query(raw))
    if not q:
        return None
    # 引号里的短语优先：“查找‘我又不是故意的’” → 我又不是故意的。
    quoted = re.findall(r"[“\"'‘《]([^”\"'’》]{2,40})[”\"'’》]", raw)
    targets: list[str] = []
    seen: set[str] = set()
    for x in quoted + [q]:
        for v in _variants(x):
            nv = _norm_name(v)
            if nv and nv not in seen:
                seen.add(nv)
                targets.append(nv)
    best = None
    for item in index.get("texts", []):
        if item.get("aux"):
            continue
        t = _norm_name(item.get("text"))
        if not t or len(t) < 2:
            continue
        for target in targets:
            if not target:
                continue
            if t == target:
                score = (3, len(target), -1.0)
            elif target in t:
                score = (2, len(target), -len(t))
            elif t in target:
                score = (1, len(t), -len(target))
            else:
                continue
            area = 1.0
            bbox = item.get("bbox_xywh_norm") or []
            if len(bbox) >= 4:
                area = max(1e-6, float(bbox[2]) * float(bbox[3]))
            # 先看命中类型，再看目标长度，最后选面积更小的紧框。
            score = (score[0], score[1], -area)
            if best is None or score > best[0]:
                best = (score, item)
            break
    if best:
        return best[1]
    # ASR 可能把英文单词读残（Kung Fu → k fu）；按 2 字母以上词片段兜底。
    qwords = set(re.findall(r"[a-z]{2,}", str(query or "").lower()))
    if qwords:
        fuzzy = None
        for item in index.get("texts", []):
            if item.get("aux"):
                continue
            tw = set(re.findall(r"[a-z]{2,}",
                                str(item.get("text") or "").lower()))
            hit = qwords & tw
            if not hit:
                continue
            score = len(hit) / max(1, len(qwords))
            if fuzzy is None or score > fuzzy[0]:
                fuzzy = (score, item)
        if fuzzy and fuzzy[0] >= 0.4:
            return fuzzy[1]
    # 本地索引未命中：SQLite/FTS5 旁路兜底（只读，DB 不可用直接跳过）。
    book_id = str(index.get("book_id") or "")
    if book_id and len(q) >= 2:
        try:
            from backend import book_db
            if book_db.available():
                rows = book_db.search_text(book_id, q, limit=1)
                if rows:
                    return dict(rows[0], aux=False, found_by="db")
        except Exception:                            # noqa: BLE001
            pass
    return None


def find_text_candidates(index: dict, query: str,
                         top_k: int = 3) -> list[dict]:
    """文字候选 + 置信度；精确匹配 1.0，包含 0.78/0.58。"""
    raw = str(query or "")
    q = _norm_name(_strip_query(raw))
    if not q:
        return []
    quoted = re.findall(r"[“\"'‘《]([^”\"'’》]{2,40})[”\"'’》]", raw)
    targets: list[str] = []
    seen: set[str] = set()
    for x in quoted + [q]:
        for v in _variants(x):
            nv = _norm_name(v)
            if nv and nv not in seen:
                seen.add(nv)
                targets.append(nv)
    scored: dict[tuple, dict] = {}
    for item in index.get("texts", []):
        if item.get("aux"):
            continue
        t = _norm_name(item.get("text"))
        if not t or len(t) < 2:
            continue
        conf = 0.0
        for target in targets:
            if not target:
                continue
            if t == target:
                conf = max(conf, 1.0)
            elif target in t:
                conf = max(conf, 0.78)
            elif t in target:
                conf = max(conf, 0.58)
        if conf <= 0:
            continue
        key = (str(item.get("text") or ""), int(item.get("start_ms") or 0))
        if key not in scored or conf > scored[key]["confidence"]:
            scored[key] = {"kind": "text", "confidence": round(conf, 3),
                           "item": item,
                           "label": str(item.get("text") or "")[:28]}
    return sorted(scored.values(), key=lambda x: -x["confidence"])[:top_k]


_SCENE_SYNONYMS = {
    "吵架": ["生气", "怪你", "不和", "吵架"],
    "生气": ["生气", "怪你", "吵架"],
    "重逢": ["见面", "对不起", "和好", "见了面"],
    "和好": ["和好", "对不起", "开心"],
    "拥抱": ["拥抱", "开心", "一起"],
    "独处": ["一个人", "独处"],
    "晃动": ["晃", "动", "小心"],
    "倒塌": ["倒", "塌", "满地"],
    "结尾": ["结尾", "最后", "还不倒"],
    "海报": ["海报", "电影", "film", "poster", "cinema", "kung fu", "charlie"],
    "歌舞": ["歌舞", "musical", "singing", "dancing"],
    "机器人": ["机器人", "robot", "machine"],
    "街机": ["街机", "游戏机", "arcade", "game"],
    "零食": ["零食", "snack", "popcorn", "爆米花", "candies", "chips", "sugar"],
    "零钱": ["零钱", "钱", "money", "coin", "saved"],
    "观众": ["观众", "audience", "crowd", "seat", "cinema", "quiet"],
    "灯光": ["灯光", "light", "dark", "film comes on", "quiet", "screen"],
    "晚餐": ["晚餐", "dinner", "supper", "table"],
    "电影": ["电影", "film", "cinema", "movie"],
    "害怕": ["害怕", "afraid", "scary", "scared", "close his eyes",
             "bury his head", "nervous"],
    "男孩": ["男孩", "boy", "kuan"],
    "爸爸": ["爸爸", "dad", "father"],
    "入座": ["入座", "audience", "crowd", "seat", "quiet"],
    "吃零食": ["吃零食", "snacks", "eating", "popcorn", "chips"],
    "会说话": ["会说话", "talk", "cars that talk"],
    "汽车": ["汽车", "car", "cars"],
    "爆米花": ["爆米花", "popcorn"],
    "机器人": ["机器人", "robot", "machine"],
    "黄瓜": ["黄瓜", "cucumber", "green cucumber"],
    "番茄": ["番茄", "tomato"], "西红柿": ["番茄", "tomato"],
    "辣椒": ["辣椒", "pepper", "chili"],
    "刺猬": ["刺猬", "hedgehog"],
    "茄子": ["茄子", "eggplant"],
    "南瓜": ["南瓜", "pumpkin"],
    "豆角": ["豆角", "bean", "beans"],
    "兔子": ["兔子", "rabbit", "bunny"],
    "大象": ["大象", "elephant"],
    "河马": ["河马", "hippo", "hippopotamus"],
    "企鹅": ["企鹅", "penguin"],
    "青蛙": ["青蛙", "frog"],
    "恐龙": ["恐龙", "dinosaur"],
    "丝带": ["丝带", "ribbon"],
    "红丝带": ["红丝带", "red ribbon", "ribbon"],
    "油污": ["油污", "oil", "oily", "oil-covered"],
    "鸭子": ["鸭子", "duck"],
    "旧书": ["旧书", "old book", "book"],
    "环保": ["环保", "environment", "environmental"],
    "喂鸟": ["喂鸟", "feeding", "bird", "birds"],
    "污染": ["污染", "pollution", "polluted"],
    "朋友": ["朋友", "friends"],
    "出门": ["出门", "go out", "outside"],
    "喝水": ["喝水", "drink", "drinking", "water"],
    "tomato": ["tomato", "番茄"],
    "cucumber": ["cucumber", "黄瓜"],
    "hedgehog": ["hedgehog", "刺猬"],
    "penguin": ["penguin", "企鹅"],
    "elephant": ["elephant", "大象"],
    "hippo": ["hippo", "河马"],
    "rabbit": ["rabbit", "兔子"],
    "frog": ["frog", "青蛙"],
    "dinosaur": ["dinosaur", "恐龙"],
}


def find_scene(index: dict, query: str, language: str = "") -> dict | None:
    """关键词重叠定位“找到……的画面”。

    中文按 2/3-gram、英文按词；不要求整句包含，避免“搭了九块积木”
    因为多了“了/的”就匹配不到“积木城堡”。少量剧情同义词（吵架→生气/
    怪你）用于官方脚本里“画面描述”和页面原文措辞不一致的情况。
    """
    q = _strip_query(query)
    if not q:
        return None
    ql = _cn_numbers(q.lower())
    toks = set(re.findall(r"[a-z']{2,}", ql))
    for seg in re.findall(r"[\u3400-\u9fff]+", ql):
        for i in range(max(0, len(seg) - 1)):
            toks.add(seg[i:i + 2])
        for i in range(max(0, len(seg) - 2)):
            toks.add(seg[i:i + 3])
    for key, vals in _SCENE_SYNONYMS.items():
        if key in ql:
            for val in vals:
                toks.add(str(val).lower())
    if not toks:
        return None
    nums = re.findall(r"[一二三四五六七八九十百千\d]+块", q)
    best = None
    for scene in index.get("scenes") or []:
        keys = set(str(k).lower() for k in (scene.get("keywords") or []))
        cap = _norm_name(scene.get("caption"))
        page = _norm_name(scene.get("page_text"))
        score = 0.0
        for tok in toks:
            if tok in keys:
                score += 2.0
            elif tok in cap:
                score += 1.0
            elif tok in page:
                score += 0.4
        if ql in cap or ql in page:
            score += 5.0
        # “九块积木”这类数量词是强定位信号，别被含“搭/积木”的邻页抢走。
        for n in nums:
            if n in cap or n in page:
                score += 4.0
        if score > 0 and (best is None or score > best[0]):
            best = (score, scene)
    # 至少命中一个 2-gram + 一个额外信号，避免“找到画面”这类空查询乱跳。
    return best[1] if best and best[0] >= 1.0 else None


def visible_texts(index: dict, time_ms: int) -> list[dict]:
    out = []
    for item in index.get("texts", []):
        if int(item.get("start_ms") or 0) <= time_ms < int(
                item.get("end_ms") or 0):
            if item.get("aux"):
                continue
            if any(m in str(item.get("text") or "") for m in _AUX_TEXT):
                continue
            out.append(item)
    return out
