# -*- coding: utf-8 -*-
"""回归：交付目录宽容识别 + 质检重检失败项。

问题（2026-11）：
  1. 项目交付目录叫「000交付-二部」（历史命名），而候选名只有 000交付 / 二部_交片，
     精确匹配落空 → 交付预览看不到任何文件。
     修法：find_delivery_dir 宽容匹配（首选名 → 候选名 → 前缀 → 含「交付」兜底）。
  2. 质检跑完后把失败集改好，希望只重检那些失败集。
     修法：qa_engine.run(only_files=[...]) 把这些文件从 checkpoint 摘掉强制重检，
     其余集继续“已检跳过”，所以重检后报告依然完整。
"""
import io
import os
import sys
import unittest
import tempfile
import shutil

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "backend"))

import output_dir_util as U  # noqa: E402


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


CFG = {
    "delivery_folder": r"C:\Users\Admin\Desktop\000交付",
    "delivery_templates": [
        {"departments": ["二部"], "source": r"C:\Users\Admin\Desktop\二部_交片"},
        {"departments": [], "source": r"C:\Users\Admin\Desktop\000交付"},
    ],
}


class FindDeliveryDirTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def _mkdir(self, name):
        os.makedirs(os.path.join(self.d, name), exist_ok=True)

    def test_prefixed_history_name(self):
        """真实场景：项目下是 000交付-二部，而候选名里没有它。"""
        self._mkdir("000交付-二部")
        got = U.find_delivery_dir(self.d, CFG, preferred="二部_交片")
        self.assertEqual(got, "000交付-二部",
                         "历史命名 000交付-二部 未被识别，交付预览会看不到文件")

    def test_exact_preferred_wins(self):
        self._mkdir("二部_交片")
        got = U.find_delivery_dir(self.d, CFG, preferred="二部_交片")
        self.assertEqual(got, "二部_交片")

    def test_exact_candidate(self):
        self._mkdir("000交付")
        got = U.find_delivery_dir(self.d, CFG, preferred="二部_交片")
        self.assertEqual(got, "000交付")

    def test_fallback_by_keyword(self):
        """名字里含「交付」但不是已知候选名，也能认出来。"""
        self._mkdir("新交付结构")
        got = U.find_delivery_dir(self.d, CFG, preferred="二部_交片")
        self.assertEqual(got, "新交付结构")

    def test_skip_source_like_folders(self):
        """名字含「交付」但像素材目录的不应被误认。"""
        self._mkdir("交付素材备份")
        got = U.find_delivery_dir(self.d, CFG, preferred="")
        self.assertEqual(got, "", "素材目录被误认为交付目录了")

    def test_empty_when_none(self):
        self._mkdir("01_前期筹备")
        self.assertEqual(U.find_delivery_dir(self.d, CFG, preferred=""), "")

    def test_nonexistent_base(self):
        self.assertEqual(U.find_delivery_dir(os.path.join(self.d, "nope"), CFG), "")


class RecheckFailedTests(unittest.TestCase):
    def test_run_accepts_only_files(self):
        src = read("backend/qa_engine.py")
        i = src.find("def run(self, project_path")
        seg = src[i:i + 600]
        self.assertIn("only_files=None", seg, "run 未支持 only_files")

    def test_only_files_removed_from_checkpoint(self):
        """关键：把这些文件从 checkpoint 摘掉，才能强制重检。"""
        src = read("backend/qa_engine.py")
        self.assertIn("_recheck = merged_opts.get('only_files')", src)
        i = src.find("_recheck = merged_opts.get('only_files')")
        seg = src[i:i + 1100]
        self.assertIn("checkpoint.pop", seg, "未从 checkpoint 移除，会直接跳过不重检")

    def test_api_passes_only_files(self):
        src = read("backend/enhanced_routes.py")
        i = src.find("def api_qa_start")
        seg = src[i:i + 3200]
        self.assertIn("only_files", seg, "启动接口未透传 only_files")
        self.assertIn("only_files=only_files", seg, "未传给 qa_engine.run")

    def test_frontend_button_and_flow(self):
        js = read("static/js/qa.js")
        self.assertIn("function qa2RecheckFailed", js)
        self.assertIn("qa_lastresult", js, "未取上次结果找失败项")
        self.assertIn("status === 'fail'", js, "未筛失败项")
        self.assertIn("opts.only_files", js, "未把 only_files 传给后端")
        self.assertIn("function qa2Start(onlyFiles)", js, "qa2Start 未接参数")

    def test_button_in_panel(self):
        html = read("templates/index.html")
        self.assertIn("qa2RecheckBtn", html, "面板缺少重检按钮")
        self.assertIn("qa2RecheckFailed()", html, "按钮未绑定函数")


if __name__ == "__main__":
    unittest.main()