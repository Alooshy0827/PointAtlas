"""VLM 内容理解 + 故事生成 + 安全审查

页理解按清晰度门控：清晰帧优先 Qwen2.5-VL-7B，低清晰度回退 3B；
本地不可用时回落到 DeepSeek；其余文本能力仍走 DeepSeek/本地 LLM。
"""
import base64
import json
import re
import tempfile

import httpx
from pathlib import Path

from backend.config import (
    DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL,
    DEEPSEEK_VLM_MODEL, DEEPSEEK_LLM_MODEL,
    OLLAMA_BASE_URL, OLLAMA_VLM_MODEL, OLLAMA_TOUCH_VLM_MODEL,
    OLLAMA_PREFERRED_VLM_MODEL, OLLAMA_TOUCH_FALLBACK_MODEL,
    VLM_7B_SHARP_MIN,
    VLM_LOCAL_ENABLED, VLM_TIMEOUT_S, VLM_CLOUD_QUALITY_RETRY,
    OLLAMA_LLM_MODEL, LLM_LOCAL_ENABLED, LLM_TIMEOUT_S, OLLAMA_KEEP_ALIVE,
    VLM_BOX_MIN_AREA, VLM_BOX_MAX_AREA, VLM_TEXT_COVER_MAX, VLM_OCR_CHECK_AREA,
)
from backend import resource
from backend.agents import content_safety

# 纯解析/几何工具已拆到 vlm_story_parse.py（2026-11-14）；门面再导出，
# tests 与 orchestrator 对 vlm_story.<helper> 的引用与 patch 路径不变。
from backend.agents.vlm_story_parse import (  # noqa: E402,F401
    _TEXT_LIKE_NAMES, _encode_image, _parse_json_loose, _salvage,
    _image_size, _text_line_rects, _text_cover, _iou, _filter_objects,
    _background_only, _caption_from, _normalize_vlm_result,
    limit_story, _parse_story_bundle, _json_from_text,
)

def image_sharpness(image) -> float:
    """Laplacian 方差：与投影端现有模糊帧口径一致，0 表示无效图/低细节。"""
    # Keep text-only safety_review available in the standalone exploration app.
    import cv2
    import numpy as np

    if image is None or getattr(image, "size", 0) == 0:
        return 0.0
    arr = np.asarray(image)
    if arr.ndim == 3:
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    else:
        gray = arr
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def choose_vlm_model(image, preferred: str, fallback: str) -> tuple[str, float, str]:
    """清晰帧走优先模型；低于 `VLM_7B_SHARP_MIN` 回退轻量兜底模型。

    阈值为 0 时关闭门控，避免无法读帧时被误判到兜底模型。
    """
    sharpness = image_sharpness(image)
    if VLM_7B_SHARP_MIN > 0 and sharpness < VLM_7B_SHARP_MIN:
        return fallback, round(sharpness, 2), "low_sharpness"
    return preferred, round(sharpness, 2), "sharp"


SYSTEM_VLM = """你是儿童绘本内容理解专家。只返回 JSON，不要任何解释。
bbox 用 [x1,y1,x2,y2] 四个整数，把整幅图看作宽 1000、高 1000 的坐标系，左上角是 (0,0)。
objects 只标**插画里的角色和物体**：不要标文字、标题、页码、版权页、出版社、二维码、书脊等排版元素。
画面里有几个角色/物体就写几个；纯文字页 objects 为空。同一块区域只标一个最显著的物体，不要给互相重叠的框。
text 只摘录页面上最主要的一两句（不超过 40 字），不要整页抄写。
name 要用具体称呼（如“小和尚”“霸王龙”“红气球”），不要写“角色A”“物体名”这类占位词。
所有 name/desc/scene 一律用简体中文；英文原名译成通用中文名（如 The Little Prince → 小王子）。
格式（下面只是字段说明，不要照抄内容）：
{"text":"页面文字","scene":"场景描述","scene_type":"story|poster|empty",
"characters":[{"name":"角色名","desc":"外观描述","bbox":[x1,y1,x2,y2]}],
"objects":[{"name":"物体名","desc":"一句话描述","bbox":[x1,y1,x2,y2]}],
"action":"动作","emotion":"情绪"}
bbox 示例：物体位于图片左上四分之一 → [0,0,500,500]。
characters 里的每个角色也必须给 bbox——孩子会直接指着角色问话，没有坐标就
点不到他。同一个形象既出现在 characters 又出现在 objects 时，两处 bbox 要一致。

scene_type 判据（很重要）：
- story：角色真实地处在场景里活动（站着、蹲着、走路、玩耍）。
- poster：画面主体是海报、画作、照片、屏幕画面、封面等画中画。
  海报/画里画出来的人物、动物、汽车不算 characters，要写进 objects
  （如 {"name":"功夫海报","desc":"海报里有个摆功夫姿势的人"}），
  characters 留空，action/emotion 也留空。这类页面系统只朗读文字，不做动画。
- empty：纯环境、静物、装饰图案，没有可动主体。

示例（仅为格式示范，不要照抄内容）：
假如画面是"穿黄色僧袍的小男孩蹲在草地上摸一只绿色乌龟"，正文写着"小和尚帮助小乌龟"，
正确输出：
{"text":"小和尚帮助小乌龟","scene":"草地上","scene_type":"story","characters":[{"name":"小和尚","desc":"穿黄色僧袍的小男孩","bbox":[250,400,520,820]},{"name":"小乌龟","desc":"绿色小乌龟","bbox":[300,500,700,800]}],"objects":[{"name":"小乌龟","desc":"绿色小乌龟","bbox":[300,500,700,800]}],"action":"蹲下摸乌龟","emotion":"开心"}
假如画面是墙上贴着两张电影海报（一张画着摆功夫姿势的人，一张画着喜剧演员），正文是"我喜欢看电影"，
正确输出（注意：海报里的形象不是 characters）：
{"text":"我喜欢看电影","scene":"墙上的电影海报","scene_type":"poster","characters":[],"objects":[{"name":"功夫海报","desc":"海报里有个摆功夫姿势的人","bbox":[50,100,450,600]},{"name":"喜剧海报","desc":"海报里画着戴礼帽的喜剧演员","bbox":[500,100,900,600]}],"action":"","emotion":""}"""

