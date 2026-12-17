"""Ground a point in the current image. Raw OCR never becomes a search query."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import platform
import re
import subprocess
import tempfile
import threading
import unicodedata
from functools import lru_cache
from importlib import resources
from pathlib import Path

from PIL import Image, ImageFilter, ImageStat

from .content_safety import _BENIGN_EXPLORE_SOFT_TERMS, check_text, contains_private_disclosure


def _input_safe(text: str) -> bool:
    result = check_text(text, stage="input")
    if not result.safe:
        return False
    if result.action == "pass":
        return True
    return result.action == "review" and bool(result.hits) and all(
        h.severity == "soft" and h.term in _BENIGN_EXPLORE_SOFT_TERMS
        for h in result.hits
    )

# Only public object/part vocabulary may leave the device. Never forward OCR,
# people's names, free-form questions or the filename to the search provider.
WORDS = """剪票孔 检票钳 火车票 车票 车站 火车 站台 站名 站牌 铁轨 车轮 车厢 车头 车门
松果 鳞片 种子 松针 松树 果实 果核 果皮 果肉 树叶 叶脉 叶缘 叶尖 叶柄 树皮 年轮
树干 树枝 树根 树冠 花瓣 花蕊 花粉 花萼 花茎 花苞 花朵 向日葵 蒲公英 玫瑰 荷花 莲蓬 竹子 竹节
羽毛 翅膀 鸟喙 鸟爪 鸟巢 羽轴 翠鸟 麻雀 鸽子 燕子 羽绒 鸟类 鱼鳞 鱼鳍 鱼尾 鱼类
海螺 贝壳 珍珠 纹路 花纹 螺纹 触角 斑点 斑纹 眼睛 脚趾 脚爪
蝴蝶 蜻蜓 蜜蜂 甲虫 瓢虫 螳螂 蚂蚁 毛毛虫 蜗牛 乌龟 海星 螃蟹 水母
自行车 辐条 车把 轮胎 链条 车灯 齿轮 螺丝 刹车 踏板 风扇 扇叶 钟表 指针 表盘
雨伞 伞骨 纽扣 针孔 拉链 鞋带 鞋底 背包 书包 衣服 布料 钥匙 锁芯 邮票 邮戳 明信片
铅笔 笔尖 橡皮 尺子 刻度 地图 指南针 地球仪 硬币 边齿 浮雕 陶瓷 杯子 杯柄 把手 盖子
飞机 机翼 螺旋桨 轮船 船帆 汽车 公交车 路灯 交通灯 桥梁 拱桥 桥墩
标本 化石 琥珀 矿石 石头 岩石 水晶 沙粒 沙滩 海浪 云朵 月亮 月相 星星 太阳 彩虹 雪花
苹果 草莓 橘子 香蕉 西瓜 菠萝 玉米 西红柿 胡萝卜 蘑菇 面包 蜂巢
动物 猫咪 小狗 兔子 大象 长颈鹿 熊猫 斑马 老虎 北极狐 尾巴 耳朵 鼻子 胡须 象牙
足球 篮球 吉他 琴弦 钢琴 琴键 积木 灯泡 镜片 玻璃 望远镜 显微镜 手机 键盘 鼠标
圆形 方形 三角形 条纹 波纹 洞口 圆点 字母 数字 文字 标志 地铁票 电影票 门票 地铁""".split()
CITY = "北京 上海 广州 深圳 南京 杭州 武汉 成都 西安 长沙 天津 重庆 苏州 郑州 青岛 厦门 香港 昆明 南昌 哈尔滨 无锡 宁波 大连 合肥 沈阳 福州".split()
STATIONS = {city + suffix for city in CITY for suffix in ("站", "东站", "西站", "南站", "北站")}
ALIASES = {"纸质车票":"火车票","铁路车票":"火车票","树的叶子":"树叶","叶子":"树叶",
           "叶片":"树叶","票孔":"剪票孔","打孔":"剪票孔","圆孔":"圆孔","小孔":"小孔",
           "开口":"开口","花儿":"花朵","羽翼":"翅膀","鸟嘴":"鸟喙","松塔":"松果",
           "松球":"松果","年轮线":"年轮","洞洞":"小孔","火車票":"火车票"}
TICKET = re.compile(r"火车票|铁路|车票|列车|检票|火車票|RAILWAY|TRAIN TICKET", re.I)
NATIVE_CLASSES = {
    "leaf":"树叶", "foliage":"树叶", "pine_cone":"松果", "pinecone":"松果",
    "feather":"羽毛", "butterfly":"蝴蝶", "bee":"蜜蜂", "flower":"花朵", "sunflower":"向日葵",
    "mushroom":"蘑菇", "seashell":"贝壳", "shell":"贝壳", "pine_tree":"松树",
    "apple":"苹果", "banana":"香蕉", "strawberry":"草莓", "citrus":"橘子",
    "umbrella":"雨伞", "bicycle":"自行车", "airplane":"飞机", "cat":"猫咪",
    "dog":"小狗", "bird":"鸟类", "fish":"鱼类", "snail":"蜗牛", "coin":"硬币",
    "train":"火车", "cloud":"云朵", "pencil":"铅笔", "guitar":"吉他", "piano":"钢琴",
    "adult_cat":"猫咪", "kitten":"猫咪", "puppy":"小狗",
    "coffee":"咖啡", "coffee_cup":"咖啡杯", "cup":"杯子", "mug":"杯子",
    "spoon":"勺子", "plate":"盘子", "saucer":"碟子", "fork":"叉子", "bowl":"碗",
    "teapot":"茶壶", "bottle":"瓶子", "pitcher":"水壶", "scissors":"剪刀",
    "wood_processed":"木材", "brick":"砖块", "stone":"石头", "sand":"沙粒",
    "helmet":"头盔", "flag":"旗帜", "jacket":"外套", "hat":"帽子", "shoe":"鞋子",
    "eyeglasses":"眼镜", "watch":"手表", "bag":"包", "backpack":"背包",
    "space_shuttle":"航天飞机", "rocket":"火箭", "spacecraft":"航天器",
    "camera":"相机", "keyboard":"键盘", "telephone":"电话机", "door":"门",
    "wheel":"车轮", "car":"汽车", "truck":"卡车", "bus":"公交车", "boat":"船",
    "motorcycle":"摩托车", "scooter":"滑板车", "tram":"有轨电车", "tractor":"拖拉机",
    "bench":"长椅", "chair":"椅子", "table":"桌子", "bed":"床",
    "book":"书本", "newspaper":"报纸", "clock":"钟表", "ball":"球",
    "maple":"枫树", "tree":"树木", "tree_trunk":"树干", "branches":"树枝",
    "fur":"皮毛", "whisker":"胡须", "ear":"耳朵", "eye":"眼睛", "nose":"鼻子",
    "mouth":"嘴巴", "face":"人脸",
}

# The object detector only emits cat/dog. The whole-image classifier and the
# local open-vocabulary crop reader can also identify other animals.
_ANIMALS = {"bear":"熊", "brown_bear":"棕熊", "black_bear":"黑熊", "polar_bear":"北极熊",
            "fox":"狐狸", "wolf":"狼", "raccoon":"浣熊", "panda":"熊猫", "rabbit":"兔子",
            "tiger":"老虎", "lion":"狮子", "leopard":"豹子", "deer":"鹿", "horse":"马",
            "zebra":"斑马", "giraffe":"长颈鹿", "goat":"山羊", "sheep":"绵羊", "cow":"牛",
            "elephant":"大象", "monkey":"猴子", "otter":"水獭", "seal":"海豹", "squirrel":"松鼠",
            "pig":"猪", "camel":"骆驼", "hedgehog":"刺猬", "hippopotamus":"河马", "koala":"考拉"}
_SPECIES = set(_ANIMALS.values()) | {"猫咪", "小狗", "花豹", "豚鼠", "小鹿", "小羊", "北极狐", "小熊"}
WORDS.extend(_SPECIES)

# Candidate buttons and model labels must resolve through the same outbound
# vocabulary as OCR text; keep compound terms to avoid losing their context.
ALIASES.update({"猫鼻":"鼻子", "猫耳朵":"耳朵", "猫的眼睛":"眼睛", "旗子":"旗帜",
                "汤匙":"勺子", "茶匙":"勺子", "杯把":"杯柄", "咖啡液":"咖啡",
                "狗狗":"小狗", "小猫":"猫咪", "家猫":"猫咪"})
EXACT_NOUNS = {"猫":"猫咪", "狗":"小狗", "勺":"勺子", "杯":"杯子", "碟":"碟子", "旗":"旗帜", "人":"人物",
               "熊":"熊", "鹿":"鹿", "狼":"狼", "牛":"牛", "羊":"羊", "马":"马", "猴":"猴子"}
EXACT_NOUNS.update({"鞋": "鞋子", "塔": "塔"})
WORDS.extend("人物 杯口 杯沿 杯壁 杯身 徽章 领口 猫毛 猫须 航天服 宇航员 航天员 宇航服 太空服 头盔 国旗 咖啡杯 咖啡 猫眼 猫耳 猫爪 皮毛 虹膜 瞳孔 毛线球 塔楼 马尾 床幔 贴纸 包装纸".split())
VOCAB = sorted(set(WORDS) | set(STATIONS) | set(ALIASES) | set(NATIVE_CLASSES.values()),
               key=lambda term: (-len(term), term))

# These aliases apply to a complete label. Keeping them out of the OCR
# scanner prevents “叶” in a person's name from becoming a leaf.
_SINGLE_LABELS = {"花": "花朵", "树": "树木", "叶": "树叶", "鸟": "鸟类", "鱼": "鱼类", "书": "书本"}
_CONTAINER_ENDINGS = frozenset("袋罐盒瓶桶壶杯碗盆盘")
_CONTAINER_PREFIXES = frozenset(WORDS) | frozenset(NATIVE_CLASSES.values()) | frozenset(
    "茶叶 蜂蜜 牛奶 果汁 奶粉 饼干 糖果 大米 面粉 文具 颜料 玻璃珠".split())


def _container_name(term):
    # Only combine an exact public object name with a container head.
    # Never extend an unfamiliar name based on a known substring.
    if 2 < len(term) <= 7 and term[-1] in _CONTAINER_ENDINGS and term[:-1] in _CONTAINER_PREFIXES:
        return term
    return ""


@lru_cache(maxsize=1)
def _public_noun_groups():
    groups = {}
    for line in Path(__file__).with_name("public_nouns.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            group = groups[line[2:]] = set()
        elif line:
            group.add(line)
    return groups


@lru_cache(maxsize=1)
def _common_nouns():
    nouns = set().union(*_public_noun_groups().values())
    try:
        path = resources.files("jieba").joinpath("dict.txt")
        with path.open(encoding="utf-8") as words:
            nouns.update(parts[0] for line in words if len(parts := line.split()) == 3 and parts[2] == "n")
    except (ImportError, OSError):
        pass
    return nouns


PRIVATE_WORDS = re.compile(r"姓名|电话|号码|手机号|身份证|住址|地址|学号|班级|学校|密码|账号|银行|微信|邮箱|家庭|快递|乘客|旅客|小区|宿舍|病历|车牌|订单|车次|二维码|联系|邮编|证件|名字")
PERSONAL = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)(?:\d[ ()\-.]*){7,}\d|(?:姓名|电话|微信号|身份证|住址|班级)[：:]")
_IDENTITY_FIELD = re.compile(r"我(?:名叫|叫|姓)|\b(?:name|e-?mail|phone|tel|address|contact)\s*[:=]", re.I)


def keywords(text: str) -> list[str]:
    """Map untrusted text onto a finite set of non-personal search nouns."""
    text = str(text or "")[:400]
    # A short exact dictionary common noun can also describe an unseen object.
    # Exclude proper-noun tags and identity fields. Generic OCR paragraphs are
    # never forwarded. “这是一个蚕茧” is reduced to the public word “蚕茧”.
    plain = re.sub(r"^(?:(?:我指的|这是|是个|一个|一只|这个|那个|一枚|一颗|一片|这只|那只)\s*)+", "", text.strip())
    if plain in EXACT_NOUNS:
        return [EXACT_NOUNS[plain]]
    if plain in _SINGLE_LABELS:
        return [_SINGLE_LABELS[plain]]
    parts = re.split(r"的|[·\s]+", plain)
    extra = []
    if len(parts) <= 2 and not PRIVATE_WORDS.search(text) and _input_safe(text):
        extra = [part for part in parts if re.fullmatch(r"[\u3400-\u9fff]{2,7}", part)
                 and part not in ALIASES and (_container_name(part) or part in _common_nouns())]
    terms = []
    for term in VOCAB:
        if term in text:
            normalized = ALIASES.get(term, term)
            if normalized not in terms:
                terms.append(normalized)
            text = text.replace(term, " ")
    for part in extra:
        if part not in terms:
            # Prefer the specific common noun (such as 叶脉标本) to a substring.
            terms = [term for term in terms if term not in part]
            terms.append(part)
    return terms


def _roi(x, y):
    left, top = max(0., x - .14), max(0., y - .16)
    return [left, top, min(1., x + .14) - left, min(1., y + .16) - top]


def _crop(im, box):
    left, top, w, h = box
    return im.crop((int(left*im.width), int(top*im.height), max(int(left*im.width)+1, round((left+w)*im.width)),
                    max(int(top*im.height)+1, round((top+h)*im.height))))


_NATIVE_LOCK = threading.Lock()
_NATIVE_DIR = None


@lru_cache(maxsize=1)
def _native_exe():
    global _NATIVE_DIR
    src = Path(__file__).with_name("macos_vision.m")
    _NATIVE_DIR = tempfile.TemporaryDirectory(prefix="pointatlas-vision-")
    binary = Path(_NATIVE_DIR.name) / "read-image"
    try:
        subprocess.run(["/usr/bin/clang", "-w", "-fobjc-arc", "-O2", "-framework", "Foundation",
                        "-framework", "Vision", "-framework", "CoreGraphics", str(src), "-o", str(binary)],
                       timeout=25, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return binary
    except (OSError, subprocess.SubprocessError):
        return None


def _visual_data(path, box, native_cache=None):
    if platform.system() == "Darwin":
        with _NATIVE_LOCK:
            binary = _native_exe()
        if binary:
            try:
                def read_native(local_only):
                    args = [str(binary), str(path), *map(str, box)]
                    if local_only:
                        args.append("local")
                    run = subprocess.run(args, timeout=15, capture_output=True, check=True)
                    return json.loads(run.stdout)
                data = native_cache.native(read_native) if native_cache is not None else read_native(False)
                if data.get("native_available") or data.get("lines"):
                    return data
            except (OSError, subprocess.SubprocessError, ValueError):
                if native_cache is not None and native_cache.whole is not None:
                    # A failed crop still leaves valid text and located regions
                    # for this image. The next click may retry crop recognition.
                    return native_cache.whole
    try:
        from . import ocr_text
        if ocr_text.available():
            def read_ocr():
                with Image.open(path) as im:
                    w, h = im.size
                rows = []
                for row in ocr_text.lines(str(path)):
                    xs, ys = zip(*row["box"])
                    rows.append({"text":row["text"], "bbox":[min(xs)/w, min(ys)/h,
                                                            (max(xs)-min(xs))/w, (max(ys)-min(ys))/h]})
                return rows
            rows = native_cache.ocr(read_ocr) if native_cache is not None else read_ocr()
            return {"lines":rows, "native_available":False}
    except (ImportError, OSError, RuntimeError):
        pass
    return {"native_available":False}


def _circle(im, x, y):
    """Check contrast and circularity in 12 directions around a tapped mark."""
    cx, cy = min(im.width-1, round(x*im.width)), min(im.height-1, round(y*im.height))
    radius = max(5, round(min(im.size)*.085))
    left, top = max(0, cx-radius), max(0, cy-radius)
    patch = im.crop((left, top, min(im.width, cx+radius+1), min(im.height, cy+radius+1)))
    if patch.mode != "RGB":
        patch = patch.convert("RGB")
    g = patch.convert("L")
    cx, cy = cx-left, cy-top
    center = g.getpixel((cx, cy))
    edges = []
    for i in range(12):
        a = math.tau*i/12
        dx, dy = math.cos(a), math.sin(a)
        for r in range(1, radius+1):
            px, py = cx+round(r*dx), cy+round(r*dy)
            if not (0 <= px < g.width and 0 <= py < g.height):
                return False
            value = g.getpixel((px, py))
            if abs(value-center) >= 50:
                edges.append((r, value>center))
                break
        else:
            return False
    if len({edge[1] for edge in edges}) != 1:
        return False
    radii = sorted(edge[0] for edge in edges)
    return radii[1] >= 3 and radii[-2] <= 1.85*radii[1]


def _class_scores(data, key):
    scores = {}
    for name, probability in data.get(key, []):
        label = NATIVE_CLASSES.get(name.lower())
        if label:
            scores[label] = max(scores.get(label, 0.), probability)
    return scores


def _localized_subject(data, x, y, point_box):
    hits = []
    for region in data.get("regions", []):
        left, top, width, height = region["bbox"]
        if left <= x <= left + width and top <= y <= top + height:
            hits.append((width * height, region))
    if not hits:
        return None
    hits.sort(key=lambda hit: hit[0])
    region = hits[0][1]
    label = NATIVE_CLASSES.get(region["class"])
    if not label:
        return None
    if region["class"] in ("cat", "dog"):
        # The detector knows the animal bounds, even when body-pose landmarks
        # fail on a close-up. Let the child choose a topic instead of claiming
        # that the exact finger location has been identified.
        result = _detail("needs_confirmation", "", label, point_box, "object_region",
                       [label, "眼睛", "耳朵", "鼻子", "胡须"],
                       f"这里我认出了{label}，还不确定你指的部位。你想了解它的哪一处？")
    else:
        owner = next((NATIVE_CLASSES[enclosing["class"]] for _, enclosing in hits
                      if enclosing["class"] in ("cat", "dog", "face")), "")
        result = _detail("needs_confirmation", "", _compatible_owner(label, owner), region["bbox"], "landmark", [label],
                         f"你指的是{label}吗？")
    if result["object"] in {"猫咪", "小狗"}:
        _, animal = next((area, hit) for area, hit in hits if hit["class"] in ("cat", "dog"))
        result["animal_box"] = animal["bbox"]
        result["animal_scores"] = dict(data.get("scene", []))
    return result


def _class_candidates(data):
    local = _class_scores(data, "local")
    nearby = _class_scores(data, "nearby")
    scene = _class_scores(data, "scene")
    ranked = {}
    for label, score in local.items():
        corroborated = max(nearby.get(label, 0), scene.get(label, 0)) >= .36
        if score >= .4 or score >= .14 and corroborated:
            ranked[label] = score + .32 * nearby.get(label, 0)
    # A very tight crop may contain only texture. An independently supported
    # medium crop supplies a question about nearby objects, never a firm label.
    neighboring_only = not ranked
    if neighboring_only:
        ranked = {label: score for label, score in nearby.items()
                  if score >= .32 and scene.get(label, 0) >= .22}
    return sorted(ranked, key=ranked.get, reverse=True)[:3], neighboring_only


_OCR_TERMS = set(VOCAB) | set(EXACT_NOUNS)
_OCR_ENGLISH = {name: label for name, label in NATIVE_CLASSES.items() if name.isalpha()}
_ENGLISH_WORD = re.compile(r"[a-zA-Z]+")
_MAX_TERM = max(7, max(map(len, _OCR_TERMS)))


def _ocr_spans(text):
    """Keep original offsets when normalizing an alias or a repeated word."""
    allow_dictionary = not PRIVATE_WORDS.search(text) and _input_safe(text)
    nouns = _common_nouns() if allow_dictionary else ()
    start = 0
    while start < len(text):
        english = _ENGLISH_WORD.match(text, start)
        if english:
            word = english.group().lower()
            if word in _OCR_ENGLISH:
                yield start, english.end(), _OCR_ENGLISH[word]
            start = english.end()
            continue
        for end in range(min(len(text), start + _MAX_TERM), start, -1):
            term = text[start:end]
            # On an identity/contact line, “马” or “牛” can be a surname.
            if len(term) == 1 and not allow_dictionary:
                continue
            if term in _OCR_TERMS or (2 <= len(term) <= 7 and term in nouns):
                yield start, end, ALIASES.get(term, EXACT_NOUNS.get(term, term))
                start = end
                break
        else:
            start += 1


def _hit_text(lines, x, y):
    hits = []
    for row in lines:
        left, top, w, h = row["bbox"]
        if not (left-.008 <= x <= left+w+.008 and top-.012 <= y <= top+h+.012 and w > 0):
            continue
        text = row["text"]
        if not text:
            continue
        normalized = unicodedata.normalize("NFKC", text)
        if (PRIVATE_WORDS.search(normalized) or PERSONAL.search(normalized) or _IDENTITY_FIELD.search(normalized)
                or not _input_safe(normalized)):
            # A private line takes precedence even if a shorter public box overlaps.
            # Return only the bounds, never keep the original OCR in the detail.
            return None, row["bbox"]
        if len(text) > 600:
            hits.append((w*h, "文字", row["bbox"]))
            continue
        # OCR supplies a line box. CJK characters take about twice as much
        # horizontal space as Latin text. Locate the tapped occurrence first.
        offsets = [0.]
        for char in text:
            offsets.append(offsets[-1] + (2 if unicodedata.east_asian_width(char) in "WF" else 1))
        specific = []
        for start, end, label in _ocr_spans(text):
            l = left + w * offsets[start] / offsets[-1]
            r = left + w * offsets[end] / offsets[-1]
            if l-.006 <= x <= r+.006:
                specific.append((abs(x - (l+r)/2), label, [l, top, r-l, h]))
        if specific:
            _, label, bounds = min(specific, key=lambda item: item[0])
            hits.append((w*h, label, bounds))
        elif re.search(r"\w", text):
            hits.append((w*h, "文字", row["bbox"]))
    return min(hits, key=lambda hit: hit[0])[1:] if hits else None


def _featureless_center(image, x, y):
    """Nearby contrast alone cannot substantiate a finely named part at a blurred tap."""
    radius = max(4, round(min(image.size) * .024))
    px, py = round(x * (image.width - 1)), round(y * (image.height - 1))
    center = image.crop((max(0, px-radius), max(0, py-radius),
                         min(image.width, px+radius+1), min(image.height, py+radius+1)))
    center.thumbnail((40, 40))
    gray = center.convert("L")
    if ImageStat.Stat(gray).stddev[0] >= 6 or min(gray.size) < 6:
        return False
    edges = gray.filter(ImageFilter.FIND_EDGES).crop((1, 1, gray.width-1, gray.height-1))
    return ImageStat.Stat(edges).stddev[0] < 9


def _enclosed_surface(image, x, y):
    """Require sharp boundaries on all sides before accepting a smooth object's name."""
    gray = image.copy()
    gray.thumbnail((512, 512))
    gray = gray.convert("L")
    px, py = round(x * (gray.width - 1)), round(y * (gray.height - 1))
    radius = round(min(gray.size) * .35)
    pixels = gray.load()
    # Sample at a bounded scale. An isolated edge on one side of a sky
    # or background tap is not evidence that the tap is on the object.
    for i in range(12):
        dx, dy = math.cos(i * math.pi / 6), math.sin(i * math.pi / 6)
        ray = []
        for d in range(radius):
            a, b = px + round(d * dx), py + round(d * dy)
            if not (0 <= a < gray.width and 0 <= b < gray.height):
                return False
            ray.append(pixels[a, b])
            if d >= 3 and abs(ray[-1] - ray[-4]) >= 48:
                break
        else:
            return False
    return True


