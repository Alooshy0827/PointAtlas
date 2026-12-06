"""探索分支内容 schema（app/explore.py）的单测。"""

import unittest

from app import explore


class TestBranchTree(unittest.TestCase):
    def test_default_tree_shape(self):
        tree = explore.build_tree([{"name": "小兔子"}, {"name": "月亮"}],
                                  "小兔子在草地上跳。")
        self.assertEqual(len(tree.ids()), 7)        # root + 2 + 4
        self.assertEqual(tree.root.children, ("left", "right"))
        self.assertEqual(tree.node(("left",)).side, "left")
        self.assertEqual(tree.node(("left", "right")).id, "root/left/right")

    def test_branch_ids_and_parse(self):
        self.assertEqual(explore.branch_id([]), "root")
        self.assertEqual(explore.child_id(("left",), "right"), "root/left/right")
        self.assertEqual(explore.parse_path("root/left/right"), ("left", "right"))
        self.assertEqual(explore.parse_path("root"), ())
        self.assertEqual(explore.parse_path("bogus"), ())

    def test_unknown_path_falls_back_to_root(self):
        tree = explore.build_tree(depth=1)
        self.assertEqual(tree.node(("left", "left")).id, "root")
        self.assertIsNone(tree.child((), "up"))

    def test_depth_zero_has_no_children(self):
        tree = explore.build_tree(depth=0)
        self.assertEqual(tree.root.children, ())
        self.assertIsNone(tree.child((), "left"))

    def test_captions_follow_objects(self):
        tree = explore.build_tree([{"name": "小兔子"}], "小兔子在草地上跳。")
        self.assertIn("小兔子", tree.node(("left",)).title)
        self.assertIn("小兔子", tree.root.caption)
        self.assertNotIn("小兔子", tree.node(("right",)).title)

    def test_without_objects_uses_placeholders(self):
        tree = explore.build_tree()
        self.assertTrue(tree.node(("right",)).title)
        self.assertTrue(tree.root.caption)


if __name__ == "__main__":
    unittest.main(verbosity=2)
