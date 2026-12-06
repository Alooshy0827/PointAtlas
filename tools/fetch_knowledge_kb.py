"""构建本地儿童知识库：古诗、蒙学、童谣、百科常识、绘本正文索引。

数据来源：
  chinese-poetry/chinese-poetry（MIT/公共领域整理）
    - 蒙学：千家诗、唐诗三百首、三字经、千字文、百家姓、弟子规、声律启蒙
    - 诗经、楚辞、论语
    - 宋词（全量，简体）
    - 全唐诗（可选 --full-tang，繁体原文）
  童谣：传统公版童谣，内置
  百科：儿童向常识问答，内置（人工整理）
  绘本正文：只做导入，不抓取；见 data/kb/stories/README.md

输出：
  data/kb/poems.jsonl     诗文
  data/kb/rhymes.jsonl    童谣
  data/kb/facts.jsonl     百科常识
  data/kb/stories.jsonl   用户自备绘本正文索引
  data/kb/meta.json       统计

用法：
  python -m tools.fetch_knowledge_kb
  python -m tools.fetch_knowledge_kb --full-tang
"""

from __future__ import annotations

import argparse
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "kb"
RAW = OUT / "raw"
BASE = ("https://raw.githubusercontent.com/chinese-poetry/chinese-poetry/"
        "master/")
UA = {"User-Agent": "PointAtlas-KB/0.1"}

# 文件名 -> (分类, 朝代, 适读年龄, 是否繁体)
MENGXUE = {
    "qianjiashi.json": ("千家诗", "宋", "6-9", True),
    "tangshisanbaishou.json": ("唐诗三百首", "唐", "6-9", True),
    "sanzijing-new.json": ("三字经", "宋", "6-9", True),
    "qianziwen.json": ("千字文", "南朝", "6-9", True),
    "baijiaxing.json": ("百家姓", "宋", "6-9", True),
    "dizigui.json": ("弟子规", "清", "6-9", True),
    "shenglvqimeng.json": ("声律启蒙", "清", "6-9", True),
}
SINGLE = {
    "诗经/shijing.json": ("诗经", "先秦", "9-12", False),
    "楚辞/chuci.json": ("楚辞", "先秦", "12-15", False),
    "论语/lunyu.json": ("论语", "先秦", "9-12", False),
}
# 繁简单字表（OpenCC，Apache-2.0）：把唐诗三百首/千家诗的繁体标题和正文转成简体
T2S_URL = ("https://raw.githubusercontent.com/BYVoid/OpenCC/master/"
           "data/dictionary/TSCharacters.txt")


def log(msg: str) -> None:
    print(msg, flush=True)