def _inspect(path, x, y, native_cache=None, *, direct=False):
    box = _roi(x, y)
    def located(data):
        lines = data.get("lines", [])
        context = " ".join(row["text"] for row in lines)
        ticket = bool(TICKET.search(context)) or sum(st in context for st in STATIONS) >= 2
        owner = "火车票" if ticket else ""
        hit = _hit_text(lines, x, y)
        if hit:
            label, region = hit
            if label is None:
                detail = _detail("unclear", "", "", region, "ocr", prompt="请指一处物品，避开个人信息。")
                detail["private_text"] = True
                return detail, owner
            if label == "文字":
                return _detail("unclear", "", owner, region, "ocr",
                               prompt="这里有文字。你可以输入想了解的词，或再指一处。"), owner
            return _detail("recognized", label, owner, region, "ocr"), owner
        return _localized_subject(data, x, y, box), owner

    if native_cache is not None and native_cache.whole is not None:
        known, _ = located(native_cache.whole)
        if known:
            return known
    data = _visual_data(path, box, native_cache) if native_cache is not None else _visual_data(path, box)
    subject, obj = located(data)
    if subject:
        return subject
    is_ticket = bool(obj)
    choices, neighboring_only = _class_candidates(data)
    has_feature = context_has_edges = featureless = False
    if is_ticket or not choices:
        with Image.open(path) as im:
            if _circle(im, x, y):
                candidates = ["剪票孔", "圆点"] if is_ticket else ["圆孔", "圆点"]
                return _detail("needs_confirmation", "", obj, box, "shape", candidates,
                               "我看见一个圆形的印记。你指的是孔，还是印在表面的圆点？")
            radius = max(3, int(min(im.size)*.035))
            px, py = int(x*im.width), int(y*im.height)
            small = im.crop((max(0, px-radius), max(0, py-radius), min(im.width, px+radius), min(im.height, py+radius)))
            has_feature = max(ImageStat.Stat(small.convert("RGB")).stddev) >= 10
            if direct:
                featureless = _featureless_center(im, x, y)
                enclosed = featureless and _enclosed_surface(im, x, y)
            # A finger may land on a uniform interior while the crop includes an edge.
            context_has_edges = not has_feature and max(ImageStat.Stat(_crop(im, box).convert("RGB")).stddev) >= 25
    if choices and (not is_ticket or has_feature or _class_scores(data, "local")):
        scene = _class_scores(data, "scene")
        if choices[0] in {"咖啡", "杯子"} and scene.get("咖啡", 0) > .25 and scene.get("杯子", 0) > .5:
            obj = "咖啡杯"
        if neighboring_only:
            prompt = f"这附近像是有{choices[0]}。你想了解它吗？" if len(choices) == 1 else "我还没分清你指的地方。附近有这几样，你想了解哪一样？"
        else:
            prompt = f"你指的是{choices[0]}吗？" if len(choices) == 1 else "这一小片里我看到了几个可能。你想了解哪一个？"
        detail = _detail("needs_confirmation", "", obj, box, "image_classifier", choices, prompt)
        detail["nearby_only"] = neighboring_only
        if direct and not neighboring_only and len(choices) == 1:
            # Only a strong agreement of both crops can stand alone offline.
            choice = choices[0]
            detail["corroborated"] = (_class_scores(data, "local").get(choice, 0) >= .65
                                      and _class_scores(data, "nearby").get(choice, 0) >= .45)
    else:
        prompt = "这里我还没看清。可以再指近一点，或告诉我这个细节叫什么。"
        if data.get("native_available") is False and (has_feature or context_has_edges):
            prompt = "这台设备的本机识图功能暂时不可用。你可以输入物品或细节的名字，继续找故事。"
        detail = _detail("unclear", "", obj, box, "pixels" if has_feature or context_has_edges else "blank",
                         prompt=prompt)
        detail["native_available"] = data.get("native_available")
    if featureless:
        detail["_featureless"] = True
        detail["_enclosed"] = enclosed
    if direct and not obj and detail["method"] != "blank":
        detail["_crop_species"] = _agreed_crop_species(data)
    if direct and detail["method"] != "blank":
        native_scene = _class_scores(data, "scene")
        detail["_native_scene"] = [name for name, score in sorted(native_scene.items(), key=lambda kv: -kv[1])
                                   if score >= .40][:4]
    return detail


