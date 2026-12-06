"""探索态分支内容：schema + 默认生成。

为什么单独一层：S7 的指左/指右只表达"往里走"的意图，真正要投什么画面、
说什么旁白由内容决定。状态机只维护一条路径（``[]`` → ``["left"]`` →
``["left", "right"]``），内容层按路径取节点——于是"反向手势撤销"只要
弹掉路径最后一节，不必回滚任何播放状态。

本模块不依赖 pygame/cv2/backend，可离线单测（tests/test_explore.py）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import config as C

SIDES = ("left", "right")
ROOT = "root"


@dataclass(frozen=True)
class Branch:
    """一个探索节点：往哪走、叫什么、投什么、说什么。"""

    id: str                      # "root" / "root/left" / "root/left/right"
    side: str                    # root / left / right
    title: str                   # 给孩子看的短名（≤ 8 字）
    caption: str                 # 一句旁白（TTS）
    prompt: str                  # 给视频生成/检索的画面提示
    children: tuple[str, ...] = ()   # 这里还能往哪走


@dataclass
class BranchTree:
    """带路径索引的分支树；未注册路径一律回落到 root。"""

    root: Branch
    nodes: dict[str, Branch] = field(default_factory=dict)

    def __post_init__(self):
        self.nodes.setdefault(self.root.id, self.root)

    def get(self, bid: str) -> Branch:
        return self.nodes.get(bid, self.root)

    def node(self, path) -> Branch:
        return self.get(branch_id(path))

    def child(self, path, side: str) -> Branch | None:
        cur = self.node(path)
        if side not in cur.children:
            return None
        return self.nodes.get(child_id(path, side))

    def has(self, path, side: str) -> bool:
        return self.child(path, side) is not None

    def ids(self) -> list[str]:
        return list(self.nodes)


def branch_id(path) -> str:
    """路径 → 节点 id；空路径就是 root。"""
    parts = [p for p in path if p in SIDES]
    return "/".join([ROOT, *parts])


def child_id(path, side: str) -> str:
    return branch_id([*path, side])


def parse_path(text: str | None) -> tuple[str, ...]:
    """``'root/left/right'`` → ``('left', 'right')``；空/非法 → ``()``。"""
    if not text:
        return ()
    return tuple(p for p in str(text).split("/") if p in SIDES)


def build_tree(objects=None, story: str = "",
               depth: int | None = None) -> BranchTree:
    """按页档案生成默认 2 层分支树。

    有物件名就用物件名（"往左：小兔子"），没有就退化成方位描述。
    这是能力层不可用/超时时的确定性兜底，保证 S7 一定有内容可切。
    """
    depth = C.BRANCH_MAX_DEPTH if depth is None else int(depth)
    depth = max(0, min(depth, 2))

    names: list[str] = []
    for obj in objects or []:
        name = str(obj.get("name") or obj.get("label") or "").strip()
        if name and name not in names:
            names.append(name)
    left_name = names[0] if names else "故事的主角"
    right_name = names[1] if len(names) > 1 else "画里的另一个角落"

    intro = (story or "").strip().split("。")[0][:40] or "我们走进故事里看看。"
    root = Branch(
        id=ROOT, side=ROOT, title="故事里", caption=intro,
        prompt=f"{intro}；镜头缓慢推进，儿童绘本插画风，柔和光线",
        children=SIDES if depth > 0 else (),
    )
    tree = BranchTree(root)
    if depth == 0:
        return tree

    def add(parent, side, title, caption):
        node = Branch(
            id=child_id(parent, side), side=side, title=title, caption=caption,
            prompt=f"{caption}；儿童绘本插画风，柔和光线，镜头缓慢移动",
            children=SIDES if len(parent) + 1 < depth else (),
        )
        tree.nodes[node.id] = node

    add((), "left", f"往左：{left_name}", f"我们跟着{left_name}往左走。")
    add((), "right", f"往右：{right_name}", f"我们转向{right_name}那边。")
    if depth > 1:
        add(("left",), "left", "再往前", f"继续跟着{left_name}往前。")
        add(("left",), "right", "换个角度", f"从旁边看看{left_name}。")
        add(("right",), "left", "走近一点", f"凑近看看{right_name}。")
        add(("right",), "right", "回头看看", "回头看看刚才走过的路。")
    return tree
