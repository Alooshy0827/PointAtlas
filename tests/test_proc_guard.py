"""启动清理：只结束同脚本的旧实例，绝不误杀自己/启动器/别的服务。"""
import unittest

from app import proc_guard


def _row(pid, ppid, cmd):
    return {"ProcessId": pid, "ParentProcessId": ppid, "CommandLine": cmd}


class TestPickStale(unittest.TestCase):
    def test_keeps_self_and_launcher_chain(self):
        """venv 启动器是父进程：命令行同样命中，但必须保留。"""
        rows = [
            _row(100, 1, r'"...\.venv\Scripts\python.exe" -u _run_projector.py'),
            _row(101, 100, r'"...\Python312\python.exe" -u _run_projector.py'),
            _row(200, 1, r'"...\python.exe" -u _run_projector.py'),
            _row(201, 200, r'"...\python.exe" -u _run_projector.py'),
        ]
        self.assertEqual(
            proc_guard.pick_stale(rows, 101, ("app.main", "_run_projector")),
            [200, 201])

    def test_other_service_not_killed(self):
        rows = [
            _row(1, 0, r'"...\python.exe" -u run_web.py'),
            _row(2, 0, r'"...\python.exe" -u _run_projector.py'),
        ]
        # 从投影端清理时，后端进程不能被误杀
        self.assertEqual(
            proc_guard.pick_stale(rows, 2, ("_run_projector",)), [])
        # 后端规则命中旧的 run_web.py
        self.assertEqual(
            proc_guard.pick_stale(rows, 2, ("run_web.py",)), [1])

    def test_case_insensitive_and_bad_rows(self):
        rows = [
            _row(9, 1, r'"...\PYTHON.EXE" -u APP.MAIN --debug'),
            {"ProcessId": 10, "CommandLine": None},
            {"CommandLine": "no pid"},
        ]
        self.assertEqual(proc_guard.pick_stale(rows, 99, ("app.main",)), [9])

    def test_no_match(self):
        rows = [_row(5, 1, r'"...\python.exe" -u tools\bench.py')]
        self.assertEqual(proc_guard.pick_stale(rows, 6, ("run_web.py",)), [])


if __name__ == "__main__":
    unittest.main()
