"""Two annotated objects and their local reading cards for the opt-in roof example."""
import re


EXAMPLE = "eaves"
# SHA-256 of frontend/assets/sample-eaves.jpg, before resizing or EXIF removal.
DIGEST = bytes.fromhex("7b8b398c9dcca661e45aad40d1b62873470a847c3ab808626ba88d9f76c0e8cd")

# Original 16:9 image, in the presentation's 800 × 450 coordinate system.
# Keep sky, tiles and the gap between the figures outside the hit areas.
_RIGHT = (
    (397, 323), (418, 207), (446, 190), (454, 106), (492, 84),
    (521, 77), (557, 94), (545, 174), (577, 164), (610, 122),
    (624, 94), (655, 74), (705, 67), (736, 78), (757, 108),
    (754, 151), (725, 185), (689, 225), (716, 242), (773, 251),
    (780, 271), (742, 279), (742, 311), (696, 319), (678, 363),
    (649, 363), (609, 382), (580, 374), (543, 337), (467, 325),
)
_LEFT = (
    (83, 282), (94, 263), (126, 251), (104, 208), (114, 197), (149, 211),
    (161, 202), (138, 176), (112, 153), (129, 148), (127, 135),
    (152, 139), (179, 155), (195, 183), (193, 208), (155, 245),
    (153, 257), (186, 269), (205, 255), (263, 238), (271, 226),
    (291, 240), (287, 273), (279, 305), (297, 333), (291, 374),
    (139, 370), (137, 341), (100, 318), (98, 304), (84, 296),
)


def hotspots():
    return [
        {"id": "ridge-right", "label": "右边的大兽", "teaser": "这只小兽叫什么？", "x": .776, "y": .54},
        {"id": "ridge-left", "label": "左边的小兽", "teaser": "小兽为什么站在屋顶上？", "x": .23, "y": .69},
    ]


def _inside(x, y, polygon):
    inside = False
    x0, y0 = polygon[-1]
    for x1, y1 in polygon:
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
            inside = not inside
        x0, y0 = x1, y1
    return inside


def region(x, y):
    if _inside(x * 800, y * 450, _RIGHT):
        return [.495, .148, .482, .703]
    if _inside(x * 800, y * 450, _LEFT):
        return [.102, .296, .271, .536]
    return None


# Excerpts from the local presentation. Its search URLs are not article links.
_CARDS = {
    "name": {
        "author": "筑思想", "title": "中国古建筑中的小构件大学问",
        "excerpt": "它们按类别分为跑兽、垂兽、“仙人”及“鸱吻”，合称“脊兽”。",
        "query": "古建筑 屋脊兽 分类",
        "text": "这是古建屋脊兽。屋脊上的这些小构件分为跑兽、垂兽、“仙人”和“鸱吻”，合称“脊兽”。",
        "guide": "猜一猜，它们为什么要站在屋顶上呢？",
        "followups": ["它有什么用？", "这是谁说的？"],
        "quiz": ("跑兽和垂兽都属于哪一类？", ["窗花", "脊兽", "斗拱"], 1, "跑兽、垂兽都属于脊兽。"),
    },
    "use": {
        "author": "伯洛古建", "title": "探索中国古建筑屋顶上的脊兽",
        "excerpt": "脊兽是中国古代建筑屋顶的屋脊上所安放的构件，最初是为了保护木栓和铁钉，防止漏水和生锈，对脊的连接部起固定和支撑作用。",
        "query": "屋脊兽最初有什么作用",
        "text": "屋脊兽最初能保护木栓和铁钉，防止漏水和生锈，也能固定和支撑屋脊的连接处。",
        "guide": "下次遇到亭子，数数檐角上有几只小兽。",
        "followups": ["它们分别叫什么？", "这段话的出处是哪里？"],
        "quiz": ("屋脊兽最初保护的是什么？", ["窗纸和窗框", "门环和门锁", "木栓和铁钉"], 2,
                 "它能保护木栓和铁钉，也能固定和支撑屋脊的连接处。"),
    },
}