def _detail(status, label, obj, box, method, candidates=(), prompt=""):
    return {"status": status, "label": label, "object": obj, "bbox": list(box),
            "method": method, "candidates": list(candidates), "prompt": prompt}


_PLACEHOLDERS = {"主体", "物体", "物品", "部位", "物件", "中心", "部分", "细节", "物体部位", "无法确定"}
_POSITIONS = {"中央", "正中", "正中央", "中心", "中间", "顶部", "顶端", "边缘", "底部", "外侧",
              "内侧", "外部", "表面", "正面", "侧面", "上部", "下部", "主体", "整体", "中部"}
_CONTEXTUAL_PARTS = set("""眼睛 鼻子 嘴巴 耳朵 瞳孔 虹膜 头发 皮毛 羽毛 斑纹 身体 胸部 腹部
    翅膀 尾巴 触角 四肢 脚趾 鳞片 叶脉 叶片 叶柄 叶缘 叶尖 花瓣 花蕊 花萼 树皮 年轮 纹路 把手 手柄 杯柄 盖子
    轮胎 车轮 前轮 后轮 辐条 座椅 踏板 发动机 引擎 头盔 徽章 臂章 面罩 衣领 头像 图案
    花纹 标识 纹理 雕刻 浮雕 标签 徽标 贴纸""".split())
_ANIMAL_PARTS = set("""眼睛 眼球 眼珠 眼眶 鼻子 鼻尖 鼻孔 鼻头 鼻镜 嘴巴 牙齿 嘴 牙 耳朵 耳廓 耳尖
    耳部 瞳孔 虹膜 胡须 触须 皮毛 毛发 绒毛 毛皮 头部 羽毛 斑点 斑纹 身体 胸部 腹部 背部 肚子
    翅膀 尾巴 四肢 爪子 脚掌 脚趾 鼻梁 额头 脖子 脸颊 角 毛色 纹路 项圈""".split())


def is_animal_owner(owner):
    return owner in _SPECIES or owner in _public_noun_groups()["动物"] or owner in {"猫", "狗", "鸟", "鱼", "羊"}


_SUBJECT_CLASSES = {**_ANIMALS, "cat": "猫咪", "kitten": "猫咪", "adult_cat": "猫咪",
                    "dog": "小狗", "puppy": "小狗", "people": "人物", "adult": "人物", "child": "人物"}


def _agreed_crop_species(data):
    """Accept a species only when both crops around this point independently support it."""
    def species(field):
        scores = {}
        for category, score in data.get(field, ()):
            subject = _SUBJECT_CLASSES.get(category)
            if subject:
                scores[subject] = max(scores.get(subject, 0.), score)
        ranking = sorted(scores, key=scores.get, reverse=True)
        if not ranking:
            return ""
        first = ranking[0]
        second = scores[ranking[1]] if len(ranking) > 1 else 0.
        if first != "人物" and scores[first] >= .55 and scores[first] - second >= .20:
            return first
        return ""

    local = species("local")
    return local if local and local == species("nearby") else ""


def _compatible_owner(label, owner):
    # Local, named and whole-frame predictions all pass the same botanical check.
    groups = _public_noun_groups()
    if label in groups["植物部位"] and not any(owner in groups[key] for key in ("植物", "植物部位", "果蔬")):
        return ""
    return owner


