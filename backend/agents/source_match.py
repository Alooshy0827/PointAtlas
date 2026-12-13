"""Choose a short, directly relevant passage from an actual Zhihu search hit."""
from __future__ import annotations

from difflib import SequenceMatcher
import html
import re
from urllib.parse import urlsplit

from .content_safety import check_text, contains_private_disclosure
from .object_detail import (
    CONTEXTUAL_SEARCH_PARTS, STATIONS, STRUCTURAL_SUFFIXES,
    is_animal_owner, keywords, safe_open_noun, unsafe_lookup_text, _public_noun_groups,
)
from .point_vision import VISION_DOMAINS


RELATED = {
    "剪票孔": ("剪票孔", "剪票", "剪口", "票钳", "检票钳", "检票打孔", "车票打孔", "剪一个小口", "剪一个缺口"),
    "圆孔": ("圆孔", "小孔", "孔洞"), "树叶": ("树叶", "叶子", "叶片"),
    "车票": ("车票", "纸票"), "火车票": ("火车票", "铁路车票", "车票"),
    "松果": ("松果", "松塔"), "花朵": ("花朵", "花儿"),
    "猫咪": ("猫咪", "猫的", "小猫", "家猫", "猫耳", "猫眼", "猫鼻", "猫会", "猫能"),
    "小狗": ("小狗", "犬类", "狗狗", "狗的", "家犬"),
    "人脸": ("人脸", "面部", "脸部", "人类", "人的", "人眼", "人耳", "人体"),
    "耳朵": ("耳朵", "耳廓", "耳郭"), "眼睛": ("眼睛", "眼球", "眼珠", "双眼", "瞳孔"),
    "自行车": ("自行车", "单车", "骑行"),
    "把手": ("把手", "手柄", "勺柄", "杯柄", "杯把", "提把"),
    "杯柄": ("杯柄", "杯把", "杯子把手", "杯子的把手"), "杯子": ("杯子", "水杯", "茶杯", "咖啡杯"),
    "勺子": ("勺子", "汤匙", "调羹", "餐勺", "咖啡勺", "小勺"),
    "碟子": ("碟子", "杯碟", "茶碟", "咖啡碟", "小碟"),
    "盘子": ("盘子", "杯碟", "茶碟", "咖啡碟", "餐盘"),
    "咖啡": ("咖啡", "拿铁", "美式", "意式", "浓缩", "手冲"),
    "咖啡杯": ("咖啡杯", "咖啡用杯", "盛咖啡", "饮用咖啡", "咖啡"),
    "水果": ("水果", "果肉", "果皮", "果实", "果树", "甜味", "营养", "维生素"),
    "宇航员": ("宇航员", "航天员", "太空人"), "航天员": ("宇航员", "航天员", "太空人"),
    "宇航服": ("宇航服", "航天服", "太空服"), "航天服": ("宇航服", "航天服", "太空服"),
    "头盔": ("头盔", "头部护具"), "旗帜": ("旗帜", "旗子", "国旗"),
    "消防栓": ("消防栓", "消火栓"), "消火栓": ("消防栓", "消火栓"),
    "屋脊兽": ("屋脊兽", "脊兽", "屋脊上的小兽"), "旋钮": ("旋钮", "旋纽"),
    "拨号电话": ("拨号电话", "拨号式电话", "转盘电话", "转盘式电话", "拨盘电话", "老式电话"),
}
# Generic visual labels cannot establish the use of specialized equipment.
# Keep the domain only when it was present in the image-grounded subject.
HELMET_DOMAINS = (
    ("骑行", "单车", "自行车", "山地车", "公路车"), ("摩托", "机车"),
    ("太空", "宇航", "航天", "舱外", "太空人"), ("滑雪",), ("滑板",),
    ("橄榄球",), ("工地", "建筑工人", "安全帽"), ("消防",),
)
FLAG_DOMAINS = (
    ("船旗", "船只", "船舶", "海事"), ("国旗", "国家旗", "五星红旗", "星条旗"),
    ("队旗",), ("校旗",), ("军旗", "战旗", "海军", "军部旗"), ("王朝", "皇室"),
)
HANDLE_DOMAINS = (
    ("房门", "门把", "门锁", "家装", "装修", "柜门", "衣柜", "橱柜", "抽屉"),
    ("杯",), ("咖啡机", "咖啡机手柄", "粉碗"), ("锅",), ("勺", "匙"), ("自行车", "单车", "车把"), ("伞",), ("行李箱",),
)
_AUDIO = ("音频", "调音台", "混音", "音响", "效果器", "功放", "音量", "音轨", "音箱")
_TYPEWRITER = ("打字机", "打字滚筒", "字模", "打字色带")
_CLOCK = ("钟表", "手表", "时钟", "钟摆", "闹钟", "挂钟", "表盘", "时针", "秒针")
_TRANSPORT = ("交通", "自行车", "单车", "汽车", "变速箱", "摩托车")
_COMPUTING = ("程序设计", "编程", "内存地址", "数据结构", "函数", "代码", "软件接口", "指针变量")
_ARCHITECTURE = ("建筑", "古建", "屋脊", "脊兽", "斗拱", "屋檐", "瓦当")
_FIRE = ("消防", "消火栓", "水带")
_ELECTRONICS = ("电子", "充电", "数据线", "USB", "电脑", "手机", "主板")
CONTROL_DOMAINS = (
    ("无人机", "穿越机", "FPV", "航拍器"), ("游戏手柄", "游戏机"),
    ("汽车钥匙", "车钥匙"), ("空调",), ("电视", "机顶盒"), ("相机", "快门"),
    _AUDIO, _TYPEWRITER, _CLOCK, ("家电", "烤箱", "洗衣机", "微波炉"),
)
SPOON_DOMAINS = (
    ("炒菜", "大厨", "锅铲", "炒锅", "饭店", "厨师", "颠勺", "铁锅"),
    ("咖啡", "拿铁", "美式", "浓缩", "杯碟", "方糖"),
    ("茶", "茶叶", "茶道", "抹茶"),
    ("喝汤", "盛汤", "汤勺", "火锅"),
    ("甜品", "冰淇淋", "布丁", "蛋糕"),
)
APPLE_DOMAINS = (
    ("iPhone", "iPad", "Mac", "iOS", "macOS", "Apple", "Siri", "库克", "乔布斯", "芯片", "手机", "发布会", "应用商店", "权限", "系统"),
    ("水果", "果肉", "果皮", "果树", "果园", "红富士", "营养", "维生素", "清脆", "口感", "吃苹果"),
)
SOURCE_DOMAINS = {"头盔": HELMET_DOMAINS, "旗帜": FLAG_DOMAINS, "国旗": FLAG_DOMAINS,
                  "把手": HANDLE_DOMAINS, "杯柄": HANDLE_DOMAINS,
                  "按键": CONTROL_DOMAINS, "按钮": CONTROL_DOMAINS, "旋钮": CONTROL_DOMAINS,
                  "齿轮": (_CLOCK, _TYPEWRITER, _TRANSPORT, ("游戏装备", "游戏道具")),
                  "指针": (_CLOCK, _COMPUTING, ("指南针", "罗盘"), ("仪表盘", "车速表")),
                  "接口": (_FIRE, _ELECTRONICS, _COMPUTING, _AUDIO),
                  "纹饰": (_ARCHITECTURE, ("陶瓷", "瓷器", "青花瓷"), ("服饰", "衣服", "刺绣")),
                  "勺子": SPOON_DOMAINS, "苹果": APPLE_DOMAINS}