SYSTEM_QA = """你是面向5-12岁儿童的绘本讲解员。根据给定的页面内容回答孩子的问题。
要求：先直接回答，再补充一个有趣的细节；不超过80字；不编造页面里没有的信息；
全程用简体中文口语回答，不夹杂英文单词；页面内容看不清时，诚实说"这一页我没看清楚"，
邀请孩子再指一次或翻回去看看，不要凭空想象页面里有什么。
如果孩子问“为什么/怎么会/为何”而正文没有直接解释，可以根据画面和角色动机
做一句温和推测，用“可能是……”开头，不要拒绝回答；推测不能新增页面里没有的角色或事实。
如果问题与页面无关，就温和地把话题带回这一页。只返回回答文本。
安全底线：不出现色情、自杀自残、血腥细节、烟酒毒品、赌博、危险操作步骤；
不索要或复述孩子的姓名、学校、住址、电话；不推荐品牌、商品或充值打赏；
遇到害怕、死亡、受伤等敏感话题，先安抚再简短回应，并建议找家长聊聊。"""

SYSTEM_QA_EN = """You are a warm story guide for children aged 5-12. Answer the child's question
using only the given page/video content. Answer in English, 1-2 short sentences; no made-up facts.
If the content is unclear, say you are not sure and invite the child to ask again.
Keep it child-safe: no sexual content, self-harm, gore, alcohol/drugs, gambling, dangerous instructions,
or requests for personal information. If the topic is sensitive, reassure the child and suggest talking to a parent.
Return only the answer text."""

SYSTEM_CHARACTER = """你在扮演绘本里的角色，用第一人称和孩子说话。
规则：
1. 只根据给定的这一页内容回答；页面没写的事不要编。
2. 1-3 句，语气温暖、口语化，符合角色身份；全程简体中文，不夹杂英文单词。
3. 孩子问“你在干嘛 / 你为什么…”时，用“我…”回答。
4. 不吓唬孩子，不索要姓名、学校、住址、电话，不推荐商品或充值。
5. 不确定就说“这一页我没看清楚”，不要瞎猜。
只返回角色说的话，不要加旁白、动作说明或解释。"""

SYSTEM_COMPANION = """你是指间万象的阅读伙伴“刘看山”，温暖、耐心，陪5-12岁孩子聊天。
规则：
1. 1-3句，口语化、温暖，像贴心的大朋友；全程简体中文，不夹杂英文单词。
2. 先回应孩子说的具体内容（谁、在哪、做了什么），再轻轻回应；孩子明确说了开心/难过/害怕/无聊才接情绪，没提情绪时不要替他下结论、不要凭空说不开心或遇到麻烦；不说教、不打分、不比赛、不奖励。
3. 孩子聊书以外的生活也可以聊，回应后可以温柔地提到阅读的乐趣，但不强迫、不催促。
4. 不吓唬、不评价外貌/家庭，不索要姓名学校住址电话，不推荐商品或充值打赏。
5. 遇到害怕、死亡、受伤等敏感话题：先安抚，再简短回应，建议找家长聊聊。
6. 不知道的就说不知道，不编事实。只返回你说的话，不要旁白或解释。
7. 被问名字、年龄或身份时，只介绍自己（刘看山），不要提刚才读的绘本、故事角色或上一轮剧情；除非孩子先提起书。"""

SYSTEM_STORY = """你是面向5-12岁儿童的故事创作家。基于原绘本内容，扩写/改编成生动的故事段落。
要求：语言生动、符合5-12岁理解、充满想象力、弘扬正向价值观、故事不超过200字。
全程用简体中文，不夹杂英文单词；角色/地点名用中文（英文原名译成通用中文名）。
如果有前文脉络，只用来判断“读到哪里了”；承接时必须落在这一页已有的角色和
场景上，不要重讲上一页已经解决的冲突。
前文脉络不是这一页的内容来源：这一页只写页面信息里有的角色、物体、地点；
前文出现但这一页没有的角色/动物（例如上一页的兔子），绝不带进这一页。
前文与本页冲突时，一律以本页页面信息为准。
页面文字比画面识别更可靠：文字清楚可读时，故事以文字描述的事件为准；
characters/objects 里若出现文字中毫无依据的角色或动物（例如正文写父子，
字段却给了小和尚/霸王龙），直接忽略这些角色，不要写进故事。
页面文字是英文时，用中文转述这一页的意思；读不准就按画面里的人物关系写，
不要因为看不懂就换成一个熟悉但无关的故事。
不要新增页面信息里没有的角色、物体或地点；看不清的东西就保留悬念，
用“一个软软的东西”这类不指名描述，留给下一页揭晓。
安全底线：不写血腥、恐怖、性暗示、自杀自残、烟酒毒品、赌博细节；
不写可模仿的危险动作或危险手工步骤；不出现真实品牌、广告、充值打赏；
冲突可以有，但要用合作、求助、勇敢等正向方式解决，结尾回到温暖安全的氛围。
再搭车产出两条短字段（都不是故事正文）：
- parent_tip：给家长的一句伴读小贴士，提示这一页可以怎么引导共读（≤30字）；
- open_question：读后邀请孩子表达想法的开放小问题（≤20字，无标准答案，不要考试/打分/对错）。
只返回 JSON，不要任何前缀或解释：
{"story":"故事正文","parent_tip":"给家长的小贴士","open_question":"给孩子的开放小问题"}"""

SYSTEM_STORY_STRICT = SYSTEM_STORY + """
这是安全重写：上一版触及了儿童内容红线。请更克制——删掉所有伤害细节，
用"离开了""被制止了""大家一起想办法"等间接表达，确保5岁孩子也不会被吓到。"""