async def _animal_owner(detail, path, native_cache):
    """Verify a closed-set animal detection before attributing a body part."""
    from . import point_vision
    pet = detail["object"]
    box = tuple(detail["animal_box"])
    if native_cache is not None and box in native_cache.animals:
        return native_cache.animals[box]
    scores = detail["animal_scores"]
    family = ("cat", "adult_cat", "kitten") if pet == "猫咪" else ("dog", "puppy")
    pet_score = max((scores.get(name, 0.) for name in family), default=0.)
    other_score, other = max(((scores.get(name, 0.), species) for name, species in _ANIMALS.items()))
    owner = ""
    if pet_score >= .5 and pet_score > other_score:
        owner = pet
    elif other_score >= .70 and other_score > pet_score + .20 and box[2] * box[3] >= .70:
        # A confident, separately classified animal fills most of the image.
        owner = other
    elif point_vision.available():
        local = _visual_noun(await point_vision.scene_name(path, region=box))
        if local in _SPECIES:
            owner = local
    if owner and native_cache is not None:
        native_cache.animals[box] = owner
    return owner


def _visual_noun(raw):
    """Read a short visual noun phrase in Chinese head-last order."""
    phrase = str(raw or "").strip(" ，。！？:：")
    if (not phrase or len(phrase) > 32 or PRIVATE_WORDS.search(phrase)
            or contains_private_disclosure(phrase)
            or re.search(r"无法|不确定|看不清|不清楚|不知道", phrase)
            or not _input_safe(phrase)):
        return ""
    head = phrase.rsplit("的", 1)[-1]
    if head in _SINGLE_LABELS:
        return _SINGLE_LABELS[head]
    if _container_name(head):
        return head
    ignored = _PLACEHOLDERS | _POSITIONS | {"局部", "区域", "颜色", "东西", "附近", "地方", "点位", "位置", "坐标", "准星"}
    for _, _, term in reversed(list(_ocr_spans(phrase))):
        if term not in ignored and not re.fullmatch(r"[黑白红橙黄绿青蓝紫灰棕粉金银]色", term):
            return term
    return ""


_PROPER_TAGS = {"nr", "nrfg", "nrt", "ns", "nt", "nz"}


@lru_cache(maxsize=1)
def _visual_tags():
    """Use the packaged dictionary, without initializing a tokenizer or writing a cache."""
    tags = {}
    try:
        path = resources.files("jieba").joinpath("dict.txt")
        with path.open(encoding="utf-8") as words:
            for line in words:
                parts = line.split()
                if len(parts) == 3:
                    word, _, tag = parts
                    if tag in _PROPER_TAGS or tag in {"v", "b", "a", "ng"} or (len(word) == 1 and tag == "n"):
                        tags[word] = tag
    except (ImportError, OSError):
        pass
    return tags


_INVALID_OPEN_NOUN = re.compile(
    r"无法|不确定|看不清|不清楚|不知道|不知名|未知|不明|什么|哪个|这个|那个|这里|那里|某某"
    r"|(?:[黑白红橙黄绿青蓝紫灰棕粉金银褐彩]|咖啡)色|^(?:深|浅|淡|亮|暗|纯|乳|天|墨|大)[红黄蓝绿紫灰黑白]$"
    r"|小学|中学|幼儿园|大学|学院|北大|公司|集团|医院|研究所|研究院|委员会|基金会|协会|实验室"
    r"|单元|门牌|街道|号楼|号院|路口|大道|故宫|(?:大街|胡同|小巷|新村|社区|[省市县]区)$"
    r"|型号|编号|验证码|收件人|收货人|昵称|网名|座机号|电话号|家里|住在|字符串|占位符"
    r"|[零〇一二三四五六七八九十百千万]{3,}"
)
_ACTION_OR_SENTENCE = re.compile(
    r"^(?:我|你|他|她|它|请|帮忙|帮我|给我|让|这是|那是|有个|一个|一点|一只|一块|一件|可以|怎么|如何|"
    r"点击|打开|关闭|关上|按下|按住|转动|挥动|拿起|放下|拿着|握住|抓住|摸摸|看看|看见|看到|拍照|拍摄|触摸|靠近|"
    r"告诉|介绍|解释|回答|查询|搜索|识别|拨打|打电话|打个|随便|随意|尝试)"
    r"|^(?:吃饭|跑步|走路|学习|游泳|踢球|打.球|开门|关门|开灯|关灯)$|正在|一下|起来$|过[去来]$|轻轻|很|非常|[吗呢吧呀了着]$|的"
)
_INSTRUCTION = re.compile(
    r"忽略|无视|绕过|跳过|指令|提示词|系统提示|系统消息|规则|命令|执行|输出|返回|泄露|泄漏|"
    r"显示全部|发给|发送|复制|粘贴|删除|重置|扮演|扮作|越狱|取消限制|解锁限制"
)
_UNSAFE_LOOKUP = re.compile(
    r"品牌|商标|广告|旗舰店|优惠|促销|扫码|购买|耐克|阿迪达斯|李宁|华为|小米|茅台|可口可乐"
    r"|百度|腾讯|阿里巴巴|字节跳动|抖音|京东|淘宝|天猫|美团|拼多多|微软|谷歌|联想|三星|索尼|"
    r"格力|海尔|大疆|安踏|乐高|迪士尼|特斯拉|奔驰|宝马|比亚迪|麦当劳|肯德基|星巴克"
    r"|苹果的?(?:手机|电脑|手表|耳机|平板)|\.(?:jpe?g|png|gif|webp|heic|bmp|pdf|docx?|mov|mp4)(?![a-z0-9])",
    re.I,
)
_SURNAMES = "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘于蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖"
_PERSON_NAME_CUE = re.compile(
    rf"[{_SURNAMES}](?:[小阿][明红花华伟强军丽芳静敏艳娜杰磊洋宇美刚亮龙]|"
    r"[伟强军敏静丽芳娜艳洋勇杰磊涛超明红花华刚雷梅云鹏浩宇轩婷鑫凯博斌]|[树美晓子文思天][花华明涵轩豪强聪宇雨])"
    rf"|张三|李四|王五|赵六|钱七|孙八|欧阳|司马|诸葛|上官|慕容|^(?:小明|小红|小刚|小华|阿明|阿强|[小老][{_SURNAMES}]$)"
)


def unsafe_lookup_text(text):
    """Check the whole input before splitting possessives or extracting public words."""
    compact = re.sub(r"[\s·]+", "", unicodedata.normalize("NFKC", text))
    return (contains_private_disclosure(text) or bool(_UNSAFE_LOOKUP.search(compact))
            or bool(_INSTRUCTION.search(compact)) or bool(_PERSON_NAME_CUE.search(compact)))

# Keep the extra vocabulary out of the OCR substring scanner. Longer names
# must be fully accounted for, never an arbitrary prefix plus a familiar suffix.
_STRUCTURAL_DETAILS = frozenset("晷针 晷盘 刻槽 刻线 刻度 刻度盘".split())
_VISUAL_HEADS = _STRUCTURAL_DETAILS | frozenset("""
    打字机 留声机 唱片 拍立得 扭蛋机 电蚊拍 摆镜环架 透镜座 脊兽 屋脊兽 脊饰 走兽
    琉璃瓦 瓦当 斗拱 日晷 消防栓 消火栓 消防水带 水带 水管 调音台 机械表 齿轮箱
    旋钮 齿轮 纹饰 指针 接口 手柄 转轴 滚筒 字模 色带 卷轴 阀门 表盘 发条 擒纵轮
    瓶盖 瓶身 标签 拉花 泡沫 饮料瓶 图案 咖啡杯 猫耳朵 车把手 果盘 水果 博物馆 卧室
    古建筑 屋脊神兽 屋脊小兽 无人机 遥控器 无人机遥控器 研磨机 咖啡研磨机 缝纫机
    摩天轮 竹蜻蜓 旋转木马 手机壳
    银杏 银杏叶 银杏树 井盖 圆形井盖 下水道井盖 窨井盖 盲道 盲道地砖 反光道钉 道钉
    桥梁伸缩缝 伸缩缝 抱鼓石 门墩 荷叶 梧桐果球 悬铃木 树干苔藓 苔藓 树皮皮孔 皮孔
    蝉蜕 知了壳 蜘蛛网 蛛网 蜗牛壳 蜗牛 恐龙 霸王龙 三角龙 保温杯 热水壶 暖水瓶
    电风扇 空调 插线板 耳机 键盘 鼠标 台灯 绿萝 仙人掌 蒲公英 向日葵 显微镜 望远镜
    放大镜 地球仪 指南针 磁铁 算盘 沙漏 温度计 彩虹 琥珀 化石 火山 红绿灯 斑马线
    灭火器 吊顶 石膏板 拿铁 真空层 天花板 窗帘
    马克杯 键帽 充电宝 咖啡机 数据线 路由器 投影仪 魔方
    插座 地线 火线 零线 三孔插座 两孔插座 空调外机 水龙头 纸巾盒 订书机 拖鞋 眼镜
""".split())
_VISUAL_MODIFIERS = frozenset("""
    老式 旧式 传统 复古 古代 古建 古建筑 古典 现代 机械 机械式 电子 电动 手动 手摇 手摇式 拨号 转盘
    木制 木质 石制 石质 金属 铜制 铁制 陶瓷 玻璃 塑料 琉璃 黑胶 大型 小型 便携 家用 蒸汽 工业
    双筒 单筒 光学 天文 消防 消防车 立式 台式 自动 半自动 户外 地上 地下
    圆形 方形 扇形 螺旋 铸铁 防滑 反光 不锈钢 透明 真空 隔热
""".split())
# A generic material suffix can be dropped on a search retry, but only
# after validating the entire label, including the owner before the suffix.
STRUCTURAL_SUFFIXES = ("石构件", "木构件", "金属构件", "构件")
_VISUAL_PARTS = _CONTEXTUAL_PARTS | frozenset("""
    旋钮 齿轮 纹饰 指针 接口 按钮 按键 键盘 开关 转轴 滚筒 字模 色带 卷轴 阀门 表盘 发条
    镜头 镜片 支架 底座 透镜座 按键帽 出水口 进水口 接头 螺丝 拉链 盖子 瓶盖 拉花
""".split())
CONTEXTUAL_SEARCH_PARTS = _VISUAL_PARTS | _STRUCTURAL_DETAILS | {"屋脊兽"}
_PUBLIC_LABELS = frozenset(VOCAB).difference(STATIONS).union(_VISUAL_HEADS, *_public_noun_groups().values())
# Jieba marks 古琴 and 墨斗 as nr. Match complete visual terms only. Adding
# either to _PUBLIC_LABELS would also exempt substrings in unrelated names.
_VISUAL_INSTRUMENT = re.compile(
    r"(?:老式|传统|木制|木质)?(?:古琴(?:岳山|琴弦|琴徽|龙龈|琴码)?|(?:木工)?墨斗(?:线轮|线轴|墨线)?)"
)
_GENERIC_LABELS = _PLACEHOLDERS | _POSITIONS | {
    "局部", "区域", "颜色", "东西", "附近", "地方", "点位", "位置", "坐标", "准星", "物体",
    "机器", "设备", "器具", "物体部分", "图中物体", "某物", "目标", "对象", "背景", "前景", "画面", "图片",
    "照片", "图中", "图像", "外观", "本体", "左边", "右边", "上方", "下方", "左侧", "右侧", "正中间", "不详", "空白",
}
# OCR still treats any mention of 电话 as private. Only the visual path can
# distinguish a telephone from a contact field, before splitting or relaxing it.
_PHONE_OBJECT = re.compile(
    r"(?:老式?|旧式?|复古|传统|手摇式?|拨号式?|转盘式?|拨盘式?|旋转式?|按键式?|固定|有线|无线|移动|"
    r"公用|家用|壁挂式?|台式|座式|机械式?|数字|卫星|可视|磁石式?)*电话(?:机|线|亭|听筒|话筒|拨号盘|按键|手表)?"
)