def _intent(question, previous):
    """Match only what the two excerpts answer. Never reflect arbitrary input."""
    q = re.sub(r"[\s，。！？、：:,.!?“”「」]", "", question)
    if not question:
        return "name"
    q = re.sub(r"^(?:请问|请|我想知道|我想问一下|你知道|能不能|可以|告诉我|给我讲讲|帮我看看|看山|刘看山)+", "", q)
    q = re.sub(r"[呢呀啊吧哦]+$", "", q)
    if q.endswith("吗") and not q.endswith("干吗"):
        q = q[:-1]
    q = re.sub(r"^(?:这段话|这个说法|这些话|这句话|刚才的回答|上面的回答|这个答案|这个知识|这些资料|你说的)的?", "", q)
    if re.fullmatch(r"(?:这|那)?个?(?:是)?(?:谁|哪[位个](?:答主|作者))(?:说|写|讲|回答|介绍)(?:的)?"
                    r"|(?:这|那)?(?:出处|来源|资料来源|作者|答主|原文|原文链接)(?:是|在|来自)?(?:什么|哪里|哪儿|哪|谁|哪位)?"
                    r"|(?:你|这是|是)?(?:从|在|来自)哪[里儿]?(?:知道|看到|读到|查到|找来|来)?的?"
                    r"|(?:谁是作者|有什么依据|有出处|有来源|参考了什么)", q):
        return "source"
    q = re.sub(r"^(?:左边|右边|古建筑|屋顶上?|房顶上?|屋檐上?|屋脊上|照片里|图中|上面|这[个只些]?|那[个只些]?|"
               r"两只|一只|它们?|他们?|小神兽|小动物|小兽|大兽|神兽|屋脊兽|脊兽|的)+", "", q)
    if re.fullmatch(r"(?:最初|原来|到底|主要|是|都|能|可以|有)*(?:(?:用来)?(?:干[啥嘛吗]|干什么|做什么)用?|用于什么|"
                    r"(?:什么|啥|哪些)?(?:用处|作用|用途|用|功能)|(?:作用|用途|用处|功能)是什么)(?:的)?"
                    r"|(?:为什么|为啥)(?:要|会|把|被|放|摆|装|站|蹲|坐|待|安|建|出现在|在|到|上|它们?|"
                    r"小动物|小兽|神兽|脊兽|屋脊兽|古建筑|屋顶|房顶|屋檐|屋脊|有)*"
                    r"|(?:能|如何|怎么)?防(?:止)?(?:漏水|生锈)|(?:最初|原来|主要)?(?:是|能)?(?:用来)?保护(?:什么|了什么|的是什么|木栓|铁钉)(?:的)?", q):
        return "use"
    if re.fullmatch(r"(?:分别|都|合|统)?(?:叫|是|叫做|称为|称作|叫什么|名字是)?(?:什么|啥)(?:名字|名称|东西|动物|兽|神兽)?"
                    r"|(?:名称|名字|分类|种类|类别|屋脊兽|脊兽)(?:是什么)?|(?:分为|有|分)(?:哪几|几|哪些)(?:类|种)?"
                    r"|(?:怎么|如何)(?:称呼|分类|叫)|(?:介绍一下|讲讲)(?:屋脊兽|脊兽|它们?)|是(?:屋脊兽|脊兽)", q):
        return "name"
    if not q and re.search(r"屋脊兽|脊兽|小兽|神兽", question):
        return "name"
    if q in {"再说一遍", "再讲一遍", "继续"}:
        return previous
    return None


async def answer(point, question, previous, progress):
    """Return a local result and a bounded topic key for the next turn."""
    shared = {"example": EXAMPLE, "provenance": "local_example"}
    result = {**shared, "version": point.version, "selection": point.selection,
              "mode": "science", "sources": [], "options": [], "query": "", "narration": "none"}
    await progress("stage", {**shared, "stage": "vision"})
    box = region(point.x, point.y)
    if not box:
        return {**result, "status": "unclear", "detail": "", "region": None,
                "text": "这张示例照片里有两只屋脊兽。点一下左边的小兽或右边的大兽吧。",
                "guide": "找找屋脊上背靠背的两只小兽。",
                "hotspots": hotspots(), "followups": ["看看右边的小兽", "看看左边的小兽"]}, None
    identified = {"detail": "屋脊兽", "region": box}
    result.update(identified)
    await progress("recognized", {**shared, **identified})
    intent = _intent(question, previous)
    if not intent:
        return {**result, "status": "no_match", "text": "这份示例资料只介绍屋脊兽的名称和作用。",
                "guide": "可以问问它叫什么，或为什么站在屋顶上。",
                "followups": ["它叫什么？", "它有什么用？"]}, previous
    topic = (previous or "name") if intent == "source" else intent
    card = _CARDS[topic]
    await progress("searching", {**shared, "query": card["query"]})
    source = {**shared, "author": card["author"], "title": card["title"], "url": "",
              "snapshot": "eaves-use.png" if topic == "use" else "eaves-name.png",
              "excerpt": card["excerpt"], "evidence": card["excerpt"]}
    await progress("matched", source)
    result.update(status="ok", narration="example", sources=[source], text=card["text"],
                  query=card["query"], guide=card["guide"], followups=card["followups"])
    if intent == "source":
        result.update(narration="attribution", text=f"这段示例选自{source['author']}的《{source['title']}》。",
                      guide="可以对照本地保存的摘录看看。", followups=["它叫什么？", "它有什么用？"])
    return result, topic


def quiz(topic):
    card = _CARDS[topic]
    question, options, index, explanation = card["quiz"]
    return {"example": EXAMPLE, "available": True, "question": question, "options": options,
            "answer_index": index, "explanation": explanation, "source_author": card["author"],
            "source_title": card["title"], "source_url": ""}
