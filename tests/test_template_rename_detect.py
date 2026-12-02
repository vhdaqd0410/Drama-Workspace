# -*- coding: utf-8 -*-
"""回归：交付模板目录改名后的失效检测与候选提示。

用户问题（2026-12）：模板目录改名后，配置还指旧名，只在用的时候报错，
希望这是可设置项 + 不用自己记住去哪改。

做法：
  1. 设置页每行显示「✓ 可用 / ✕ 不存在」；
  2. 失效时在同级目录找名字片段真正对上的候选（不能只靠「含交付」乱猜）；
  3. 选模板弹窗对失效项标红，可一键改用候选路径并写回配置；
  4. 「待交付」复制失败时，报错文案直接带上候选路径。
"""
import io
import os
import sys
import tempfile
import shutil
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "backend"))

from output_dir_util import suggest_renamed_template  # noqa: E402


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class SuggestRenamedTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        for name in ("000交付", "000交付-二部", "短剧剧本交付"):
            os.makedirs(os.path.join(self.d, name))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_finds_renamed_by_department_token(self):
        old = os.path.join(self.d, "二部_交片")
        got = suggest_renamed_template(old)
        self.assertEqual(os.path.basename(got), "000交付-二部",
                         "改名后应能找到 000交付-二部")

    def test_does_not_guess_without_token_match(self):
        """六部没对应目录，不能因为「000交付」含交付就乱指。"""
        old = os.path.join(self.d, "六部_交片")
        self.assertEqual(suggest_renamed_template(old), "",
                         "没有片段命中时不应给候选")

    def test_missing_parent_returns_empty(self):
        self.assertEqual(
            suggest_renamed_template(os.path.join(self.d, "no_such_dir", "二部_交片")), "")

    def test_existing_path_returns_itself(self):
        """已经存在时，返回它自己也无害（调用方只在失效时才用）。"""
        p = os.path.join(self.d, "000交付")
        self.assertEqual(suggest_renamed_template(p), p)


class ConfigApiTests(unittest.TestCase):
    def test_config_returns_exists_and_suggest(self):
        src = read("backend/enhanced_routes.py")
        i = src.find("_struct = []")
        seg = src[i:i + 1400]
        self.assertIn('"exists"', seg, "设置页拿不到模板是否可用")
        self.assertIn("suggest_renamed_template", seg, "失效时未给候选")

    def test_picker_api_returns_source_exists(self):
        src = read("backend/enhanced_routes.py")
        i = src.find("def project_delivery_templates")
        seg = src[i:i + 3200]
        self.assertIn("source_exists", seg, "弹窗不知道模板目录已失效")
        self.assertIn("suggest_source", seg, "失效时未给候选路径")

    def test_copy_error_mentions_suggestion(self):
        src = read("backend/deliver.py")
        i = src.find("交付模板文件夹不存在")
        seg = src[max(0, i - 400):i + 700]
        self.assertIn("suggest_renamed_template", seg, "复制失败时未提示候选")
        self.assertIn("可能已改名为", seg, "报错文案未说明改名")


class FrontendTests(unittest.TestCase):
    def test_settings_row_shows_status(self):
        js = read("static/js/team.js")
        self.assertIn("dt-flag", js, "设置页未显示模板可用状态")
        self.assertIn("dtUseSuggest", js, "缺一键采用候选路径")

    def test_picker_marks_broken(self):
        js = read("static/js/delivery-template-picker.js")
        self.assertIn("source_exists", js, "弹窗未判断模板是否失效")
        self.assertIn("dtm-fix-btn", js, "失效项没有修复按钮")
        self.assertIn("/api/config", js, "修复后未写回配置")

    def test_styles(self):
        html = read("templates/index.html")
        for c in (".dt-flag.bad", ".dtm-item.broken", ".dtm-fix-btn"):
            self.assertIn(c, html, "缺少样式 %s" % c)

    def test_config_response_is_unwrapped(self):
        """后端 /api/config 返回 {ok, config:{...}}，前端必须解包。
        不解包会把 group_root / delivery_templates 全读成 undefined，
        交付模板区就会一直显示「还没有配置」。"""
        back = read("backend/enhanced_routes.py")
        i = back.find("def api_config_get")
        seg = back[i:i + 8000]
        self.assertIn('"config": flat', seg, "后端返回结构变了，请同步前端")

        fe = read("static/js/team.js")
        j = fe.find("async function loadConfig")
        seg2 = fe[j:j + 1400]
        self.assertIn("_res.config", seg2, "前端未解包 config，设置页会全空")

    def test_delivery_templates_passed_to_render(self):
        fe = read("static/js/team.js")
        j = fe.find("async function loadConfig")
        seg = fe[j:j + 1600]
        self.assertIn("loadDeliveryTemplates(cfg.delivery_templates", seg,
                      "未把模板数据传给渲染")


if __name__ == "__main__":
    unittest.main()