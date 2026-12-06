"""VLM 质量门：只描述背景/天空时重试一次找前景主体。"""
import unittest
from unittest import mock

from backend.agents import vlm_story as v

SPARSE = {"text": "24", "scene": "夜空中的星星。",
          "characters": [{"name": "小星星", "desc": "闪烁的星星"}],
          "objects": [], "action": "闪烁", "emotion": "宁静"}
GOOD = {"text": "24", "scene": "夜晚的沙漠，一只恐龙在星空下",
        "characters": [{"name": "恐龙", "desc": "黑色带红斑点"}],
        "objects": [{"name": "恐龙", "desc": "前景主体",
                     "bbox": [0.1, 0.5, 0.3, 0.3]}],
        "action": "蜿蜒前行", "emotion": "平静"}


class TestBackgroundOnlyGate(unittest.IsolatedAsyncioTestCase):
    async def _run(self, side_effect):
        with mock.patch.object(v, "_encode_image", return_value="x"), \
             mock.patch.object(v, "VLM_LOCAL_ENABLED", True), \
             mock.patch.object(v, "_call_ollama_vlm",
                               side_effect=side_effect) as call:
            data = await v.vlm_understand_page("p.jpg")
        return data, call

    async def test_sparse_then_good_retries_and_keeps_good(self):
        data, call = await self._run([SPARSE, GOOD])
        self.assertEqual(call.await_count, 2)
        self.assertTrue(data["objects"])           # 拿到了前景主体
        self.assertIn("前景", call.await_args_list[1].kwargs["system"])

    async def test_good_first_no_retry(self):
        data, call = await self._run([GOOD])
        self.assertEqual(call.await_count, 1)
        self.assertTrue(data["objects"])

    async def test_sparse_both_returns_without_crash(self):
        data, call = await self._run([SPARSE, SPARSE])
        self.assertEqual(call.await_count, 2)
        self.assertEqual(data["objects"], [])      # 两版都空也不崩溃

    async def test_retry_failure_keeps_first_result(self):
        # 重试超时/报错不能把已经拿到的第一版整页理解丢去降级。
        data, call = await self._run([SPARSE, RuntimeError("timeout")])
        self.assertEqual(call.await_count, 2)
        self.assertEqual(data["scene"], SPARSE["scene"])
        self.assertEqual(data["objects"], [])


class TestComfyBusyGuard(unittest.IsolatedAsyncioTestCase):
    """视频生成期间本地模型让路：不把 Ollama 模型重新搬回显存抢卡。"""

    async def test_ollama_vlm_fails_fast_when_comfy_busy(self):
        with mock.patch.object(v.resource, "preempt_video_for_interactive",
                                  side_effect=v.resource.ResourceBusy("busy")):
            with self.assertRaises(v.resource.ResourceBusy):
                await v._call_ollama_vlm("x")

    async def test_ollama_llm_fails_fast_when_comfy_busy(self):
        with mock.patch.object(v.resource, "preempt_video_for_interactive",
                                  side_effect=v.resource.ResourceBusy("busy")):
            with self.assertRaises(v.resource.ResourceBusy):
                await v._call_ollama_llm({"messages": []})

    async def test_call_llm_raises_resourcebusy_when_comfy_busy_no_cloud(self):
        # 本地让路 + 没配云端 Key：调用方拿到 ResourceBusy，走固定暖心话术，
        # 而不是 60s 超时或悄悄把 7B 加载进显存。
        with mock.patch.object(v.resource, "preempt_video_for_interactive",
                                  side_effect=v.resource.ResourceBusy("busy")), \
             mock.patch.object(v, "DEEPSEEK_API_KEY", ""), \
             mock.patch.object(v, "LLM_LOCAL_ENABLED", True):
            with self.assertRaises(v.resource.ResourceBusy):
                await v._call_llm({"messages": []})

    async def test_ollama_llm_proceeds_when_gpu_idle(self):
        client = mock.MagicMock()
        resp = mock.MagicMock()
        resp.json.return_value = {"message": {"content": "你好呀"}}
        client.post = mock.AsyncMock(return_value=resp)
        factory = mock.MagicMock()
        factory.return_value.__aenter__ = mock.AsyncMock(return_value=client)
        factory.return_value.__aexit__ = mock.AsyncMock(return_value=False)
        with mock.patch.object(v.resource, "preempt_video_for_interactive",
                                  return_value=None), \
             mock.patch.object(v.httpx, "AsyncClient", factory):
            out = await v._call_ollama_llm(
                {"messages": [], "max_tokens": 20, "temperature": 0.5})
        self.assertEqual(out, "你好呀")

    async def test_ollama_vlm_keeps_model_loaded(self):
        """VLM 请求必须带 keep_alive：默认 5 min 卸载会让每次翻页重载 7B。"""
        captured: dict = {}

        async def post(_url, json=None):
            captured.update(json or {})
            resp = mock.MagicMock()
            resp.json.return_value = {"message": {"content":
                '{"text":"","scene":"","characters":[],"objects":[]}'}}
            return resp

        client = mock.MagicMock()
        client.post = post
        factory = mock.MagicMock()
        factory.return_value.__aenter__ = mock.AsyncMock(return_value=client)
        factory.return_value.__aexit__ = mock.AsyncMock(return_value=False)
        with mock.patch.object(v.resource, "preempt_video_for_interactive",
                                  return_value=None), \
             mock.patch.object(v.httpx, "AsyncClient", factory):
            await v._call_ollama_vlm("x")
        self.assertEqual(captured.get("keep_alive"), v.OLLAMA_KEEP_ALIVE)

    def test_background_only_predicate(self):
        self.assertTrue(v._background_only(
            {"objects": [], "scene": "夜空中的星星。"}))
        self.assertFalse(v._background_only(
            {"objects": [{"name": "恐龙"}], "scene": "短"}))
        self.assertFalse(v._background_only(
            {"objects": [], "scene": "夜晚的沙漠，一只恐龙在星空下慢慢走"}))