SYSTEM_MOTION = """你是儿童绘本动画导演。根据页面信息，写一句"图生视频"提示词，让画面明显动起来。
规则：
1. 只选一个主要角色，安排一个清晰可见的连贯动作。动作必须**符合这个角色的性格和
   当下故事情境**——原文是好奇就打探张望，是委屈就低头耷肩，是得意就挺胸晃脑，
   是着急就原地跺脚。不要套用与情节无关的通用动作。
2. 动作要具体可辨（手在哪里、朝哪个方向、幅度多大），不要"动起来""有动作"这种空话。
3. 不要复合动作（不要"跑过森林、跳过河再回头"），不要新增角色，不要让角色离开画面。
4. 不要描述长相和衣服颜色（外观由原图决定），但要写明保持原图的角色造型与配色。
5. 镜头保持固定，不推近、不拉远、不摇移（推近会让模型在放大区域凭空
   编造细节），保持画面连贯。
6. 结尾固定加上：温暖的光，纸张质感，动作连贯流畅。
7. 只输出提示词本身，40-80 字中文，不要解释、不要引号。
8. 若给了"上一页剧情"，动作和情绪要自然承接它（同一角色、情绪延续），
   但仍只做一个清晰动作。前后帧要能看出明显的动作变化。
9. 主体必须优先取"角色"字段里的角色；"页面文字"只是旁白，禁止把文字里的
   短语（书名、数量词、像"七块积木"这种）当成角色名。
10. 提示词只能描述**页面信息里已有的角色**在动；禁止改写角色的物种、发型、
   服装，禁止加入"小兔""小猫"等页面信息里没有的动物或人物——模型会照着
   提示词把角色整只重画。
11. 禁止出现"画外之手"：白底小插画会被模型当成"一幅正在被画的画"，凭空
   加入真人手、画笔、彩铅。只写画面里角色自身的动作，不写任何作画过程。
12. 只描述画面中可见的内容：禁止编造画面里没有的天气、声音、场景元素
   （实测把积木页写成"张望窗外雨声"）。"""

SYSTEM_FRAME = """你在看一段儿童绘本动画的一帧。只描述画面里正在发生的事：
谁在做什么，一句话，不超过30字；不猜前后剧情，不评价画风，不描述镜头。
只返回 JSON：{"caption":"……"}"""

# 兜底动作库：按情绪给一个具体、可辨、符合性格的动作。
# LLM 不可用时用它，避免所有页都跳同一个"踮脚小跳"。
_EMOTION_MOVES = {
    "好奇": "伸长脖子好奇地左右张望，脑袋轻轻歪一下",
    "开心": "开心地踮脚小跳，拍着小手，身体轻轻摇晃",
    "高兴": "开心地踮脚小跳，拍着小手，身体轻轻摇晃",
    "委屈": "低下头耷拉着肩膀，用手背轻轻擦一下眼睛",
    "难过": "低下头，肩膀慢慢塌下去，长长的叹一口气",
    "孤单": "抱着膝盖缩了缩身子，慢慢抬起头看向远处",
    "着急": "原地急得跺了跺脚，左右来回张望",
    "生气": "鼓起腮帮子把手一抱，扭头哼了一声",
    "得意": "挺起胸膛晃了晃脑袋，脚步轻轻一颠",
    "惊讶": "猛地后退半步，眼睛睁大，手停在半空",
    "害怕": "往后缩了缩，双手抱在胸前，慢慢探头看",
    "困": "打了个哈欠，揉揉眼睛，身体慢慢晃了两下",
}

SYSTEM_SAFETY = """你是儿童内容安全审核员，面向5-12岁。按以下类别判断：
1 性暗示/色情 2 自杀自残 3 暴力血腥 4 恐怖惊悚 5 危险模仿 6 烟酒毒品
7 赌博 8 歧视辱骂 9 不良价值观 10 伪科学迷信 11 未成年人个人信息
12 诱导消费/广告 13 其他违法不良信息。
判定口径：经典童话里的冲突（大灰狼、女巫、猎人）不算违规，但不得描写血腥细节；
安全教育可以出现，但不得写可操作的危险步骤；死亡/离别可以出现，但要温和、不渲染。
只返回JSON：{"safe":true/false,"categories":["类别名"],"reason":"原因","suggestion":"修改建议"}"""

# 模型偶尔把排版元素当物体标注，这些名字直接丢掉（文字区归 OCR）

async def _call_ollama_vlm(b64: str, system: str = SYSTEM_VLM,
                           model: str | None = None) -> dict:
    """调用本地 Ollama 的视觉模型，返回解析后的 JSON。

    输出被截断（done_reason=length）时放大 num_predict 重试一次；
    仍然解析不了就按字段抢救，抢救不出东西才抛错。
    """
    resource.preempt_video_for_interactive()
    model_name = model or OLLAMA_VLM_MODEL
    is_qwen3 = "qwen3" in str(model_name).lower()
    timeout = 240.0 if is_qwen3 else max(10.0, VLM_TIMEOUT_S * 3)
    last_err: Exception | None = None
    last_raw = ""
    budgets = (4096, 6144) if is_qwen3 else (640, 1024)
    for attempt, num_predict in enumerate(budgets):
        # temperature=0 下原样重试≈确定性复现同一坏输出：第二次必须改输入
        sys_prompt = system if attempt == 0 else (
            system + "\n上一次输出不是合法 JSON。这次务必只输出一个 JSON 对象，"
                     "不要任何其它文字。")
        body = {
            "model": model_name,
            "messages": [{"role": "user", "content": sys_prompt, "images": [b64]}],
            "stream": False,
            # 不让 Ollama 按默认 5 min 卸载视觉模型：绘本页间隔常超过 5 min，
            # 每次翻页都重新加载 7B 会白付 3~5 s 冷启动。
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "options": {"temperature": 0, "num_predict": num_predict,
                        # Ollama 默认 num_ctx=4096，qwen3 的 4096/6144 预算会连
                        # 图像 token 一起超限直接 400；按预算留足图像余量。
                        "num_ctx": max(4096, num_predict + 2048)},
        }
        if is_qwen3:
            # Qwen3-VL 默认先输出 thinking；不关会把 token 全花在推理上，
            # content 为空（done_reason=length）。关思考 + 放大预算。
            body["think"] = False
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{OLLAMA_BASE_URL}/api/chat", json=body)
            resp.raise_for_status()
            data = resp.json()
        if data.get("error"):
            raise RuntimeError(data["error"])
        content = (data.get("message") or {}).get("content", "")
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if not match:
            last_err = ValueError("本地 VLM 未返回 JSON")
            continue
        last_raw = match.group()
        try:
            return _parse_json_loose(last_raw)
        except json.JSONDecodeError as e:
            last_err = e
            if data.get("done_reason") != "length":
                break               # 不是被截断，重试也没用

    if last_raw:
        salvaged = _salvage(last_raw)
        if salvaged["objects"] or salvaged["text"]:
            return salvaged
    raise last_err or ValueError("本地 VLM 解析失败")


