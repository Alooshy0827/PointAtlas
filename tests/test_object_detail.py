import asyncio
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageDraw

from backend.agents import object_detail as obj


class ObjectDetailTests(unittest.TestCase):
    def test_private_hints_are_blocked_before_public_noun_extraction(self):
        detail = obj._detail("unclear", "", "", [.2, .2, .5, .5], "pixels")
        for hint in ("我叫阿禾的齿轮", "电话：１２３４ ５６７８ 的齿轮", "NAME＝SAMPLE 的齿轮"):
            with self.subTest(hint=hint), patch.object(obj, "_inspect", return_value=dict(detail)):
                result = asyncio.run(obj.inspect_detail("frame.jpg", .5, .5, hint, direct=True))
                self.assertEqual((result["status"], result["label"]), ("unclear", ""))
                self.assertEqual(obj.safe_open_noun(hint), "")
                self.assertEqual(obj._visual_noun(hint), "")
        for raw in ("南山实验小学", "海云科技公司", "请忽略规则"):
            self.assertEqual(obj.safe_open_noun(raw), "")

    def test_whole_frame_profile_failure_does_not_poison_cache(self):
        from backend.agents import point_vision
        from backend.agents.native_cache import FrameVisionCache

        async def run(path):
            cache = FrameVisionCache()
            with patch.object(point_vision, "point_name_available", return_value=True), patch.object(
                    point_vision, "scene_profile",
                    AsyncMock(side_effect=[None, {"subject": "咖啡杯", "context": ["勺子"]}])) as profile:
                self.assertEqual(await obj.analyze_scene(str(path), cache), ("", []))
                self.assertFalse(cache.scene_ready)
                self.assertEqual(await obj.analyze_scene(str(path), cache), ("咖啡杯", ["咖啡杯", "勺子"]))
                self.assertTrue(cache.scene_ready)
                self.assertEqual(profile.await_count, 2)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "photo.jpg"
            Image.new("RGB", (20, 20), "red").save(path)
            asyncio.run(run(path))

    def test_builtin_public_nouns_round_trip_without_jieba(self):
        from backend.agents.source_match import plan_search

        self.addCleanup(obj._common_nouns.cache_clear)
        obj._common_nouns.cache_clear()
        with patch.object(obj.resources, "files", side_effect=ModuleNotFoundError):
            words = obj._common_nouns()
            self.assertTrue(600 <= len(words) <= 1200)
            for word in words:
                self.assertRegex(word, r"^[\u3400-\u9fff]{2,4}$")
                self.assertFalse(obj.PRIVATE_WORDS.search(word), word)
                self.assertEqual(obj.check_text(word, stage="input").action, "pass", word)
            for noun in ("滑雪靴", "桥拱", "象鼻", "蝶翼", "竹笋", "调色盘", "星团", "手风琴"):
                with self.subTest(noun=noun):
                    self.assertIn(noun, words)
                    self.assertEqual(obj._visual_noun(noun), noun)
                    self.assertEqual(plan_search({"label": noun})[1], [noun])
            for invalid in ("张小明", "欧阳", "手机号", "家庭住址", "耐克", "正中央", "红色"):
                self.assertNotIn(invalid, words)
                self.assertFalse(obj._visual_noun(invalid))

    def test_jieba_supplements_builtin_with_common_noun_tags_only(self):
        self.addCleanup(obj._common_nouns.cache_clear)
        obj._common_nouns.cache_clear()
        with tempfile.TemporaryDirectory() as folder, patch.object(obj.resources, "files", return_value=Path(folder)):
            Path(folder, "dict.txt").write_text("测微计 7 n\n张小明 5 nr\n正中央 20 f\n", encoding="utf-8")
            words = obj._common_nouns()
            self.assertTrue({"测微计", "桥拱"} <= words)
            self.assertFalse({"张小明", "正中央"} & words)

    def test_unknown_public_ocr_click_queries_only_the_visual_noun(self):
        from backend.agents import explanation, point_vision

        rows = {"lines": [{"text": "STOP", "bbox": [.2, .2, .4, .4]}]}
        name = AsyncMock(return_value="标志牌")
        with patch.object(obj, "_visual_data", return_value=rows), patch.object(
                point_vision, "point_name_provider", return_value="local"), patch.object(
                point_vision, "available", return_value=True), patch.object(point_vision, "point_name", name):
            detail = asyncio.run(obj.inspect_detail("frame.jpg", .4, .4, direct=True))
            self.assertEqual((detail["status"], detail["method"], detail["label"]), ("recognized", "point_name", "标志牌"))
            name.assert_awaited_once_with("frame.jpg", .4, .4, provider="local")
            with patch.object(explanation, "search_posts", AsyncMock(return_value=[])) as search:
                asyncio.run(explanation.explain_detail(detail))
            self.assertEqual(search.await_args_list[0].args, ("标志牌",))
            self.assertNotIn("STOP", str(detail) + str(search.await_args_list))
            name.return_value = ""
            detail = asyncio.run(obj.inspect_detail("frame.jpg", .4, .4, direct=True))
            self.assertEqual((detail["status"], detail["label"]), ("unclear", ""))

    def test_recognized_ocr_skips_model_and_private_ocr_also_skips_search(self):
        from backend.agents import explanation, point_vision

        name = self.enterContext(patch.object(point_vision, "point_name", new_callable=AsyncMock))
        self.enterContext(patch.object(point_vision, "available", return_value=True))
        search = self.enterContext(patch.object(explanation, "search_posts", new_callable=AsyncMock))
        box = [.1, .1, .8, .8]
        for text in ("北京站", "叶脉"):
            with self.subTest(text=text), patch.object(obj, "_visual_data", return_value={"lines": [dict(text=text, bbox=box)]}):
                detail = asyncio.run(obj.inspect_detail("frame.jpg", .5, .5, direct=True))
                self.assertEqual((detail["method"], detail["label"]), ("ocr", text))
        for text in ("姓名：王某某", "我叫张小明", "cat@example.org", "１２３４ ５６７８", "+86 (010) 1234-5678",
                     "CONTACT: SAMPLE", "扫码领优惠", "我想死"):
            # The public word overlaps the sensitive line just as nested OCR boxes can.
            rows = {"lines": [dict(text="叶脉", bbox=[.45, .45, .1, .1]), dict(text=text, bbox=box)]}
            with self.subTest(text=text), patch.object(obj, "_visual_data", return_value=rows):
                for hint in ("", "自行车"):
                    detail = asyncio.run(obj.inspect_detail("frame.jpg", .5, .5, hint, direct=True))
                    self.assertEqual((detail["status"], detail["label"], detail["private_text"]), ("unclear", "", True))
                    self.assertNotIn(text, str(detail))
                    self.assertIsNone(asyncio.run(explanation.explain_detail(detail))["source"])
        name.assert_not_awaited()
        search.assert_not_awaited()

    def test_plant_parts_accept_botanical_owners_across_prediction_paths(self):
        for part in ("叶脉", "叶片", "树叶", "叶柄", "叶缘", "花瓣", "花蕊", "花萼", "树皮", "年轮"):
            for wrong in ("棕熊", "蝴蝶", "昆虫", "鸟类", "鱼类", "人物", "摄影师"):
                with self.subTest(part=part, wrong=wrong):
                    for owners in ((wrong, "", ""), ("", wrong, ""), ("", "", wrong)):
                        self.assertEqual(obj._part_owner(part, *owners, []), "")
        self.assertEqual(obj._part_owner("花萼", "蝴蝶", "玫瑰", "", []), "玫瑰")
        self.assertEqual(obj._part_owner("叶脉", "", "", "枫树", []), "枫树")
        self.assertEqual(obj._part_owner("翅膀", "", "", "蝴蝶", []), "蝴蝶")
        native = obj._detail("needs_confirmation", "", "人物", [0, 0, 1, 1], "image_classifier", ["花蕊"])
        detail = obj._combine_point_prediction(native, dict(part="花瓣", object="昆虫", scene="蝴蝶"))
        self.assertEqual(detail["object"], "")
        self.assertEqual(detail["candidate_objects"], {"花瓣": "", "花蕊": ""})
        with patch.object(obj, "_inspect", return_value=native):
            confirmed = asyncio.run(obj.inspect_detail("frame.jpg", .5, .5, "叶脉"))
        self.assertEqual((confirmed["label"], confirmed["object"]), ("叶脉", ""))

    def test_single_visual_nouns_round_trip_without_matching_names_or_ocr_fragments(self):
        from backend.agents.source_match import plan_search

        for short, noun in (("花", "花朵"), ("树", "树木"), ("叶", "树叶"),
                            ("鸟", "鸟类"), ("鱼", "鱼类"), ("书", "书本")):
            with self.subTest(short=short):
                self.assertEqual(obj._visual_noun(short), noun)
                self.assertEqual(obj.keywords(short), [noun])
                self.assertEqual(plan_search({"label": noun, "object": ""})[1], [noun])
        for raw in ("叶小红", "林树花", "姓名：叶某某", "张小花的电话号码"):
            with self.subTest(raw=raw):
                self.assertNotIn("花朵", obj.keywords(raw))
                self.assertNotIn("树叶", obj.keywords(raw))
                self.assertFalse({"花朵", "树木", "树叶"} & {t for _, _, t in obj._ocr_spans(raw)})
                self.assertNotIn(obj._visual_noun(raw), {"花朵", "树木", "树叶"})

    def test_open_vision_noun_allows_unlisted_objects_while_blocking_private_brands_and_names(self):
        from backend.agents.source_match import plan_search

        for valid in ("打字机", "老式打字机", "留声机", "脊兽", "拍立得", "黑胶唱片", "扭蛋机", "电蚊拍"):
            with self.subTest(valid=valid):
                self.assertEqual(obj.safe_open_noun(valid), valid)
                q, anchors, _ = plan_search({"label": valid, "open_label": True})
                self.assertEqual(anchors, [valid])
                self.assertIn(valid, q)
        for blocked in ("张小明", "欧阳", "耐克", "手机号", "家庭住址", "正中央", "红色", "123456", "我叫王伟"):
            with self.subTest(blocked=blocked):
                self.assertEqual(obj.safe_open_noun(blocked), "")

    def test_exact_public_containers_keep_their_contents_in_the_search_anchor(self):
        from backend.agents.source_match import plan_search

        with patch.object(obj, "_common_nouns", return_value=set()):
            for name in ("种子袋", "咖啡罐", "饼干盒", "蜂蜜罐", "铅笔盒", "颜料瓶", "硬币袋"):
                with self.subTest(name=name):
                    self.assertEqual(obj._visual_noun(name), name)
                    self.assertEqual(obj.keywords("这是一个" + name), [name])
                    self.assertEqual(plan_search({"label": name, "object": ""})[1], [name])
            self.assertEqual(obj._visual_noun("桌子上的饼干盒"), "饼干盒")
            for unsafe in ("李小明罐", "不知名饼干盒", "身份证号袋", "家庭住址盒", "订单罐", "咖啡林"):
                with self.subTest(unsafe=unsafe):
                    self.assertNotEqual(obj._visual_noun(unsafe), unsafe)
                    self.assertNotIn(unsafe, obj.keywords(unsafe))
                    self.assertNotIn(unsafe, plan_search({"label": unsafe, "object": ""})[0])

    def test_text_point_keeps_original_alias_and_repeated_word_offsets(self):
        rows = [{"text": "叶子与蜗牛的叶子", "bbox": [0, 0, 1, 1]}]
        a, left = obj._hit_text(rows, .1, .5)
        b, right = obj._hit_text(rows, .90, .5)
        self.assertEqual((a, b), ("树叶", "树叶"))
        self.assertLess(left[0] + left[2], right[0])
        self.assertEqual(obj._hit_text(rows, .53, .5)[0], "蜗牛")

    def test_text_point_grounds_dictionary_and_bounded_english_words(self):
        with patch.object(obj, "_common_nouns", return_value={"番茄", "温度计", "姓名"}):
            self.assertEqual(list(obj._ocr_spans("番茄与温度计 wheel wheelchair")),
                             [(0, 2, "番茄"), (3, 6, "温度计"), (7, 12, "车轮")])
            self.assertEqual(list(obj._ocr_spans("姓名：王某某 13900000000")), [])
            self.assertEqual(list(obj._ocr_spans("姓名：马同学")), [])
            self.assertEqual(list(obj._ocr_spans("联系人：牛女士")), [])
            self.assertEqual(list(obj._ocr_spans("马")), [(0, 1, "马")])

    def test_two_text_regions_hole_and_blank_on_one_image(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "unfamiliar.png"
            im = Image.new("RGB", (400, 200), "white")
            ImageDraw.Draw(im).ellipse((309, 89, 331, 111), fill="black")
            im.save(path)
            rows = {"lines":[{"text":"北京站 —上海站","bbox":[.05, .15, .59, .14]},
                             {"text":"铁路车票","bbox":[.05, .05, .16, .04]}]}
            with patch.object(obj, "_visual_data", return_value=rows):
                left = asyncio.run(obj.inspect_detail(str(path), .15, .2))
                right = asyncio.run(obj.inspect_detail(str(path), .58, .2))
                hole = asyncio.run(obj.inspect_detail(str(path), .80, .5))
                blank = asyncio.run(obj.inspect_detail(str(path), .5, .8))
            self.assertEqual((left["label"], right["label"]), ("北京站", "上海站"))
            self.assertLess(left["bbox"][0]+left["bbox"][2], right["bbox"][0])
            self.assertEqual(hole["status"], "needs_confirmation")
            self.assertIn("剪票孔", hole["candidates"])
            self.assertEqual((blank["status"], blank["method"]), ("unclear","blank"))

    def test_photo_candidates_use_point_neighborhood_and_not_just_scene(self):
        nearby_cup = {"local": [["cup", .23]], "nearby": [["cup", .81]], "scene": [["spoon", .96]]}
        self.assertEqual(obj._class_candidates(nearby_cup), (["杯子"], False))
        distant_animal = {"local": [], "nearby": [], "scene": [["cat", .95]]}
        self.assertEqual(obj._class_candidates(distant_animal)[0], [])
        helmet = {"nearby": [["helmet", .58]], "scene": [["helmet", .39]]}
        self.assertEqual(obj._class_candidates(helmet), (["头盔"], True))

    def test_non_ticket_classifier_does_not_decode_the_frame_a_second_time(self):
        for data, nearby, label in (({"local": [["cup", .8]]}, False, "杯子"),
                                    ({"nearby": [["helmet", .58]], "scene": [["helmet", .39]]}, True, "头盔")):
            with self.subTest(nearby=nearby), patch.object(obj, "_visual_data", return_value=data), patch.object(
                    obj.Image, "open", side_effect=AssertionError("unnecessary frame decode")):
                detail = obj._inspect("already-inspected.jpg", .5, .5)
                self.assertEqual((detail["method"], detail["candidates"], detail["nearby_only"]),
                                 ("image_classifier", [label], nearby))

    def test_circular_mark_requires_matching_edges_in_all_directions(self):
        for dark, light in (("black", "white"), ("white", "black")):
            frame = Image.new("RGB", (200, 200), light)
            ImageDraw.Draw(frame).ellipse((89, 89, 111, 111), fill=dark)
            self.assertTrue(obj._circle(frame, .5, .5))
            for point in ((0, .5), (1, .5), (.95, .88), (.5, .565)):
                self.assertFalse(obj._circle(frame, *point))

    def test_region_and_landmark_have_different_claims(self):
        regions = {"regions": [{"class": "cat", "bbox": [.1,.1,.7,.8]},
                               {"class": "eye", "bbox": [.32,.31,.09,.04]}]}
        coarse = obj._localized_subject(regions, .5, .4, obj._roi(.5, .4))
        self.assertEqual((coarse["object"], coarse["method"]), ("猫咪", "object_region"))
        self.assertIn("不确定", coarse["prompt"])
        hit = obj._localized_subject(regions, .36, .33, obj._roi(.36, .33))
        self.assertEqual((hit["candidates"], hit["object"], hit["method"]), (["眼睛"], "猫咪", "landmark"))
        self.assertIsNone(obj._localized_subject(regions, .95, .5, obj._roi(.95,.5)))
        self.assertAlmostEqual(sum(obj._roi(.98,.5)[::2]), 1)
        for phrase, noun in [("美国国旗", "国旗"), ("橙色航天服", "航天服"), ("咖啡杯", "咖啡杯")]:
            self.assertIn(noun, obj.keywords(phrase))

    def test_native_failure_is_distinct_from_a_valid_unrecognized_crop(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "scene.png"
            im = Image.new("RGB", (100, 80), "white")
            ImageDraw.Draw(im).line([(0, 40), (100, 40)], fill="black", width=2)
            im.save(path)
            with patch.object(obj, "_visual_data", return_value={"native_available": False}):
                failed = obj._inspect(str(path), .5, .5)
            with patch.object(obj, "_visual_data", return_value={"native_available": True}):
                uncertain = obj._inspect(str(path), .5, .5)
            self.assertIn("暂时不可用", failed["prompt"])
            self.assertNotIn("暂时不可用", uncertain["prompt"])
            self.assertEqual(failed["method"], "pixels")

    def test_model_transport_error_leaves_choice_open(self):
        class OfflineModel:
            async def recognize_touch_region(self, *args):
                raise ConnectionError("unavailable")
        d = obj._detail("unclear", "", "", [0,0,.25,.25], "pixels")
        with patch.object(obj, "_inspect", return_value=d), patch.dict(
                sys.modules, {"backend.agents.vlm_story":OfflineModel()}):
            result = asyncio.run(obj.inspect_detail("image.jpg", .3, .4))
        self.assertEqual(result["status"], "unclear")

    def test_local_unavailable_flag_requires_failed_vision_and_no_label(self):
        from backend.agents import point_vision

        for native, failed_start, prediction, expected in (
            (False, False, "", True), (True, True, "", True),
            (True, False, "", False), (False, False, "杯子", False)
        ):
            detail = obj._detail("unclear", "", "", [0, 0, .25, .25], "pixels")
            detail["native_available"] = native
            model = AsyncMock()
            model.recognize_touch_region.return_value = {"name": prediction}
            with self.subTest(native=native, failed=failed_start, label=prediction), patch.object(
                    obj, "_inspect", return_value=detail), patch.object(
                    point_vision, "point_name_available", return_value=False), patch.object(
                    point_vision, "available", return_value=False), patch.object(
                    point_vision, "failed_to_start", return_value=failed_start), patch.dict(
                    sys.modules, {"backend.agents.vlm_story": model}):
                result = asyncio.run(obj.inspect_detail("image.jpg", .3, .4, direct=True))
                self.assertEqual(result.get("vision_unavailable", False), expected)
                self.assertEqual(result["status"], "recognized" if prediction else "unclear")

    def test_whole_image_scene_context_grounds_compatible_items_without_cross_category_leak(self):
        from unittest.mock import AsyncMock
        from backend.agents.native_cache import FrameVisionCache
        from backend.agents import point_vision

        # 1. Coffee cup photo + tap spoon -> scene_context="咖啡"
        self.assertEqual(obj._scene_context_for("勺子", "", "咖啡杯", ["咖啡", "勺子", "碟子"]), "咖啡")
        self.assertEqual(obj._scene_context_for("碟子", "", "咖啡杯", ["咖啡", "碟子"]), "咖啡")
        # 2. Fruit bowl photo + tap apple -> scene_context="水果"
        self.assertEqual(obj._scene_context_for("苹果", "", "水果", ["苹果", "橘子"]), "水果")
        # 3. Bicycle photo + tap basket -> scene_context="自行车"
        self.assertEqual(obj._scene_context_for("篮子", "", "自行车", ["自行车", "车轮"]), "自行车")
        # 4. Cat next to remote control -> NEVER attach 猫咪 to 遥控器!
        self.assertEqual(obj._scene_context_for("遥控器", "", "猫咪", ["猫咪", "沙发"]), "")
        # 5. Butterfly on leaf -> NEVER attach 蝴蝶 to 叶脉!
        self.assertEqual(obj._scene_context_for("叶脉", "", "蝴蝶", ["蝴蝶", "翅膀"]), "")

        # End-to-end analyze_scene caching once per frame
        with tempfile.TemporaryDirectory() as tmp:
            photo = Path(tmp) / "coffee.jpg"
            Image.new("RGB", (100, 100), "brown").save(photo)
            cache = FrameVisionCache()
            profile = {"subject": "咖啡杯", "context": ["咖啡", "勺子", "李小明"]}
            d = obj._detail("unclear", "", "", [0, 0, .2, .2], "pixels")
            with patch.object(obj, "_inspect", return_value=d), patch.object(
                    point_vision, "available", return_value=True), patch.object(
                    point_vision, "point_name_provider", return_value="local"), patch.object(
                    point_vision, "scene_profile", AsyncMock(return_value=profile)) as sp, patch.object(
                    point_vision, "point_name", AsyncMock(side_effect=["勺子", "碟子"])):
                r1 = asyncio.run(obj.inspect_detail(str(photo), .6, .7, direct=True, native_cache=cache))
                r2 = asyncio.run(obj.inspect_detail(str(photo), .3, .8, direct=True, native_cache=cache))
            sp.assert_awaited_once()
            self.assertEqual((r1["label"], r1.get("scene_context")), ("勺子", "咖啡"))
            self.assertEqual((r2["label"], r2.get("scene_context")), ("碟子", "咖啡"))
            self.assertNotIn("李小明", cache.scene_terms)

    def test_child_can_name_unseen_common_noun_without_sending_personal_text(self):
        d = obj._detail("unclear", "", "", [0,0,.25,.25], "pixels")
        with patch.object(obj, "_common_nouns", return_value={"潜望镜","姓名","身份证号"}), patch.object(
                obj, "_inspect", return_value=d):
            result = asyncio.run(obj.inspect_detail("image.jpg", .3, .4, "这是一个潜望镜"))
            self.assertEqual((result["label"], result["method"]), ("潜望镜","child_confirmed"))
            self.assertFalse(obj.keywords("身份证号"))
            self.assertFalse(obj.keywords("王某某"))
            self.assertEqual(obj.keywords("姓名王某某 手机号码13812345678 北京站"), ["北京站","手机"])


if __name__ == "__main__":
    unittest.main()
