import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from backend.agents import source_match as sm
from backend.agents import zhihu_search as zs
from backend.provenance import source_md5


def row(text, title="蚕茧的用处", url="https://www.zhihu.com/question/10/answer/20"):
    return dict(ContentText=text, Title=title, AuthorName="观察者", Url=url)


class SourceMatchTests(unittest.TestCase):
    def test_search_and_matching_keep_open_terms_in_compound_labels_and_owners(self):
        query, anchors, _ = sm.plan_search({"label": "潜望镜的透镜座", "open_label": True})
        self.assertEqual((query, anchors), ("潜望镜 透镜座", ["潜望镜", "透镜座"]))
        owner = {"label": "螺丝", "object": "摆镜环架", "open_label": True}
        query, anchors, _ = sm.plan_search(owner)
        self.assertEqual(query, "摆镜环架 螺丝")
        unrelated = row("自行车的螺丝用来固定车架上的部件。", title="自行车结构")
        relevant = row("摆镜环架上的螺丝用来把支架固定在转轴上。", title="摆镜环架结构")
        self.assertIsNone(sm.match_source([unrelated], owner, anchors))
        self.assertIsNotNone(sm.match_source([relevant], owner, anchors))

    def test_enriched_excerpt_cannot_repeat_the_exact_previous_evidence(self):
        first = "贝壳的内侧常常有几层颜色不同的纹理"
        second = "这种纹理能够在光线照过来的时候变亮"
        item = row(first + "。" + second + "。", title="贝壳的纹理")
        prior = sm.match_source([item], {"label": "贝壳"}, ["贝壳"])[1]["evidence"]
        self.assertEqual(prior, first + "。" + second)
        self.assertIsNone(sm.match_source([item], {"label": "贝壳"}, ["贝壳"], previous_evidence=prior))

    def test_alternative_excludes_article_aliases_copied_claims_and_clipped_qualifiers(self):
        full = "水壶的壶嘴用来引导水流，但不能保证壶里的水已经放凉"
        refused = {"url": "https://www.zhihu.com/question/10/answer/20?from=search", "evidence": full}
        copied = [
            row("水壶可以储存和携带饮用水。", "水壶的用处", "https://zhihu.com/answer/20/"),
            row(full + "。", "水壶设计", "https://zhuanlan.zhihu.com/p/30"),
            row("水壶的壶嘴用来引导水流。", "观察水壶", "https://zhuanlan.zhihu.com/p/31"),
            row(full.replace("不能", "能") + "。", "水壶的材料", "https://zhuanlan.zhihu.com/p/32"),
        ]
        detail = dict(object="水壶", label="水壶")
        for item in copied:
            with self.subTest(url=item["Url"]):
                self.assertIsNone(sm.match_source([item], detail, ["水壶"], refused=refused, different_post=True))
        other = row("水壶的外壳有多层，中间常留有一层空气。", "水壶的结构", "https://zhuanlan.zhihu.com/p/20")
        match = sm.match_source(copied + [other], detail, ["水壶"], refused=refused, different_post=True)
        self.assertEqual(match[1]["url"], other["Url"])

    def test_source_owner_is_grounded_in_original_neighboring_sentences(self):
        detail = {"object": "猫咪", "label": "鼻子"}
        fact = "长长的鼻子用来吸水和搬运树枝。"
        text = "猫咪的窝里装有柔软的坐垫，它喜欢在这里睡觉。中午天气渐渐变热了。下午我们来到大象馆。大象伸出了它的鼻子。" + fact
        self.assertIsNone(sm.match_source([row(text, title="动物观察笔记")], detail, ["鼻子"]))
        self.assertIsNone(sm.match_source([row("猫咪正在花园里休息。\n\n" + fact, title="动物观察笔记")],
                                          detail, ["鼻子"]))
        supported = row("猫咪正在花园里休息。它的鼻子能够分辨多种气味。", title="动物观察笔记")
        self.assertEqual(sm.match_source([supported], detail, ["鼻子"])[1]["evidence"], "它的鼻子能够分辨多种气味")

    def test_shopping_titles_are_rejected_even_with_a_clean_factual_body(self):
        fact = "水壶的壶嘴用来引导水流，方便把水倒进杯子里。"
        for marker in ("推荐", "评测", "实测", "好物", "选购", "必买", "上新", "排行", "tOp 10",
                       "怎么选", "哪个牌子", "最值得", "剁手", "众筹", "种草", "双十一", "618"):
            with self.subTest(marker=marker):
                self.assertIsNone(sm.match_source([row(fact, title="水壶" + marker)], {}, ["水壶"]))
        self.assertEqual(sm.match_source([row(fact, title="水壶的结构")], {}, ["水壶"])[1]["evidence"], fact[:-1])

    def test_store_instructions_cannot_be_quoted_as_facts_or_paired_stories(self):
        for marker in ("淘宝", "京东", "拼多多", "店家", "下单", "购买链接", "售价"):
            with self.subTest(marker=marker):
                text = "水壶的壶嘴用来引导水流，详情可以看" + marker + "。"
                self.assertIsNone(sm.match_source([row(text)], {}, ["水壶"]))
        clean = "水壶的壶嘴通常比壶身窄。"
        self.assertEqual(sm.match_source([row("去淘宝看水壶。" + clean)], {}, ["水壶"])[1]["evidence"], clean[:-1])
        detail = {"label": "水壶"}
        _, anchors, focus = sm.plan_search(detail, "讲个故事")
        self.assertIsNone(sm.match_source([row("我在京东看到一个水壶。我带它回家。")], detail, anchors, focus))

    def test_real_animal_parts_do_not_use_toy_repairs(self):
        for animal in ("熊", "兔子", "海豚", "企鹅"):
            detail = {"object": animal, "label": "鼻子"}
            fact = animal + "的鼻子可以用来分辨各种气味。"
            for toy in ("玩具熊", "毛绒玩具", "娃娃", "玩偶", "公仔"):
                with self.subTest(animal=animal, toy=toy):
                    self.assertIsNone(sm.match_source([row(fact, title=toy + "的鼻子怎么修")], detail, ["鼻子"]))
                    self.assertIsNone(sm.match_source([row(toy + "需要修补。" + fact)], detail, ["鼻子"]))
            self.assertEqual(sm.match_source([row(fact, title="动物观察")], detail, ["鼻子"])[0], "science")
        repair = row("玩具熊的鼻子通常由一对扣件固定在布面上。", title="玩具熊的鼻子如何修理")
        for detail in ({"object": "玩具熊", "label": "鼻子"}, {"object": "熊", "label": "玩偶的鼻子"}):
            self.assertEqual(sm.match_source([repair], detail, ["鼻子"])[0], "science")
        ears = row("兔子毛绒绒的耳朵能够转向声音传来的方向。", title="兔子的听觉")
        self.assertIsNotNone(sm.match_source([ears], {"object": "兔子"}, ["耳朵"]))

    def test_leaf_vein_fact_passes_with_full_width_colon_and_grounded_context(self):
        fact = "植物的叶脉主要作用：输导水分和养料，传送到各个部分。"
        article = row(fact, title="植物如何运送水分")
        for owner in ("", "植物"):
            detail = {"label": "叶脉", "object": owner}
            _, anchors, focus = sm.plan_search(detail)
            self.assertEqual(sm.match_source([article], detail, anchors, focus)[1]["evidence"], fact[:-1])
        self.assertIsNone(sm.match_source([article], {"object": "蝴蝶"}, ["叶脉"]))

    def test_unidentified_control_does_not_take_on_a_specialized_devices_function(self):
        evidence = row("遥控器右手食指下方的按键可以控制飞行器的翻转功能。",
                       title="FPV无人机遥控器按键说明")
        self.assertIsNone(sm.match_source([evidence], {"object":"遥控器","label":"按键"}, ["按键"]))
        result = sm.match_source([evidence], {"object":"无人机遥控器","label":"按键"}, ["按键"])
        self.assertIsNotNone(result)

    def test_reject_spoofed_link_unsafe_and_title_only(self):
        rows = [row("春天可以去公园里看大片盛开的花朵。"),
                row("蚕茧能够保护里面的蛹。加微信领优惠。"),
                row("蚕茧可以保护里面的蛹，让它安稳生长。", url="https://www.zhihu.com.evil.test/p/7")]
        self.assertIsNone(sm.match_source(rows, {}, ["蚕茧"]))

    def test_visible_detail_and_background_must_both_match(self):
        fish = row("这些鳞片可以挡住外来的擦碰，保护鱼的身体。", title="鱼的鳞片")
        cone = row("松果的鳞片会随天气变化张开和闭合。", title="松果的结构", url="https://zhuanlan.zhihu.com/p/21")
        self.assertIsNone(sm.match_source([fish], {"object":"松果"}, ["鳞片"]))
        kind, source = sm.match_source([fish, cone], {"object":"松果"}, ["鳞片"])
        self.assertEqual((kind, source["url"]), ("science", cone["Url"]))
        self.assertIn(source["evidence"], cone["ContentText"])

    def test_reject_meta_and_dangling_evidence(self):
        vague = row("我看到很多回答，都提到了蜂巢的六边形。")
        other = row("到上海站开始投入使用，这几项建筑突破影响至今。")
        self.assertIsNone(sm.match_source([vague], {}, ["蜂巢"]))
        self.assertIsNone(sm.match_source([other], {}, ["上海站"]))
        self.assertIsNone(sm.match_source([row("蜂巢里的六边形究竟是如何形成的？")], {}, ["蜂巢"]))

    def test_followup_query_keeps_current_detail_and_no_raw_question(self):
        query, anchors, focus = sm.plan_search({"object":"火车票","label":"北京站"},
                                              "我叫小王，电话是13812345678，那以前呢？")
        self.assertEqual((query, anchors,focus[0]), ("北京站 火车站 历史",["北京站"],"历史"))

    def test_common_photo_terms_preserve_subject_and_reject_wrong_helmet(self):
        space = row("航天员佩戴的航天服头盔具有隔热功能，面罩能够保护眼睛。", title="航天员的装备")
        bike = row("骑车的时候头盔可以保护骑手的头部。", title="自行车头盔")
        self.assertIsNone(sm.match_source([bike], {"object":"宇航员"}, ["头盔"]))
        self.assertEqual(sm.match_source([space], {"object":"宇航员"}, ["头盔"])[1]["author"], "观察者")
        self.assertEqual(sm.plan_search({"object":"咖啡杯", "label":"咖啡"})[:2], ("咖啡", ["咖啡"]))
        self.assertIsNone(sm.match_source([row("3D打印用于宇航服设计制造△ SpaceX 3D 打印头盔")], {}, ["头盔"]))

    def test_brand_mention_in_article_does_not_hide_a_clean_fact(self):
        text = "不同品牌的杯口会有区别。咖啡杯的杯口形状可以影响香气。"
        self.assertIsNotNone(sm.match_source([row(text, title="杯口形状")], {}, ["咖啡杯"]))
        self.assertIsNone(sm.match_source([row(text, title="咖啡杯选购推荐")], {}, ["咖啡杯"]))
        self.assertIsNone(sm.match_source([row(text + "加微信领优惠。")], {}, ["咖啡杯"]))

    def test_subtype_claim_requires_observed_context(self):
        bike = row("骑行头盔具有减轻颠簸碰撞的作用。", title="骑行装备")
        ship = row("船只上使用以辨别所属国籍的旗帜叫做船旗。", title="旗帜的用途")
        for label, article in (("头盔", bike), ("旗帜", ship)):
            self.assertIsNone(sm.match_source([article], {"label":label, "object":label}, [label]))
        for term, text in (("头盔", "是头盔的核心部分，由泡沫材料制成。"),
                           ("旗帜", "所谓仪仗旗，指表示礼仪队伍所属的旗帜。"),
                           ("旗帜", "旗帜识别符号是一组用来做识别的符号。"),
                           ("把手", "把手晃，通常是内部转动机构出了问题。")):
            self.assertIsNone(sm.match_source([row(text)], {"label":term}, [term]))
        self.assertIsNotNone(sm.match_source([bike], {"object":"自行车", "label":"头盔"}, ["头盔"]))
        self.assertIsNotNone(sm.match_source([row("旗帜可以通过颜色和图案传达不同的信息。")], {"label":"旗帜"}, ["旗帜"]))
        mixed = row("骑行头盔具有减轻颠簸碰撞的作用。", title="宇航员和自行车运动员的头盔")
        self.assertIsNone(sm.match_source([mixed], {"object":"宇航员", "label":"头盔"}, ["头盔"]))

    def test_handle_keeps_its_object(self):
        door = row("门把手是用来带动门锁的装置。", title="咖啡杯形状的家装门把手")
        for obj in ("", "咖啡杯"):
            self.assertIsNone(sm.match_source([door], {"object":obj, "label":"把手"}, ["把手"]))
        cup = row("咖啡杯的杯柄呈圆环状，形成一个方便拿取的位置。", title="咖啡杯的形状")
        self.assertIsNotNone(sm.match_source([cup], {"object":"咖啡杯","label":"把手"}, ["把手"]))

    def test_eye_alias_and_physiognomy(self):
        q, anchors, _ = sm.plan_search({"label":"眼珠","object":"猫咪"})
        self.assertEqual((q, anchors), ("猫咪 眼睛", ["眼睛"]))
        suspect = row("人的鼻子具有独特的结构，有些鼻头呈圆形。", title="鼻子的结构")
        suspect["AuthorName"] = "明灯相法"
        self.assertIsNone(sm.match_source([suspect], {"object":"人脸"}, ["鼻子"]))

    def test_generic_we_is_not_a_personal_story(self):
        kind, _ = sm.match_source([row("我们可以通过观察对方的眼睛发现对方在看什么。")], {}, ["眼睛"])
        self.assertEqual(kind, "science")
        emblem = row("作为我国第一次载人航天飞行任务，徽章的轮廓被设计为火箭的头部形状。",
                     title="中国载人航天飞行中的任务徽章")
        kind, _ = sm.match_source([emblem], {}, ["徽章"])
        self.assertEqual(kind, "science")

    def test_story_can_link_a_detail_to_the_authors_next_action(self):
        detail = {"object": "猫咪", "label": "猫咪"}
        _, anchors, focus = sm.plan_search(detail, "有没有人讲过亲眼看到猫的故事？")
        related = row("昨天有一只小猫跑进院子。我给它准备了一个小盒子。")
        story_kind, source = sm.match_source([related], detail, anchors, focus)
        self.assertEqual(story_kind, "story")
        self.assertIn(source["evidence"], related["ContentText"])
        self.assertIn("小猫跑进院子。我给它", source["evidence"])
        unrelated = row("昨天有一只小猫跑进院子。我拿出文件交给同事。")
        self.assertIsNone(sm.match_source([unrelated], detail, anchors, focus))

    def test_generic_helmet_can_use_independent_purpose_without_material(self):
        post = row("头盔的主要作用是保护头部免受意外伤害，而EPS缓冲层是头盔的重要组成部分。", title="头盔与缓冲层")
        _, source = sm.match_source([post], {"label": "头盔", "object": "头盔"}, ["头盔"])
        self.assertEqual(source["evidence"], "头盔的主要作用是保护头部免受意外伤害")

    def test_intro_and_risky_pet_instructions_are_not_told(self):
        for sentence in ("接下来我会带大家看看咖啡的制作步骤。", "如果猫咪比较乖，可以随时扒开猫咪的外耳廓观察它的耳道。"):
            self.assertIsNone(sm.match_source([row(sentence)], {}, ["咖啡" if "咖啡" in sentence else "耳朵"]))

    def test_cli_timeout_terminates_and_reaps_process(self):
        class Slow:
            returncode = None
            async def communicate(self):
                raise TimeoutError()
            def kill(self):
                self.killed = True
            async def wait(self):
                self.returncode = -9
        process = Slow()
        with patch.object(asyncio, "create_subprocess_exec", AsyncMock(return_value=process)):
            with self.assertRaises(zs.SearchUnavailable):
                asyncio.run(zs.search_posts("北京站"))
        self.assertTrue(process.killed)
        self.assertEqual(process.returncode, -9)

    def test_scene_context_grounds_spoon_and_apple_and_rejects_wrong_domain(self):
        coffee_spoon = {"label": "勺子", "object": "", "scene_context": "咖啡"}
        q, anchors, _ = sm.plan_search(coffee_spoon)
        self.assertEqual((q, anchors), ("咖啡 勺子", ["勺子"]))
        wok = row("在家炒菜都用铲子，饭店大厨多数用勺子翻炒，因为大勺用来掂锅更顺手。",
                  title="在家炒菜都用铲子。为啥饭店大厨多数用勺子? - 知乎")
        cafe = row("咖啡的勺子用法也很讲究，它是在你加完糖和牛奶后用来搅拌的。",
                   title="喝咖啡中的知识 - 知乎", url="https://zhuanlan.zhihu.com/p/676750382")
        self.assertIsNone(sm.match_source([wok], coffee_spoon, anchors))
        self.assertIsNone(sm.match_source([wok], coffee_spoon, anchors, use_scene_context=False))
        kind, src = sm.match_source([wok, cafe], coffee_spoon, anchors)
        self.assertEqual((kind, src["url"]), ("science", cafe["Url"]))

        fruit_apple = {"label": "苹果", "object": "", "scene_context": "水果"}
        q2, anchors2, _ = sm.plan_search(fruit_apple)
        self.assertEqual((q2, anchors2), ("水果 苹果", ["苹果"]))
        tech = row("苹果会在应用取得权限后增加权限使用提示，帮助 iPhone 用户管理数据。",
                   title="苹果急了!Apple Intelligence将迎Agent升级 - 知乎")
        fruit = row("苹果可以说是营养最为全面的水果之一，果肉里含有丰富的维生素。",
                    title="你是怎么吃苹果的? - 知乎", url="https://zhuanlan.zhihu.com/p/991")
        self.assertIsNone(sm.match_source([tech], fruit_apple, anchors2))
        self.assertIsNone(sm.match_source([tech], fruit_apple, anchors2, use_scene_context=False))
        self.assertEqual(sm.match_source([tech, fruit], fruit_apple, anchors2)[1]["url"], fruit["Url"])

    def test_malformed_result_is_service_failure(self):
        process = AsyncMock()
        process.returncode = 0
        process.communicate.return_value = (b'{"Code":0,"Data":{"Items":{}}}', b"")
        with patch.object(asyncio, "create_subprocess_exec", AsyncMock(return_value=process)):
            with self.assertRaises(zs.SearchUnavailable):
                asyncio.run(zs.search_posts("松果"))

    def test_enriches_multi_sentence_same_paragraph_without_crossing_breaks_or_unsafe_lines(self):
        article = row(
            "塑料饮料瓶通常用轻巧结实的PET材料吹塑制成。"
            "它的瓶底常常做成梅花瓣一样的凹槽，用来分摊内部压力。"
            "而且瓶身上还有一圈圈凹纹，能让瓶子握在手里更稳不容易捏瘪。\n\n"
            "另外一段完全无关的回忆。",
            title="饮料瓶的结构设计",
        )
        kind, src = sm.match_source([article], {"label": "饮料瓶"}, ["饮料瓶"])
        self.assertEqual(kind, "science")
        self.assertIn("PET材料吹塑制成", src["evidence"])
        self.assertIn("梅花瓣一样的凹槽", src["evidence"])
        self.assertIn("一圈圈凹纹", src["evidence"])
        self.assertNotIn("无关的回忆", src["evidence"])

    def test_matched_source_and_perspectives_carry_stable_md5(self):
        detail = {"label": "蚕茧"}
        first = row("蚕茧可以保护里面的蛹，让它安稳生长。", title="蚕茧的用处 - 知乎",
                    url="https://www.zhihu.com/question/10/answer/20")
        second = row("蚕茧由蚕丝构成，能够保护里面的蛹。", title="蚕茧的结构",
                     url="https://zhuanlan.zhihu.com/p/30")
        second["AuthorName"] = "另一位作者"

        primary = sm.match_source([first], detail, ["蚕茧"])
        self.assertIsNotNone(primary)
        kind, source = primary
        self.assertRegex(source["source_md5"], r"^[0-9a-f]{32}$")
        self.assertEqual(source["source_md5"], source_md5(first))

        same_post = dict(first, Url=first["Url"] + "?utm_source=search#fragment")
        kind_again, source_again = sm.match_source([same_post], detail, ["蚕茧"])
        self.assertEqual((kind_again, source_again["source_md5"]), (kind, source["source_md5"]))

        perspectives = sm.match_perspectives([first, second], detail, ["蚕茧"], kind, source, limit=3)
        self.assertEqual(len(perspectives), 2)
        self.assertEqual(perspectives[0]["source_md5"], source["source_md5"])
        for perspective in perspectives:
            self.assertEqual(perspective["source_md5"], source_md5(perspective))


if __name__ == "__main__":
    unittest.main()