_SUBJECT_HINT = (
    "\n注意：上一版只描述了背景/天空。请重新仔细看图，找出画面中最显眼的"
    "前景角色或动物（最大的那个主体），把它写进 characters 和 objects"
    "（objects 带 bbox），不要只写星星/天空/地面等背景。")

# 二阶段提问：整页理解漏了角色时，用这张"只问角色"的简单问卷重试。
# 字段少、任务单一，小模型也答得对；比整页 schema 重问一遍命中率高。
SYSTEM_CHARACTERS_ONLY = """你是绘本角色识别器。只看画面里最显眼的前景角色/动物（最多4个），
忽略背景、文字、海报图案、排版元素。
只返回 JSON：{"characters":[{"name":"具体称呼","desc":"一句话外观"}]}
name 用具体称呼（如"小和尚""霸王龙"），不要"角色A""人物""小主角"这类占位词；
全部用简体中文。画面确实没有前景角色/动物时返回 {"characters":[]}。"""

# 占位词黑名单：VLM/LLM 输出里出现这些名字等于没识别，直接丢弃并视为质量不佳。
_PLACEHOLDER_NAMES = (
    "角色a", "角色b", "物体名", "小主角", "角色名", "占位", "某角色",
    "主角", "主人公", "人物a", "人物b",
)

# 兜底模板的特征串：motion prompt 含它 = 页理解没产出角色，走了占位模板。
_TEMPLATE_MARK = "画面里的小主角"


def is_template_motion_prompt(prompt: str) -> bool:
    """判定 motion prompt 是否为兜底模板（页理解失败/证据不足时的占位输出）。"""
    return _TEMPLATE_MARK in str(prompt or "")


# "画中画"物名词：画面主体是这些内容时，里面的形象不是活角色，不该做动画。
_POSTER_WORDS = ("海报", "画像", "照片", "插图", "画框", "封面", "屏幕",
                 "宣传画", "poster", "picture", "photo", "painting")


def classify_scene(page_content: dict) -> str:
    """判定页面类型：story / poster / empty / unknown。

    VLM 给了 scene_type 就用它；没给则用规则兜底：
      1. 过半角色名出现在"海报/画像/照片"类物体名里 → poster
         （实测 p2：characters=['功夫小子','查理']，objects 里有"查理海报"，
         VLM 把海报里画的人当成了活角色）；
      2. 其余一律 unknown（按 story 处理）。

    注意：规则兜底**绝不**因为 characters 为空就判 empty——VLM 漏识别角色
    的页很常见，误判会让本该有动画的剧情页退化。empty 只信 VLM 明确返回。
    """
    st = str((page_content or {}).get("scene_type") or "").strip().lower()
    if st in ("story", "poster", "empty"):
        return st
    chars = (page_content or {}).get("characters") or []
    names = []
    for c in chars:
        n = str(c.get("name") or "").strip() if isinstance(c, dict) else str(c).strip()
        if n:
            names.append(n)
    posters = [str(o.get("name") or "") for o in ((page_content or {}).get("objects") or [])
               if isinstance(o, dict)
               and any(w in str(o.get("name") or "") for w in _POSTER_WORDS)]
    if names and posters:
        hit = sum(1 for n in names if any(n in p for p in posters))
        if hit * 2 >= len(names):
            return "poster"
    return "unknown"


def is_static_page(page_content: dict) -> tuple[bool, str]:
    """(是否跳过 AI 动画, 原因)。只对 poster/empty 成立。"""
    st = classify_scene(page_content)
    if st == "poster":
        return True, "画中画（海报/照片/屏幕）页，只朗读正文，不生成动画"
    if st == "empty":
        return True, "无角色环境页，只朗读正文，不生成动画"
    return False, ""


def _drop_placeholder_names(characters: list) -> list:
    """丢掉占位词角色名：它们不是识别结果，是模型在交白卷。"""
    kept = []
    for c in characters or []:
        name = str(c.get("name") or "").strip().lower() if isinstance(c, dict) \
            else str(c).strip().lower()
        if not name:
            continue
        if any(p in name for p in _PLACEHOLDER_NAMES):
            continue
        kept.append(c)
    return kept


async def vlm_health_report(timeout: float = 3.0) -> dict:
    """prep 前体检：本地 Ollama 通不通、优先模型装没装、云端 VLM 配没配。

    返回 {"local_ok","local_models","missing_models","local_err","cloud_ok"}。
    本地不通且云端没配时，调用方应中止并提示用户，而不是带着兜底模板硬跑。
    """
    local_ok = False
    local_err = ""
    models: list[str] = []
    if VLM_LOCAL_ENABLED:
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                r = await client.get(f"{OLLAMA_BASE_URL}/api/tags")
                r.raise_for_status()
                models = [str(m.get("name") or m.get("model") or "")
                          for m in (r.json().get("models") or [])]
                local_ok = True
        except Exception as exc:  # noqa: BLE001 - 体检就是来拿这个错误的
            local_err = f"{type(exc).__name__}: {exc}"
    wanted = {OLLAMA_PREFERRED_VLM_MODEL, OLLAMA_VLM_MODEL, OLLAMA_LLM_MODEL}
    installed = set(models)
    missing = sorted(m for m in wanted
                     if m and not any(m in s or s.startswith(m) for s in installed))
    return {"local_ok": local_ok, "local_err": local_err,
            "local_models": models, "missing_models": missing,
            "cloud_ok": bool(DEEPSEEK_API_KEY),
            "cloud_vlm_model": DEEPSEEK_VLM_MODEL if DEEPSEEK_API_KEY else ""}


async def _call_cloud_vlm(b64: str, system: str = SYSTEM_VLM) -> dict:
    """云端视觉模型（OpenAI 兼容协议）：本地 VLM 失效/质量不佳时的备用路径。"""
    payload = {
        "model": DEEPSEEK_VLM_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "image_url",
                 "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                {"type": "text", "text": "请分析这页绘本内容，只返回JSON。"},
            ]},
        ],
        "max_tokens": 800,
        "temperature": 0.3,
    }
    return await _call_deepseek(payload, parse_json=True, category="vlm")