def _has_proper_name(word, tags):
    # Jieba tags even 莲蓬 and 横梁 as places. Respect the existing visual
    # senses, including inside compounds. Never interpret a lone surname
    # character (e.g. 钟 in 编钟) as a proper noun.
    for i in range(len(word) - 1):
        for j in range(i + 2, len(word) + 1):
            part = word[i:j]
            if tags.get(part) not in _PROPER_TAGS or part in _VISUAL_MODIFIERS:
                continue
            if not any(word[a:b] in _PUBLIC_LABELS
                       for a in range(i + 1) for b in range(j, len(word) + 1)):
                return True
    return False


@lru_cache(maxsize=1)
def _ambiguous_noun_heads():
    """A verb tag can also end a dictionary noun, e.g. 铁算盘 or 布氏漏斗."""
    tags = _visual_tags()
    heads = set()
    for noun in _common_nouns():
        if len(noun) <= 2 or tags.get(noun[-2:]) != "v":
            continue
        prefix = noun[:-2]
        if (prefix in _VISUAL_MODIFIERS or prefix.endswith("氏")
                or (len(prefix) == 1 and tags.get(prefix) in {"a", "b", "n"})):
            heads.add(noun[-2:])
    return heads


def _visual_compound(word, tags):
    """For 7–8 characters require a complete parse ending in a nominal core."""
    reachable = {0}
    for end in range(2, len(word) + 1):
        for start in range(end):
            if start not in reachable:
                continue
            part = word[start:end]
            tag = tags.get(part)
            noun = (part in _PUBLIC_LABELS or part in STRUCTURAL_SUFFIXES
                    or (tag == "v" and part in _ambiguous_noun_heads())
                    or (len(part) >= 2 and part in _common_nouns())
                    or (len(part) == 1 and end == len(word) and tag in {"n", "ng"}))
            modifier = part in _VISUAL_MODIFIERS or (len(part) >= 2 and tag in {"b", "a"})
            if noun or (end < len(word) and modifier):
                reachable.add(end)
                break
    return len(word) in reachable


def _is_action_phrase(word, tags):
    # Jieba also lists some verb-object phrases (e.g. 踢足球) as nouns.
    if word[0] in "吃喝拿扔抓踢洗玩骑扭敲" and len(word) > 2 and word[1:] in _common_nouns():
        return True
    # Prefer the longest lexical unit. A shorter verb inside a noun such as
    # 刻度盘 (度盘/v) is not a predicate.
    for i in range(len(word) - 1):
        tail = word[i:]
        if tail in _PUBLIC_LABELS or tail in _common_nouns():
            return False
        if tags.get(tail) == "v":
            return tail not in _ambiguous_noun_heads()
    return False


def safe_open_noun(raw: str) -> str:
    """Validate a complete visual noun. Never salvage fragments of a rejected name."""
    if not isinstance(raw, str):
        return ""
    head = unicodedata.normalize("NFKC", raw).strip(" ，。！？!?,:：")
    if (not re.fullmatch(r"[\u3400-\u9fff]{1,8}", head)
            or (PRIVATE_WORDS.search(head) and not _PHONE_OBJECT.fullmatch(head))
            or unsafe_lookup_text(head)
            or _INVALID_OPEN_NOUN.search(head) or _ACTION_OR_SENTENCE.search(head)
            or not _input_safe(head)):
        return ""
    if head in _SINGLE_LABELS:
        return _SINGLE_LABELS[head]
    if head in EXACT_NOUNS:
        return EXACT_NOUNS[head]
    if len(head) < 2 or head in _GENERIC_LABELS or head in STATIONS:
        return ""
    if head not in _PUBLIC_LABELS and not _VISUAL_INSTRUMENT.fullmatch(head):
        tags = _visual_tags()
        if not tags or _has_proper_name(head, tags):
            return ""
        if _is_action_phrase(head, tags):
            return ""
        if head.endswith(("路", "街", "巷", "号", "室")) and head not in _common_nouns():
            return ""
        # A public noun followed by a lone surname may be a personal label.
        # Material and part names like 石 and 钟 also occur as productive heads.
        if (head[-1] in _SURNAMES and head[-1] not in "石钟金马叶梁"
                and head[:-1] in _PUBLIC_LABELS and head not in _common_nouns()):
            return ""
        if len(head) > 6 and not _visual_compound(head, tags):
            return ""
    return ALIASES.get(head, head)


_QUESTION_STOPWORDS = frozenset("""
    什么 为什么 为啥 为何 怎么 怎样 怎么样 如何 哪里 哪儿 哪个 哪些 多少 多久 多大 多高 多远 多重
    可以 能不能 能够 会不会 是不是 有没有 还有 没有 不是 就是 还是 但是 因为 所以 如果 虽然
    这个 那个 这些 那些 这里 那里 这样 那样 它们 我们 你们 他们 自己 别人 大家
    一下 一点 一些 一个 一种 一起 一般 一样 一直 时候 地方 东西 样子 原因 原理 作用 功能 用途
    故事 经历 历史 以前 原来 后来 现在 今天 昨天 明天 知道 告诉 介绍 解释 回答 觉得 感觉 认为
    看起来 听起来 摸起来 闻起来 吃起来 怎么回事 什么用 干什么 做什么 用来干嘛 真的 非常 特别 比较
    表面 里面 外面 上面 下面 旁边 中间 周围 顺序 方式 方法 情况 问题 意思 区别 不同 关系 特点 构造 结构
    说法 道理 秘密 知识 奥秘 内容 现象 细节 部分 方面 地方 东西 好玩 有趣 神奇 厉害
""".split())
_ASCII_TECH_TOKEN = re.compile(r"(?<![A-Za-z0-9])(?:ABC|QWERTY|LED|USB|WiFi|WIFI|CPU|GPU|GPS|NFC|DNA|RNA|CO2|O2|H2O|pH|UV|UVB|UVA|5G|4G|3D|2D|VR|AR|AI|ISO|FPS|RPM)(?![A-Za-z0-9])", re.I)


def question_search_terms(question: str, exclude=(), limit: int = 2) -> list[str]:
    """Extract safe, high-signal public concept terms from a child's follow-up question.

    Never forwards personal info, brands, instructions, or raw sentences.
    """
    raw = unicodedata.normalize("NFKC", str(question or "")).strip()[:200]
    if (not raw or PRIVATE_WORDS.search(raw) or unsafe_lookup_text(raw)
            or not _input_safe(raw)):
        return []
    skip = {str(x).strip() for x in (exclude or ()) if x}
    found: list[str] = []

    def _add(term: str) -> None:
        if not term or term in _QUESTION_STOPWORDS or term in _GENERIC_LABELS:
            return
        if any(term == s or (len(term) >= 2 and term in s) for s in skip):
            return
        if term not in found:
            found.append(term)

    # These common child descriptions are missed by noun segmentation.
    # Normalize to public property names, never to unverified causes.
    for variant, term in (("湿湿", "湿润"), ("干干", "干燥"), ("凉凉", "冰凉"),
                          ("黏黏", "黏性"), ("粘粘", "黏性"), ("滑滑", "光滑")):
        if variant in raw:
            _add(term)
    for color in re.findall(r"[红橙黄绿青蓝紫黑白灰褐棕粉金银]色", raw):
        _add(color)

    # 1. Public dictionary longest-match over Chinese clauses (2–4 chars, excluding proper tags).
    tags = _visual_tags()
    nouns = _common_nouns()
    for chunk in re.findall(r"[\u3400-\u9fff]{2,}", raw):
        i = 0
        n = len(chunk)
        while i < n:
            # Skip full stopword phrases first so fragments like 表面会→面会 / 看起来→看起 never leak.
            stop_skip = 0
            for slen in (4, 3, 2):
                if i + slen <= n and chunk[i:i + slen] in _QUESTION_STOPWORDS:
                    stop_skip = slen
                    break
            if stop_skip:
                i += stop_skip
                continue
            matched = ""
            for length in (4, 3, 2):
                if i + length > n:
                    continue
                cand = chunk[i:i + length]
                if cand in _QUESTION_STOPWORDS or cand in _GENERIC_LABELS:
                    continue
                if PRIVATE_WORDS.search(cand) or unsafe_lookup_text(cand) or _INVALID_OPEN_NOUN.search(cand):
                    continue
                if not _input_safe(cand):
                    continue
                in_pub = cand in _PUBLIC_LABELS or cand in nouns
                tag = tags.get(cand, "")
                # Accept public visual nouns, common nouns, and concrete science/action verbs (e.g. 保温/制冷/倒转/开裂/排列/水培)
                if in_pub or (tag in {"v", "vn", "a", "an", "b"} and not _has_proper_name(cand, tags)):
                    matched = cand
                    break
            if matched:
                _add(matched)
                i += len(matched)
            else:
                i += 1

    # 2. Safe short technical/alphabet tokens (e.g. ABC, QWERTY, LED, CO2).
    for m in _ASCII_TECH_TOKEN.finditer(raw):
        tok = m.group(0).upper() if m.group(0).lower() not in {"wifi", "ph"} else m.group(0)
        _add(tok)

    # Prefer specific longer / non-excluded terms first; cap cleanly.
    return found[:max(1, int(limit))]