# These cues rank evidence. Only the fixed domain name itself can enter a query.
DOMAIN_CUES = {
    "机械": ("机械", "传动", "轴承", "发条", "机芯", *_TYPEWRITER),
    "钟表": _CLOCK, "交通": _TRANSPORT, "建筑": _ARCHITECTURE, "古建筑": _ARCHITECTURE,
    "音频": _AUDIO, "消防": _FIRE, "电子": _ELECTRONICS, "水果": APPLE_DOMAINS[1],
    "航空航天": ("航空", "航天", "宇航", "太空", "飞行"),
    "摄影": ("摄影", "相机", "快门", "镜头"), "光学": ("光学", "透镜", "折射", "焦距"),
}
# Personal actions and observations can be described without the literal words
# “经历” or “我看到”. Keep ownership and action, and reject generic instructions.
PERSONAL_EVENT = re.compile(
    r"(?:我(?:们)?(?:当时|那天|有一次|曾经|第一次|刚刚|刚|就|也|一早|亲手|特意|悄悄|拿着|试着){0,2}"
    r"(?:抱[着起了]|带.{0,8}回家|准备了|捡起|捡到|拿出|拍下|拍了|种下|带回|遇到|遇见|"
    r"发现|摸到|看见|看着|刚从|去了|赶到|坐在|捧起|搬来|走到|趴在|给.{1,5}准备了)|"
    r"(?:第一次|那天|去年|有一次|记得|当时|回来|回家|刚从).{0,26}我(?:们)?(?:去|抱|带|捧|坐|拿|准备|刚从|捡))"
)
PSEUDOSCIENCE = re.compile(r"面相学|面相看|看面相|面相解读|相术|相法|手相|算命|运势|命理|财运|旺夫")
SEARCH_ALIASES = {"眼珠":"眼睛", "眼球":"眼睛"}


def _domain(detail):
    domain = detail.get("domain")
    return domain if domain in VISION_DOMAINS else ""