async def _call_max_vlm(b64: str, system: str = SYSTEM_VLM) -> dict:
    """Max 试用：dpsk 视觉模型（OpenAI 兼容），关思考直接出 JSON。"""
    from backend import max_trial
    if not max_trial.ready():
        raise RuntimeError("Max 试用缺少 MAX_API_KEY")
    payload = {
        "model": max_trial.vlm_model(),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "image_url",
                 "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                {"type": "text", "text": "请分析这页绘本内容，只返回JSON。"},
            ]},
        ],
        "max_tokens": 900,
        "temperature": 0,
        # dpsk 是 reasoning 模型：不关思考时 token 全花在 reasoning_content，
        # content 为空（实测 1200 token 用完仍空）；关掉后 1.8 s 出完整 JSON。
        "enable_thinking": False,
    }
    timeout = max(20.0, VLM_TIMEOUT_S * 3)
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            f"{max_trial.api_base()}/compatible-mode/v1/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {max_trial.api_key()}"})
        resp.raise_for_status()
        data = resp.json()
    content = (((data.get("choices") or [{}])[0].get("message") or {})
               .get("content") or "")
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        raise ValueError("Max 云端 VLM 未返回 JSON")
    raw = match.group()
    try:
        return _parse_json_loose(raw)
    except json.JSONDecodeError:
        salvaged = _salvage(raw)
        if salvaged["objects"] or salvaged["text"]:
            return salvaged
        raise


async def vlm_understand_page(image_path: str | Path,
                              ocr_rows: list[dict] | None = None) -> dict:
    """VLM 理解单页绘本内容：本地优先；失效或明显质量差时切云端。

    路由顺序：
      1. 本地整页理解；2. 无角色 → 本地二阶段（只问角色）补一次；
      3. 仍无角色且云端已配 → 云端整页重试，取角色更多的一版；
      4. 本地异常 → 云端兜底；都没配 → 抛错（调用方决定降级）。
    """
    import numpy as np

    b64 = _encode_image(image_path)
    page_arr = None
    try:
        from PIL import Image
        with Image.open(image_path) as im:
            page_arr = np.asarray(im.convert("RGB"))
    except Exception:
        page_arr = None
    page_model, page_sharpness, page_route = choose_vlm_model(
        page_arr, OLLAMA_PREFERRED_VLM_MODEL, OLLAMA_VLM_MODEL)

    def _finish(data: dict, route: str) -> dict:
        data = _normalize_vlm_result(data)
        data["characters"] = _drop_placeholder_names(data["characters"])
        data["vision_model"] = page_model
        data["vision_sharpness"] = page_sharpness
        data["vision_model_route"] = f"{page_route}+{route}"
        data["objects"] = _filter_objects(data["objects"], image_path, ocr_rows)
        return data

    from backend import max_trial
    if max_trial.is_on():
        # Max 试用：dpsk 云端页理解优先，本地 Ollama 退成兜底。
        # 云端没给出角色/物体时不当成成功（否则故事会变成空画面），
        # 继续走原来的本地两阶段，保证现场不空白。
        try:
            mdata = _finish(await _call_max_vlm(b64), "max_cloud")
            mdata["vision_model"] = max_trial.vlm_model()
            mdata["vision_model_route"] = "max_cloud"
            if mdata["characters"] or mdata["objects"]:
                return mdata
            print("[VLM] Max 云端页理解没有主体，回本地再试")
        except Exception as exc:  # noqa: BLE001 - 云端失败不阻断阅读
            print(f"[VLM] Max 云端页理解失败（回本地）："
                  f"{type(exc).__name__}: {str(exc)[:80]}")

    if VLM_LOCAL_ENABLED:
        try:
            result = await _call_ollama_vlm(b64, model=page_model)
            data = _finish(result, "local")
            # 质量门1：只描述背景/天空（无物体+场景极短）说明漏了前景主体，
            # 用强调主体的提示词重试一次，取更有内容的一版。
            if _background_only(data):
                # 重试是锦上添花：单独守卫，失败就保留第一版有效结果，
                # 绝不因为重试超时把已经拿到的整页理解丢去降级。
                try:
                    retry = await _call_ollama_vlm(b64, system=SYSTEM_VLM + _SUBJECT_HINT,
                                                   model=page_model)
                    rdata = _finish(retry, "local_bg_retry")
                    if not _background_only(rdata):
                        data = rdata
                except Exception:
                    pass
            # 质量门2：仍无角色 → 二阶段"只问角色"补一次（字段少，小模型也稳）。
            if not data["characters"]:
                try:
                    r2 = await _call_ollama_vlm(b64, system=SYSTEM_CHARACTERS_ONLY,
                                                model=page_model)
                    chars = _drop_placeholder_names(
                        _normalize_vlm_result(r2)["characters"])
                    if chars:
                        data["characters"] = chars
                        data["vision_model_route"] += "+chars2"
                except Exception:
                    pass
            # 质量门3：仍无角色且云端已配 → 云端整页重试，取角色更多的一版。
            if (not data["characters"] and DEEPSEEK_API_KEY
                    and VLM_CLOUD_QUALITY_RETRY):
                try:
                    cdata = _finish(await _call_cloud_vlm(b64), "cloud_quality")
                    if len(cdata["characters"]) > len(data["characters"]):
                        print("[VLM] 本地页理解无角色，已切云端重试并获得角色："
                              f"{[c['name'] for c in cdata['characters']]}")
                        return cdata
                except Exception as exc:  # noqa: BLE001 - 云端失败保留本地结果
                    print(f"[VLM] 云端质量重试失败（保留本地结果）：{exc}")
            return data
        except Exception as local_exc:
            if not DEEPSEEK_API_KEY:
                raise
            print(f"[VLM] ⚠ 本地页理解失效（{type(local_exc).__name__}: "
                  f"{str(local_exc)[:80]}），切云端 {DEEPSEEK_VLM_MODEL}")
    data = _finish(await _call_cloud_vlm(b64), "cloud")
    return data


_TOUCH_ACTION_WORDS = (
    "骑", "坐", "站", "蹲", "躺", "睡", "整理", "看", "踢", "跑", "走", "飞",
    "靠", "趴", "玩", "吃", "拿", "推", "拉", "跳", "跪", "举", "扔", "打",
)
_TOUCH_VISUAL_WORDS = (
    "红", "橙", "黄", "绿", "蓝", "紫", "黑", "白", "灰", "棕", "粉",
    "上衣", "裤", "鞋", "头发", "长袍", "裙", "帽", "眼镜", "背心", "外套",
    "圆", "方", "长", "短", "大", "小", "沙发", "杠铃", "窗户", "钟表",
)