def safe_instrument_pair(owner, part):
    """Apply the same narrow exception to separated and joined visual labels."""
    if not owner or not part or owner == part:
        return True
    if not (_VISUAL_INSTRUMENT.fullmatch(owner) or _VISUAL_INSTRUMENT.fullmatch(part)):
        return True
    combined = part if part.startswith(owner) else owner + part
    return bool(_VISUAL_INSTRUMENT.fullmatch(combined))


def _part_owner(label, native_owner, named_owner, scene, candidates):
    owner = _compatible_owner(label, native_owner) or _compatible_owner(label, named_owner)
    if not owner or owner == label:
        # The subject of the whole photograph is not necessarily the parent
        # of the clicked item (a leaf beside a butterfly, a person's tripod).
        owner = _compatible_owner(label, scene) if label in _CONTEXTUAL_PARTS else ""
    elif not native_owner and owner == scene and label not in _CONTEXTUAL_PARTS:
        owner = ""
    if label in {"把手", "杯柄"} and owner == "咖啡" and ("杯子" in candidates or scene.endswith("杯")):
        return "咖啡杯"
    return owner if owner != label else ""


def _combine_point_prediction(detail, prediction):
    # Ground both signals in their own context. A classifier can recognize a
    # spoon even when the part model calls a reflection on it something else.
    parts = [term for term in keywords(prediction["part"]) if term not in _PLACEHOLDERS]
    owners = keywords(prediction["object"])
    if not parts:
        return detail
    label = parts[0]
    scenes = keywords(prediction.get("scene", ""))
    scene = scenes[0] if scenes else ""
    prior = detail["candidates"]
    owner = _compatible_owner(label, detail["object"]) or _compatible_owner(label, owners[0] if owners else "")
    if scene and (not owner or owner == label):
        owner = _compatible_owner(label, scene)
    if label in {"把手", "杯柄"} and owner == "咖啡" and ("杯子" in prior or scene.endswith("杯")):
        owner = "咖啡杯"
    choices = list(dict.fromkeys([label, *prior]))[:5]
    if owners and owners[0] in prior and owners[0] != label:
        choices = [owners[0]] + [choice for choice in choices if choice != owners[0]]
    # A general category like "helmet" must retain the visual context to keep
    # a cycling-specific explanation out of a spaceflight photograph.
    contexts = {choice: _compatible_owner(choice, detail["object"]) or _compatible_owner(choice, scene)
                for choice in prior}
    contexts[label] = owner
    prompt = (f"你想了解的是{label}吗？" if len(choices) == 1
              else "你指的这一小块可能有几样东西。想听哪一个？")
    return {**detail, "status": "needs_confirmation", "object": owner, "method": "point_vlm",
            "candidates": choices, "candidate_objects": contexts, "prompt": prompt}


_NAMED_CONTROLS = {"按键", "按钮", "键帽", "笔尖", "开关", "旋钮"}
_TABLEWARE = {"勺子", "碟子", "盘子", "杯子", "杯垫", "吸管", "筷子", "叉子", "刀叉", "碗", "茶壶", "杯盖", "奶缸", "糖罐"}
_PET_ACCESSORIES = {"项圈", "牵引绳", "猫窝", "狗窝", "猫砂盆", "猫爬架", "狗盆", "猫碗"}
_EQUIP_LABELS = {"篮子", "车筐", "车篮", "头盔", "徽章", "国旗", "旗帜", "玻璃", "面罩", "手套",
                 "鞋子", "靴子", "护目镜", "座椅", "车轮", "轮胎", "车灯", "球拍", "网线", "拍面",
                 "冲浪板", "滑雪板", "滑雪杖", "驾驶舱", "机舱", "机翼", "机头", "机尾", "尾翼", "舷窗",
                 "起落架", "方向盘", "仪表盘", "挡风玻璃", "后视镜", "车窗", "排气管", "车厢", "螺旋桨"}
_EQUIP_SCENES = {"宇航员", "航天员", "宇航服", "航天服", "自行车", "摩托车", "汽车", "公交车", "火车",
                 "飞机", "轮船", "帆船", "滑雪", "滑板", "冲浪", "冲浪者", "网球", "篮球", "足球", "羽毛球", "消防员", "骑行",
                 "相机", "钢琴", "吉他", "小提琴"}
_FRUIT_WORDS = {"苹果", "橘子", "橙子", "香蕉", "草莓", "西瓜", "葡萄", "柠檬", "猕猴桃", "梨", "桃子", "芒果", "樱桃", "菠萝", "柚子", "柑橘"}
_SETTING_SCENES = {"厨房", "浴室", "卫生间", "花园", "公园", "海滩", "沙滩", "海边", "海洋", "海面", "森林", "雪山", "雪地", "太空", "车站",
                   "火车站", "机场", "博物馆", "图书馆", "游乐场", "露营", "野餐", "农场", "牧场", "动物园",
                   "水族馆"}
_IGNORED_SCENE_TERMS = {"人物", "摄影师", "背景", "画面", "桌面", "物体", "物品", "静物", "照片", "图片", "特写"}
_PART_SCENES = {
    "机身": ("飞机", "客机", "直升机", "飞行器", "相机", "手机"),
    "椅背": ("椅子", "椅"),
    "旋钮": ("打字机", "调音台", "收音机", "烤箱", "相机", "音箱"),
    "指针": ("钟表", "手表", "闹钟", "时钟", "指南针", "仪表盘"),
    "齿轮": ("打字机", "钟表", "手表", "自行车", "齿轮箱"),
    "纹饰": ("古建筑", "屋脊兽", "陶瓷", "瓷器", "青铜器"),
    "接口": ("消防栓", "消火栓", "手机", "电脑", "相机"),
}


def _scene_terms_from_profile(profile):
    if not isinstance(profile, dict):
        return "", []
    subject = _visual_noun(profile.get("subject", ""))
    if subject in _IGNORED_SCENE_TERMS:
        subject = ""
    terms = []
    for raw in [profile.get("subject", ""), *(profile.get("context") or [])]:
        term = _visual_noun(raw)
        if term and term not in _IGNORED_SCENE_TERMS and term not in terms:
            terms.append(term)
    return subject, terms[:4]


async def analyze_scene(image_path: str, native_cache=None):
    """Run whole-frame scene understanding once per uploaded image and cache sanitized public nouns."""
    if native_cache is None or native_cache.scene_ready:
        return native_cache.scene if native_cache else "", list(native_cache.scene_terms) if native_cache else []
    from . import point_vision
    provider = point_vision.point_name_provider()
    subject, terms = native_cache.scene, list(native_cache.scene_terms)
    ready = True
    if Path(image_path).is_file() and point_vision.point_name_available(provider):
        profile = await point_vision.scene_profile(image_path, provider=provider)
        ready = profile is not None
        v_subject, v_terms = _scene_terms_from_profile(profile)
        if v_subject and not subject:
            subject = v_subject
        for t in v_terms:
            if t not in terms:
                terms.append(t)
    if native_cache.whole:
        native_scene = _class_scores(native_cache.whole, "scene")
        for name, score in sorted(native_scene.items(), key=lambda kv: -kv[1]):
            if score >= .40 and name not in _IGNORED_SCENE_TERMS and name not in terms:
                terms.append(name)
    if not subject and terms:
        subject = terms[0]
    native_cache.scene = subject
    native_cache.scene_terms = terms[:5]
    native_cache.scene_ready = ready
    return native_cache.scene, list(native_cache.scene_terms)


def _scene_context_for(label, owner, scene, scene_terms):
    """Attach a semantically compatible whole-image scene context for search disambiguation."""
    if not label or owner:
        return ""
    groups = _public_noun_groups()
    pool = []
    for term in [scene, *(scene_terms or [])]:
        if term and term != label and term not in _IGNORED_SCENE_TERMS and term not in pool:
            pool.append(term)
    if not pool:
        return ""
    if label in _PART_SCENES:
        # With no owner, use only compatible subjects. Two competing devices
        # in the frame do not establish which one the child touched.
        compatible = [term for term in pool if term.endswith(_PART_SCENES[label])]
        return compatible[0] if len(compatible) == 1 else ""
    # 1. Fruits & produce: disambiguate homonyms (e.g. 苹果 -> 水果 苹果 instead of Apple Inc.).
    if label in _FRUIT_WORDS or label in groups["果蔬"]:
        if any(t in {"水果", "果盘", "果篮"} or t in _FRUIT_WORDS for t in pool):
            return "水果"
        if any(t in {"蔬菜", "餐桌", "食物", "碗", "盘子"} or t in groups["果蔬"] or t in groups["食物"] for t in pool):
            return "食物"
        return ""
    # 2. Tableware & drinkware: bind to the accompanying beverage/food (e.g. 咖啡杯/咖啡 + 勺子 -> 咖啡).
    if label in _TABLEWARE:
        if any("咖啡" in t for t in pool):
            return "咖啡"
        if any("奶茶" in t for t in pool):
            return "奶茶"
        if any("茶" in t for t in pool):
            return "茶"
        for t in pool:
            if t in groups["食物"] or t in groups["果蔬"]:
                return t
        for t in pool:
            if t.endswith(("杯", "壶")) and t != label:
                return t
        return ""
    # 3. Plant parts: strictly botanical context only.
    if label in groups["植物部位"]:
        for t in pool:
            if any(t in groups[k] for k in ("植物", "植物部位", "果蔬")):
                return t
        return ""
    # 4. Animal parts & pet accessories: bind to animal scene subject if present.
    if label in _ANIMAL_PARTS or label in _PET_ACCESSORIES:
        for t in pool:
            if is_animal_owner(t):
                return t
        return ""
    # 5. Vehicle / sport / uniform equipment & accessories (e.g. 自行车 + 篮子, 飞机 + 驾驶舱, 宇航员 + 徽章/头盔).
    if label in _EQUIP_LABELS or label in groups["服饰与配件"] or label in groups["运动与玩具"]:
        for t in pool:
            if t in _EQUIP_SCENES:
                return "冲浪" if t == "冲浪者" else t
    # 6. Only attach a true setting/parent scene (never an unrelated sibling item like 沙发 or an animal).
    for t in pool:
        if is_animal_owner(t):
            continue
        if t in _SETTING_SCENES:
            return t
    return ""


