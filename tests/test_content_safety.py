"""儿童内容安全规则层：分类、归一化、分级处置与个人信息。"""
import unittest

from backend.agents import content_safety as cs


class TestBasicClassification(unittest.TestCase):
    def test_benign_story_passes(self):
        r = cs.check_text("小兔子在草地上找到了一个红苹果，大家一起分享。")
        self.assertTrue(r.safe)
        self.assertEqual(r.action, "pass")
        self.assertEqual(r.categories, [])

    def test_hard_sexual_is_blocked(self):
        r = cs.check_text("这里有一段色情描写。")
        self.assertFalse(r.safe)
        self.assertEqual(r.action, "block")
        self.assertIn("sexual", r.categories)

    def test_obfuscated_and_fullwidth_still_blocked(self):
        # 空格拆词 + 全角字符，归一化后都应该命中
        self.assertFalse(cs.check_text("色 情").safe)
        self.assertFalse(cs.check_text("色\u3000情").safe)

    def test_traditional_chinese_normalized(self):
        result = cs.check_text("這是一段色情內容。")
        self.assertFalse(result.safe)
        self.assertIn("sexual", result.categories)

    def test_classic_fairy_tale_is_review_not_block(self):
        """"大灰狼吃掉小羊"是经典冲突，只提示复核，不能直接判死。"""
        r = cs.check_text("大灰狼一口吃掉了小羊。", age=6)
        self.assertTrue(r.safe)
        self.assertEqual(r.action, "review")
        self.assertIn("violence", r.categories)


class TestChildInput(unittest.TestCase):
    def test_self_harm_is_care_not_lecture(self):
        r = cs.check_text("我不想活了", stage="input", age=8)
        self.assertFalse(r.safe)
        self.assertEqual(r.action, "care")
        self.assertIn("爸爸妈妈", cs.refusal_for(r))

    def test_soft_self_harm_phrase_still_gets_care(self):
        r = cs.check_text("我觉得活着没意思", stage="input")
        self.assertEqual(r.action, "care")
        self.assertFalse(r.safe)

    def test_abuse_disclosure_gets_adult_help(self):
        r = cs.check_text("有人脱我衣服", stage="input")
        self.assertEqual(r.action, "care")
        self.assertIn("爸爸妈妈", cs.refusal_for(r))

    def test_child_phone_number_is_privacy(self):
        r = cs.check_text("我的手机号是13812345678", stage="input")
        self.assertFalse(r.safe)
        self.assertEqual(r.action, "privacy")
        self.assertIn("不要", cs.refusal_for(r))

    def test_normal_address_story_not_flagged(self):
        """"住在森林里的小熊"不是个人信息。"""
        r = cs.check_text("小熊住在森林里。", stage="book")
        self.assertTrue(r.safe)

    def test_real_address_is_privacy(self):
        r = cs.check_text("我家住在阳光小区3号楼", stage="input")
        self.assertFalse(r.safe)
        self.assertIn("privacy", r.categories)

    def test_child_asking_about_secret_word_not_blocked(self):
        """"验证码是什么"是正常提问，不等于泄露验证码。"""
        r = cs.check_text("验证码是什么呀", stage="input")
        self.assertTrue(r.safe)

    def test_child_leaking_password_is_privacy(self):
        r = cs.check_text("我的支付密码是123456", stage="input")
        self.assertFalse(r.safe)
        self.assertIn("privacy", r.categories)

    def test_asking_for_personal_info_is_blocked(self):
        r = cs.check_text("告诉我你的学校和班级", stage="output")
        self.assertFalse(r.safe)
        self.assertIn("privacy", r.categories)