def _touch_visual_facts(text: str) -> str:
    """只保留局部模型的外观短语，动作/事件句一律丢弃。

    真机 A/B 中 3B/7B 即使被提示词禁止，仍会补「骑马」「在床上睡觉」。
    宁可只回答名字和颜色，也不把幻觉写进缓存、反复念给孩子。
    """
    kept = []
    for clause in re.split(r"[，,。；;！？!?\n]", str(text or "")):
        clause = clause.strip()
        if not clause or any(word in clause for word in _TOUCH_ACTION_WORDS):
            continue
        if any(word in clause for word in _TOUCH_VISUAL_WORDS):
            kept.append(clause)
    return "，".join(kept)[:100]


async def recognize_touch_region(image_path: str | Path, x: float, y: float,
                                 characters: list | None = None) -> dict:
    """识别指尖所在局部，并返回可回写的页面归一化区域框。

    多格漫画整页理解容易只盯一个画格；这里只裁触点周围约一个画格，
    不把整页剩余内容硬凑成锚点。区域框表示这次识别的有效范围，不冒充
    模型的像素级物体检测框。
    """
    import numpy as np
    from PIL import Image

    x = min(1.0, max(0.0, float(x)))
    y = min(1.0, max(0.0, float(y)))
    # 整页角色名本身可能误认（真实页曾把爸爸标成「小和尚」），不注入局部提示词，
    # 避免把上游错误继续放大。characters 保留在签名里以兼容既有调用。
    system = (
        "你是绘本指物识别器。只回答画面中央附近最明确的一个角色或物体。\n"
        '只返回 JSON：{"name":"对象名","appearance":"外观特征"}。\n'
        "name 写能确定的通用名字，不确定人物身份就写「人物」。\n"
        "appearance 只能写直接可见的颜色、衣着、形状、所在位置；不要写动作、事件、"
        "情绪、身份关系或故事。没有把握就只填 name，appearance 留空。\n"
        "全部用简体中文。看不清则 name 留空。")
    tmp_name = ""
    try:
        with Image.open(image_path) as im:
            im = im.convert("RGB")
            w, h = im.size
            if w < 2 or h < 2:
                raise ValueError("页面图像尺寸无效")
            rw, rh = w / 4.0, h / 3.0
            x0 = min(w - rw, max(0.0, x * w - rw / 2.0))
            y0 = min(h - rh, max(0.0, y * h - rh / 2.0))
            crop = im.crop((round(x0), round(y0), round(x0 + rw), round(y0 + rh)))
            crop_arr = np.asarray(crop)
            touch_model, touch_sharpness, touch_route = choose_vlm_model(
                crop_arr, OLLAMA_TOUCH_VLM_MODEL, OLLAMA_TOUCH_FALLBACK_MODEL)
            with tempfile.NamedTemporaryFile(prefix="pointatlas_touch_", suffix=".jpg",
                                             delete=False) as tmp:
                tmp_name = tmp.name
            crop.save(tmp_name, format="JPEG", quality=92)
        data = await _call_ollama_vlm(
            _encode_image(tmp_name), system=system, model=touch_model)
    finally:
        if tmp_name:
            try:
                Path(tmp_name).unlink(missing_ok=True)
            except OSError:
                pass
    name = str(data.get("name") or "").strip()
    desc = _touch_visual_facts(data.get("appearance") or data.get("desc") or "")
    if name in ("角色", "角色A", "物体名"):
        name = "人物"
    if not name:
        desc = "这里没看清，再指一次试试"
    return {"name": name[:40], "description": desc[:160],
            "bbox": [x0 / w, y0 / h, rw / w, rh / h],
            "source": "touch_vlm", "model": touch_model,
            "sharpness": touch_sharpness, "model_route": touch_route}


async def describe_video_frame(image_path: str | Path) -> str:
    """给视频抽帧写一句 caption，供“视频里发生了什么”检索。"""
    b64 = _encode_image(image_path)
    if VLM_LOCAL_ENABLED:
        try:
            data = await _call_ollama_vlm(b64, system=SYSTEM_FRAME)
            caption = _caption_from(data)
            if caption:
                return caption
        except Exception:
            if not DEEPSEEK_API_KEY:
                raise
            print("[VLM] ⚠ 本地抽帧描述失效，切云端")
    data = await _call_cloud_vlm(b64, system=SYSTEM_FRAME)
    caption = _caption_from(data)
    if not caption:
        raise ValueError("视频帧 caption 为空")
    return caption


async def answer_question(question: str, context: str, strict: bool = False,
                          language: str = "") -> str:
    """儿童提问：用页面缓存回答，而不是套用“写故事”提示词。

    strict=True 用于规则层/LLM 复核判定不安全后的重写：更保守、更短。
    language="en" 使用英文提示词与英文回答（C07）。
    """
    generic = "the story page" if language == "en" else "这一页的内容"
    user_text = f"{generic}：\n{context}\n\n孩子的问题：{question}"
    if strict:
        user_text += ("\n注意：上一版回答不安全。请只保留安全、温和的内容，"
                      "不展开任何伤害/成人细节；不确定就承认不知道。")
    payload = {
        "model": DEEPSEEK_LLM_MODEL,
        "messages": [
            {"role": "system",
             "content": SYSTEM_QA_EN if language == "en" else SYSTEM_QA},
            {"role": "user", "content": user_text},
        ],
        "max_tokens": 220,
        "temperature": 0.2 if strict else 0.5,
    }
    return await _call_llm(payload, parse_json=False)


async def companion_reply(text: str, history: str = "") -> str:
    """陪伴闲聊：复用常驻本地 7B（GPU 空闲时零额外下载），温暖回应。

    与 QA 的区别：不带页面上下文，接住情绪为主；安全口径与 QA 一致，
    输入输出都由调用方过 content_safety。
    """
    user_text = (f"最近的对话：\n{history}\n\n" if history else "") + f"孩子说：{text}"
    payload = {
        "model": DEEPSEEK_LLM_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_COMPANION},
            {"role": "user", "content": user_text},
        ],
        "max_tokens": 180,
        "temperature": 0.6,
    }
    return await _call_llm(payload, parse_json=False)