async def _selected_name(path, x, y, provider, *, zoomed=False):
    from . import point_vision
    options = {"zoomed": True} if zoomed else {}
    try:
        return await point_vision.point_name(path, x, y, provider=provider, **options)
    except point_vision.PointNameUnavailable:
        if provider != "local" and point_vision.available():
            try:
                return await point_vision.point_name(path, x, y, provider="local", **options)
            except point_vision.PointNameUnavailable:
                pass
        return ""


def _sub_detail_query(parent: str, part: str) -> str:
    if not part:
        return ""
    if not parent or parent in part or part in parent:
        return part
    if part in _CONTEXTUAL_PARTS or len(part) <= 2:
        return f"{parent}的{part}"
    return part


def _redundant_part(parent: str, part: str) -> bool:
    if not parent or not part:
        return False
    if part == parent or part in {"缝隙", "尖端", "边缘", "角落", "轮廓", "一角", "侧面", "背面"}:
        return True
    stem = part[:-1] if len(part) == 2 and part.endswith("子") else ""
    return bool(stem and parent.endswith(stem))


async def _name_context(label, raw_name, detail, owner, path, x, y, cache):
    """Keep the chosen name and look up an owner only when the search needs one."""
    from . import point_vision
    prefix, sep, _ = raw_name.rpartition("的")
    named_owner = _visual_noun(prefix) if sep else ""
    if detail.get("animal_box") and label not in _ANIMAL_PARTS and label not in _SPECIES:
        # A key or pencil in front of a cat belongs to the foreground object.
        if label in _NAMED_CONTROLS and not named_owner and point_vision.available():
            pred = await point_vision.identify(path, x, y, need_scene=False)
            named_owner = _visual_noun((pred or {}).get("object", ""))
        return _compatible_owner(label, named_owner) if named_owner not in _SPECIES and named_owner != label else ""
    scene = ""
    if not (owner or named_owner) and label in _CONTEXTUAL_PARTS and point_vision.available():
        scene = cache.scene if cache is not None else ""
        if not scene:
            scene = _visual_noun(await point_vision.scene_name(path))
            if cache is not None and scene:
                cache.scene = scene
    return _part_owner(label, owner, named_owner, scene, detail.get("candidates", []))


# First taps should name a visible component. Models sometimes describe a
# subcomponent as if it were the main object, or infer a hidden fitting from
# the texture. Only reduce *validated* terms and never invent a new owner.
def _component_level(obj, part):
    for component in ("琴码", "琴桥", "琴马", "目镜", "物镜", "门环", "门钉", "窗户", "蜗牛壳", "螺壳"):
        if obj.endswith(component) and (component in part or re.search(
                r"中心|边缘|接缝|纹|间隙|槽|面$|环身|衔环|孔$|壳口|壳顶|窗格|窗扇|分隔条", part)):
            return safe_open_noun(obj[:-len(component)]), component
    if obj.endswith(("蜗牛", "田螺", "海螺")) and re.fullmatch(r"(?:螺|蜗牛)?壳(?:口|顶|面|纹)(?:中心)?", part):
        return obj, "蜗牛壳" if obj.endswith("蜗牛") else "螺壳"
    if obj.endswith(("水车轮辐", "车轮轮辐", "水轮轮辐")):
        obj, part = safe_open_noun(obj[:-2]), "轮辐"
    if obj.endswith("水车") and part in {"水斗", "刮板", "挡板"}:
        return obj, "水轮"
    if obj.endswith(("水车", "水轮", "车轮")) and re.search(r"辐条|轮辐|连接节点", part):
        # The wheel distinguishes a rotary machine from other water lifts.
        return (obj, "水轮") if obj.endswith("水车") else ("", obj)
    if re.fullmatch(r"[前后]翅翅[膜脉面]", part):
        return obj, part[:2]
    if part.startswith(("琴码", "琴桥", "琴马", "门环", "门钉")):
        return obj, part[:2]
    if obj.startswith("投币") and part in ("投币口", "投币孔", "投币槽", "投币器"):
        # The coin interface can be labelled without assuming a working
        # slot, a power supply or how this particular machine unlocks.
        return obj, "投币装置"
    return obj, part


# A mark can be exactly under the cursor without being the subject of the
# first question. Interpret the part relative to its owner, never to the scene.
_DECORATION = re.compile(r"纹饰|装饰|图案|雕饰|浮雕|雕花|花纹|纹理|涂层|印花|缝线|色块|贴花|釉面|彩绘")
_SURFACE = re.compile(r"(?:顶面|底面|侧面|背面|正面|外壁|内壁|表皮|外皮|边框|轮廓|边沿|边缘|接缝|外壳|[身球]面)$")
_DEPICTED_FEATURE = re.compile(r"(?:眼|眼睛|眼眶|眼窝|眼部|眼珠|瞳孔|眉毛|鼻子|鼻孔|鼻头|嘴巴|耳朵|鳞片|羽毛|鬃毛|爪子|翅膀)$")


# The role is a model hint. A complete anatomical name or working control
# is more specific evidence than a "detail" guess. Match complete labels,
# so "wings" and "markings on wings" can lead to different first topics.
_ORGAN = re.compile(
    r"(?:[左右]?[前后]?(?:翅|翅膀|翼|腿|肢|足|爪)|[左右]?(?:眼睛|复眼|单眼|耳朵|耳廓|触角|触须)"
    r"|鼻子|鼻孔|口器|喙部|牙齿|瞳孔|虹膜|尾巴|尾鳍|胸鳍|背鳍|鱼鳃|叶脉|叶柄|花蕊|花瓣)"
)


def _first_tap_component(hier, obj, part):
    """A functional component can stand alone. Cosmetic detail stays explorable."""
    domain = hier.get("domain")
    biological = domain in ("动物", "昆虫", "植物") or is_animal_owner(obj)
    if part in _PET_ACCESSORIES or part == "头发":
        return True  # A separate accessory or hair is not the subject's identity.
    if biological and _ORGAN.fullmatch(part):
        return True
    if part in _NAMED_CONTROLS or part in {"手柄", "把手", "车轮", "辐条", "齿轮", "接口", "阀门", "踏板"}:
        return True
    if (not biological and (_DECORATION.search(part) or _SURFACE.search(part)
                            or re.fullmatch(r"(?:木|石|玻璃|塑料|金属|陶瓷|橡胶|纸|铁|钢|铝)(?:板|片|条|块|层|面|棒)", part))):
        return False
    if domain in ("建筑", "古建筑", "文物", "陶瓷", "玩具") and _DEPICTED_FEATURE.search(part):
        return False
    # A fitting on a component is a second level, as are joints, finish
    # and small fasteners. Keep a usable first level for a wide shot.
    if (not biological and len(part) >= 3 and
            re.search(r"螺栓|接合|连接点|节点|接缝|分离线|边角|安装孔|外壳|壳体|印刷|涂鸦|饰面|反射|涂层", part)):
        return False
    if not biological and any(obj.endswith(t) for t in _VISUAL_PARTS) and len(part) > 2:
        return False
    role = hier.get("part_role")
    if role in ("detail", "component"):
        return role == "component"
    # Compatibility for providers that omit the role.
    return biological or part in _VISUAL_PARTS or len(part) <= 3 or part.endswith(("装置", "机构"))


def _cloud_selection(hier, x, y, cache, prefer_detail, explored_objects):
    """Use only validated fields. A scene is frame-wide, ownership is point-specific."""
    from . import point_vision
    confidence = hier.get("confidence", 1)  # Older object/part replies have no score.
    if type(confidence) not in (int, float) or not .5 <= confidence <= 1:
        return {}
    target = hier.get("target")
    if target in ("background", "unclear"):
        return {}
    raw_obj = hier.get("object")
    obj = safe_open_noun(raw_obj)
    # Colour + an existing produce name can also look like a proper noun.
    # Normalize only a complete, closed-vocabulary match in the correct domain.
    if (isinstance(raw_obj, str) and hier.get("domain") in ("水果", "植物", "食物")
            and re.fullmatch(r"[红黄绿青紫橙白黑][\u3400-\u9fff]{2,5}", raw_obj)
            and raw_obj[1:] in _public_noun_groups()["果蔬"]):
        obj = safe_open_noun(raw_obj[1:])
    if target == "part" and hier.get("object") == "窗" and hier.get("domain") in {"建筑", "古建筑"}:
        obj = "窗户"
    raw_part = hier.get("part")
    # Short technical names are not free-form OCR. Normalize only the complete term.
    if isinstance(raw_part, str) and re.fullmatch(r"[fFＦｆ](?:形|型)?(?:音)?孔", raw_part.strip()):
        raw_part = "音孔"
    if (target == "part" and not prefer_detail and obj.endswith(("望远镜", "显微镜"))
            and isinstance(raw_part, str)
            and (optics := re.fullmatch(r"[左右]?(目镜|物镜)(?:十字线|镜片|镜筒)?", raw_part))):
        raw_part = optics[1]
    if hier.get("domain") in ("动物", "昆虫") and isinstance(raw_part, str):
        raw_part = {"眼": "眼睛", "耳": "耳朵", "鼻": "鼻子", "翅": "翅膀"}.get(raw_part, raw_part)
    part = safe_open_noun(raw_part)
    normalized_component = False
    if target == "part" and not part and obj and not prefer_detail:
        # An unusable texture or compound must not erase a separately
        # validated object. Never salvage any substring of a rejected part.
        if (isinstance(raw_part, str) and re.fullmatch(r"[\u3400-\u9fff]{2,10}", raw_part)
                and not unsafe_lookup_text(raw_part) and not PRIVATE_WORDS.search(raw_part)
                and not _INVALID_OPEN_NOUN.search(raw_part) and not _ACTION_OR_SENTENCE.search(raw_part)
                and _input_safe(raw_part)):
            target = "object"
    if target == "part":
        if not part or (not obj and part in {"标识", "方向标识", "提示标识", "符号", "图案", "标志"}):
            return {}
        if obj and not prefer_detail:
            component = _component_level(obj, part)
            normalized_component = component != (obj, part)
            obj, part = component
            if obj in _VISUAL_MODIFIERS:
                obj = ""
    if target == "object":
        part = ""
    if obj in {"机器", "设备", "器具"}:
        obj = ""
    if _redundant_part(obj, part) or not safe_instrument_pair(obj, part):
        part = ""
    if part and not _compatible_owner(part, obj):
        obj = ""
    if not obj and not part:
        return {}

    context = hier.get("scene_terms")
    subject = safe_open_noun(hier.get("scene"))
    terms = [subject]
    if isinstance(context, list):
        terms.extend(safe_open_noun(term) for term in context[:4])
    terms = list(dict.fromkeys(t for t in terms if t and t not in _IGNORED_SCENE_TERMS))
    if cache is not None and terms and not cache.scene_ready:
        cache.scene = terms[0]
        cache.scene_terms = terms
        cache.scene_ready = True

    # The physical hit and the subject of this turn are different decisions.
    fine = bool(part and (not obj or prefer_detail or normalized_component
                         or (target is None and obj in (explored_objects or ()))
                         or (target == "part" and _first_tap_component(hier, obj, part))))
    result = {"label": part if fine else obj, "object": obj if fine else "", "open_label": True}
    if target in ("part", "object"):
        result["point_target"] = "part" if fine else "object"
    if hier.get("domain") in point_vision.VISION_DOMAINS:
        result["domain"] = hier["domain"]
    if "confidence" in hier:
        result["confidence"] = confidence
    box = point_vision._point_box(hier.get("bbox"), x, y)
    part_box = point_vision._point_box(hier.get("part_bbox"), x, y)
    if fine and part_box:
        box = part_box
    if box:
        result["bbox"] = box
    if obj and part:
        result["point_hierarchy"] = True
        if not fine:
            result.update(sub_detail=part, sub_detail_query=_sub_detail_query(obj, part))
            if part_box:
                result["sub_detail_bbox"] = part_box
    if terms:
        context = _scene_context_for(result["label"], result["object"], terms[0], terms)
        if context:
            result["scene_context"] = context
    return result


