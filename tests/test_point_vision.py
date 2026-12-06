"""Point geometry and evidence merging in the ordinary-photograph pipeline."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, call, patch

import httpx
from PIL import Image, ImageDraw

from backend.agents.object_detail import _combine_point_prediction, _detail, _part_owner, _visual_noun, inspect_detail
from backend.agents import point_vision
from backend.agents import object_detail
from backend.agents.native_cache import FrameVisionCache


class PointVisionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"POINTATLAS_VISION_PROVIDER": "local"}))

    def test_landmark_does_not_force_a_wild_animal_into_cat_or_dog(self):
        d = _detail("needs_confirmation", "", "小狗", [.2,.2,.1,.1], "landmark", ["耳朵"])
        d.update(animal_box=[0,0,.98,.97], animal_scores={"fox": .93, "mammal": .97})
        with patch("backend.agents.object_detail._inspect", return_value=d), patch.object(
                point_vision, "scene_name", AsyncMock()) as called:
            r = asyncio.run(inspect_detail("photo.jpg", .2, .2, direct=True))
        self.assertEqual((r["object"], r["label"]), ("狐狸", "耳朵"))
        called.assert_not_awaited()

    def test_small_animal_is_verified_by_its_own_box_and_reused_on_same_frame(self):
        d = _detail("needs_confirmation", "", "小狗", [.2,.2,.1,.1], "landmark", ["眼睛"])
        box = [.10,.1,.15,.2]
        d.update(animal_box=box, animal_scores={"deer": .91})
        cache = FrameVisionCache()
        with patch("backend.agents.object_detail._inspect", return_value=d), patch.object(
                point_vision, "available", return_value=True), patch.object(
                point_vision, "scene_name", AsyncMock(return_value="狐狸")) as cropped:
            for x in (.15, .16):
                r = asyncio.run(inspect_detail("photo.jpg", x, .22, direct=True, native_cache=cache))
                self.assertEqual((r["object"], r["label"]), ("狐狸", "眼睛"))
        cropped.assert_awaited_once_with("photo.jpg", region=tuple(box))

    def test_foreground_pen_tip_keeps_single_name_and_uses_local_identify_for_owner(self):
        d = _detail("needs_confirmation", "", "猫咪", [.1, .1, .2, .2], "object_region", ["猫咪"])
        d.update(animal_box=[0, 0, .9, .9], animal_scores={"cat": .8})
        name = AsyncMock(return_value="笔尖")
        local_owner = AsyncMock(return_value={"object": "铅笔", "part": "橡皮"})
        with patch.dict(os.environ, {"POINTATLAS_VISION_PROVIDER": "deepseek",
                                     "POINTATLAS_DEEPSEEK_API_KEY": "test-only"}), patch(
                "backend.agents.object_detail._inspect", return_value=d), patch.object(
                point_vision, "available", return_value=True), patch.object(
                point_vision, "point_name", name), patch.object(point_vision, "identify", local_owner):
            result = asyncio.run(inspect_detail("photo.jpg", .3, .3, direct=True))
        self.assertEqual((result["label"], result["object"], result["method"]), ("笔尖", "铅笔", "point_name"))
        name.assert_awaited_once_with("photo.jpg", .3, .3, provider="deepseek")
        local_owner.assert_awaited_once_with("photo.jpg", .3, .3, need_scene=False)

    def test_species_needs_two_local_crops_and_a_clear_margin_over_other_subjects(self):
        agree = {"local": [("kitten", .73)], "nearby": [("adult_cat", .76)]}
        self.assertEqual(object_detail._agreed_crop_species(agree), "猫咪")
        for local, nearby in (
                ([("goat", .9)], [("horse", .95)]),
                ([("goat", .51)], [("goat", .97)]),
                ([("goat", .72), ("sheep", .63)], [("goat", .97)]),
                ([("goat", .82)], [("goat", .86), ("people", .81)]),
                ([], [("goat", .97)])):
            with self.subTest(local=local, nearby=nearby):
                data = {"local": local, "nearby": nearby, "scene": [("goat", .99)]}
                self.assertEqual(object_detail._agreed_crop_species(data), "")

    def test_direct_point_passes_local_species_only_for_animal_parts(self):
        with tempfile.TemporaryDirectory() as tmp:
            photo = Path(tmp) / "striped.png"
            im = Image.new("RGB", (120, 90), "white")
            ImageDraw.Draw(im).rectangle((60, 0, 119, 89), fill="black")
            im.save(photo)
            for name, local, expected, reads in (
                    ("耳朵", "horse", "马", 0),
                    ("镜片", "horse", "", 0),
                    ("耳朵", "sheep", "小狗", 1)):
                data = {"local": [(local, .82)], "nearby": [("horse", .94)], "scene": [("dog", .98)]}
                with self.subTest(name=name, local=local), patch.object(
                        object_detail, "_visual_data", return_value=data), patch.object(
                        point_vision, "available", return_value=True), patch.object(
                        point_vision, "point_name", AsyncMock(return_value=name)), patch.object(
                        point_vision, "scene_name", AsyncMock(return_value="小狗")) as scene:
                    result = asyncio.run(inspect_detail(photo, .5, .5, direct=True))
                    self.assertEqual((result["label"], result["object"]), (name, expected))
                    self.assertNotIn("_crop_species", result)
                    self.assertEqual(scene.await_count, reads)

    def test_foreground_control_does_not_classify_the_animal_behind_it(self):
        detail = _detail("needs_confirmation", "", "小狗", [.2, .2, .3, .3], "object_region", ["小狗"])
        detail.update(animal_box=[.1, .1, .4, .4], animal_scores={})
        scene = AsyncMock(return_value="犀牛")
        identify = AsyncMock(return_value={"object": "遥控器", "part": "按钮"})
        with patch.object(object_detail, "_inspect", return_value=detail), patch.object(
                point_vision, "available", return_value=True), patch.object(
                point_vision, "point_name", AsyncMock(return_value="按钮")), patch.object(
                point_vision, "scene_name", scene), patch.object(point_vision, "identify", identify):
            result = asyncio.run(inspect_detail("photo.jpg", .3, .3, direct=True))
        self.assertEqual((result["label"], result["object"]), ("按钮", "遥控器"))
        scene.assert_not_awaited()
        identify.assert_awaited_once_with("photo.jpg", .3, .3, need_scene=False)

    def test_missing_name_still_verifies_the_native_animal_fallback(self):
        detail = _detail("needs_confirmation", "", "小狗", [.2, .2, .3, .3], "object_region", ["小狗"])
        detail.update(animal_box=[.1, .1, .4, .4], animal_scores={})
        scene = AsyncMock(return_value="熊")
        with patch.object(object_detail, "_inspect", return_value=detail), patch.object(
                point_vision, "available", return_value=True), patch.object(
                point_vision, "point_name", AsyncMock(return_value="")), patch.object(
                point_vision, "scene_name", scene):
            result = asyncio.run(inspect_detail("photo.jpg", .3, .3, direct=True))
        self.assertEqual((result["label"], result["object"]), ("熊", "熊"))
        scene.assert_awaited_once_with("photo.jpg", region=(.1, .1, .4, .4))

    def test_prefer_complete_weight_pair_and_keep_legacy_install(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                point_vision.QWEN3_FILE_SIZES, {'language.gguf': 2, 'vision.gguf': 3}, clear=True):
            models = Path(directory)
            new = models / 'qwen3-vl-4b'
            new.mkdir()
            (new / 'language.gguf').write_bytes(b'ab')
            self.assertEqual(point_vision._installed_model_dir(models), models / 'point-vision')
            (new / 'vision.gguf').write_bytes(b'c')
            self.assertEqual(point_vision._installed_model_dir(models), models / 'point-vision')
            (new / 'vision.gguf').write_bytes(b'cde')
            self.assertEqual(point_vision._installed_model_dir(models), new)

    def test_click_label_selects_the_part_named_in_a_phrase(self):
        self.assertEqual(_visual_noun("蜗牛的触角"), "触角")
        self.assertEqual(_visual_noun("红色的自行车车轮"), "车轮")
        self.assertEqual(_visual_noun("相机的三脚架"), "三脚架")
        self.assertEqual(_visual_noun("无法判断是什么物体"), "")
        self.assertEqual(_visual_noun("棕色"), "")

    def test_independent_item_does_not_inherit_the_subject_of_the_photo(self):
        self.assertEqual(_part_owner("树叶", "", "树叶", "蝴蝶", []), "")
        self.assertEqual(_part_owner("头像", "", "硬币", "硬币", []), "硬币")
        self.assertEqual(_part_owner("耳朵", "兔子", "", "", []), "兔子")

    def test_direct_single_name_is_primary_over_a_native_class(self):
        d = _detail("needs_confirmation", "", "", [.1, .1, .3, .3], "image_classifier", ["外套"])
        with patch("backend.agents.object_detail._inspect", return_value=d), patch.object(
                point_vision, "available", return_value=True), patch.object(
                point_vision, "point_name", AsyncMock(return_value="纽扣")) as name, patch.object(
                point_vision, "identify", AsyncMock()) as pair, patch.object(
                point_vision, "scene_name", AsyncMock()) as scene:
            result = asyncio.run(inspect_detail("photo.jpg", .3, .4, direct=True))
        self.assertEqual((result["status"], result["label"], result["candidates"], result["method"]),
                         ("recognized", "纽扣", [], "point_name"))
        name.assert_awaited_once_with("photo.jpg", .3, .4, provider="local")
        pair.assert_not_awaited()
        scene.assert_not_awaited()

    def test_reuse_frame_scene_still_reads_the_new_point(self):
        posted = []
        def reply(request):
            body = json.loads(request.content)
            posted.append(body)
            if len(posted) == 5:
                raise httpx.ReadTimeout("scene timed out", request=request)
            content = '{"object":"衣服","part":"衣领"}' if 'response_format' in body else '宇航员'
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        client_type = httpx.AsyncClient
        def local_client(**kwargs):
            return client_type(transport=httpx.MockTransport(reply), **kwargs)

        im = Image.new('RGB', (32, 32))
        with patch.object(point_vision, 'available', return_value=True), patch.object(
                point_vision, '_url', 'http://local'), patch.object(point_vision, '_views', return_value=(im, im)), patch.object(
                point_vision.httpx, 'AsyncClient', side_effect=local_client):
            first = asyncio.run(point_vision.identify('same.jpg', .1, .2, need_scene=True))
            again = asyncio.run(point_vision.identify('same.jpg', .4, .9, need_scene=True,
                                                      scene_hint=first['scene']))
            timed_out = asyncio.run(point_vision.identify('other.jpg', .4, .9, need_scene=True))
        self.assertEqual([('response_format' in req) for req in posted], [True, False, True, True, False])
        self.assertEqual((again['scene'], again['part']), ('宇航员', '衣领'))
        self.assertEqual(timed_out, {'object': '衣服', 'part': '衣领'})

    def test_scene_only_uses_full_frame_and_no_proposed_class(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'large.png'
            scene = Image.new('RGB', (900, 450), 'green')
            ImageDraw.Draw(scene).rectangle((600, 20, 899, 430), fill='red')
            scene.save(path)
            scanner = AsyncMock(return_value='长颈鹿')
            with patch.object(point_vision, 'available', return_value=True), patch.object(
                    point_vision, '_read_scene', scanner):
                self.assertEqual(asyncio.run(point_vision.scene_name(path)), '长颈鹿')
                self.assertEqual(scanner.await_args.args[1].size, (420, 210))
                self.assertEqual(asyncio.run(point_vision.scene_name(path, region=(.80, .3, .19, .4))), '长颈鹿')
                region = scanner.await_args.args[1]
                self.assertEqual(region.getcolors(), [(region.width*region.height, (255, 0, 0))])
                self.assertEqual(asyncio.run(point_vision.scene_name(path, region=(.8, .2, 0, .3))), '')
                self.assertEqual(scanner.await_count, 2)

    def test_corner_focus_is_not_replaced_by_image_center(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'photo.png'
            im = Image.new('RGB', (400, 240), 'white')
            ImageDraw.Draw(im).rectangle((385, 226, 399, 239), fill='blue')
            im.save(p)
            scene, crop = point_vision._views(p, 1, 1)
            self.assertEqual(scene.size, (400, 240))
            self.assertEqual(crop.getpixel((447,447)), (0,0,255))
            self.assertEqual(crop.getpixel((224,224)), (255,255,255))

    def test_grounded_alternatives_keep_their_context(self):
        d = _detail('needs_confirmation', '', '', [.1,.1,.3,.3], 'image_classifier', ['头盔'])
        r = _combine_point_prediction(d, dict(part='玻璃', object='玻璃', scene='宇航员'))
        self.assertIn('头盔', r['candidates'])
        self.assertEqual(r['candidate_objects']['头盔'], '宇航员')
        self.assertEqual(r['candidate_objects']['玻璃'], '宇航员')

    def test_schema_placeholders_and_ambiguous_handle(self):
        d = _detail('needs_confirmation', '', '', [.1,.1,.3,.3], 'image_classifier', ['勺子', '杯子'])
        boilerplate = _combine_point_prediction(d, dict(part='主体', object='物体'))
        self.assertNotIn('主体', boilerplate['candidates'])
        handle = _combine_point_prediction(d, dict(part='把手', object='咖啡', scene='咖啡杯'))
        self.assertEqual(handle['candidate_objects']['把手'], '咖啡杯')
        from backend.agents.source_match import _scope_supported
        self.assertFalse(_scope_supported(['把手'], {'object': '咖啡杯','label': '把手'},
                                          '咖啡机手柄的挑选', '这种把手用于压紧粉碗。'))

    def test_no_model_files_keeps_the_web_service_usable(self):
        with tempfile.TemporaryDirectory() as d, patch.object(point_vision, 'MODEL_DIR', Path(d)), patch.object(
                point_vision, "_requested", True):
            with point_vision.local_model():
                self.assertFalse(point_vision.available())
                self.assertFalse(point_vision.failed_to_start())

    def test_unhealthy_server_ignoring_termination_still_allows_web_startup(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(point_vision, "ROOT", root))
        self.enterContext(patch.object(point_vision, "MODEL_DIR", root))
        self.enterContext(patch.object(point_vision.Path, "is_file", return_value=True))
        self.enterContext(patch.object(point_vision.socket, "socket"))
        self.enterContext(patch.object(point_vision.httpx, "Client"))
        self.enterContext(patch.object(point_vision.time, "monotonic", side_effect=[0, 51]))
        proc = self.enterContext(patch.object(point_vision.subprocess, "Popen")).return_value
        proc.poll.return_value = None
        proc.wait.side_effect = [point_vision.subprocess.TimeoutExpired("test server", 5), 1]
        proc.kill.side_effect = lambda: setattr(proc.poll, "return_value", 1)
        with self.assertLogs(point_vision.LOG, level="WARNING"), point_vision.local_model():
            self.assertTrue(point_vision.failed_to_start())
            self.assertFalse(point_vision.available())
        proc.terminate.assert_called_once()
        proc.kill.assert_called_once()
        self.assertFalse(point_vision.failed_to_start())

    def test_contextual_names_get_an_independent_scene_per_frame(self):
        cache = FrameVisionCache()
        native = _detail("unclear", "", "", [.1, .1, .3, .3], "pixels")
        name = AsyncMock(side_effect=["衣领", "徽章", "蝴蝶的翅膀", "眼睛"])
        scene = AsyncMock(side_effect=["宇航员", "猫咪"])
        with patch("backend.agents.object_detail._inspect", return_value=native), patch.object(
                point_vision, "available", return_value=True), patch.object(
                point_vision, "point_name", name), patch.object(point_vision, "scene_name", scene):
            results = [asyncio.run(inspect_detail("first.jpg", x, .5, direct=True, native_cache=cache))
                       for x in (.2, .3, .4)]
            results.append(asyncio.run(inspect_detail("next.jpg", .2, .5, direct=True,
                                                       native_cache=FrameVisionCache())))
        self.assertEqual([(r["label"], r["object"]) for r in results],
                         [("衣领", "宇航员"), ("徽章", "宇航员"), ("翅膀", "蝴蝶"), ("眼睛", "猫咪")])
        self.assertEqual(scene.await_args_list, [call("first.jpg"), call("next.jpg")])
        self.assertEqual(name.await_count, 4)
        self.assertEqual(cache.scene, "宇航员")

    def test_nearby_only_candidate_is_not_promoted_after_abstention_or_no_model(self):
        d = _detail("needs_confirmation", "", "", [.1, .1, .3, .3], "image_classifier", ["头盔"])
        d["nearby_only"] = True
        for available, label in ((True, ""), (True, "无法判断"), (False, "")):
            with self.subTest(available=available, label=label), patch(
                    "backend.agents.object_detail._inspect", return_value=d), patch.object(
                    point_vision, "available", return_value=available), patch.object(
                    point_vision, "point_name", AsyncMock(return_value=label)) as name, patch.object(
                    point_vision, "identify", AsyncMock()) as paired, patch.object(
                    point_vision, "focused_label", AsyncMock()) as zoom:
                result = asyncio.run(inspect_detail("photo.jpg", .33, .76, direct=True))
                self.assertEqual((result["status"], result["label"], result["candidates"]), ("unclear", "", []))
                self.assertEqual(name.await_count, int(available))
                paired.assert_not_awaited()
                zoom.assert_not_awaited()

    def test_explicit_cloud_falls_back_to_local_once_only_on_failure(self):
        d = _detail("needs_confirmation", "", "", [.1, .1, .3, .3], "image_classifier", ["头盔"])
        d["nearby_only"] = True
        outage = point_vision.PointNameUnavailable("temporary failure")
        scenarios = [([outage, "雨伞"], True, ["deepseek", "local"], "雨伞"),
                     ([outage, outage], True, ["deepseek", "local"], ""),
                     ([outage], False, ["deepseek"], ""),
                     ([""], True, ["deepseek"], "")]
        for responses, local_available, providers, label in scenarios:
            with self.subTest(responses=responses, local=local_available), patch.dict(
                    os.environ, {"POINTATLAS_VISION_PROVIDER": "deepseek", "POINTATLAS_DEEPSEEK_API_KEY": "test-only"}), patch(
                    "backend.agents.object_detail._inspect", return_value=d), patch.object(
                    point_vision, "available", return_value=local_available), patch.object(
                    point_vision, "point_name", AsyncMock(side_effect=responses)) as name:
                result = asyncio.run(inspect_detail("photo.jpg", .33, .76, direct=True))
                self.assertEqual((result["status"], result["label"]), ("recognized" if label else "unclear", label))
                self.assertEqual(name.await_args_list, [call("photo.jpg", .33, .76, provider=p) for p in providers])


if __name__ == '__main__':
    unittest.main()