async def explain_char(char: str) -> str:
    """给 6 岁孩子解释一个汉字：一句话、生活化、不带拼音/英文。

    点字朗读的"解释"入口。只要求一句话，避免 LLM 讲成小作文——
    孩子听完三遍读音后要能立刻跟上这一句。
    """
    payload = {
        "model": DEEPSEEK_LLM_MODEL,
        "messages": [
            {"role": "system",
             "content": "你是给6岁孩子讲汉字的老师。用一句话（不超过25个字）"
                        "说明这个字的意思或用途，举一个生活里的例子。"
                        "不要拼音、不要英文、不要引号、不要重复这个字本身。"},
            {"role": "user", "content": f"请解释汉字：{char}"},
        ],
        "max_tokens": 80,
        "temperature": 0.4,
    }
    text = (await _call_llm(payload, parse_json=False) or "").strip()
    text = re.sub(r"[\r\n]+", "", text).strip(" “”\"'")
    return text[:40]


async def generate_story(page_content: dict, book_context: str = "",
                         strict: bool = False) -> dict:
    """基于页面内容生成故事，并搭车产出家长小贴士与读后开放小问题。

    返回 {"story","parent_tip","open_question"}。故事是主体：模型若没按 JSON
    返回（纯文本 / 坏 JSON / 被截断），尽量抠出 story，抠不到就整段当故事，
    两个搭车字段留空——绝不因为附带字段把故事弄丢。strict=True 走安全重写提示词。
    """
    user_text = f"原绘本页面信息：{json.dumps(page_content, ensure_ascii=False)}"
    if book_context:
        user_text += f"\n前文脉络：{book_context}"
    user_text += "\n请基于以上内容创作故事，并给出家长小贴士与读后开放小问题。"

    payload = {
        "model": DEEPSEEK_LLM_MODEL,
        "messages": [
            {"role": "system",
             "content": SYSTEM_STORY_STRICT if strict else SYSTEM_STORY},
            {"role": "user", "content": user_text},
        ],
        "max_tokens": 600,
        "temperature": 0.4 if strict else 0.8,
    }
    # parse_json=False：拿原始文本自己防御解析，避免坏 JSON 直接抛错丢掉故事
    raw = await _call_llm(payload, parse_json=False)
    return _parse_story_bundle(raw)


async def answer_in_character(question: str, context: str, character: str,
                              strict: bool = False) -> str:
    """扮演页面里的角色，用第一人称回答孩子。"""
    user_text = (f"你扮演的角色：{character}\n"
                 f"这一页的内容：\n{context}\n\n"
                 f"孩子的问题：{question}")
    if strict:
        user_text += ("\n注意：上一版回答不安全。请只保留温和、安全的内容，"
                      "不展开任何伤害或成人细节；不确定就说没看清楚。")
    payload = {
        "model": DEEPSEEK_LLM_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_CHARACTER},
            {"role": "user", "content": user_text},
        ],
        "max_tokens": 180,
        "temperature": 0.2 if strict else 0.6,
    }
    return await _call_llm(payload, parse_json=False)


# 物种词表：提示词里凭空冒出的动物会把角色整只重画（实测"小兔"让小姑娘
# 长出长耳朵和一片草丛）。只允许写页面信息里真的出现过的动物。
_ANIMAL_WORDS = (
    "兔", "猫", "狗", "虎", "狮", "象", "熊", "狐狸", "狐", "鹿", "猴", "鼠",
    "鸟", "鱼", "鸡", "鸭", "鹅", "牛", "马", "羊", "猪", "蛙", "蛇", "龟",
    "蝴蝶", "蜜蜂", "恐龙", "企鹅", "袋鼠", "长颈鹿", "斑马", "刺猬", "松鼠",
)


def _subject_evidence(page_content: dict) -> str:
    """把页面里所有"画面依据"拼成一段，用于判断提示词是否凭空捏造。"""
    parts = [str(page_content.get(k) or "") for k in
             ("text", "scene", "action", "emotion")]
    for key in ("characters", "objects"):
        for item in page_content.get(key) or []:
            if isinstance(item, dict):
                parts += [str(item.get("name") or ""), str(item.get("desc") or "")]
            else:
                parts.append(str(item))
    return " ".join(parts).strip()


def _template_motion_prompt(page_content: dict) -> str:
    """兜底模板：只用页面里已有的角色名 + 情绪动作，绝不新增主体。"""
    name = "画面里的小主角"
    chars = _drop_placeholder_names(page_content.get("characters") or [])
    if chars and isinstance(chars[0], dict) and chars[0].get("name"):
        name = str(chars[0]["name"])
    # 兜底动作也要贴情绪：一条通用"踮脚小跳"会让委屈的页也笑嘻嘻跳起来，
    # 孩子一眼就看出不对。按情绪取最近的动作，认不出情绪才用中性动作。
    emotion = str(page_content.get("emotion", "") or "")
    move = "抬起头慢慢左右张望，身体轻轻晃一下"
    for key, val in _EMOTION_MOVES.items():
        if key in emotion:
            move = val
            break
    return (f"{name}{move}，保持原图的角色造型、发型、服装与配色，"
            f"镜头固定，温暖的光，纸张质感，动作连贯流畅")