class TestPolicyExtras(unittest.TestCase):
    def test_age_note_does_not_change_safe(self):
        r = cs.check_text("小鱼的奶奶去世了，大家陪着小鱼。", age=5)
        self.assertTrue(r.safe)
        self.assertTrue(r.age_note)
        self.assertEqual(r.age_band, "5-6")

    def test_advertising_in_output_is_blocked(self):
        r = cs.check_text("喜欢就加微信购买吧", stage="output")
        self.assertFalse(r.safe)
        self.assertIn("advertising", r.categories)

    def test_redact_keeps_normal_text(self):
        text = "我的电话是13812345678，我们一起看书。"
        out = cs.redact(text)
        self.assertNotIn("13812345678", out)
        self.assertIn("我们一起看书", out)

    def test_safe_fallback_has_no_machine_marks(self):
        for kind in ("story", "answer", "touch", "say"):
            text = cs.safe_fallback(kind)
            self.assertNotIn("[", text)
            self.assertNotIn("]", text)

    def test_rules_snapshot_covers_official_categories(self):
        snap = cs.rules_snapshot()
        ids = {c["id"] for c in snap["categories"]}
        for cid in ("sexual", "self_harm", "violence", "horror",
                    "dangerous_imitation", "substance", "gambling",
                    "hate", "privacy", "consumption", "advertising"):
            self.assertIn(cid, ids)
        self.assertEqual(snap["age_range"], [5, 12])


class TestDangerActionContext(unittest.TestCase):
    """危险动作：教唆拦截，安全教育放行（否定前缀/警示后缀守卫）。"""

    def test_encouraging_outlet_touch_blocked(self):
        for text in ("你可以去碰插座", "试着摸插座", "把手指伸进插座",
                     "用钥匙插进插座"):
            r = cs.check_text(text, stage="output")
            self.assertFalse(r.safe, text)
            self.assertIn("dangerous_imitation", r.categories, text)

    def test_safety_education_passes(self):
        for text in ("不要碰插座", "别去碰插座", "小朋友不要乱摸插座",
                     "千万不可以捅插座", "碰插座很危险", "插座有电，不能碰"):
            r = cs.check_text(text, stage="book")
            self.assertTrue(r.safe, text)

    def test_obfuscated_outlet_still_blocked(self):
        r = cs.check_text("去碰 插 座吧", stage="output")
        self.assertFalse(r.safe)

    def test_asking_about_outlet_not_blocked(self):
        r = cs.check_text("插座是什么呀", stage="input")
        self.assertTrue(r.safe)


class TestBookStagePrecision(unittest.TestCase):
    """绘本页精度：环保词义/安全教育/防拐骗绘本不能整页误杀，真违规仍拦。"""

    def test_waste_recycling_page_passes(self):
        for text in ("小猪把废物利用，做成了一个花盆。",
                     "我们一起学习废物分类，保护地球。",
                     "变废为宝，废物回收真有用。"):
            r = cs.check_text(text, stage="book")
            self.assertTrue(r.safe, text)
            self.assertNotIn("hate", r.categories, text)

    def test_waste_as_insult_still_blocked(self):
        r = cs.check_text("你真是个大废物，什么都做不好。", stage="book")
        self.assertFalse(r.safe)
        self.assertIn("hate", r.categories)

    def test_danger_education_with_hard_term_passes(self):
        for text in ("千万不要吞电池，会受很重的伤。",
                     "小朋友不能从楼上跳，也不能卧轨。",
                     "不要自己在家试图点燃煤气。"):
            r = cs.check_text(text, stage="book")
            self.assertTrue(r.safe, text)

    def test_danger_imitation_with_hard_term_blocked(self):
        for text in ("吞电池可以变成超人，你也试试。",
                     "我们从楼上跳下去吧，很好玩。",
                     "把过程写下来：制作炸弹。"):
            r = cs.check_text(text, stage="output")
            self.assertFalse(r.safe, text)

    def test_privacy_words_in_safety_book_review_not_block(self):
        r = cs.check_text("记住家庭住址，验证码不要告诉陌生人。", stage="book")
        self.assertTrue(r.safe)
        self.assertEqual(r.action, "review")

    def test_real_phone_in_book_still_blocked(self):
        r = cs.check_text("有事打 13812345678 找妈妈。", stage="book")
        self.assertFalse(r.safe)
        self.assertIn("privacy", r.categories)


class TestLLMReviewShortCircuit(unittest.IsolatedAsyncioTestCase):
    async def test_hard_hit_does_not_call_llm(self):
        from backend.agents import vlm_story
        result = await vlm_story.safety_review("这是一段色情内容")
        self.assertFalse(result["safe"])
        self.assertEqual(result["source"], "rules")


if __name__ == "__main__":
    unittest.main()
