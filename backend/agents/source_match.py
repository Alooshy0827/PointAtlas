"""Choose a short, directly relevant passage from an actual Zhihu search hit."""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import html
import re
from urllib.parse import urlsplit

from .answer_focus import covers_focus, mounting_place
from .content_safety import _BENIGN_EXPLORE_SOFT_TERMS, check_text, contains_private_disclosure, is_explore_safe
from .object_detail import (
    CONTEXTUAL_SEARCH_PARTS, STATIONS, STRUCTURAL_SUFFIXES, safe_instrument_pair,
    is_animal_owner, keywords, question_search_terms, safe_open_noun, unsafe_lookup_text, _public_noun_groups,
)
from .point_vision import VISION_DOMAINS
from ..provenance import attach_source_md5


RELATED = {
    "音孔": ("音孔", "共鸣孔", "f孔", "F孔", "f形孔", "F形孔"),
    "琴码": ("琴码", "琴桥", "琴马"), "琴桥": ("琴桥", "琴码", "琴马"),
    "前翅": ("前翅", "前后翅"), "后翅": ("后翅", "前后翅"),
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
    "木工墨斗": ("木工墨斗", "墨斗"), "线轮": ("线轮", "绕线轮", "线轴"),
    "颈环": ("颈环", "颈圈", "颈部连接环"), "卡环": ("卡环", "挡圈", "卡簧"),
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
CEILING_DOMAINS = (
    ("吊顶", "屋顶", "墙面", "房间", "室内", "装修", "建筑", "石膏板", "灯光", "吸顶灯", "楼板"),
    ("美食", "生腌", "小吃", "食材", "餐厅", "穿搭", "颜值", "演技", "战力", "甜品", "火锅"),
)
_AIRCRAFT = ("飞机", "客机", "直升机", "飞行器", "航空", "机翼", "机舱", "起落架")
BODY_DOMAINS = (
    _AIRCRAFT,
    ("手机", "智能机", "折叠屏", "全面屏", "手机壳", "蜂窝网络"),
    ("相机", "单反", "微单", "快门", "取景器", "摄影"),
)
CHAIR_BACK_DOMAINS = (
    ("工学椅", "办公椅", "电竞椅", "动态支撑", "追背", "同步后仰", "腰托"),
    ("汽车", "车载", "驾驶座"),
)
# Even a known type of chair does not identify the particular model in a review.
_CHAIR_PRODUCT = re.compile(
    r"单品讲解|新品发布|旗舰|(?:这|那|该|本|此)(?:一?款|一?型号)|[a-z]{1,8}[- ]?\d{2,5}", re.I
)
SOURCE_DOMAINS = {"头盔": HELMET_DOMAINS, "旗帜": FLAG_DOMAINS, "国旗": FLAG_DOMAINS,
                  "机身": BODY_DOMAINS, "椅背": CHAIR_BACK_DOMAINS,
                  "把手": HANDLE_DOMAINS, "杯柄": HANDLE_DOMAINS,
                  "按键": CONTROL_DOMAINS, "按钮": CONTROL_DOMAINS, "旋钮": CONTROL_DOMAINS,
                  "齿轮": (_CLOCK, _TYPEWRITER, _TRANSPORT, ("游戏装备", "游戏道具")),
                  "指针": (_CLOCK, _COMPUTING, ("指南针", "罗盘"), ("仪表盘", "车速表")),
                  "接口": (_FIRE, _ELECTRONICS, _COMPUTING, _AUDIO),
                  "纹饰": (_ARCHITECTURE, ("陶瓷", "瓷器", "青花瓷"), ("服饰", "衣服", "刺绣")),
                  "勺子": SPOON_DOMAINS, "苹果": APPLE_DOMAINS, "天花板": CEILING_DOMAINS}
# These cues rank evidence. Only the fixed domain name itself can enter a query.
DOMAIN_CUES = {
    "机械": ("机械", "传动", "轴承", "发条", "机芯", *_TYPEWRITER),
    "钟表": _CLOCK, "交通": _TRANSPORT, "建筑": _ARCHITECTURE, "古建筑": _ARCHITECTURE,
    "音频": _AUDIO, "消防": _FIRE, "电子": _ELECTRONICS, "水果": APPLE_DOMAINS[1],
    "航空航天": (*_AIRCRAFT, "航天", "宇航", "太空", "飞行"),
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


_BUSINESS_CONTEXT = re.compile(
    r"电商|鞋企|鞋业|皮鞋|营业收入|业绩|市值|股价|股东|净利润|营收|财报|上市公司|品牌营销|市场份额|连锁门店")
_NATURAL_DOMAINS = {"动物", "昆虫", "植物", "水果"}


# The topic before a transition is mentioned only to close it. Treat the
# sentence as editorial text even if it would otherwise enrich a good quote.
_CHANGE_OF_SUBJECT = re.compile(
    r"(?:说|聊|讲|介绍|看|谈)完(?:了)?[^，,。；]{1,22}[，,；]\s*(?:我们|咱们)?(?:再|接着|然后|接下来|下面|就来|来聊|换)"
)
_ACTION_EFFECT = re.compile(
    r"(?:吹|推|压|敲|撞|打|冲|拉|碰|落)(?:击|动|到|在|向|上|下|开|进|过|打|撞)"
    r"[^。！？]{1,24}(?:转动|转起来|旋转|发出|响声|振动|震动|弹起|升起|移动|滑动|形变|变形|亮起|打开|合上)"
)


def _unconfirmed_variant(detail, title, sentence):
    """Naming a subtype or contrasting two types alone cannot identify the tapped item."""
    label = detail.get("label")
    if detail.get("point_target") != "object" or not label or label not in sentence:
        return False
    if (re.search(r"误认为|以讹传讹|托名为|相区别|混为一谈|才是正宗", title + " " + sentence)
            or re.search(r"原以为.{1,80}(?:才发现|其实|没想到)", sentence)):
        return True
    # A qualified noun that introduces its own alias, e.g. 折叠自行车（又称…）.
    # Do not penalize a confirmed full name, a determiner or a plain subject.
    named = re.search(r"(?:^|[，,：:；;“])([\u3400-\u9fff]{1,6})" + re.escape(label) +
                      r"[”）(（，, ]*(?:又名|又叫|又称|也叫|亦称|俗称|学名)", sentence)
    return bool(named and not named[1].endswith(("的", "这种", "这类", "这个", "其中", "一般", "通常")))


def _scope_supported(anchors, detail, title, sentence, *, context=None):
    if _CHANGE_OF_SUBJECT.search(sentence) or _unconfirmed_variant(detail, title, sentence):
        return False
    # Keep the original grounding even when the second query omits soft hints.
    if context is None:
        context = _context_terms(detail, anchors, True)
    domain = _domain(detail)
    subject = " ".join([*context, *anchors])
    # Keep collisions out of whole-object rescues and continuations too.
    passage = (title + " " + sentence).casefold()
    natural = domain in _NATURAL_DOMAINS or any(
        is_animal_owner(t) or is_animal_owner(_without_color(t)) for t in (*context, *anchors))
    # Architecture terms can also denote load-bearing parts of a car.
    if domain in {"建筑", "古建筑"} and re.search(
            r"车身|车架|车门框|汽车|车企|车型|乘用车|热成[形型]|碰撞测试|[abc]柱|mpv|suv", passage):
        return False
    if natural and _BUSINESS_CONTEXT.search(passage):
        return False
    if (detail.get("point_target") and re.search(r"标配|全系搭载|旗舰款|高配版|新品上市|出厂配置", passage)):
        return False
    if "窗" in subject and ("建筑" in domain or detail.get("point_target")):
        if re.search(r"多标签|浏览器|(?:资源|文件)管理器|任务栏|菜单栏|快捷键|操作系统|选项卡|对话框|文件树", passage):
            return False
        # 窗格 and 窗口 also refer to software panes. A matching string
        # alone is not evidence about a physical building.
        if (any(a in {"窗格", "窗口"} for a in anchors)
                and not re.search(r"建筑|窗户|门窗|窗框|窗棂|玻璃|窗扇|窗台|木窗|房间|采光|通风|房屋|墙", passage)):
            return False
    if detail.get("point_target") == "part" and context:
        # An owner mentioned only as a comparator is not the subject of the
        # explanation. Require the passage to be about the tapped part.
        for owner in context:
            name = _without_color(owner)
            compared = re.search(rf"(?:与|和|比|像|不同于|区别于|相对于)(?:{re.escape(owner)}|{re.escape(name)})", sentence)
            if compared and name not in sentence[:compared.start()]:
                return False
    if (any(t in subject for t in ("打字机", "航天服", "宇航服", "太空服", "墨斗"))
            and any(t in passage for t in _AUDIO)
            or any(t in subject for t in ("航天服", "宇航服", "太空服"))
            and re.search(r"骑行|自行车|摩托|滑雪|橄榄球", passage)
            or "墨斗" in subject and re.search(r"鱼线|钓鱼|渔轮|鱼竿|海竿", passage)
            or "留声机" in subject and ("喇叭" in anchors or detail.get("_original_part") == "喇叭")
            and re.search(r"汽车|车载|鸣笛|喇叭花|牵牛花|手机|蓝牙音箱", passage)
            or any(t in subject for t in ("松果", "松塔")) and re.search(r"鱼|蛇鳞|爬行动物", passage)
            or "苹果" in subject and ("水果" in subject or domain == "水果")
            and any(t.casefold() in passage for t in APPLE_DOMAINS[0])):
        return False
    # Keep domain vetoes on the parent path without requiring the missing
    # part to occur literally in a passage about the whole object.
    for term in (*anchors, detail.get("_original_part", "")):
        domains = SOURCE_DOMAINS.get(term)
        if not domains:
            continue
        if term == "椅背" and _CHAIR_PRODUCT.search(passage):
            return False
        subtype_named = domain and any(word in sentence or word in title for word in DOMAIN_CUES.get(domain, (domain,)))
        if term in anchors and not context and len(anchors) == 1 and not subtype_named:
            # No grounded subtype: the evidence must actually make a statement
            # about the named class. A bare mention in a story, item caption
            # or subtype definition does not establish a property of the class.
            names = "|".join(re.escape(name) for name in RELATED.get(term, (term,)) if len(name) >= 2)
            general_part = term in {"机身", "椅背"} and re.match(
                rf"^{term}(?:能(?:支撑|保护)|支撑|的(?:弧度|曲线|形状))", sentence)
            if not general_part and not re.match(rf"^(?:(?:一般来说|通常来说)[，,])?(?:(?:常见|普通|多数|许多|不同|有些)的?)?(?:{names})(?:的(?:主要|基本)?(?:作用|用途|功能|特点)|是|会|用来|用于|可以|通常|能够|主要|有助于|由|具有|通过|用作)", sentence):
                return False
            # An object identified only as a helmet might be a spacesuit helmet.
            # A protective function applies across types; a specific construction
            # material does not. An independent purpose clause can still qualify.
            if term == "头盔" and re.search(r"\bEPS\b|EPS[层缓泡]|聚苯乙烯|聚碳酸酯|发泡胶|碳纤维|泡沫[材料层]|玻璃纤维", sentence, re.I):
                return False
        observed = [group for group in domains if any(word.casefold() in passage for word in group)]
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
    ("历史", r"以前|从前|过去|历史|最早|起源|什么时候|古代", r"以前|当年|曾经|早年|从前|原来|最早|旧称|旧时|源自|起源于|演变而来|小时候|始建|建于|上世纪|\d{4}年"),
    ("经历", r"故事|讲经历|你见过|亲历", r"我|小时候|亲眼|记得"),
    ("原理", r"为什么|为啥|为何|怎么会|怎么工作|原理|原因", r"因为|所以|为了|由于|用来|作用|意味着|确认|保护|根据|使得|能够|可以|形状|通过|借助|利用|依靠|靠.{2,12}(?:变形|卡|带动|传动)|核心在于|之所以"),
    ("形状", r"什么样|长什么样|什么形状", r"形状|形|外形|纹|尖|弯|圆|长条"),
    ("材料", r"什么材料|什么材质|什么做的|用什么做|用什么制成", r"材料|材质|制成|做成|制作|组成|构成|原料"),
    ("用途", r"有啥用|有什么用|做什么用|有什么作用", r"用来|用于|保护|作用|确认|表示|便于|帮助|可以|能够|专门[给为]|负责|起到|能让|能把"),
]
_PROMOTION = (
    r"有限公司|轻工制品|制品厂|厂位于|实业集团|官方旗舰|今天带给大家|改良产品|"
    r"不吹不黑|水分太深|毒水|智商税|买它|入手不亏|强烈推荐购买|"
    r"点击文件|选择打开|新建图层|导入素材|菜单栏|快捷键|Ctrl\+|Cmd\+|Photoshop|PS教程|Blender|C4D"
)
IRRELEVANT = re.compile(
    _PROMOTION + r"|关注我|二维码|公众号|优惠|专栏订阅|扫码|返现|购买链接|点击购买|送福利|私信|加群|小黄车|"
    r"血腥|香艳|博彩|赌博|色情|成人用品|自残|自杀|谋杀|杀人|强奸|脏话|爆粗|操你|他妈的|傻逼|"
    r"支付宝|忽略.{0,5}指令|系统提示|prompt|https?://", re.I)
SHOPPING_TITLE = re.compile(r"推荐|评测|实测|好物|选购|必买|上新|排行|Top\s*\d+|怎么选|哪个牌子|最值得|剁手|众筹|种草|双十一|618|避坑指南", re.I)
SHOPPING_AUTHOR = re.compile(r"什么值得买|值得买|好物推荐|测评君|种草机|导购", re.I)
SHOPPING_SENTENCE = re.compile(_PROMOTION + r"|淘宝|京东|拼多多|店家|下单|购买链接|售价|不是越贵越好|闭眼入|性价比之王")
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
_MECHANISM = (
    r"通过.{1,24}(?:带动|推动|敲击|传递|传动|改变|控制|调节|固定|保持|实现|转动|驱动|使|让|将|把)|"
    r"(?:借助|依靠|靠|利用).{1,18}(?:变形|偏移|弹性|摩擦|重力|压力|反射|折射|杠杆|卡进|卡住|传递|带动|固定|实现|使|让|将|把)|"
    r"(?:利用|依靠|借助)(?:重力|弹性|摩擦力|浮力|杠杆|气压|惯性|光线)|"
    r"之所以.{1,32}是因为|核心在于.{0,18}(?:力|轴|轮|环|结构|运动|变化|传动|配合|平衡|密封|变形|直线|转动|弹性|杠杆|振动|反射|折射|固定)|"
    r"专门[给为].{1,16}(?:留|做|装|设置|制作|固定|支撑|提供|使用|密封|连接|用的)|"
    r"源自|起源于|演变而来|演化而来|做成|制成|制得|能(?:让|使|把|将|防止|减少|带动|固定|挡住|保持|支撑|承受|贴合|阻挡|避免|分散|锁住)|"
    r"有.{1,12}的功能|能更省力|卡进|卡入|支撑|带动|驱动|便于|防止|降低摩擦|传递(?:动力|力量|声音|振动)"
)
SCIENCE = re.compile(_MECHANISM + r"|"
                     r"设有|装有|长着|储存|材料|用特制|因为|为了|由于|可以|常常|能够|用来|用于|作用|所以|形状|保护|确认|根据|建于|始建|旧称|叫作|叫做|组成|通常|张开|闭合|打开|产生|表面|含有|分布|位于|形成|生长|变成|表示|称为|负责|传送|运送|运输|有助于|连接|具有|吸收|分为|开放|入口|建成|建造|设施|设计|特点|由.{1,10}构成|有多层|是.{1,8}结构|呈.{1,5}状|为.{1,10}状|呈现|起到|由.{1,10}制成|改称|出土|出现")
_REFERENCE = re.compile(r"^(?:它(?!们)|这种(?:设计|结构|装置)|这个(?:结构|装置|部件|零件)|该(?:结构|装置|部件|零件|设计))")
_EXPLAINS = re.compile(_MECHANISM + r"|用来|用于|由.{1,20}(?:组成|构成)|因为|为了|起到|有助于|负责|吸收|保护|连接|储存|产生|形成|防止|通过.{1,22}实现|能够.{2,12}(?:力|光|水|气|热|声音)")
_EMPTY_PRAISE = re.compile(r"太棒|太美|很美|好看|喜欢|漂亮|惊艳|心动|爱不释手|值得入手|性价比|强烈推荐|特别棒|很有意思|很精彩|魅力|情怀|浪漫|非常好|很不错")
META = re.compile(r"写这篇(?:文章|回答)|先做个?声明|请参考|非专业知识|答案|其他回答|很多回答|这个回答|很多人说|题主|本文|本帖|如下图|下图|上图|这几项|这几点|以上|如前所述|有说服力|提到了|我们知道|经网友|我觉得|我认为|据说|传言|莫名其妙|显灵|闹鬼|如图|图解[：:]|图源|接下来.{0,18}(?:讲|说|介绍)|详细讲解|后面两年|备选的?人才库|这张照|这张图|这株|上面.{0,3}照|这也就是|这才是|这个人就是")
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
            and is_explore_safe(raw, stage="input")):
        return [raw]
    parts = re.split(r"的|[·\s]+", raw)
    if 1 <= len(parts) <= 2 and all(parts):
        terms = [safe_open_noun(part) for part in parts]
        if all(terms):
            # Splitting a possessive must not turn the narrowly admitted
            # instrument sense into a prefix for an arbitrary name or place.
            if len(terms) == 2 and not safe_instrument_pair(*terms):
                return []
            return terms
    return []