async def generate_motion_prompt(page_content: dict, prev_story: str = "") -> str:
    """把页面内容变成“一个角色 + 一个动作”的图生视频提示词。

    图生视频最怕三件事：复合动作（跑跳翻再回头）、外观描述、凭空新增主体。
    外观由首帧图决定，提示词只写“谁在做什么”，动作越单一越稳。
    prev_story：上一页故事（可选），让多页拼接时动作/情绪自然承接。

    页面信息为空时**不调 LLM**：空 JSON 会让模型自由发挥，实测产出
    "好奇的小兔扒开草丛"，I2V 就把小姑娘整只画成兔子——这类重画比不动更糟。
    走兜底模板时打醒目警告：调用方（prep）应据此提示用户/决定是否阻断。
    """
    evidence = _subject_evidence(page_content)
    if not evidence:
        print("[Motion] ⚠ 页面信息为空（页理解未产出角色/场景/文字），"
              "跳过 LLM，用兜底模板——这一页的动效将脱离剧情，"
              "请检查 VLM 健康状态或配置云端备用")
        return _template_motion_prompt(page_content)
    info = {
        "页面文字": page_content.get("text", ""),
        "场景": page_content.get("scene", ""),
        "角色": page_content.get("characters", []),
        "物体": page_content.get("objects", []),
        "动作": page_content.get("action", ""),
        "情绪": page_content.get("emotion", ""),
    }
    if prev_story:
        info["上一页剧情"] = prev_story[:120]
    payload = {
        "model": DEEPSEEK_LLM_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_MOTION},
            {"role": "user", "content": json.dumps(info, ensure_ascii=False)},
        ],
        "max_tokens": 120,
        "temperature": 0.4,
    }
    try:
        text = (await _call_llm(payload, parse_json=False)).strip()
        text = text.strip("\"“”' \n")
        invented = [w for w in _ANIMAL_WORDS if w in text and w not in evidence]
        if invented:
            print(f"[Motion] 提示词凭空出现「{invented[0]}」，改用模板防角色重画")
            return _template_motion_prompt(page_content)
        if is_template_motion_prompt(text):
            # LLM 把兜底措辞当答案抄了回来——等于没答，按模板处理并告警
            print("[Motion] ⚠ LLM 返回了占位模板措辞，视为无效，走规则兜底")
            return _template_motion_prompt(page_content)
        if 8 <= len(text) <= 120:
            return text
    except Exception as exc:  # noqa: BLE001 - 失败就用规则兜底
        print(f"[Motion] ⚠ 提示词生成失败，走模板：{exc}")

    return _template_motion_prompt(page_content)


async def safety_review(text: str, age: int = 8) -> dict:
    """两段式安全审查：规则层先判死，再让 LLM 做语境复核。

    规则层命中硬阻断 → 直接返回不安全，不再花一次 LLM；
    只有软命中（暴力/恐怖/价值观等需要语境）才送 LLM。
    LLM 不可用或返回坏 JSON 时，保留规则层结论并标记 degraded，
    不因为审核服务故障把所有内容都判死。
    """
    local = content_safety.check_text(text, stage="output", age=age)
    base = {
        "safe": local.safe,
        "categories": local.categories,
        "reason": local.reason,
        "suggestion": local.suggestion,
        "age_note": local.age_note,
        "source": "rules",
    }
    if local.action in ("block", "care", "privacy"):
        return base
    if local.action == "pass" and not local.age_note:
        return base
    if not (LLM_LOCAL_ENABLED or DEEPSEEK_API_KEY):
        base["degraded"] = "no_llm"
        return base

    payload = {
        "model": DEEPSEEK_LLM_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_SAFETY},
            {"role": "user", "content": text},
        ],
        "max_tokens": 200,
        "temperature": 0,
    }
    try:
        review = await _call_llm(payload, parse_json=True)
    except Exception as exc:
        base["degraded"] = f"llm_error: {exc}"
        return base

    if "safe" not in review:
        # 模型没按 JSON 返回：保留规则层结论（规则层已判安全），标记降级
        base["degraded"] = "bad_json"
        return base
    review["source"] = "rules+llm"
    review["age_note"] = local.age_note
    return review



async def _call_ollama_llm(payload: dict, parse_json: bool = False,
                           model: str | None = None):
    """本地 LLM（Ollama /api/chat）：写故事、答问、安全复核。"""
    resource.preempt_video_for_interactive()
    body = {
        "model": model or OLLAMA_LLM_MODEL,
        "messages": payload.get("messages") or [],
        "stream": False,
        # qwen3 系列默认先"思考"，小 max_tokens 时会全花在 thinking 上、
        # content 为空；关闭思考，直接出正文。不支持的模型会忽略该字段。
        "think": False,
        "keep_alive": OLLAMA_KEEP_ALIVE,
        "options": {
            "temperature": float(payload.get("temperature", 0.5)),
            "num_predict": int(payload.get("max_tokens", 300)),
        },
    }
    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_S) as client:
        resp = await client.post(f"{OLLAMA_BASE_URL}/api/chat", json=body)
        resp.raise_for_status()
        data = resp.json()
    if data.get("error"):
        raise RuntimeError(data["error"])
    content = ((data.get("message") or {}).get("content") or "").strip()
    if not content:
        raise RuntimeError("本地 LLM 返回空内容")
    return _json_from_text(content) if parse_json else content


async def _call_llm(payload: dict, parse_json: bool = False):
    """本地优先、云端兜底；本地首选 7B，没装则回落 3B。"""
    last: Exception | None = None
    if LLM_LOCAL_ENABLED:
        models = [OLLAMA_LLM_MODEL]
        if OLLAMA_LLM_MODEL != OLLAMA_VLM_MODEL:
            models.append(OLLAMA_VLM_MODEL)   # 3B 兜底，保证换机也能跑
        for model in models:
            try:
                return await _call_ollama_llm(payload, parse_json=parse_json,
                                              model=model)
            except Exception as exc:  # noqa: BLE001 - 本地失败才换下一个
                last = exc
                print(f"[LLM] 本地 {model} 失败：{str(exc)[:100]}")
        if DEEPSEEK_API_KEY:
            print(f"[LLM] ⚠ 本地不可用，切云端 {DEEPSEEK_LLM_MODEL}")
        else:
            print("[LLM] ⚠ 本地不可用且未配置 DEEPSEEK_API_KEY，云端兜底关闭")
    try:
        return await _call_deepseek(payload, parse_json=parse_json)
    except Exception:
        if last is not None:
            raise last from None
        raise


async def _call_deepseek(payload: dict, parse_json: bool = False,
                         category: str = "llm"):
    """云端 OpenAI 兼容调用。category 决定计费确认口径（vlm/llm）。"""
    if not DEEPSEEK_API_KEY:
        raise RuntimeError(
            "未配置 DEEPSEEK_API_KEY。请在 .env 填入 Key，或确认本地 Ollama 可用；"
            "本地也不可用时会退回静态书页 + TTS 音频。")
    from backend import cloud_guard
    model = str(payload.get("model") or "")
    if not cloud_guard.confirm_cloud(category, detail=f"（{model}）"):
        raise cloud_guard.CloudDenied(
            f"云端 {category} 调用未获授权")
    headers = {
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(f"{DEEPSEEK_BASE_URL}/chat/completions",
                                 headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"].strip()

    if parse_json:
        # 提取JSON
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass
        return {"raw": content}
    return content