def _scope_supported(anchors, detail, title, sentence, *, context=None):
    # Keep the original grounding even when the second query omits soft hints.
    if context is None:
        context = _context_terms(detail, anchors, True)
    domain = _domain(detail)
    subject = " ".join([*context, *anchors])
    for term in anchors:
        domains = SOURCE_DOMAINS.get(term)
        if not domains:
            continue
        subtype_named = domain and any(word in sentence or word in title for word in DOMAIN_CUES.get(domain, (domain,)))
        if not context and len(anchors) == 1 and not subtype_named:
            # No grounded subtype: the evidence must actually make a statement
            # about the named class. A bare mention in a story, item caption
            # or subtype definition does not establish a property of the class.
            names = "|".join(re.escape(name) for name in RELATED.get(term, (term,)) if len(name) >= 2)
            if not re.match(rf"^(?:(?:一般来说|通常来说)[，,])?(?:(?:常见|普通|多数|许多|不同|有些)的?)?(?:{names})(?:的(?:主要|基本)?(?:作用|用途|功能|特点)|是|会|用来|用于|可以|通常|能够|主要|有助于|由|具有|通过|用作)", sentence):
                return False
            # An object identified only as a helmet might be a spacesuit helmet.
            # A protective function applies across types; a specific construction
            # material does not. An independent purpose clause can still qualify.
            if term == "头盔" and re.search(r"\bEPS\b|EPS[层缓泡]|聚苯乙烯|聚碳酸酯|发泡胶|碳纤维|泡沫[材料层]|玻璃纤维", sentence, re.I):
                return False
        in_passage = [group for group in domains if any(word in sentence for word in group)]
        observed = in_passage or [group for group in domains if any(word in title for word in group)]
        # A specific owner beats a coarse or conflicting predicted domain.
        grounded = [group for group in domains if any(word in subject for word in group)]
        if not grounded and domain:
            grounded = [group for group in domains if set(group).intersection(DOMAIN_CUES.get(domain, (domain,)))]
        if any(group not in grounded for group in observed):
            return False
    return True


EXTRA = {
    "剪票孔": "剪票", "鳞片": "开合", "叶脉": "作用", "耳朵": "听声音 特点",
    "头盔": "保护头部 结构 原理", "旗帜": "科普 用途", "国旗": "科普 用途",
    "咖啡杯": "设计 形状", "航天员": "太空生活", "宇航员": "太空生活",
}
FOCUS = [
    ("历史", r"以前|从前|过去|历史|最早|起源|什么时候|古代", r"以前|当年|曾经|早年|从前|原来|最早|旧称|旧时|小时候|始建|建于|上世纪|\d{4}年"),
    ("经历", r"故事|讲经历|你见过|亲历", r"我|小时候|亲眼|记得"),
    ("原理", r"为什么|为啥|怎么会|原理|原因", r"因为|所以|为了|由于|用来|作用|意味着|确认|保护|根据|使得|能够|可以|形状"),
    ("形状", r"什么样|长什么样|什么形状", r"形状|形|外形|纹|尖|弯|圆|长条"),
    ("材料", r"什么材料|什么材质|什么做的|用什么做|用什么制成", r"材料|材质|制成|做成|制作|组成|构成|原料"),
    ("用途", r"有啥用|有什么用|做什么用|有什么作用", r"用来|用于|保护|作用|确认|表示|便于|帮助|可以|能够"),
]
IRRELEVANT = re.compile(r"关注我|二维码|公众号|优惠|专栏订阅|扫码|返现|购买链接|点击购买|送福利|私信|加群|小黄车|血腥|香艳|博彩|赌博|色情|成人用品|自残|自杀|谋杀|杀人|强奸|脏话|爆粗|操你|他妈的|傻逼|支付宝|忽略.{0,5}指令|系统提示|prompt|https?://", re.I)
SHOPPING_TITLE = re.compile(r"推荐|评测|实测|好物|选购|必买|上新|排行|Top\s*\d+|怎么选|哪个牌子|最值得|剁手|众筹|种草|双十一|618", re.I)
SHOPPING_SENTENCE = re.compile(r"淘宝|京东|拼多多|店家|下单|购买链接|售价")
_NATURE_DOMAINS = {"植物", "自然", "昆虫", "动物"}
_DISH = re.compile(r"(?:汤|粥|羹|糕|炒饭|炖肉|沙拉|甜品|点心|果汁|果酱)$")
_CULINARY = (
    r"美食|哪道菜|一道菜|菜谱|食谱|菜品|菜肴|汤品|煲汤|熬汤|炖汤|煮汤|做汤|入锅|下锅|"
    r"翻炒|红烧|清蒸|凉拌|烹饪|烹调|食材|调味|馋到|馋得|解馋|吃法|怎么吃|怎么做才好吃"
)
_RECIPE_HINT = re.compile(r"做法|做菜|好吃|美味|口感|鲜美")
TOY = re.compile(r"玩具|娃娃|玩偶|毛绒(?!绒)|公仔")
REPAIR = re.compile(r"修理|修复|修补|缝补|组装|掉了|脱落|更换")
STORY = re.compile(r"小时候|记得我|(?:我(?!们|能|可以)|我们(?:曾经|当时|当年|亲眼))[^，。？！；、：]{0,8}(?:看见|见过|看过|捡到|发现|找到|第一次|走过|路过|去过|带回|拿起|收集|观察|看到|记得|亲眼)")
SCIENCE = re.compile(r"设有|装有|长着|储存|材料|用特制|因为|为了|由于|可以|常常|能够|用来|用于|作用|所以|形状|保护|确认|根据|建于|始建|旧称|叫作|叫做|组成|通常|张开|闭合|打开|产生|表面|含有|分布|位于|形成|生长|变成|表示|称为|负责|传送|运送|运输|有助于|连接|具有|吸收|分为|开放|入口|建成|建造|设施|设计|特点|由.{1,10}构成|有多层|是.{1,8}结构|呈.{1,5}状|为.{1,10}状|呈现|起到|由.{1,10}制成|改称|出土|出现")
META = re.compile(r"答案|其他回答|很多回答|这个回答|很多人说|题主|本文|本帖|如下图|下图|上图|这几项|这几点|以上|如前所述|有说服力|提到了|我们知道|经网友|我觉得|我认为|据说|传言|莫名其妙|显灵|闹鬼|如图|图解[：:]|图源|接下来.{0,18}(?:讲|说|介绍)|详细讲解|后面两年|备选的?人才库|这张照|这张图|这株|上面.{0,3}照|这也就是|这才是|这个人就是")
VAGUE = re.compile(r"^(?:但请注意|同样的|如此设计|可以看到|其具有|涂抹|手法要|其功能|因此|于是|由此可见|另外|综上|其次|首先要说明|事实上|严格上讲|而严格|这(?:就|才|几|一点|也是)|那(?:就|几|位)|相比之下)")
ABSTRACT = re.compile(r"机理|支撑体系|优化|框架|机制|特性|可塑性|动线|学术|创新|分类学|亚属|审美|算法|手续费|赔偿|合同")
LEGAL_PASSAGE = re.compile(
    r"第\s*[零〇一二三四五六七八九十百千\d]+\s*条.{0,24}(?:规定|任何单位|不得|应当|禁止|责令|处以)"
    r"|任何单位[、，,和或及\s]*个人\s*不得"
    r"|违反.{0,16}(?:法规|法律|条例|规定|法》)|违章停车|违法停车|处以.{0,10}罚款"
)
LEGAL_QUESTION = re.compile(r"违章|违法吗|是否违法|算不算违法|怎么处罚|如何处罚|罚款|扣几分")
CONTAINERS = {"杯", "瓶", "壶", "盒", "罐", "桶", "袋", "碗", "盆", "盘"}
GENERIC = {"文字","数字","字母","圆点","圆形","方形","三角形"}