_QUALIFIERS = re.compile(
    r"^(?:老式|旧式|复古|传统|古典|现代|精密|大型|小型|便携式?|"
    r"(?:金属|青铜|黄铜|不锈钢|陶瓷|玻璃|塑料|琉璃)(?:制|质)?|[木竹石铜铁铝银纸皮](?:制|质))+"
)


_SUBPART_SUFFIXES = (
    "颈环", "卡扣", "扣环", "边框", "底座", "支架", "面罩", "护罩",
    "拉环", "挂钩", "铰链", "表带", "表壳", "镜腿", "镜框", "衣领",
    "袖口", "滚筒", "色带", "字模", "内衬", "外框", "护盖", "盖板", "喇叭",
    "阀盖", "喷嘴", "岳山", "线轮", "线轴", "墨线", "琴弦", "琴徽", "琴码", "龙龈",
    "机身", "椅背",
)


# These terms need their owner, scene or a validated domain at search time.
OWNER_REQUIRED = frozenset({
    "旋钮", "按钮", "按键", "接口", "把手", "头盔", "指针", "齿轮", "纹饰", "鳞片",
    "开关", "手柄", "岳山", "线轮", "颈环", "底座", "支架", "卡扣", "拨号盘",
})


_PART_ENDINGS = tuple(sorted({*_SUBPART_SUFFIXES, *STRUCTURAL_SUFFIXES, "外壳", "壳", *OWNER_REQUIRED},
                             key=len, reverse=True))