def _download(rel: str, retries: int = 3) -> object | None:
    """下载并缓存 JSON；失败返回 None，不阻塞其他文件。"""
    local = RAW / rel.replace("/", "__")
    if local.exists() and local.stat().st_size > 200:
        try:
            return json.loads(local.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            local.unlink(missing_ok=True)
    url = BASE + requests.utils.quote(rel, safe="/")
    for i in range(retries):
        try:
            r = requests.get(url, headers=UA, timeout=40)
            r.raise_for_status()
            data = r.json()
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return data
        except Exception as exc:  # noqa: BLE001
            if i == retries - 1:
                log(f"  ! {rel}: {str(exc)[:90]}")
            time.sleep(1.2 * (i + 1))
    return None


def _paras(texts) -> list[str]:
    out = []
    for t in texts or []:
        if isinstance(t, str):
            s = t.strip()
            if s:
                out.append(s)
    return out


def _walk(obj, ctx: dict, sink: list[dict]) -> None:
    """兼容仓库里几种不同的诗词 JSON 结构。"""
    if isinstance(obj, list):
        for item in obj:
            _walk(item, ctx, sink)
        return
    if not isinstance(obj, dict):
        return

    title = str(obj.get("title") or obj.get("chapter") or obj.get("rhythmic")
                or ctx.get("title") or "").strip()
    author = str(obj.get("author") or obj.get("chapter_author") or ctx.get("author") or "").strip()
    paras = _paras(obj.get("paragraphs"))
    if paras:
        sink.append({
            "title": title or ctx.get("title", ""),
            "author": author,
            "paragraphs": paras,
        })
        return
    content = obj.get("content")
    # 诗经/楚辞：content 直接是字符串列表
    if isinstance(content, list) and content and all(isinstance(x, str) for x in content):
        lines = _paras(content)
        if lines:
            sink.append({
                "title": title or ctx.get("title", ""),
                "author": author,
                "paragraphs": lines,
            })
        return
    # 千家诗/楚辞：content 里再嵌一层
    if isinstance(content, list):
        child_ctx = dict(ctx)
        if obj.get("title"):
            child_ctx["title"] = str(obj["title"])
        if obj.get("author"):
            child_ctx["author"] = str(obj["author"])
        _walk(content, child_ctx, sink)


def _books_from(obj, title: str, author: str, category: str,
                dynasty: str, age_band: str, traditional: bool,
                source: str) -> list[dict]:
    sink: list[dict] = []
    _walk(obj, {"title": title, "author": author}, sink)
    books = []
    for i, item in enumerate(sink):
        text = item["paragraphs"]
        if not text or sum(len(x) for x in text) < 6:
            continue
        books.append({
            "id": f"poem:{source}:{i}",
            "kind": "poem",
            "category": category,
            "title": item["title"] or f"{category}·{i + 1}",
            "author": item["author"],
            "dynasty": dynasty,
            "text": text,
            "age_band": age_band,
            "script": "traditional" if traditional else "simplified",
            "source": "chinese-poetry",
        })
    return books


def fetch_poems(full_tang: bool = False) -> list[dict]:
    books: list[dict] = []
    jobs: list[tuple[str, str, str, str, str, bool]] = []
    for name, (cat, dyn, age, trad) in MENGXUE.items():
        jobs.append((f"蒙学/{name}", cat, "", dyn, age, trad))
    for rel, (cat, dyn, age, trad) in SINGLE.items():
        jobs.append((rel, cat, "", dyn, age, trad))
    if full_tang:
        for i in range(58):
            jobs.append((f"全唐诗/poet.tang.{i}.json", "全唐诗", "唐", "12-15", True))

    def one(job):
        rel, cat, author, dyn, age, trad = job
        data = _download(rel)
        if data is None:
            return []
        return _books_from(data, cat, author, cat, dyn, age, trad, rel)

    with ThreadPoolExecutor(max_workers=6) as pool:
        for got in pool.map(one, jobs):
            books.extend(got)
    log(f"  诗文 {len(books)} 条（含蒙学/诗经/楚辞/论语）")

    # 宋词：22 个分片，文件名步长 1000（ci.song.0 / 1000 / ... / 21000），简体
    def one_ci(i):
        rel = f"宋词/ci.song.{i * 1000}.json"
        data = _download(rel)
        if data is None:
            return []
        return _books_from(data, "宋词", "", "宋词", "宋", "9-12", False, rel)

    with ThreadPoolExecutor(max_workers=6) as pool:
        for got in pool.map(one_ci, range(22)):
            books.extend(got)
    log(f"  含宋词共 {len(books)} 条")
    return books


# --------------------------------------------------------------------------- #
# 童谣（传统公版）
# --------------------------------------------------------------------------- #

RHYMES = [
    ("小老鼠上灯台", ["小老鼠，上灯台，偷油吃，下不来。", "喵喵喵，猫来了，叽里咕噜滚下来。"], ["动物", "押韵"]),
    ("摇啊摇", ["摇啊摇，摇啊摇，摇到外婆桥。", "外婆叫我好宝宝，糖一包，果一包，", "少吃滋味多，多吃滋味少。"], ["哄睡", "亲情"]),
    ("小白兔", ["小白兔，白又白，两只耳朵竖起来。", "爱吃萝卜和青菜，蹦蹦跳跳真可爱。"], ["动物"]),
    ("拔萝卜", ["拔萝卜，拔萝卜，嘿哟嘿哟拔萝卜。", "嘿哟嘿哟拔不动，老太婆，快快来，快来帮我们拔萝卜。"], ["合作", "动物"]),
    ("小兔子乖乖", ["小兔子乖乖，把门儿开开。", "快点儿开开，我要进来。", "不开不开我不开，妈妈没回来，谁来也不开。"], ["安全", "动物"]),
    ("两只老虎", ["两只老虎，两只老虎，跑得快，跑得快。", "一只没有耳朵，一只没有尾巴，真奇怪，真奇怪。"], ["动物", "节奏"]),
    ("一闪一闪亮晶晶", ["一闪一闪亮晶晶，满天都是小星星。", "挂在天上放光明，好像许多小眼睛。"], ["星星", "哄睡"]),
    ("找朋友", ["找呀找呀找朋友，找到一个好朋友。", "敬个礼，握握手，你是我的好朋友。"], ["社交"]),
    ("丢手绢", ["丢手绢，丢手绢，轻轻地放在小朋友的后面。", "大家不要告诉他，快点快点捉住他。"], ["游戏", "社交"]),
    ("数鸭子", ["门前大桥下，游过一群鸭。", "快来快来数一数，二四六七八。"], ["数字", "动物"]),
    ("小燕子", ["小燕子，穿花衣，年年春天来这里。", "我问燕子你为啥来，燕子说，这里的春天最美丽。"], ["春天", "动物"]),
    ("一二三四五", ["一二三四五，上山打老虎。", "老虎没打着，打到小松鼠。", "松鼠有几只，让我数一数。"], ["数字", "动物"]),
    ("排排坐", ["排排坐，吃果果，你一个，我一个，", "妹妹睡了留一个。"], ["分享", "生活习惯"]),
    ("拉大锯", ["拉大锯，扯大锯，姥姥家，唱大戏。", "接闺女，请女婿，小外孙子也要去。"], ["亲情", "节奏"]),
    ("虫虫飞", ["虫虫飞，虫虫飞，飞到南山喝露水。", "露水喝饱了，回头就跑了。"], ["动物", "哄睡"]),
    ("点点虫", ["点点虫，虫会飞；点点鸡，鸡会啼；", "点点狗，狗会叫；点点猫，猫会跳。"], ["动物", "互动"]),
    ("金钩钩", ["金钩钩，银钩钩，说话要算数，", "请你伸出小手手，拉钩上吊，一百年不许变。"], ["约定", "社交"]),
    ("城门城门几丈高", ["城门城门几丈高？三十六丈高。", "骑白马，带把刀，走进城门瞧一瞧。"], ["游戏", "节奏"]),
    ("炒萝卜", ["炒萝卜，炒萝卜，切切切；", "包饺子，包饺子，捏捏捏；", "好好好，宝宝乖。"], ["生活", "互动"]),
    ("小皮球", ["小皮球，香蕉梨，马兰开花二十一。", "二五六，二五七，二八二九三十一。"], ["数字", "游戏"]),
    ("大头大头", ["大头大头，下雨不愁。", "人家有伞，我有大头。"], ["幽默", "天气"]),
    ("你拍一我拍一", ["你拍一，我拍一，一个小孩坐飞机。", "你拍二，我拍二，两个小孩丢手绢。"], ["数字", "游戏"]),
    ("月光光", ["月光光，照地堂。", "年卅晚，摘槟榔。", "槟榔香，摘子姜。"], ["月亮", "方言"]),
    ("月亮粑粑", ["月亮粑粑，跟我走，我到南边去喝酒。", "你喝酒，我吃肉，咱俩做个好朋友。"], ["月亮", "方言"]),
    ("小小子儿", ["小小子儿，坐门墩儿，哭着喊着要媳妇儿。", "要媳妇儿，做什么？点灯说话儿，吹灯作伴儿。"], ["幽默", "亲情"]),
    ("唐僧骑马", ["唐僧骑马咚那个咚，后面跟着个孙悟空。", "孙悟空，跑得快，后面跟着个猪八戒。"], ["故事", "节奏"]),
    ("三轮车", ["三轮车，跑得快，上面坐个老太太。", "要五毛，给一块，你说奇怪不奇怪。"], ["幽默", "数字"]),
    ("数字歌", ["一二三，爬上山；四五六，翻跟头；", "七八九，拍皮球；伸出两只手，十个手指头。"], ["数字", "互动"]),
    ("春天到", ["春天到，春天到，花儿开，鸟儿叫。", "小草偷偷探出头，柳树姐姐弯弯腰。"], ["春天", "自然"]),
    ("小雨点", ["小雨点，沙沙沙，落在花园里，花儿乐得张嘴巴。", "落在池塘里，鱼儿乐得摇尾巴。"], ["天气", "自然"]),
]


def build_rhymes() -> list[dict]:
    out = []
    for i, (title, lines, tags) in enumerate(RHYMES):
        out.append({
            "id": f"rhyme:{i}",
            "kind": "rhyme",
            "title": title,
            "text": lines,
            "tags": tags,
            "age_band": "3-6",
            "source": "traditional",
        })
    return out


# --------------------------------------------------------------------------- #
# 百科常识（儿童向，人工整理）
# --------------------------------------------------------------------------- #

FACTS = [
    # 动物
    ("为什么长颈鹿的脖子那么长？", "长颈鹿的脖子很长，可以吃到高处的树叶。它的脖子和人的一样，只有七块骨头，只是每块特别长。", ["动物", "长颈鹿"]),
    ("大象的鼻子有什么用？", "大象的鼻子可以闻气味、喝水、洗澡，还能卷起东西，就像一只灵巧的手。", ["动物", "大象"]),
    ("蜜蜂为什么会采蜜？", "蜜蜂采花蜜当食物，酿成蜂蜜储存在蜂巢里，冬天就有东西吃了。采蜜时它还帮花儿传播花粉。", ["动物", "蜜蜂", "植物"]),
    ("蚂蚁为什么排队走？", "蚂蚁会留下气味做的路标，后面的蚂蚁闻着气味走，就排成了一条队。", ["动物", "蚂蚁"]),
    ("青蛙小时候是什么样子？", "青蛙小时候叫蝌蚪，生活在水里，有尾巴；长大后长出四条腿，尾巴消失，就能跳到岸上了。", ["动物", "青蛙", "成长"]),
    ("小鸟为什么会飞？", "鸟有翅膀，骨头又轻又空，还有发达的胸肌，扇动翅膀就能飞起来。", ["动物", "鸟"]),
    ("鱼在水里怎么呼吸？", "鱼用鳃呼吸。水流过鳃，水里的氧气就被鱼吸收，再吐出二氧化碳。", ["动物", "鱼"]),
    ("熊猫为什么爱吃竹子？", "熊猫的祖先是吃肉的，后来慢慢变成主要吃竹子。它的牙齿和爪子很适合抓握竹子。", ["动物", "熊猫"]),
    ("猫为什么白天睡觉晚上精神？", "猫天生是黄昏和夜间活动的动物，眼睛在暗处也能看清，所以白天爱睡觉。", ["动物", "猫"]),
    ("狗为什么爱摇尾巴？", "狗摇尾巴大多表示开心、想和你玩。尾巴摇得越快，通常越兴奋。", ["动物", "狗"]),
    # 植物
    ("植物为什么要晒太阳？", "植物用阳光、水和空气做食物，这个过程叫光合作用。没有阳光，叶子就会发黄。", ["植物", "光"]),
    ("花为什么有香味？", "花香是为了吸引蜜蜂和蝴蝶来帮忙传粉，让植物能结出种子。", ["植物", "花"]),
    ("种子是怎么发芽的？", "种子喝到水、感到温暖、呼吸到空气，就会慢慢长出小芽，先长根再长叶。", ["植物", "种子", "成长"]),
    ("树叶为什么会变黄？", "秋天日照变短、天气变冷，叶子里的绿色素慢慢减少，黄色和橙色的色素就显现出来了。", ["植物", "秋天"]),
    ("仙人掌为什么不怕旱？", "仙人掌把水存在胖胖的身体里，叶子变成刺，水分不容易跑掉，所以能在沙漠里活。", ["植物", "仙人掌"]),
    ("蒲公英的种子怎么飞？", "蒲公英的种子带着小降落伞，风一吹就飘到远处，找到新地方发芽。", ["植物", "蒲公英", "风"]),
    # 自然
    ("天空为什么是蓝色的？", "阳光里有各种颜色，空气把蓝光散射得最多，所以我们抬头看到的是蓝色。", ["自然", "天空", "光"]),
    ("彩虹是怎么来的？", "雨后空气里有许多小水珠，阳光穿过水珠时被分成七种颜色，就出现了彩虹。", ["自然", "彩虹", "天气"]),
    ("为什么会打雷？", "云里的冰晶和雨滴互相碰撞，产生电。电一下子放出来就是闪电，空气被震响就是雷声。", ["自然", "天气", "雷"]),
    ("雪是怎么形成的？", "天气很冷时，云里的水汽直接变成小冰晶，冰晶越长越大，落下来就是雪花。", ["自然", "雪", "天气"]),
    ("月亮为什么会变形状？", "月亮自己不发光，我们看到的是被太阳照亮的部分。月亮绕地球转，亮的部分就时多时少。", ["自然", "月亮"]),
    ("太阳有多远？", "太阳离地球大约一亿五千万公里。阳光跑到地球要八分多钟。", ["自然", "太阳", "宇宙"]),
    ("地球为什么会有白天和黑夜？", "地球一直在自转。转到太阳照到的一面就是白天，背对太阳的一面就是黑夜。", ["自然", "地球", "昼夜"]),
    ("风是从哪里来的？", "空气有冷有热。热空气轻会上升，冷空气重会流过来补充，流动的空气就是风。", ["自然", "风"]),
    ("海水为什么是咸的？", "雨水把岩石和泥土里的盐分冲进河里，河水流进大海，盐就留在了海里。", ["自然", "海洋"]),
    ("火山为什么会喷发？", "地球深处有很热的岩浆。压力太大时，岩浆从地壳的裂缝冲出来，就是火山喷发。", ["自然", "火山", "地球"]),
    ("地震是怎么发生的？", "地球的表面由许多大板块拼成。板块慢慢移动、挤压，突然错动时就会地震。", ["自然", "地震", "安全"]),
    # 人体
    ("人为什么会打喷嚏？", "鼻子里进了灰尘或花粉，身体想把它赶出去，就会用力喷气，这就是喷嚏。", ["人体", "鼻子"]),
    ("心脏是做什么的？", "心脏像一台小水泵，不停地把血液送到全身，带去氧气和营养。", ["人体", "心脏"]),
    ("人为什么要睡觉？", "睡觉时身体和大脑都在休息、整理白天学到的东西。小朋友睡够了才能长高。", ["人体", "睡眠"]),
    ("眼泪有什么用？", "眼泪能滋润眼睛、冲走灰尘；难过或开心时，眼泪也会自己跑出来。", ["人体", "眼睛", "情绪"]),
    ("为什么要刷牙？", "牙齿上会粘食物残渣，细菌吃了会产酸，把牙蛀坏。刷牙能把它们刷掉。", ["人体", "牙齿", "卫生"]),
    ("人为什么会出汗？", "天热或运动时，汗从皮肤里出来，蒸发时带走热量，身体就凉快了。", ["人体", "皮肤"]),
    ("头发为什么会长长？", "头皮里的毛囊一直在制造新的头发，旧头发被慢慢顶出去，所以就变长了。", ["人体", "头发"]),
    ("为什么会打嗝？", "吃得太快或吸进冷空气，横膈膜突然抽动，声门快速关闭，就发出“嗝”的声音。", ["人体", "消化"]),
    # 安全
    ("为什么不能摸插座？", "插座里有电，电会通过身体，可能让人受伤。手湿的时候更不能碰。", ["安全", "电"]),
    ("过马路要看什么？", "先看左边，再看右边，等绿灯亮了，走斑马线，还要牵着大人的手。", ["安全", "交通"]),
    ("为什么不能跟陌生人走？", "不认识的人说要带你走、给你东西，都要先问爸爸妈妈。安全比礼貌更重要。", ["安全", "陌生人"]),
    ("着火了自己能救火吗？", "小朋友不要救火。要马上离开，大声喊大人，打 119，用湿毛巾捂住口鼻弯腰走。", ["安全", "火"]),
    ("为什么不能把东西放进嘴里？", "小零件、珠子、药片放进嘴里可能卡住气管，非常危险。吃东西也要坐好慢慢嚼。", ["安全", "异物"]),
    ("烫的东西怎么拿？", "先用手指背轻轻靠近试温度，烫就用厚布垫着，或者请大人帮忙。", ["安全", "烫伤"]),
    ("为什么不能在河边玩？", "水边很滑，水又深，脚下一滑就会掉下去。玩水一定要有大人陪着。", ["安全", "水"]),
    ("走丢了怎么办？", "站在原地不乱跑，找穿制服的工作人员或带孩子的家长，说出爸爸妈妈的电话。", ["安全", "走失"]),
    ("为什么骑车要戴头盔？", "头盔能在摔倒时保护脑袋，减少受伤。扣好带子才算戴好。", ["安全", "头盔"]),
    ("打雷时能躲在大树下吗？", "不能。大树容易被雷打到。要进屋子，或者蹲下、双脚并拢、降低身体。", ["安全", "雷"]),
    # 宇宙
    ("星星为什么会眨眼？", "星光穿过地球的空气时被扰动，看起来就一闪一闪的，其实星星一直在发光。", ["宇宙", "星星"]),
    ("地球是圆的，为什么我们感觉是平的？", "地球太大了，我们只看到很小的一块，所以感觉是平的。站得越高，越能看出弯曲。", ["宇宙", "地球"]),
    ("宇航员在太空怎么吃饭？", "太空里没有重力，食物会飘起来。宇航员吃袋装或罐装食物，喝水要用吸管。", ["宇宙", "宇航员"]),
    ("为什么会有四季？", "地球绕太阳转的时候是斜着身的，不同季节阳光照的角度不同，就分出春夏秋冬。", ["自然", "四季"]),
    ("流星是什么？", "太空里的小石块冲进地球大气层，摩擦发热烧起来，就划出一道亮光，叫流星。", ["宇宙", "流星"]),
    ("月球上为什么没有声音？", "声音要靠空气传播。月球上没有空气，所以即使说话也听不见。", ["宇宙", "月球", "声音"]),
    # 生活与科学
    ("为什么冰会浮在水面上？", "水结冰后体积变大、变轻，所以冰块能浮在水面上。", ["科学", "水", "冰"]),
    ("影子是怎么来的？", "光走直线，被东西挡住的地方照不到光，就留下黑黑的影子。", ["科学", "光", "影子"]),
    ("磁铁为什么能吸铁？", "磁铁周围有看不见的磁场，能把铁做的东西吸过来。", ["科学", "磁铁"]),
    ("为什么船能浮在水上？", "船里面是空的，整体比同体积的水轻，水的浮力就能把船托住。", ["科学", "浮力", "船"]),
    ("肥皂为什么能洗掉油？", "肥皂一头喜欢水、一头喜欢油，能把油污包起来，跟着水冲走。", ["科学", "生活"]),
    ("为什么会有回声？", "声音碰到墙壁或山崖会反弹回来，再被耳朵听到，就是回声。", ["科学", "声音"]),
]


def build_facts() -> list[dict]:
    out = []
    for i, (q, a, tags) in enumerate(FACTS):
        out.append({
            "id": f"fact:{i}",
            "kind": "fact",
            "question": q,
            "text": [a],
            "tags": tags,
            "age_band": "6-9",
            "source": "curated",
        })
    return out


# --------------------------------------------------------------------------- #
# 绘本正文索引（用户自备）
# --------------------------------------------------------------------------- #

STORY_README = """# 绘本正文目录（用户自备）

这里只导入你**自己拥有纸质书**的正文，不抓取网络上的绘本内容。

格式：每本书一个 `.txt`，UTF-8 编码：

```
# 书名
作者：XXX
适读年龄：3-6

## 第 1 页
这一页的正文……

## 第 2 页
这一页的正文……
```

放好后运行：

    python -m tools.fetch_knowledge_kb

脚本会扫描本目录，生成 `data/kb/stories.jsonl` 索引，供问答和讲读优先使用。
"""


def scan_stories() -> list[dict]:
    story_dir = OUT / "stories"
    story_dir.mkdir(parents=True, exist_ok=True)
    (story_dir / "README.md").write_text(STORY_README, encoding="utf-8")
    out: list[dict] = []
    for path in sorted(story_dir.glob("*.txt")):
        raw = path.read_text(encoding="utf-8", errors="ignore")
        title = path.stem
        author = ""
        age = ""
        pages: list[dict] = []
        cur: dict | None = None
        for line in raw.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("# "):
                title = s[2:].strip()
            elif s.startswith("作者"):
                author = re.sub(r"^作者[:：]\s*", "", s)
            elif s.startswith("适读年龄"):
                age = re.sub(r"^适读年龄[:：]\s*", "", s)
            elif s.startswith("## "):
                cur = {"page": s[3:].strip(), "text": []}
                pages.append(cur)
            elif cur is not None:
                cur["text"].append(s)
        if pages:
            out.append({
                "id": f"story:{path.stem}",
                "kind": "story",
                "title": title,
                "author": author,
                "age_band": age,
                "pages": [{"page": p["page"], "text": "\n".join(p["text"])}
                          for p in pages],
                "source": "user",
            })
    return out


# --------------------------------------------------------------------------- #

def _download_t2s() -> None:
    local = RAW / "t2s.txt"
    if local.exists() and local.stat().st_size > 1000:
        return
    try:
        r = requests.get(T2S_URL, headers=UA, timeout=40)
        r.raise_for_status()
        local.write_text(r.text, encoding="utf-8")
        log("  繁简单字表已下载")
    except Exception as exc:  # noqa: BLE001
        log(f"  ! 繁简表下载失败（可用原文继续）：{str(exc)[:80]}")


def _write(name: str, rows: list[dict]) -> None:
    path = OUT / name
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    log(f"  -> {path.name} {len(rows)} 条 ({path.stat().st_size / 1e6:.1f} MB)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="构建本地儿童知识库")
    ap.add_argument("--full-tang", action="store_true", help="追加全唐诗（繁体，5.7 万首）")
    args = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    RAW.mkdir(parents=True, exist_ok=True)
    _download_t2s()

    log("[poems] 古诗/蒙学 ...")
    poems = fetch_poems(args.full_tang)
    log("[rhymes] 童谣 ...")
    rhymes = build_rhymes()
    log("[facts] 百科常识 ...")
    facts = build_facts()
    log("[stories] 绘本正文 ...")
    stories = scan_stories()

    _write("poems.jsonl", poems)
    _write("rhymes.jsonl", rhymes)
    _write("facts.jsonl", facts)
    _write("stories.jsonl", stories)

    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "counts": {
            "poems": len(poems),
            "rhymes": len(rhymes),
            "facts": len(facts),
            "stories": len(stories),
        },
        "notes": "诗文来自 chinese-poetry（整理自公共领域）；童谣/百科为内置公版内容；绘本正文仅导入用户自备文本。",
    }
    (OUT / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    log(f"总计 {sum(meta['counts'].values())} 条 -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