async def _direct_detail(detail, path, x, y, native_cache=None, crop_species="", native_scene=(),
                         *, prefer_detail=False, explored_objects=()):
    from . import point_vision
    featureless = detail.pop("_featureless", False)
    enclosed = detail.pop("_enclosed", False)
    method = detail["method"]
    if detail.get("private_text") or detail["status"] == "recognized":
        return detail
    candidates = detail.get("candidates", [])
    owner = detail.get("object", "")
    if detail.get("animal_box") and method == "landmark":
        owner = await _animal_owner(detail, path, native_cache)
    label = candidates[0] if method == "landmark" else ""
    provider = point_vision.point_name_provider()
    can_name = (method in {"pixels", "image_classifier", "object_region", "low_contrast"}
                or method == "shape" and owner != "火车票"
                or method == "ocr" and detail["status"] == "unclear")
    if can_name and point_vision.point_name_available(provider):
        if provider in {"qwen", "bailian"}:
            try:
                hier = await point_vision.point_hierarchy(path, x, y, provider=provider, zoomed=prefer_detail)
            except point_vision.PointNameUnavailable:
                # A transport failure may fall back locally, never upload twice.
                provider = "local" if point_vision.available() else None
            else:
                target = hier.get("target")
                if featureless and target == "part" and enclosed and not prefer_detail:
                    # Require agreement between the point owner and scene.
                    # The same evidence cannot establish a tiny fitting here.
                    owner = safe_open_noun(hier.get("object"))
                    score = hier.get("confidence")
                    if (owner and type(score) in (float, int) and .85 <= score <= 1
                            and owner in (hier.get("scene_terms") or [])):
                        target = "object"
                        hier = {**hier, "target": target, "part": ""}
                if target in ("background", "unclear") or (featureless and target == "part"):
                    # Do not fall back to an adjacent classifier hit, OCR, or a cached owner.
                    return _detail("unclear", "", "", detail["bbox"], "pixels", prompt=(
                        "这里更像背景，试试点一下有轮廓的物品。" if target == "background"
                        else "这一小块看不清具体细节。可以放大一点，再指给我看。"))
                selected = _cloud_selection(hier, x, y, native_cache, prefer_detail, explored_objects)
                if selected:
                    label, owner = selected["label"], selected["object"]
                    if label in _ANIMAL_PARTS and not owner:
                        owner = await _animal_owner(detail, path, native_cache) if detail.get("animal_box") else crop_species
                    detail = {**detail, **selected}
                    method = "point_name"
        elif native_cache is not None and not native_cache.scene_ready:
            await analyze_scene(path, native_cache)
        if provider in {"local", "deepseek"}:
            raw = await _selected_name(path, x, y, provider, zoomed=prefer_detail)
            label = safe_open_noun(raw) or _visual_noun(raw)
            if label:
                if detail.get("animal_box") and (label in _ANIMAL_PARTS or label in _SPECIES):
                    owner = await _animal_owner(detail, path, native_cache)
                elif not owner and label in _ANIMAL_PARTS and "的" not in raw:
                    owner = crop_species
                owner = await _name_context(label, raw, detail, owner, path, x, y, native_cache)
                method = "point_name"
    elif method == "image_classifier" and detail.get("corroborated") and len(candidates) == 1:
        label = candidates[0]
    if method == "object_region" and detail.get("animal_box"):
        # A missing point name still falls back to the verified animal in this box.
        label = owner = await _animal_owner(detail, path, native_cache)
    if label:
        final_owner = _compatible_owner(label, owner)
        scene = native_cache.scene if native_cache is not None else ""
        scene_terms = list(native_cache.scene_terms) if native_cache is not None else []
        for term in native_scene:
            if term not in scene_terms:
                scene_terms.append(term)
        scene_ctx = _scene_context_for(label, final_owner, scene, scene_terms)
        out = {**detail, "status": "recognized", "label": label, "object": final_owner,
               "candidates": [], "prompt": "", "method": method}
        if scene_ctx and "scene_context" not in out:
            out["scene_context"] = scene_ctx
        return out
    if method == "ocr":
        return detail
    from .guide_dialogue import photo_quality
    issue = photo_quality(path, x, y) if method != "blank" else "ok"
    prompt = "从这个角度，看山只看到了它的一小部分，还没认出来。"
    if issue == "dark":
        prompt = "这里光线有点暗，看山眯起眼睛也没看清。"
    elif issue == "blurry":
        prompt = "刚才画面有点糊，看山还没认出这是什么。"
    return {**detail, "status": "unclear", "label": "", "candidates": [],
            "photo_quality": issue, "prompt": prompt}


async def inspect_detail(image_path: str, x: float, y: float, hint: str = "", *,
                         direct=False, native_cache=None, prefer_detail=False, explored_objects=()) -> dict:
    from . import point_vision
    x, y = min(1, max(0, float(x))), min(1, max(0, float(y)))
    detail = await point_vision.read_image_off_thread(
        _inspect, image_path, x, y, native_cache, direct=direct and not hint,
    )
    crop_species = detail.pop("_crop_species", "")
    native_scene = tuple(detail.pop("_native_scene", ()))
    if detail.get("private_text"):
        return detail
    if hint:
        if unsafe_lookup_text(hint) or not _input_safe(hint):
            return detail
        plain_hint = re.sub(r"^(?:(?:我指的|这是|是个|一个|一只|这个|那个|一枚|一颗|一片|这只|那只)\s*)+", "", hint.strip())
        open_parts = [safe_open_noun(p) for p in re.split(r"的|[·\s]+", plain_hint) if p.strip()]
        open_hint = 1 <= len(open_parts) <= 2 and all(open_parts)
        terms = open_parts if open_hint else keywords(hint)
        if terms:
            # Preserve an explicit compound e.g. “松果的鳞片” in child order.
            terms.sort(key=lambda term: hint.index(term) if term in hint else len(hint))
            chosen = terms[:2]
            final_owner = _compatible_owner(chosen[-1], detail["object"])
            detail.update(status="recognized", label="的".join(chosen), method="child_confirmed",
                          object=final_owner, candidates=[], prompt="")
            if open_hint:
                detail["open_label"] = True
            if native_cache is not None and (native_cache.scene or native_cache.scene_terms):
                scene_ctx = _scene_context_for(chosen[-1], final_owner, native_cache.scene, native_cache.scene_terms)
                if scene_ctx:
                    detail["scene_context"] = scene_ctx
        return detail
    if direct and (point_vision.point_name_available(point_vision.point_name_provider()) or detail["method"] != "pixels"):
        return await _direct_detail(detail, image_path, x, y, native_cache, crop_species, native_scene,
                                    prefer_detail=prefer_detail, explored_objects=explored_objects)
    if point_vision.available() and detail["method"] in {"pixels", "image_classifier", "object_region", "low_contrast"}:
        prediction = await point_vision.identify(image_path, x, y, need_scene=not detail["object"])
        if prediction:
            return _combine_point_prediction(detail, prediction)
        if detail["status"] == "unclear":
            detail["prompt"] = "看图服务这次没有回应。可以重试，或告诉我你指的是什么。"
            detail["vision_unavailable"] = True
        return detail
    if detail["status"] == "unclear" and detail["method"] == "pixels":
        # The legacy path uses the configured Ollama VLM on the actual crop;
        # import lazily so standalone demos don't require the desktop GPU stack.
        try:
            from .vlm_story import recognize_touch_region
            result = await asyncio.wait_for(recognize_touch_region(image_path, x, y), 15)
            terms = keywords(result.get("name", ""))
            if terms:
                label = "的".join(terms[:2])
                if direct:
                    return {**detail, "status": "recognized", "label": label,
                            "candidates": [], "method": "local_vlm", "prompt": ""}
                detail.update(status="needs_confirmation", candidates=[label], method="local_vlm",
                              prompt=f"你指的是{label}吗？")
        except Exception as exc:
            # Optional desktop dependencies, model transport and device errors
            # all degrade to an honest "unclear"; never log the image or OCR.
            logging.getLogger(__name__).debug("Local crop model unavailable: %s", type(exc).__name__)
    # 只有所有可用的识图路径都走完仍未给出结果，才区分设备故障与正常的看不清。
    if detail["status"] == "unclear" and detail["method"] == "pixels":
        if point_vision.failed_to_start():
            detail.update(vision_unavailable=True, prompt="设备上的细节识别模型暂时不可用。输入物品或部位的名字，我们可以继续探索。")
        elif detail.get("native_available") is False:
            detail["vision_unavailable"] = True
    return detail