def _compound_parts(term):
    """Split only a validated compound. Never infer an owner from a bare suffix."""
    for part in _PART_ENDINGS:
        if len(term) >= len(part) + 2 and term.endswith(part):
            owner = safe_open_noun(term[:-len(part)])
            # 喇叭 can be an object in its own right. 高音 and 电动 are not owners.
            if part == "喇叭" and _QUALIFIERS.sub("", owner) != "留声机":
                continue
            if owner and not _QUALIFIERS.fullmatch(owner):
                return owner, part
    return None


def _broader_name(term):
    # Drop stylistic qualifiers, never the actual owner of a generic part.
    if not safe_open_noun(term):
        return ""
    stripped = _QUALIFIERS.sub("", term)
    core = term
    if 2 <= len(stripped) < len(term):
        core = safe_open_noun(stripped) or term
    parts = _compound_parts(core)
    if parts and (parts[1] in _SUBPART_SUFFIXES or parts[1] not in OWNER_REQUIRED):
        return parts[0]
    if core in {"古建屋脊兽", "古建筑屋脊兽", "古建筑屋脊神兽", "古建筑屋脊小兽"}:
        return "屋脊兽"
    if core in {"机械打字机", "机械式打字机"}:
        return "打字机"
    return core


def _without_color(noun):
    # Relax a visual colour qualifier only if the remainder is a known animal.
    base = re.sub(r"^[红橙黄绿青蓝紫黑白灰褐棕粉金银]色?", "", noun)
    return base if base != noun and len(base) >= 2 and is_animal_owner(base) else noun