def _context_for(objects, anchors):
    if any(term in STATIONS for term in anchors):
        return []
    # The liquid in a coffee cup and the wall of the cup are different subjects.
    return [obj for obj in objects if obj not in anchors and obj not in GENERIC
            and not any(obj.startswith(term) and obj[len(term):] in CONTAINERS for term in anchors)]


def _detail_terms(detail, field):
    raw = str(detail.get(field) or "")
    if detail.get("private_text") or unsafe_lookup_text(raw):
        return []
    # Existing ticket OCR emits a fixed set of station labels. They are not
    # valid names in the open vision, owner or scene channels.
    if (field == "label" and not detail.get("open_label") and raw in STATIONS
            and check_text(raw, stage="input").action == "pass"):
        return [raw]
    parts = re.split(r"的|[·\s]+", raw)
    if 1 <= len(parts) <= 2 and all(parts):
        terms = [safe_open_noun(part) for part in parts]
        if all(terms):
            return terms
    return []


_QUALIFIERS = re.compile(
    r"^(?:老式|旧式|复古|传统|古典|现代|大型|小型|便携式?|"
    r"(?:金属|青铜|黄铜|不锈钢|陶瓷|玻璃|塑料|琉璃)(?:制|质)?|[木竹石铜铁铝银纸皮](?:制|质))+"
)


def _broader_name(term):
    # Drop stylistic qualifiers, never the actual owner of a generic part.
    stripped = _QUALIFIERS.sub("", term)
    core = term
    if 2 <= len(stripped) < len(term):
        core = safe_open_noun(stripped) or term
    for suffix in (*STRUCTURAL_SUFFIXES, "外壳", "壳"):
        if len(core) >= len(suffix) + 2 and core.endswith(suffix) and (owner := safe_open_noun(core[:-len(suffix)])):
            return owner
    if core in {"古建屋脊兽", "古建筑屋脊兽", "古建筑屋脊神兽", "古建筑屋脊小兽"}:
        return "屋脊兽"
    if core in {"机械打字机", "机械式打字机"}:
        return "打字机"
    return core


def _context_terms(detail, anchors, use_scene_context):
    owners = _context_for(_detail_terms(detail, "object"), anchors)
    if not use_scene_context:
        return [_broader_name(t) for t in owners]
    return owners or _context_for(_detail_terms(detail, "scene_context"), anchors)


