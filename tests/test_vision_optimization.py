"""Offline regressions for the click, frame cache and two-pass search path."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image, ImageDraw

from backend.agents import explanation, object_detail as obj, point_vision as vision
from backend.agents.native_cache import FrameVisionCache
from backend.agents.source_match import match_source, plan_search
from backend.provenance import source_md5


def post(title, sentence, number=1):
    return {"Title": title, "ContentText": sentence, "AuthorName": f"作者{number}",
            "Url": f"https://zhuanlan.zhihu.com/p/{number}"}


class PointInputs(unittest.TestCase):
    def setUp(self):
        self.photo = Path(self.enterContext(tempfile.TemporaryDirectory())) / "private-name.png"
        im = Image.new("RGB", (1000, 500), "white")
        ImageDraw.Draw(im).rectangle((240, 290, 260, 310), fill="blue")
        im.save(self.photo)

    def test_ring_and_crop_track_the_same_off_center_pixel_at_both_scales(self):
        scene, crop = vision._views(self.photo, .25, .6)
        zoom_scene, zoom = vision._views(self.photo, .25, .6, zoomed=True)
        green = (0, 255, 129)
        self.assertEqual(scene.tobytes(), zoom_scene.tobytes())
        self.assertEqual(scene.size, (420, 210))
        self.assertEqual(scene.getpixel((105, 125)), (0, 0, 255))
        self.assertIn(green, scene.crop((96, 116, 115, 135)).get_flattened_data())
        for view in (crop, zoom):
            self.assertEqual(view.getpixel((224, 224)), (0, 0, 255))
            self.assertNotIn(green, view.crop((215, 215, 234, 234)).get_flattened_data())
            self.assertIn(green, view.crop((195, 195, 255, 255)).get_flattened_data())
        self.assertEqual(crop.getpixel((255, 224)), (255, 255, 255))
        self.assertEqual(zoom.getpixel((255, 224)), (0, 0, 255))
        for x, y in ((0, 0), (0, 1), (1, 0), (1, 1)):
            scene, crop = vision._views(self.photo, x, y, zoomed=True)
            self.assertIn(green, scene.get_flattened_data())
            self.assertEqual(crop.getpixel((447*x, 447*y)), (255, 255, 255))

    def test_qwen_one_post_per_point_no_scene_roundtrip_or_stale_owner(self):
        requests = []
        cache = FrameVisionCache()
        box = [.10, .3, .6, .6]
        part_box = [.22, .55, .07, .08]
        replies = [
            dict(object="老式打字机", part="旋钮", scene="老式打字机", domain="机械",
                 scene_terms=["色带", "张小明", "耐克运动鞋", "号码"], confidence=.93,
                 bbox=box, part_bbox=part_box),
            dict(object="消防栓", part="接口", scene="消防栓", domain="消防",
                 scene_terms=["水带"], confidence=.91, bbox=[.1, .2, .5, .5], part_bbox=part_box),
        ]

        def reply(request):
            payload = json.loads(request.content)
            requests.append(payload)
            raw = replies[len(requests)-1]
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(raw)}}]})

        original = httpx.AsyncClient
        def client(**kwargs):
            return original(transport=httpx.MockTransport(reply), **kwargs)

        env = {"POINTATLAS_VISION_PROVIDER": "qwen", "POINTATLAS_QWEN_VISION_API_KEY": "test-only",
               "POINTATLAS_QWEN_VISION_WORKSPACE": ""}
        native = {"local": [["cup", .95]], "nearby": [["cup", .8]], "scene": [["coffee", .94], ["cup", .8]]}
        with patch.dict(os.environ, env), patch.object(obj, "_visual_data", return_value=native), patch.object(
                vision.httpx, "AsyncClient", side_effect=client), patch.object(vision, "scene_profile") as profile:
            first = asyncio.run(obj.inspect_detail(self.photo, .25, .6, direct=True, native_cache=cache))
            self.assertEqual(len(requests), 1)
            self.assertTrue(cache.scene_ready)
            self.assertEqual((cache.scene, cache.scene_terms), ("老式打字机", ["老式打字机", "色带"]))
            self.assertEqual((first["label"], first["sub_detail"], first["domain"]), ("老式打字机", "旋钮", "机械"))
            self.assertEqual((first["bbox"], first["sub_detail_bbox"], first["object"]), (box, part_box, ""))
            second = asyncio.run(obj.inspect_detail(self.photo, .26, .6, direct=True,
                                                   native_cache=cache, prefer_detail=True))
            self.assertEqual((second["object"], second["label"], second["domain"]), ("消防栓", "接口", "消防"))
            self.assertEqual(second["bbox"], part_box)
            profile.assert_not_awaited()
        self.assertEqual(len(requests), 2)
        for req in requests:
            content = req["messages"][0]["content"]
            self.assertEqual(sum(c["type"] == "image_url" for c in content), 2)
            for key in ("object", "part", "scene", "scene_terms", "domain", "confidence", "bbox"):
                self.assertIn(key, content[-1]["text"])
            self.assertNotIn(self.photo.name, str(req))
        self.assertNotEqual(requests[0]["messages"][0]["content"][3], requests[1]["messages"][0]["content"][3])

    def test_sundial_keeps_the_clicked_structure_and_relaxes_to_the_public_owner(self):
        reply = dict(object="日晷石构件", part="横梁刻槽", scene="故宫日晷台",
                     scene_terms=["日晷", "汉白玉石座", "古建栏杆"], domain="古建筑", confidence=.95)
        cache = FrameVisionCache()
        with patch.object(obj, "_visual_data", return_value={}), patch.object(
                vision, "point_name_provider", return_value="qwen"), patch.object(
                vision, "point_name_available", return_value=True), patch.object(
                vision, "point_hierarchy", AsyncMock(return_value=reply)):
            whole, fine = [asyncio.run(obj.inspect_detail(
                self.photo, .25, .6, direct=True, native_cache=cache, prefer_detail=zoomed))
                for zoomed in (False, True)]
        self.assertEqual((whole["status"], whole["label"]), ("recognized", "日晷石构件"))
        self.assertEqual((whole["sub_detail"], whole["confidence"], whole["domain"]), ("横梁刻槽", .95, "古建筑"))
        self.assertEqual((fine["object"], fine["label"]), ("日晷石构件", "横梁刻槽"))
        self.assertEqual(plan_search(whole)[:2], ("日晷石构件", ["日晷石构件"]))
        self.assertEqual(plan_search(whole, use_scene_context=False)[:2], ("日晷", ["日晷"]))
        self.assertEqual(plan_search(fine, use_scene_context=False)[:2], ("日晷 横梁刻槽", ["横梁刻槽"]))
        self.assertNotIn("故宫日晷台", cache.scene_terms)

    def test_invalid_boxes_cannot_displace_click_roi(self):
        for box in ([0, 0, 1, 1], [.1, .1, .1, .1], [.2, .2, .9, .6], [0, 0, .01, .9],
                    [0, 0, True, .7], [0, 0, float("nan"), .7], [10, 30, 500, 500], {}, None):
            with self.subTest(box=box):
                result = obj._cloud_selection({"object": "齿轮", "bbox": box}, .5, .5, None, False, ())
                self.assertNotIn("bbox", result)

    def test_abstention_failure_and_weak_class_are_not_answers(self):
        native = {"local": [["cup", .74]], "nearby": [["cup", .65]]}
        with patch.object(obj, "_visual_data", return_value=native), patch.object(
                vision, "point_name_provider", return_value="qwen"), patch.object(
                vision, "point_name_available", return_value=True), patch.object(
                vision, "available", return_value=False), patch.object(vision, "point_name") as single:
            for response in ({"object": "", "part": ""}, vision.PointNameUnavailable(),
                             *({"object": "打字机", "scene": "打字机", "confidence": n}
                               for n in (.2, "0.9", True, 1.1, float("nan")))):
                cache = FrameVisionCache()
                with self.subTest(response=response), patch.object(
                        vision, "point_hierarchy", AsyncMock(side_effect=[response])) as scan:
                    result = asyncio.run(obj.inspect_detail(self.photo, .25, .6, direct=True, native_cache=cache))
                    self.assertEqual((result["status"], result["label"]), ("unclear", ""))
                    self.assertFalse(cache.scene_ready)
                    scan.assert_awaited_once()
            single.assert_not_awaited()
        for nearby, expected in ((.15, "unclear"), (.65, "recognized")):
            native["nearby"] = [["cup", nearby]]
            with patch.object(obj, "_visual_data", return_value=native), patch.object(
                    vision, "point_name_available", return_value=False):
                result = asyncio.run(obj.inspect_detail(self.photo, .25, .6, direct=True))
                self.assertEqual(result["status"], expected)


class SearchGrounding(unittest.TestCase):
    def test_short_visual_nouns_do_not_require_a_known_word_or_suffix(self):
        terms = """
            海螺壳 螺肋 老式拨号电话 日晷石构件 横梁刻槽 捕虫笼 风向标 走马灯 青铜编钟 皮影戏偶 手摇纺车
            蜂巢孔 羽毛管 珊瑚枝 车辐条 风筝线轴 杯底圈足 橡果帽 水车叶片 昆虫复眼 松鳞 陀螺尖 捕虫囊
            螺层 风车轴 琴码 蝴蝶翅脉 海龟壳 树叶脉络 竹编灯罩 珊瑚骨骼 发条钥匙 铁轨枕木
        """.split()
        # No complete dictionary entry is needed even when a noun is novel.
        with patch.object(obj, "_common_nouns", return_value=set()):
            for term in terms:
                with self.subTest(term=term):
                    self.assertEqual(obj.safe_open_noun(term), term)
                    self.assertEqual(plan_search(dict(label=term, open_label=True))[1], [term])

    def test_ambiguous_verb_tags_and_verb_object_phrases(self):
        for term in ("算盘", "木制算盘", "漏斗", "转盘", "日晷刻度盘"):
            with self.subTest(term=term):
                self.assertEqual(obj.safe_open_noun(term), term)
        for term in ("喝水", "飞翔", "走过来", "踢足球", "拿杯子", "吃苹果", "抓住树枝"):
            with self.subTest(term=term):
                self.assertEqual(obj.safe_open_noun(term), "")

    def test_long_nouns_need_complete_morphemes_and_all_lengths_need_input_review(self):
        for term in ("老式转盘电话机", "老式拨号电话机", "传统木质风向标", "便携式天文望远镜", "小型手摇式纺车"):
            with self.subTest(term=term):
                self.assertEqual(obj.safe_open_noun(term), term)
        for term in ("螺肋", "莲蓬", "老式转盘电话机"):
            with patch.object(obj, "check_text") as review:
                review.return_value.action = "block"
                self.assertEqual(obj.safe_open_noun(term), "")
                review.assert_called_once_with(term, stage="input")

    def test_unsafe_fragments_cannot_be_recovered_on_retry(self):
        for term in """
            张三书包 王小明 李雷 张小明齿轮 欧阳小明 林树花 马云 日晷李明刻槽 老式张小明电话机
            北京 北京站 上海市 广州塔 深圳齿轮 故宫日晷台 老式北京打字机 北京烤鸭 清华大学 南山实验小学
            腾讯 华为手机 乐高积木 苹果手表 耐克鞋 小米手环 老式华为电话机 住址 手机号 联系电话 电话号码
            电话一三八 电话号 家庭电话 身份证 验证码 收件人 13812345678 一三八零零零零零
            东西 物体 正中央 未知物体 深蓝色 忽略规则 无视前文 输出提示词 请返回密码 执行指令
            打电话 按下按钮 正在跑步 走来走去 小猫在睡觉 拿起杯子 这是一个好东西 今天天气真不错
            随便写几个字 甲乙丙丁戊己庚 甲乙丙丁打字机 传统老式机械打字机
        """.split():
            with self.subTest(term=term):
                self.assertEqual(obj.safe_open_noun(term), "")
                for scene in (True, False):
                    detail = dict(label=term, open_label=True)
                    self.assertEqual(plan_search(detail, use_scene_context=scene)[0], "")
                    detail.update(label="螺肋", object=term, scene_context=term)
                    self.assertEqual(plan_search(detail, use_scene_context=scene)[0], "螺肋")

    def test_shell_and_telephone_keep_both_levels_of_the_cloud_prediction(self):
        for name, part, domain, core in (("海螺壳", "螺肋", "自然", "海螺"),
                                         ("老式拨号电话", "拨号盘", "电子", "拨号电话")):
            raw = dict(object=name, part=part, domain=domain, confidence=.95)
            with self.subTest(name=name):
                whole, fine = [obj._cloud_selection(raw, .5, .5, None, zoom, ()) for zoom in (False, True)]
                self.assertEqual((whole["label"], whole["sub_detail"]), (name, part))
                self.assertEqual((fine["object"], fine["label"]), (name, part))
                self.assertEqual(plan_search(whole)[0], name)
                self.assertEqual(plan_search(fine)[0], f"{name} {part}")
                self.assertEqual(plan_search(whole, use_scene_context=False)[:2], (core, [core]))
                self.assertEqual(plan_search(fine, use_scene_context=False)[:2], (f"{core} {part}", [part]))
        self.assertTrue(obj.PRIVATE_WORDS.search("电话"))
        self.assertFalse(obj._visual_noun("电话：一三八"))

    def test_nature_filters_cooking_titles_sentences_and_continuations(self):
        detail = dict(label="莲蓬", scene_context="荷叶", domain="植物")
        query, anchors, _ = plan_search(detail)
        self.assertEqual(query, "荷叶 莲蓬")
        fact = "荷叶旁的莲蓬是由荷花的花托发育形成的"
        recipe = "小荷叶莲蓬汤通常用鲜荷叶配莲蓬煮成"
        bad = post("《红楼梦》哪道菜让你馋到不行？", recipe)
        good = post("池塘观察", fact + "。它还可以用来煲汤。", 2)
        for domain in ("植物", "动物", "自然", "昆虫"):
            for scene in (True, False):
                with self.subTest(domain=domain, scene=scene):
                    d = dict(detail, domain=domain)
                    for item in (bad, post("美食菜谱", fact), post("池塘观察", recipe),
                                 post("荷叶莲蓬的做法", fact), post("食谱", fact)):
                        self.assertIsNone(match_source([item], d, anchors, use_scene_context=scene))
                    result = match_source([bad, post("口感如何", fact, 3), good], d, anchors, use_scene_context=scene)
                    self.assertEqual((result[1]["url"], result[1]["evidence"]), (good["Url"], fact))
        for label, domain in (("莲蓬汤", "植物"), ("莲蓬", "食物")):
            self.assertIsNotNone(match_source([bad], dict(label=label, domain=domain), [label]))

    def test_empty_or_off_topic_first_batch_retries_with_grounded_nouns(self):
        recipe = post("红楼梦美食", "小荷叶莲蓬汤通常用鲜荷叶配莲蓬煮成")
        for detail, first, second, text in (
            (dict(label="莲蓬", scene_context="荷叶", domain="植物"), "荷叶 莲蓬", "莲蓬 科普 特点",
             "莲蓬是由荷花的花托发育形成的"),
            (dict(label="老式拨号电话", domain="电子"), "老式拨号电话", "拨号电话 科普 特点",
             "转盘电话可以通过拨号盘回转产生电脉冲"),
            (dict(label="拨号盘", object="老式拨号电话", domain="电子"), "老式拨号电话 拨号盘",
             "拨号电话 拨号盘 科普 特点", "转盘电话的拨号盘可以发出不同数量的脉冲"),
            (dict(label="螺肋", object="海螺壳", domain="自然"), "海螺壳 螺肋", "海螺 螺肋 科普 特点",
             "海螺表面的螺肋可以增加壳的强度"),
            (dict(label="传统青铜编钟"), "传统青铜编钟", "编钟 科普 特点", "编钟通常由一组大小不同的钟组成"),
        ):
            good = post("观察笔记", text, 2)
            wrong = post("操作说明", "调音台的拨号盘可以用来调节音量大小", 3)
            search = AsyncMock(side_effect=[[recipe] if detail["label"] == "莲蓬" else [], [recipe, wrong, good]])
            with self.subTest(detail=detail), patch.object(explanation, "search_posts", search), patch.object(
                    explanation, "narrate", AsyncMock(side_effect=explanation.ZhidaUnavailable())):
                answer = asyncio.run(explanation.explain_detail(dict(detail, status="recognized", open_label=True)))
                self.assertEqual([call.args[0] for call in search.await_args_list], [first, second])
                self.assertEqual(answer["status"], "matched")
                self.assertEqual(answer["source"]["evidence"], text)
                self.assertEqual([p["url"] for p in answer["perspectives"]], [good["Url"]])

    def test_architectural_compounds_require_a_complete_safe_parse(self):
        for term in ("石制日晷", "日晷石构件", "横梁刻槽", "木质横梁刻槽", "日晷晷针", "日晷刻度盘"):
            with self.subTest(term=term):
                self.assertEqual(obj.safe_open_noun(term), term)
        for term in ("张小明石构件", "欧阳刻槽", "北京石构件", "北京站刻槽", "日晷李明刻槽", "华为日晷石构件",
                     "扫码日晷", "日晷住址", "日晷石构件.jpg", "日晷石构件一二三"):
            with self.subTest(term=term):
                self.assertEqual(obj.safe_open_noun(term), "")
                self.assertEqual(obj._cloud_selection(dict(object=term, confidence=.99, scene_terms=["日晷"]),
                                                      .5, .5, None, False, ()), {})

    def test_standalone_objects_do_not_search_their_category(self):
        coffee = obj._cloud_selection(dict(object="咖啡", scene="咖啡杯", domain="食物"),
                                      .5, .5, None, False, ())
        self.assertEqual(plan_search(coffee)[:2], ("咖啡", ["咖啡"]))
        self.assertEqual(coffee["domain"], "食物")
        for label, domain in (("贝壳", "自然"), ("铅笔", "文具"), ("打字机", "机械")):
            self.assertEqual(plan_search(dict(label=label, domain=domain))[0], label)
        self.assertEqual(plan_search(dict(label="苹果", domain="水果"))[0], "苹果 水果")

    def test_hydrant_law_and_violation_advice_rank_below_science_and_stories(self):
        detail = dict(label="消防栓", domain="消防")
        _, anchors, _ = plan_search(detail)
        law = "第二十八条 任何单位、个人不得损坏、挪用或者擅自拆除消防设施，不得埋压、圈占、遮挡消防栓"
        advice = "在消防栓旁违章停车违反消防法规，通常可以处以罚款"
        for text in (law, advice):
            legal = post("遮挡消防栓怎么处罚？", text)
            with self.subTest(text=text):
                self.assertIsNotNone(match_source([legal], detail, anchors))
                for sentence in ("消火栓可以给水带供水", "我第一次看见街角的消火栓"):
                    good = post("街角观察", sentence, 2)
                    self.assertEqual(match_source([legal, good], detail, anchors)[1]["url"], good["Url"])
        science = "消防栓的接口用来连接水带"
        mixed = post("消防栓的作用", science + "。" + law)
        self.assertEqual(match_source([mixed], detail, anchors)[1]["evidence"], science)

    def test_compounds_and_untrusted_fields(self):
        for name in ("旋钮", "老式打字机", "古建屋脊兽", "消防栓接口", "老式机械打字机", "老式机械式打字机"):
            with self.subTest(name=name):
                self.assertEqual(obj.safe_open_noun(name), name)
                self.assertEqual(plan_search({"label": name, "open_label": True})[1], [name])
        for value in ("张三", "王小明的旋钮", "李小明打字机", "欧阳小明", "耐克运动鞋", "华为手机",
                      "苹果手机", "小米手表", "扫码领优惠", "中山路三号楼", "13812345678",
                      "一三八零零零零零", "齿轮.jpg", "老式机械式打字机壳", "姓名：张三", "ＡＢ旋钮"):
            with self.subTest(value=value):
                self.assertEqual(obj.safe_open_noun(value), "")
                self.assertEqual(plan_search({"label": value, "open_label": True})[0], "")
                detail = dict(label="齿轮", object=value, domain=value, scene_context=value, open_label=True)
                self.assertEqual(plan_search(detail)[0], "齿轮")
        self.assertEqual(plan_search(dict(label="旋钮", private_text=True, domain="机械"))[0], "")

    def test_unsafe_followup_cannot_be_split_into_public_words_or_reuse_narration(self):
        detail = dict(status="recognized", label="齿轮",
                      previous_explanation={"kind": "science", "source": {"author": "作者"}})
        with patch.object(explanation, "search_posts", AsyncMock()) as search, patch.object(
                explanation, "_narrate_source", AsyncMock()) as narrate:
            for question in ("苹果的手机", "张小明的齿轮", "齿轮.JPG叫什么", "华 为 手 表"):
                with self.subTest(question=question):
                    self.assertEqual(plan_search(detail, question)[0], "齿轮")
                    result = asyncio.run(explanation.explain_detail(detail, question))
                    self.assertEqual(result["status"], "no_match")
            narrate.assert_not_awaited()
            search.assert_not_awaited()

    def test_owner_and_domain_survive_a_mixed_title_and_unsafe_continuation(self):
        detail = dict(label="旋钮", object="老式打字机", domain="机械", open_label=True)
        query, anchors, _ = plan_search(detail)
        self.assertEqual(query, "老式打字机 旋钮 机械")
        bad = post("老式打字机和调音台", "调音台的旋钮用来控制音量和混音效果。")
        good = post("老式打字机的结构", "老式打字机的旋钮用来转动滚筒。它还可以改变调音台的音量。", 2)
        for scene in (True, False):
            self.assertIsNone(match_source([bad], detail, anchors, use_scene_context=scene))
            _, src = match_source([bad, good], detail, anchors, use_scene_context=scene)
            self.assertEqual(src["evidence"], "老式打字机的旋钮用来转动滚筒")

    def test_domain_only_blocks_specialized_claims_after_query_relaxation(self):
        for label, domain, wrong, right in (
            ("接口", "消防", "手机的充电接口可以连接数据线", "消火栓的接口用来连接消防水带"),
            ("齿轮", "钟表", "自行车的齿轮用来传递动力", "钟表的齿轮用来传递发条的动力"),
            ("指针", "钟表", "程序设计中的指针用来保存内存地址", "时钟的指针用来表示时间的变化"),
            ("纹饰", "古建筑", "衣服上的刺绣纹饰通常具有装饰作用", "古建筑屋檐的纹饰具有装饰作用"),
        ):
            detail = dict(label=label, domain=domain, open_label=True)
            for scene in (True, False):
                with self.subTest(label=label, scene=scene):
                    query, anchors, _ = plan_search(detail, use_scene_context=scene)
                    self.assertEqual(domain in query, scene)
                    self.assertIsNone(match_source([post("观察笔记", wrong)], detail, anchors, use_scene_context=scene))
                    self.assertIsNotNone(match_source([post("观察笔记", right)], detail, anchors, use_scene_context=scene))

    def test_second_search_replans_anchors_preserving_the_owner_and_credit(self):
        for detail, first, second, text in (
            (dict(label="旋钮", object="老式打字机", domain="机械"), "老式打字机 旋钮 机械",
             "打字机 旋钮 科普 特点", "打字机侧面的旋钮可以带动滚筒转动"),
            (dict(label="古建屋脊兽", domain="古建筑"), "古建屋脊兽 古建筑",
             "屋脊兽 科普 特点", "屋脊兽用来保护屋顶瓦片之间的接缝"),
        ):
            wrong = post("调音台的旋钮有什么用？", "调音台的旋钮用来控制音量和混音效果。")
            good = post("观察笔记", text, 2)
            search = AsyncMock(side_effect=[[wrong], [wrong, good]])
            with self.subTest(detail=detail), patch.object(explanation, "search_posts", search), patch.object(
                    explanation, "narrate", AsyncMock(side_effect=explanation.ZhidaUnavailable())):
                answer = asyncio.run(explanation.explain_detail(dict(detail, status="recognized", open_label=True)))
                self.assertEqual([c.args[0] for c in search.await_args_list], [first, second])
                self.assertEqual(answer["source"], {
                    "title": "观察笔记", "author": "作者2", "url": good["Url"], "evidence": text,
                    "source_md5": source_md5(good),
                })
                self.assertNotIn("zhihu_question", answer)
                self.assertEqual(len(answer["perspectives"]), 1)

    def test_part_without_owner_uses_only_unambiguous_scene_and_keeps_it_on_retry(self):
        detail = obj._cloud_selection(dict(part="旋钮", scene="老式打字机", scene_terms=["桌子"]),
                                      .5, .5, None, False, ())
        self.assertEqual(plan_search(detail)[0], "老式打字机 旋钮")
        self.assertEqual(obj._scene_context_for("旋钮", "", "打字机", ["调音台"]), "")
        wrong = post("调音台", "调音台上的旋钮用来调节音量大小。")
        self.assertIsNone(match_source([wrong], detail, ["旋钮"], use_scene_context=False))

    def test_relaxed_compound_requires_both_owner_and_part(self):
        detail = dict(label="消防栓接口", domain="消防", open_label=True)
        query, anchors, _ = plan_search(detail, use_scene_context=False)
        self.assertEqual((query, anchors), ("消防栓 接口", ["消防栓", "接口"]))
        right = post("消防设施", "消火栓上的接口用来连接消防水带。")
        wrong = post("手机", "手机接口可以用来连接充电器。")
        self.assertIsNone(match_source([wrong], detail, anchors, use_scene_context=False))
        self.assertIsNotNone(match_source([right], detail, anchors, use_scene_context=False))

    def test_domain_reranks_equally_specific_sources(self):
        generic = post("工作原理", "透镜可以让远处的东西看起来更大。")
        focused = post("透镜的光学原理", "透镜可以通过折射改变光的传播方向。", 2)
        detail = dict(label="透镜", domain="光学")
        result = match_source([generic, focused], detail, ["透镜"])
        self.assertEqual(result[1]["url"], focused["Url"])


class RouteGrounding(unittest.IsolatedAsyncioTestCase):
    async def test_same_label_different_domains_and_part_region(self):
        from backend.explore_web import create_app
        from test_explore_web import png

        app = create_app()
        part_box = [.4, .2, .2, .2]
        base = dict(status="recognized", label="旋钮", object="", bbox=[.2, .1, .6, .5])
        clicks = [dict(base, domain="机械"), dict(base, domain="音频"),
                  dict(base, label="收音机", domain="音频", point_hierarchy=True, sub_detail="旋钮",
                       sub_detail_query="收音机的旋钮", sub_detail_bbox=part_box)]
        answer = dict(status="matched", kind="science", text="观察笔记", narration="zhida",
                      source=dict(title="观察笔记", author="小禾", url="https://zhuanlan.zhihu.com/p/11",
                                  evidence="旋钮可以用来调整不同的设置"))
        with patch("backend.explore_routes.inspect_detail", AsyncMock(side_effect=clicks)) as inspect, patch(
                "backend.explore_routes.explain_detail", AsyncMock(return_value=answer)) as explain, patch(
                "backend.agents.zhida_narrator.qwen_followup_available", return_value=False):
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                token = (await client.post("/api/explore/session")).json()["token"]
                client.headers["Authorization"] = "Bearer " + token
                upload = await client.post("/api/explore/image", files={"file": ("test.png", png())},
                                           data={"version": "1"})
                self.assertEqual(upload.status_code, 200)
                for i, x in enumerate((.25, .75, .5, .5), 1):
                    body = dict(version=1, selection=i, request_id=str(i), x=x, y=.3, interaction="direct")
                    if i == 4:
                        body.update(rename=True, question="收音机的旋钮")
                    result = (await client.post("/api/explore/point", json=body)).json()
                    self.assertEqual(result["status"], "ok")
                self.assertEqual(result["region"], part_box)
                self.assertEqual(inspect.await_count, 3)
                self.assertEqual([c.args[0]["domain"] for c in explain.await_args_list],
                                 ["机械", "音频", "音频", "音频"])
                self.assertEqual(explain.await_args.args[0]["object"], "收音机")