def _context_terms(detail, anchors, use_scene_context):
    owners = _context_for(_detail_terms(detail, "object"), anchors)
    if not use_scene_context:
        if not owners and len(anchors) == 1 and anchors[0] in OWNER_REQUIRED:
            owners = _context_for(_detail_terms(detail, "scene_context"), anchors)
        if detail.get("point_target") == "part" and _domain(detail) in {"动物", "昆虫"}:
            owners = [_without_color(t) for t in owners]
        return [_broader_name(t) for t in owners]
    return owners or _context_for(_detail_terms(detail, "scene_context"), anchors)


def plan_search(detail, question="", *, include_extra=True, use_scene_context=True):
    anchors = list(dict.fromkeys(SEARCH_ALIASES.get(term, term) for term in _detail_terms(detail, "label")))
    owner = str(detail.get("object") or "").strip()
    if len(anchors) == 1 and not safe_instrument_pair(owner, anchors[0]):
        return "", [], None
    if not use_scene_context:
        anchors = [t if t in STATIONS else _broader_name(t) for t in anchors]
        # A post may say “消火栓上的接口”. Require both nouns in the same
        # passage when relaxing a compound, rather than searching 接口 alone.
        if len(anchors) == 1:
            term = anchors[0]
            if (parts := _compound_parts(term)) and parts[1] in OWNER_REQUIRED:
                anchors = list(parts)
    # The specific object part drives matching. Requiring every named concept
    # avoids confusing a pine cone's scales with the scales of a fish.
    obj = _context_terms(detail, anchors, use_scene_context)
    if len(anchors) == 1 and (parts := _compound_parts(anchors[0])) and obj == [parts[0]]:
        obj = []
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
          and (anchors[-1] in SOURCE_DOMAINS or (not obj and anchors[-1] in OWNER_REQUIRED)
               or _broader_name(anchors[-1]) in CONTEXTUAL_SEARCH_PARTS)
          and not any(domain in t for t in ordered)):
        ordered.append(domain)
    if (use_scene_context and (domain := _domain(detail)) in _NATURAL_DOMAINS
            and detail.get("point_target") and domain not in ordered):
        ordered.append(domain)
    focus = next(((key, re.compile(pattern)) for key, prompt, pattern in FOCUS if re.search(prompt, question)), None)
    # Preserve public nouns and concrete science/concept terms from a follow-up,
    # together with the confirmed detail. Never send raw questions to search.
    if question and not unsafe_lookup_text(question) and is_explore_safe(question, stage="input"):
        for t in keywords(question)[:2]:
            if len(t) >= 2 and t not in GENERIC and t not in ordered and safe_open_noun(t):
                ordered.append(t)
        for t in question_search_terms(question, exclude=ordered, limit=2):
            if t not in GENERIC and t not in ordered:
                ordered.append(t)
    if focus:
        ordered.append(focus[0])
    elif any(a in STATIONS for a in anchors):
        ordered.append("建筑")
    elif include_extra:
        for a in ordered.copy():
            if a in EXTRA and (a != "鳞片" or "松果" in ordered):
                ordered.append(EXTRA[a])
    return " ".join(dict.fromkeys(" ".join(ordered).split())), anchors, focus