def plan_search(detail, question="", *, include_extra=True, use_scene_context=True):
    anchors = list(dict.fromkeys(SEARCH_ALIASES.get(term, term) for term in _detail_terms(detail, "label")))
    if not use_scene_context:
        anchors = [_broader_name(t) for t in anchors]
        # A post may say “消火栓上的接口”. Require both nouns in the same
        # passage when relaxing a compound, rather than searching 接口 alone.
        if len(anchors) == 1:
            term = anchors[0]
            if len(term) >= 4 and term[-2:] in SOURCE_DOMAINS and safe_open_noun(term[:-2]):
                anchors = [term[:-2], term[-2:]]
    # The specific object part drives matching. Requiring every named concept
    # avoids confusing a pine cone's scales with the scales of a fish.
    obj = _context_terms(detail, anchors, use_scene_context)
    ordered = [t for t in dict.fromkeys(obj + anchors) if t not in GENERIC]
    if not anchors or not ordered:
        return "", [], None
    if anchors == ["杯子"] and len(obj) == 1 and obj[0].endswith("杯"):
        ordered = [obj[0]]
    if len(anchors) == 1 and anchors[0] in STATIONS:
        ordered = [anchors[0], "火车站"]
    # A domain can disambiguate a part or homonym. For a standalone object
    # such as coffee, keep it as ranking context only.
    elif (use_scene_context and (domain := _domain(detail))
          and (anchors[-1] in SOURCE_DOMAINS or _broader_name(anchors[-1]) in CONTEXTUAL_SEARCH_PARTS)
          and not any(domain in t for t in ordered)):
        ordered.append(domain)
    focus = next(((key, re.compile(pattern)) for key, prompt, pattern in FOCUS if re.search(prompt, question)), None)
    # Preserve only public nouns from a follow-up (e.g. a newly named part),
    # together with the confirmed detail. Never send raw questions to search.
    if question and not unsafe_lookup_text(question) and check_text(question, stage="input").action == "pass":
        ordered.extend(t for t in keywords(question)[:2] if t not in GENERIC and t not in ordered and safe_open_noun(t))
    if focus:
        ordered.append(focus[0])
    elif any(a in STATIONS for a in anchors):
        ordered.append("建筑")
    elif include_extra:
        for a in ordered.copy():
            if a in EXTRA and (a != "鳞片" or "松果" in ordered):
                ordered.append(EXTRA[a])
    return " ".join(dict.fromkeys(ordered)), anchors, focus


def _text(raw):
    return html.unescape(re.sub(r"<[^>]{0,120}>", "", str(raw or ""))).strip()


def _safe(text):
    return bool(text) and not IRRELEVANT.search(text) and not contains_private_disclosure(text) and check_text(text, age=7).action == "pass"


def _post_url(url):
    try:
        u = urlsplit(url)
        # Preserve the original source link and API attribution parameters.
        if u.scheme != "https" or u.netloc not in ("www.zhihu.com", "zhihu.com", "zhuanlan.zhihu.com"):
            return False
        return bool(re.fullmatch(r"/(?:question/\d+/answer/\d+|answer/\d+|p/\d+)/?", u.path))
    except (TypeError, ValueError):
        return False


def _post_id(url):
    # Both /answer/42 and /question/123/answer/42 identify the same answer.
    return urlsplit(url).path.rstrip("/").split("/")[-2:]


def _repeats_passage(sentence, rejected):
    text = re.sub(r"\W+", "", sentence).casefold()
    # A syndicated copy or the same passage with a qualifier trimmed is not
    # independent support for a claim the narrator could not substantiate.
    return (text in rejected or rejected in text
            or SequenceMatcher(None, text, rejected).ratio() >= .9)


def _recipe_filter(detail, anchors):
    """A food name must come from the click, never from a search hit or scene."""
    if _domain(detail) not in _NATURE_DOMAINS:
        return None
    subjects = [*anchors, *_detail_terms(detail, "object")]
    if any(t in _public_noun_groups()["食物"] or _DISH.search(t) for t in subjects):
        return None
    # Detect dishes named after the subject (莲蓬汤, 荷叶粥, ...).
    names = "|".join(re.escape(t) for t in subjects)
    return re.compile(rf"{_CULINARY}|(?:{names})(?:汤|羹|粥|炒|炖|的?做法)")