class TestAnchorDedup(unittest.TestCase):
    """HW-03 bbox 去重（2026-11-15 真机页证据）。

    真实页锚点「桌子(0.15,0.32,0.15,0.08) / 门(0.20,0.32,0.10,0.08)」IoU
    ≈0.67，旧阈值 0.85 只挡几乎重合的框，双双放行 → 指物命中五五开。
    新规则：IoU ≥ VLM_DEDUP_IOU（默认 0.55）保更紧的小框、弃更糊的大框，
    与投影端 _object_near「同距取小框」一致。
    """

    @staticmethod
    def _objs(*pairs):
        return [{"name": n, "desc": "", "bbox": list(b)} for n, b in pairs]

    def test_overlapping_pair_keeps_tighter_box(self):
        objs = self._objs(("桌子", (0.10, 0.30, 0.16, 0.09)),
                          ("门", (0.13, 0.30, 0.10, 0.08)))   # IoU≈0.56
        names = [o["name"] for o in v._filter_objects(objs, "dummy.jpg")]
        self.assertIn("门", names)
        self.assertNotIn("桌子", names)

    def test_new_bigger_box_dropped_when_tighter_kept(self):
        objs = self._objs(("门", (0.13, 0.30, 0.10, 0.08)),
                          ("桌子", (0.10, 0.30, 0.16, 0.09)))
        names = [o["name"] for o in v._filter_objects(objs, "dummy.jpg")]
        self.assertIn("门", names)
        self.assertNotIn("桌子", names)

    def test_moderate_overlap_both_kept(self):
        objs = self._objs(("汽车", (0.70, 0.10, 0.20, 0.12)),
                          ("房子", (0.30, 0.50, 0.25, 0.15)))   # 不相交
        names = [o["name"] for o in v._filter_objects(objs, "dummy.jpg")]
        self.assertEqual(names, ["汽车", "房子"])

    def test_near_identical_boxes_still_dedup(self):
        objs = self._objs(("气球", (0.40, 0.40, 0.15, 0.15)),
                          ("红气球", (0.402, 0.402, 0.148, 0.148)))
        names = [o["name"] for o in v._filter_objects(objs, "dummy.jpg")]
        self.assertEqual(names, ["红气球"])     # 旧行为：重合框只留一个（留紧的）

    def test_old_threshold_restores_old_behavior(self):
        from backend.agents import vlm_story_parse as vp
        objs = self._objs(("桌子", (0.10, 0.30, 0.16, 0.09)),
                          ("门", (0.13, 0.30, 0.10, 0.08)))
        with mock.patch.object(vp, "VLM_DEDUP_IOU", 0.85):
            names = [o["name"] for o in v._filter_objects(objs, "dummy.jpg")]
        self.assertEqual(names, ["桌子", "门"])    # 回滚开关：0.85 时都保留


if __name__ == "__main__":
    unittest.main()