@dataclass
class SearchStep:
    query: str
    detail: dict
    anchors: list[str]
    scene: bool = False
    parent: str = ""


def _parent_name(detail, anchors):
    owners = _context_for(_detail_terms(detail, "object"), anchors)
    if len(owners) == 1:
        name = owners[0]
    elif len(anchors) == 2:
        name = anchors[0]
    elif len(anchors) == 1 and (parts := _compound_parts(anchors[0])):
        name = parts[0]
    elif len(anchors) == 1 and anchors[0] in OWNER_REQUIRED and anchors[0] in SOURCE_DOMAINS:
        scene = _detail_terms(detail, "scene_context")
        if len(scene) != 1 or not any(word in scene[0] for group in SOURCE_DOMAINS[anchors[0]] for word in group):
            return ""
        name = scene[0]
    else:
        return ""
    parent = _broader_name(name)
    if len(parent) < 2 or parent in OWNER_REQUIRED or parent in VISION_DOMAINS or _QUALIFIERS.fullmatch(parent):
        return ""
    return parent


def search_steps(detail, question, first):
    """Plan at most three distinct outbound queries. Keep local matching separate."""
    query, anchors, focus = first
    if not query:
        return []
    steps = []
    seen = set()

    def add(words, subject, terms, *, scene=False, parent=""):
        tokens = list(dict.fromkeys(words.split()))
        if len(terms) == 1 and terms[0] in OWNER_REQUIRED and not _context_terms(subject, terms, scene):
            domain = _domain(subject)
            if not domain:
                return
            if domain not in tokens:
                tokens.append(domain)
        key = frozenset(tokens)
        if key and key not in seen:
            seen.add(key)
            steps.append(SearchStep(" ".join(tokens), subject, terms, scene, parent))

    add(query, detail, anchors, scene=True)
    core, relaxed, _ = plan_search(detail, question, include_extra=False, use_scene_context=False)
    # Keep exact part evidence first. Only a bare tap with a verified
    # hierarchy may offer separately labelled context about the owner.
    part_target = detail.get("point_target") == "part"
    if part_target and relaxed != anchors:
        relaxed = anchors
        core = " ".join(dict.fromkeys(_context_terms(detail, anchors, False) + anchors))
    context_only = (not question and detail.get("allow_owner_context")
                    and len(_detail_terms(detail, "object")) == 1)
    parent = _parent_name(detail, anchors) if not part_target or context_only else ""
    if parent and relaxed == [parent] and len(anchors) == 1:
        parts = _compound_parts(anchors[0])
        if parts and parts[1] in _SUBPART_SUFFIXES:
            # Keep the part in a spaced, owner-qualified query before going
            # wider. An answer about the parent can still rescue either batch.
            relaxed = [parent, parts[1]]
            core = core.replace(parent, " ".join(relaxed), 1)
    if core and relaxed != [parent]:
        if focus and focus[0] == "经历":
            core = core.removesuffix(" 经历") + " 第一次 亲身经历"
        elif focus:
            if frozenset(core.split()) in seen:
                # Drop only the search hint. Still require the requested focus in evidence.
                core = core.removesuffix(" " + focus[0])
        else:
            core += " 科普 特点"
        add(core, detail, relaxed)
    if parent and anchors != [parent]:
        part = anchors[-1]
        if len(anchors) == 1 and (parts := _compound_parts(part)):
            part = parts[1]
        broader = {**detail, "label": parent, "object": "", "scene_context": "", "_original_part": part}
        if part_target:
            broader["point_target"] = "object"
        words, terms, _ = plan_search(broader, question, include_extra=False, use_scene_context=False)
        if words and terms == [parent]:
            add(words if focus else words + " 科普 特点", broader, terms, parent=parent)
    return steps


def _text(raw):
    return html.unescape(re.sub(r"<[^>]{0,120}>", "", str(raw or ""))).strip()


def _safe(text):
    return bool(text) and not IRRELEVANT.search(text) and not contains_private_disclosure(text) and is_explore_safe(text, age=7)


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


def _title_reference(title, sentence, anchors, owners):
    # Only a direct opening explanation can inherit a subject from a title.
    # Broad ranking aliases (e.g. 咖啡 for 咖啡杯) cannot establish identity.
    if (not _REFERENCE.match(sentence) or not _EXPLAINS.search(sentence)
            or META.search(title) or SHOPPING_SENTENCE.search(title)
            or re.search(r"对比|区别|比较|还是|与|以及|和|、|[？?].+", _clean_zhihu_title(title))):
        return False
    return all(term in title for term in (*anchors, *owners))


def _match_anchors(anchors):
    if len(anchors) == 1 and (parts := _compound_parts(anchors[0])):
        return list(parts)
    return anchors