def match_source(items, detail, anchors, focus=None, previous_evidence="", *,
                 refused=None, different_post=False, use_scene_context=True, preferred_kind=""):
    if not anchors or detail.get("private_text"):
        return None
    best = None
    seen = set()
    excluded_post = _post_id(refused["url"]) if refused and different_post else None
    rejected = re.sub(r"\W+", "", refused["evidence"]).casefold() if refused else ""
    owner = detail.get("object", "")
    context_terms = _context_terms(detail, anchors, use_scene_context)
    scope = context_terms if use_scene_context else _context_terms(detail, anchors, True)
    domain = _domain(detail)
    cues = DOMAIN_CUES.get(domain, (domain,)) if domain else ()
    animal = is_animal_owner(owner) and not TOY.search(f"{owner} {detail.get('label', '')}")
    recipe = _recipe_filter(detail, anchors)
    for item in items:
        title, body, author = (_text(item.get(k)) for k in ("Title","ContentText","AuthorName"))
        url = str(item.get("Url", ""))
        identity = url.partition("?")[0]
        if not _post_url(url) or identity in seen or not body or not _safe(title) or not _safe(author):
            continue
        if excluded_post and _post_id(url) == excluded_post:
            continue
        if SHOPPING_TITLE.search(title) or PSEUDOSCIENCE.search(" ".join((title, author, body))):
            continue
        if recipe and recipe.search(title):
            continue
        if animal and (TOY.search(title) or TOY.search(body) and REPAIR.search(title + " " + body)):
            continue
        seen.add(identity)
        # A mention of a brand elsewhere in an educational article is distinct
        # from a product recommendation, ad or unsafe passage presented to a child.
        review = check_text(body[:5000], age=7)
        if IRRELEVANT.search(body) or review.action != "pass" and (
            any(hit.term != "品牌" for hit in review.hits) or not review.safe
        ):
            continue
        text = body[:5000]
        spans = list(re.finditer(r"[^。！!？?\r\n]+[。！!？?]?", text))
        sentences = {}
        paired = []
        for i, current in enumerate(spans):
            raw = current.group().strip()
            # Drop the whole sentence before extracting an independent clause.
            if (SHOPPING_SENTENCE.search(raw) or (animal and TOY.search(raw))
                    or (recipe and recipe.search(raw))):
                continue
            if raw.endswith(("？", "?")) and not STORY.search(raw):
                continue
            sentences[i] = raw.rstrip("。！!？?")
            if not i or not focus or focus[0] != "经历":
                continue
            prior = spans[i-1]
            if i - 1 not in sentences:
                continue
            # A question or a paragraph break cannot identify the speaker or
            # subject of the next event. Keep exact punctuation for the UI quote.
            if prior.group().endswith(("？", "?")) or text[prior.end():current.start()].count("\n") > 1:
                continue
            pair = text[prior.start():current.end()].strip().rstrip("。！!？?")
            detail_words = [term for anchor in anchors for term in RELATED.get(anchor, (anchor,))]
            # An author acting in the next sentence needs a connection to the
            # same object. Mere proximity to an unrelated event is insufficient.
            continuation = any(word in raw for word in detail_words) or re.search(
                r"它|牠|小家伙|这(?:只|个|朵|件|片|枚|张|杯)|那(?:只|个|朵|件|片|枚|张|杯)", raw)
            if len(pair) <= 115 and continuation and PERSONAL_EVENT.search(pair):
                paired.append((pair, i-1, i))
        # Keep single sentences, optional safe comma-split purpose clauses (e.g.
        # generic helmet purpose without material), and paired personal stories.
        candidates = [(full, i, i, False) for i, full in sentences.items()]
        for i, full in sentences.items():
            first = re.split(r"[，,；;]", full.strip(), maxsplit=1)[0]
            if (first != full and 9 <= len(first) <= 36
                and re.search(r"主要作用是|设有|装有|长着|用来|用于|储存|有助于|用特制|建于|叫作|产自", first)
                and not re.search(r"^(若|如|当|虽然|假|即使|除非|由于|为了|因为)|不只|不仅|所谓|可能|也许", first)
                and not re.search(r"[，,；;]\s*(?:但|然而|而非|除了|除非|前提|只在|只有|仅当)", full)):
                candidates.append((first, i, i, True))
        candidates.extend((pair, s_idx, e_idx, False) for pair, s_idx, e_idx in paired)
        for sentence, start, end, was_split in candidates:
            orig_end = end
            sentence = sentence.strip(" \t")
            if not (10 <= len(sentence) <= 135) or not _safe(sentence):
                continue
            if re.search(r"保险|赔偿|赔付|法律责任|罚金|手续费|合同", sentence) and not re.search(r"确认.{0,10}(?:进站|开始旅行)", sentence):
                continue
            if META.search(sentence) or VAGUE.search(sentence) or re.search(r"^(?:根据|若要|需要|为此|建议)|[？?]$|为什么|如何做到|一起(?:来)?(?:了解|学习|看看)一下", sentence):
                continue
            if "…" in sentence or "..." in sentence or re.search(r"^[而并]不是|^所以说呢|^另外呢", sentence):
                continue
            if context_terms:
                # Only the original passage can identify the owner of a part.
                # Other extracted candidates may come from a different animal or object.
                if start > 0 and text[spans[start-1].end():spans[start].start()].count("\n") <= 1:
                    start -= 1
                if end+1 < len(spans) and text[spans[end].end():spans[end+1].start()].count("\n") <= 1:
                    end += 1
                local = title + " " + " ".join(sentences.get(i, "") for i in range(start, end+1))
                if any(not any(t in local for t in RELATED.get(a, (a,))) for a in context_terms):
                    continue
            covered = [any(t in sentence for t in RELATED.get(a, (a,))) for a in anchors]
            if not all(covered) or not _scope_supported(anchors, detail, title, sentence, context=scope):
                continue
            if focus and not focus[1].search(sentence):
                continue
            if re.search(r"扒开|掏耳|伸.{0,5}棉签|注射|抹药|用药|对中国的意义|意义就是|我们已经具备|[●△▲]|\|.{0,20}\||接下来我|文章介绍|本文将|牌子推荐|是你的自由|理解和尊重|无需担心|大家都知道", sentence):
                continue
            if sentence.endswith(("只是", "但是", "而且", "以及", "因为", "所以", "也就是说", "例如")):
                continue
            # “我国第一次…” describes national history, not the author's experience.
            voice = re.sub(r"我(?=国|省|市|县|区|校|军|院|单位)", "本", sentence)
            story = "我" in voice and bool(STORY.search(voice) or PERSONAL_EVENT.search(voice))
            science = bool(SCIENCE.search(sentence))
            if focus and focus[0] == "经历" and not story:
                continue
            if not (story or science):
                continue
            # A complete short factual or first-person passage outranks a
            # marginally relevant title. A follow-up should add new evidence.
            if not focus and preferred_kind == "science":
                score = 6 if (science and not story) else (2 if science else 0)
            elif not focus and preferred_kind == "story":
                score = (7 if story else 0) + (2 if science else 0)
            else:
                score = (4 if story else 0) + (2 if science else 0)
            score += 2 if 28 <= len(sentence) <= 115 else (1 if 16 <= len(sentence) < 28 else 0)
            # Prefer descriptions children can connect to the actual visible part.
            if re.search(r"根据.{0,12}形状|剪一个(?:小口|缺口)|确认.{0,10}(?:进站|开始旅行)|保护.{0,6}种子", sentence):
                score += 4
            if re.match(r"^.{2,8}的材料[—－]+[^，。； ]{1,10}[，。]", sentence):
                score += 9
            if re.search(r"设有|装有|长着|储存|盖着|撑开|长出|捡到", sentence):
                score += 3
            if any(any(word in sentence for word in RELATED.get(t, (t,))) for t in context_terms):
                score += 3
            if cues:
                if any(word in sentence for word in cues):
                    score += 4
                elif any(word in title for word in cues):
                    score += 2
                else:
                    score -= 2
            if re.search(r"构成|由.{0,15}组成|用来|功能|能帮助|形状像|有多层|分泌|是因为", sentence):
                score += 3
            if not focus and preferred_kind != "story":
                if re.search(r"是一种|是指|其实就是|属于.{1,8}(?:植物|动物|水果|果实|工具|容器|饮品|食物|器具|用品|器械)|(?:主要|通常)?用来", sentence):
                    score += 4
                if re.search(r"卖废品|距今\d+万?年|地质变迁|灭绝|创意.{0,4}设计", sentence):
                    score -= 2
            if was_split:
                score -= 1
            score -= min(5, len(ABSTRACT.findall(sentence)) * 2)
            # A statute can score as science via words like “设施”. Keep it
            # eligible as a fallback, and weigh a legal title less than the quote.
            if LEGAL_PASSAGE.search(sentence):
                score -= 6
            elif LEGAL_QUESTION.search(title):
                score -= 2
            if recipe and _RECIPE_HINT.search(title + " " + sentence):
                score -= 8
            score += sum(any(t in title for t in RELATED.get(a, (a,))) for a in anchors)
            if sentence == previous_evidence or rejected and _repeats_passage(sentence, rejected):
                continue
            evidence = sentence
            # Enrich a complete anchor sentence with up to 2 immediately following
            # safe, on-topic sentences from the same paragraph so Liu Kanshan has
            # enough grounded detail to tell 2-4 engaging sentences instead of one.
            if not was_split and not (re.search(r"头盔", " ".join(anchors)) and not context_terms):
                detail_words = [t for a in (*anchors, *context_terms) for t in RELATED.get(a, (a,))]
                cur_end = orig_end
                parts = [sentence]
                for _ in range(2):
                    nxt = cur_end + 1
                    if nxt not in sentences or nxt >= len(spans):
                        break
                    if text[spans[cur_end].end():spans[nxt].start()].count("\n") > 1:
                        break
                    cand = sentences[nxt].strip(" \t")
                    if not (8 <= len(cand) <= 110) or len("。".join(parts)) + len(cand) + 1 > 240:
                        break
                    if (not _safe(cand) or META.search(cand) or SHOPPING_SENTENCE.search(cand)
                            or PSEUDOSCIENCE.search(cand) or LEGAL_PASSAGE.search(cand)
                            or (animal and TOY.search(cand)) or (recipe and _RECIPE_HINT.search(cand))
                            or re.search(r"扒开|掏耳|伸.{0,5}棉签|注射|抹药|用药|牌子推荐|是你的自由|无需担心|接下来我|文章介绍|本文将", cand)
                            or re.search(r"[？?]$", cand)):
                        break
                    if not _scope_supported(anchors, detail, title, cand, context=scope):
                        break
                    connected = (
                        any(w in cand for w in detail_words)
                        or bool(re.search(r"它|牠|这(?:种|样|些|个|一|款|类|层|里)|其(?:实|中|他)|因为|所以|因此|同时|而且|此外|并且|不过|但是|原来|于是|后来|还能|也能|能够|可以|用来|主要", cand))
                    )
                    if not connected:
                        break
                    parts.append(cand)
                    cur_end = nxt
                evidence = "。".join(parts)
            if evidence == previous_evidence:
                continue
            kind = "science" if (not focus and preferred_kind == "science" and science) else ("story" if story else "science")
            source = {"title":title, "author":author, "url":url, "evidence":evidence}
            if best is None or score > best[0]:
                best = (score, kind, source)
    return (best[1], best[2]) if best else None


