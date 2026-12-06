"""B01：页面内容/媒体提交的唯一进程内保护。

为什么需要它
------------
`content_revision` 只能判断"检查时"的版本；检查之后、发布/写缓存之前，
另一线程仍可能把新内容写进缓存（regen、重新处理）。旧任务随后发布旧片、
把整个旧 PageContent 写回，就出现"检查通过但仍是旧内容"的竞态。

约定
----
所有改变页面内容版本或媒体凭证的路径（process_page 写缓存、regen、视频
发布、补检、QA/索引回写、预算重置）都必须持有同一把按页锁，并在锁内
**重新读取当前版本**再决定是否提交。锁只包同步的检查/合并/写盘，不跨
模型推理或 await。

边界：这是**单进程**锁。HTTP 多 worker 或 direct 进程同时写同一数据目录
时，仍需要共享文件锁或单写者部署；本模块不宣称跨进程事务。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager

_locks: dict[str, threading.RLock] = {}
_guard = threading.Lock()


def page_key(page_id: str) -> str:
    return f"page:{page_id}"


@contextmanager
def commit_lock(key: str):
    """按 key 串行化提交；同一线程可重入。"""
    with _guard:
        lock = _locks.setdefault(str(key), threading.RLock())
    with lock:
        yield