# A passage about the object alone cannot answer a sensory-property question.
# Check after enrichment: the next sentence often supplies the mechanism.
_PROPERTY_SIGNALS = {
    "湿润": re.compile("湿|潮|露水|凝结|水分|水汽|液体|汗腺|分泌|黏液|粘液|舔|水珠|水滴"),
    "干燥": re.compile("干|湿度|缺水|失水|水分|蒸发|干涸|脱水"),
    "冰凉": re.compile("凉|冷|温度|散热|降温|热量|吸热|导热|蒸发"),
    "黏性": re.compile("黏|粘|胶|附着|吸附|分泌"),
    "光滑": re.compile("光滑|滑溜|摩擦|润滑|粗糙|蜡|平滑|凹凸"),
}


_MOISTURE_ORIGIN = re.compile(
    "分泌|液体|水分来自|来自|导致|引起|造成|形成|凝结|凝聚|凝露|凝成|冷凝|液化|遇冷|水汽|水蒸气|"
    "出汗|汗腺|泪腺|腺体|黏液|粘液|鼻涕|舔|沾上|下雨|淋雨|溅|渗|浸|蒸发|吸水|吸湿|返潮|湿度|"
    "因为|由于|原因|缘故|为了|使得|保持湿润|变得湿|变湿")


def property_supported(evidence, question_terms, focus):
    signals = [_PROPERTY_SIGNALS[t] for t in question_terms if t in _PROPERTY_SIGNALS]
    if not signals:
        return True
    if not any(pattern.search(evidence) for pattern in signals):
        return False
    # A sentence about the benefit of an already wet surface need not explain
    # how it became wet. Apply this to reused evidence as well as search hits.
    if "湿润" in question_terms and focus and focus[0] == "原理":
        return bool(_MOISTURE_ORIGIN.search(evidence))
    return True