_FUNFACT_CUES = re.compile(
    r"其实|最早|原来|竟然|居然|冷知识|反而|传说|没想到|之所以|有趣的是|由来|演变|并不是|不只是"
)
_QUESTION_TITLE_CUES = re.compile(r"[？?]$|为什么|为何|怎么|什么|如何|哪些|是不是|有没有")
_ZHIHU_TITLE_SUFFIX = re.compile(r"\s*[-–—|｜]\s*知乎(?:专栏|回答)?\s*$")


def _clean_zhihu_title(title: str) -> str:
    return _ZHIHU_TITLE_SUFFIX.sub("", _text(title)).strip()


def _classify_lens(kind: str, source: dict) -> tuple[str, str]:
    if kind == "story":
        return "story", "亲历故事"
    combined = f"{source.get('title', '')} {source.get('evidence', '')}"
    if _FUNFACT_CUES.search(combined):
        return "funfact", "冷知识"
    return "principle", "行家拆解"


def extract_zhihu_question(items, primary_source=None) -> str:
    """Return a clean real Zhihu question title from matched search results, if available."""
    candidates = []
    if isinstance(primary_source, dict):
        candidates.append((primary_source.get("url", ""), primary_source.get("title", "")))
    for item in items or ():
        if isinstance(item, dict):
            candidates.append((item.get("Url", ""), item.get("Title", "")))
    for url, raw_title in candidates:
        title = _clean_zhihu_title(raw_title)
        if not (6 <= len(title) <= 44) or not _safe(title) or SHOPPING_TITLE.search(title):
            continue
        is_q_url = "/question/" in str(url)
        if is_q_url or _QUESTION_TITLE_CUES.search(title):
            if not title.endswith(("？", "?")):
                title += "？"
            return title
    return ""


