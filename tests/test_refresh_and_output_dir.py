# -*- coding: utf-8 -*-
"""回归：刷新拿最新集数 / 剪辑完成通知 / 成片目录模糊识别。"""
import io
import os
import sys
import tempfile
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "backend"))


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class ForceRefreshTests(unittest.TestCase):
    def test_backend_force_param(self):
        py = read("backend/deliver.py")
        i = py.find("def get_episode_status")
        seg = py[i:i + 1800]
        self.assertIn("force=False", seg, "get_episode_status 不支持 force")
        self.assertIn("not force", seg, "force 时仍读缓存")

    def test_route_passes_force(self):
        py = read("backend/enhanced_routes.py")
        i = py.find("def api_episodes_status(")
        seg = py[i:i + 900]
        self.assertIn("force", seg, "episodes_status 路由没透传 force")
        j = py.find("def api_episodes_status_batch")
        seg2 = py[j:j + 1200]
        self.assertIn("force", seg2, "批量接口没透传 force")

    def test_frontend_force(self):
        js = read("static/js/episode.js")
        self.assertIn("force ? '?force=1'", js, "前端刷新没带 force")
        i = js.find("function refreshProjectStatus")
        self.assertIn("fetchEpisodeStatus(name, true)", js[i:i + 500], "刷新按钮没走 force")
        self.assertIn("force: true", js, "批量刷新没带 force")


class EditCompleteNotifyTests(unittest.TestCase):
    def test_frontend_calls_notify_event(self):
        js = read("static/js/core.js")
        i = js.find("function showEditCompleteDialog")
        seg = js[i:i + 900]
        self.assertIn("/api/_self/notify_event", seg, "剪辑完成没触发后端通知（后台收不到）")
        self.assertIn("document.hidden", seg, "没有区分前后台")

    def test_backend_route(self):
        py = read("main_desktop.py")
        self.assertIn("/api/_self/notify_event", py, "缺少通知触发接口")
        i = py.find("/api/_self/notify_event")
        seg = py[i:i + 1200]
        self.assertIn("_record_notify_event", seg, "接口没写通知流水/浮窗")

    def test_custom_title_supported(self):
        py = read("backend/sync.py")
        i = py.find("def _record_notify_event")
        seg = py[i:i + 3000]
        self.assertIn('event.get("title")', seg, "不支持自定义标题")


class FuzzyOutputDirTests(unittest.TestCase):
    def test_fuzzy_finds_and_prefers_hardsub(self):
        from scan import find_dir_fuzzy
        root = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(root, "03_交片", "01上映单集版-有码版本"))
            os.makedirs(os.path.join(root, "03_交片", "02上映单集版-无码版本"))
            os.makedirs(os.path.join(root, "02_抽卡素材"))
            got = find_dir_fuzzy(root, "01上映单集版")
            names = [os.path.basename(p) for p in got]
            self.assertIn("01上映单集版-有码版本", names, "没找到有码成片目录")
            self.assertEqual(names[0], "01上映单集版-有码版本", "有码版本应排第一")
            self.assertNotIn("03_交片", names, "父目录 03_交片 不应被当成成片目录")
            self.assertNotIn("02_抽卡素材", names, "素材目录不应入选")
        finally:
            import shutil
            shutil.rmtree(root, ignore_errors=True)

    def test_sync_uses_fuzzy_fallback(self):
        py = read("backend/sync.py")
        i = py.find("dirs = find_dir_recursive(base_path, dir_name)")
        self.assertGreater(i, 0, "没找到 _find_output_dirs 里的精确查找")
        seg = py[i:i + 700]
        self.assertIn("find_dir_fuzzy", seg, "_find_output_dirs 没有模糊兜底")


if __name__ == "__main__":
    unittest.main()