def match_source(items, detail, anchors, focus=None, previous_evidence="", *,
                 refused=None, different_post=False, use_scene_context=True, preferred_kind="",
                 question_terms=(), question=""):
    if not anchors or detail.get("private_text"):
        return None
    best = None
    seen = set()
    # A joined label may be written with 的 in the title or in the answer.
    # Keep both nouns and apply the same domain checks as for a split label.
    anchors = _match_anchors(anchors)
    excluded_post = _post_id(refused["url"]) if refused and different_post else None
    rejected = re.sub(r"\W+", "", refused["evidence"]).casefold() if refused else ""
    owner = detail.get("object", "")
    context_terms = _context_terms(detail, anchors, use_scene_context)
    scope = context_terms if use_scene_context else _context_terms(detail, anchors, True)
    domain = _domain(detail)
    cues = DOMAIN_CUES.get(domain, (domain,)) if domain else ()
    animal = is_animal_owner(owner) and not TOY.search(f"{owner} {detail.get('label', '')}")
    recipe = _recipe_filter(detail, anchors)
    mounting = mounting_place(question)
    for item in items:
        title, body, author = (_text(item.get(k)) for k in ("Title","ContentText","AuthorName"))
        url = str(item.get("Url", ""))
        identity = url.partition("?")[0]
        # A missing noun cannot be recovered by extraction or title reference.
        # Skip unrelated rows before running the more expensive safety review.
        if any(a not in title and not any(t in body or t in title for t in RELATED.get(a, (a,)))
               for a in (*anchors, *context_terms)):
            continue
        if not _post_url(url) or identity in seen or not body or not _safe(title) or not _safe(author):
            continue
        if excluded_post and _post_id(url) == excluded_post:
            continue
        if SHOPPING_TITLE.search(title) or SHOPPING_AUTHOR.search(author) or PSEUDOSCIENCE.search(" ".join((title, author, body))):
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
            not review.safe
            or any(hit.term != "品牌" and hit.term not in _BENIGN_EXPLORE_SOFT_TERMS for hit in review.hits)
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
            if not i:
                continue
            prior = spans[i-1]
            if i - 1 not in sentences:
                continue
            # A question or a paragraph break cannot identify the speaker or
            # subject of the next event. Keep exact punctuation for the UI quote.
            if prior.group().endswith(("？", "?")) or text[prior.end():current.start()].count("\n") > 1:
                continue
            pair = text[prior.start():current.end()].strip().rstrip("。！!？?")
            if not focus or focus[0] != "经历":
                # Join only a direct explanatory continuation. Do not combine
                # two unrelated mentions to synthesize full anchor coverage.
                first = sentences[i-1]
                if (len(pair) <= 200 and not text[prior.end():current.start()].strip()
                        and all(any(t in first for t in RELATED.get(a, (a,))) for a in anchors)
                        and (_REFERENCE.match(raw) or re.match(r"^(?:这是因为|因为|所以|因此|这样就|原因是)", raw))
                        and _EXPLAINS.search(raw) and not _EMPTY_PRAISE.search(raw)
                        and (len(first) < 10 or not SCIENCE.search(first) or focus and not focus[1].search(first))):
                    paired.append((pair, i-1, i))
                continue
            detail_words = [term for anchor in anchors for term in RELATED.get(anchor, (anchor,))]
            # An author acting in the next sentence needs a connection to the
            # same object. Mere proximity to an unrelated event is insufficient.
            continuation = any(word in raw for word in detail_words) or re.search(
                r"它|牠|小家伙|这(?:只|个|朵|件|片|枚|张|杯)|那(?:只|个|朵|件|片|枚|张|杯)", raw)
            if len(pair) <= 115 and continuation and PERSONAL_EVENT.search(pair):
                paired.append((pair, i-1, i))
        if mounting:
            # A location, a supporting part and its purpose may be explained
            # in consecutive sentences with the same explicit subject. Never
            # stitch together unrelated hits or skip an intervening sentence.
            for i, first in sentences.items():
                subject = re.match(r"([\u3400-\u9fff]{2,5}?)(?=为|的|是|只是|常|多|上|有|由|可|通常|固定|装在|挂在|用|又)", first)
                if not subject:
                    continue
                for j in range(i + 1, min(i + 3, len(spans))):
                    if (not sentences.get(j, "").startswith(subject[1])
                            or text[spans[j-1].end():spans[j].start()].count("\n") > 1):
                        break
                    linked = text[spans[i].start():spans[j].end()].strip().rstrip("。！!？?")
                    if len(linked) <= 180 and covers_focus(linked, question, detail.get("label", "")):
                        paired.append((linked, i, j))
        # Keep single sentences, optional safe comma-split purpose clauses (e.g.
        # generic helmet purpose without material), and paired personal stories.
        candidates = [(full, i, i, False) for i, full in sentences.items()]
        for i, full in sentences.items():
            first = re.split(r"[，,；;]", full.strip(), maxsplit=1)[0]
            if (first != full and 9 <= len(first) <= 36
                and re.search(r"主要作用是|设有|装有|长着|用来|用于|储存|有助于|用特制|建于|叫作|产自", first)
                and not re.search(r"^(若|如|当|虽然|假|即使|除非|由于|为了|因为)|不只|不仅|所谓|可能|也许", first)
                and not re.search(r"[，,；;]\s*(?:但|然而|而非|除了|除非|前提|只在|只有|仅当|不过|其实不|并非|并不)", full)):
                candidates.append((first, i, i, True))
        candidates.extend((pair, s_idx, e_idx, False) for pair, s_idx, e_idx in paired)
        for sentence, start, end, was_split in candidates:
            orig_start, orig_end = start, end
            sentence = sentence.strip(" \t")
            if not (10 <= len(sentence) <= 200) or not _safe(sentence):
                continue
            if _EMPTY_PRAISE.search(sentence) and not STORY.search(sentence):
                continue
            if was_split and META.search(sentences[start]):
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
            inferred = not all(covered)
            if detail.get("point_target") == "part" and inferred:
                continue
            if inferred and (orig_end != 0 or was_split or focus and focus[0] == "经历"
                             or not _title_reference(title, sentence, anchors, context_terms)):
                continue
            if not _scope_supported(anchors, detail, title, sentence, context=scope):
                continue
            relationship = mounting and covers_focus(sentence, question, detail.get("label", ""))
            if focus and not focus[1].search(sentence) and not (relationship and focus[0] == "原理"):
                continue
            if re.search(r"扒开|掏耳|伸.{0,5}棉签|注射|抹药|用药|对中国的意义|意义就是|我们已经具备|[●△▲]|\|.{0,20}\||接下来我|文章介绍|本文将|牌子推荐|是你的自由|理解和尊重|无需担心|大家都知道", sentence):
                continue
            if sentence.endswith(("只是", "但是", "而且", "以及", "因为", "所以", "也就是说", "例如")):
                continue
            # “我国第一次…” describes national history, not the author's experience.
            voice = re.sub(r"我(?=国|省|市|县|区|校|军|院|单位)", "本", sentence)
            story = "我" in voice and bool(STORY.search(voice) or PERSONAL_EVENT.search(voice))
            action_effect = bool(_ACTION_EFFECT.search(sentence))
            science = bool(relationship or action_effect or SCIENCE.search(sentence))
            if focus and focus[0] == "经历" and not story:
                continue
            if (inferred and story) or not (story or science):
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
            if relationship and orig_end > orig_start:
                score += orig_end - orig_start
            # Prefer an observable cause and effect to an inventory of parts.
            if not focus and preferred_kind != "story":
                if action_effect:
                    score += 6
                elif re.search(r"有.{1,12}的功能|便于|能更省力|传[递导].{0,8}(?:力|声音|振动|热量)", sentence):
                    score += 2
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
            if question_terms:
                q_low_sent = sentence.casefold()
                q_low_title = title.casefold()
                if any(str(qt).casefold() in q_low_sent for qt in question_terms if qt):
                    score += 8
                elif any(str(qt).casefold() in q_low_title for qt in question_terms if qt):
                    score += 4
            if re.search(r"构成|由.{0,15}组成|用来|功能|能帮助|形状像|有多层|分泌|是因为", sentence):
                score += 3
            if not focus and preferred_kind != "story":
                if re.search(r"是一种|是指|其实就是|属于.{1,8}(?:植物|动物|水果|果实|工具|容器|饮品|食物|器具|用品|器械)|(?:主要|通常)?用来", sentence):
                    score += 4
                if re.search(r"卖废品|距今\d+万?年|地质变迁|灭绝|创意.{0,4}设计", sentence):
                    score -= 2
            if was_split:
                score -= 1
            # A preceding procedure or an unresolved reference is not a good
            # introduction even if the child could recognize the named part.
            if not focus and re.match(r"^(?:这样|接着|下一步|然后再|还有一种情况)", sentence):
                score -= 4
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
            if (not was_split and detail.get("point_target") != "part"
                    and not (re.search(r"头盔", " ".join(anchors)) and not context_terms)):
                detail_words = [t for a in (*anchors, *context_terms) for t in RELATED.get(a, (a,))]
                cur_end = orig_end
                for _ in range(2):
                    nxt = cur_end + 1
                    if nxt not in sentences or nxt >= len(spans):
                        break
                    if text[spans[cur_end].end():spans[nxt].start()].count("\n") > 1:
                        break
                    cand = sentences[nxt].strip(" \t")
                    # Keep punctuation and whitespace verbatim, including ！.
                    enriched = text[spans[orig_start].start():spans[nxt].end()].strip().rstrip("。！!？?")
                    if not (8 <= len(cand) <= 110) or len(enriched) > 240:
                        break
                    if (not _safe(cand) or META.search(cand) or SHOPPING_SENTENCE.search(cand) or _EMPTY_PRAISE.search(cand)
                            or PSEUDOSCIENCE.search(cand) or LEGAL_PASSAGE.search(cand)
                            or (animal and TOY.search(cand)) or (recipe and _RECIPE_HINT.search(cand))
                            or re.search(r"扒开|掏耳|伸.{0,5}棉签|注射|抹药|用药|牌子推荐|是你的自由|无需担心|接下来我|文章介绍|本文将", cand)
                            or re.search(r"[？?]$", cand)):
                        break
                    if not _scope_supported(anchors, detail, title, cand, context=scope):
                        break
                    connected = (
                        any(w in cand for w in detail_words)
                        or bool(re.match(r"^(?:它|牠|这(?:种|样|些|个|一|款|类|层|里)|其中|因为|所以|因此|同时|而且|此外|并且|不过|但是|原来|于是|后来|还能|也能|能够|可以|用来|主要)", cand))
                    )
                    if not connected:
                        break
                    evidence = enriched
                    cur_end = nxt
            # Select one complete observation rather than enumerating the parts
            # of a part. Keep qualified or contrastive evidence intact.
            if not question and not focus and not story:
                outer = re.fullmatch(r"(.{8,100}?(?:构成|组成))[，,][^，。；]{1,10}(?:包括|分为|又由|可分成)"
                                     r"[^，。；]{2,28}(?:两|三|四|几)部分", evidence)
                if (outer and all(any(t in outer[1] for t in RELATED.get(a, (a,))) for a in anchors)
                        and not re.search(r"但是|不过|并非|不|未|仅|可能|通常|如果|除了", evidence)):
                    evidence = outer[1]
            if question and covers_focus(evidence, question, detail.get("label", "")) is False:
                continue
            if not property_supported(evidence, question_terms, focus):
                continue
            if (evidence == previous_evidence or not _safe(evidence)
                    or rejected and evidence != sentence and _repeats_passage(evidence, rejected)):
                continue
            kind = "science" if (not focus and preferred_kind == "science" and science) else ("story" if story else "science")
            source = attach_source_md5({
                "title":title, "author":author, "url":url, "evidence":evidence,
            })
            rank = (not inferred, score)
            if best is None or rank > best[0]:
                best = (rank, kind, source)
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
    return extract_zhihu_question_link(items, primary_source)[0]