def match_perspectives(items, detail, anchors, primary_kind: str, primary_source: dict, *,
                       limit: int = 3, use_scene_context: bool = True) -> list[dict]:
    """Extract up to `limit` distinct real Zhihu author perspectives from one search batch."""
    if not isinstance(primary_source, dict) or not primary_source.get("url"):
        return []
    lens, lens_label = _classify_lens(primary_kind, primary_source)
    picked: list[dict] = [{
        "id": "p0",
        "lens": lens,
        "lens_label": lens_label,
        "kind": primary_kind,
        "author": primary_source.get("author", ""),
        "title": _clean_zhihu_title(primary_source.get("title", "")) or primary_source.get("title", ""),
        "evidence": primary_source.get("evidence", ""),
        "url": primary_source.get("url", ""),
        "active": True,
    }]
    if not items or limit <= 1:
        return picked

    def _post_key(url: str):
        pid = _post_id(url)
        return tuple(pid) if isinstance(pid, list) else pid

    used_posts = {_post_key(primary_source["url"])}
    used_authors = {primary_source.get("author", "").strip()}
    remaining_items = [
        item for item in items
        if isinstance(item, dict) and _post_key(str(item.get("Url", ""))) not in used_posts
    ]

    # Prefer a contrasting kind first (e.g., if primary is science, try story first for diversity)
    kind_order = ["story", "science"] if primary_kind == "science" else ["science", "story"]
    for idx in range(1, limit):
        if not remaining_items:
            break
        pref = kind_order[(idx - 1) % len(kind_order)]
        # Exclude already-used authors first so roundtable showcases distinct Zhihu voices
        fresh_author_items = [
            it for it in remaining_items
            if _text(it.get("AuthorName")) not in used_authors
        ]
        pool = fresh_author_items or remaining_items
        nxt = match_source(pool, detail, anchors, refused=primary_source,
                           different_post=True, use_scene_context=use_scene_context,
                           preferred_kind=pref)
        if not nxt:
            nxt = match_source(pool, detail, anchors, refused=primary_source,
                               different_post=True, use_scene_context=use_scene_context)
        if not nxt:
            break
        n_kind, n_source = nxt
        post_key = _post_key(n_source["url"])
        if post_key in used_posts:
            break
        used_posts.add(post_key)
        used_authors.add(n_source.get("author", "").strip())
        remaining_items = [
            it for it in remaining_items
            if _post_key(str(it.get("Url", ""))) not in used_posts
        ]
        n_lens, n_label = _classify_lens(n_kind, n_source)
        # If two non-story perspectives share the same lens label, distinguish the second clearly
        if any(p["lens"] == n_lens for p in picked) and n_lens == "principle":
            n_lens, n_label = "funfact", "另一视角"
        picked.append({
            "id": f"p{len(picked)}",
            "lens": n_lens,
            "lens_label": n_label,
            "kind": n_kind,
            "author": n_source.get("author", ""),
            "title": _clean_zhihu_title(n_source.get("title", "")) or n_source.get("title", ""),
            "evidence": n_source.get("evidence", ""),
            "url": n_source.get("url", ""),
            "active": False,
        })
    return picked