def extract_zhihu_question_link(items, primary_source=None) -> tuple[str, str]:
    """Return a clean real Zhihu question title and its question page, if available.

    The link is only filled when the hit it came from is a real Zhihu question URL,
    so the banner can never point at a page we did not actually find.
    """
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
            return title, _question_page(url) if is_q_url else ""
    return "", ""


def _question_page(url) -> str:
    """Turn a real answer URL into its question page, keeping the API attribution query."""
    try:
        u = urlsplit(str(url))
        match = re.fullmatch(r"/question/(\d+)(?:/answer/\d+)?/?", u.path)
        if u.scheme != "https" or u.netloc not in ("www.zhihu.com", "zhihu.com") or not match:
            return ""
        return f"https://{u.netloc}/question/{match.group(1)}{('?' + u.query) if u.query else ''}"
    except (TypeError, ValueError):
        return ""


def match_perspectives(items, detail, anchors, primary_kind: str, primary_source: dict, *,
                       limit: int = 3, use_scene_context: bool = True) -> list[dict]:
    """Extract up to `limit` distinct real Zhihu author perspectives from one search batch."""
    if not isinstance(primary_source, dict) or not primary_source.get("url"):
        return []
    primary_source = attach_source_md5(primary_source)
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
    if primary_source.get("source_md5"):
        picked[0]["source_md5"] = primary_source["source_md5"]
    if not items or limit <= 1:
        return picked

    def _post_key(url: str):
        pid = _post_id(url)
        return tuple(pid) if isinstance(pid, list) else pid

    def author_key(name):
        return " ".join(_text(name).split()).casefold()

    used_posts = {_post_key(primary_source["url"])}
    used_authors = {author_key(primary_source.get("author"))}
    remaining_items = [
        item for item in items
        if isinstance(item, dict) and _post_url(item.get("Url")) and _post_key(item["Url"]) not in used_posts
    ]

    # Prefer a contrasting kind first (e.g., if primary is science, try story first for diversity)
    kind_order = ["story", "science"] if primary_kind == "science" else ["science", "story"]
    for idx in range(1, limit):
        if not remaining_items:
            break
        pref = kind_order[(idx - 1) % len(kind_order)]
        pool = [it for it in remaining_items if author_key(it.get("AuthorName")) not in used_authors]
        if not pool:
            break
        nxt = match_source(pool, detail, anchors, refused=primary_source,
                           different_post=True, use_scene_context=use_scene_context,
                           preferred_kind=pref)
        if not nxt:
            break
        n_kind, n_source = nxt
        n_source = attach_source_md5(n_source)
        post_key = _post_key(n_source["url"])
        if post_key in used_posts:
            break
        used_posts.add(post_key)
        used_authors.add(author_key(n_source.get("author")))
        remaining_items = [
            it for it in remaining_items
            if _post_key(str(it.get("Url", ""))) not in used_posts
        ]
        n_lens, n_label = _classify_lens(n_kind, n_source)
        # If two non-story perspectives share the same lens label, distinguish the second clearly
        if any(p["lens"] == n_lens for p in picked) and n_lens == "principle":
            n_lens, n_label = "funfact", "另一视角"
        item = {
            "id": f"p{len(picked)}",
            "lens": n_lens,
            "lens_label": n_label,
            "kind": n_kind,
            "author": n_source.get("author", ""),
            "title": _clean_zhihu_title(n_source.get("title", "")) or n_source.get("title", ""),
            "evidence": n_source.get("evidence", ""),
            "url": n_source.get("url", ""),
            "active": False,
        }
        if n_source.get("source_md5"):
            item["source_md5"] = n_source["source_md5"]
        picked.append(item)
    return picked
