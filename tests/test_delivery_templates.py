# -*- coding: utf-8 -*-
"""回归：按部门的交付模板。

需求（2026-11）：不同部门交付版本不一样。
  二部：C:\\Users\\Admin\\Desktop\\二部_交片
  一部及其他：C:\\Users\\Admin\\Desktop\\000交付
改为由配置 delivery_templates 决定，不再写死 000交付。

关键设计（别改坏）：
  1. 优先级：项目级 delivery_folder > 部门模板 > 全局 delivery_folder。
  2. 目标文件夹名跟模板源最后一段一致。
  3. 「沿用已有」：模板切换后同一项目不能出现两套交付目录，
     项目下已存在旧名目录时沿用旧名。
  4. 复制时目标已存在就跳过，不覆盖用户已放进去的交付物。
"""
import io
import os
import sys
import tempfile
import unittest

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


class FakeDB:
    def __init__(self, projects):
        self.projects = projects

    def get_project(self, name):
        return self.projects.get(name)


class TemplateResolveTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB({
            "二部项目": {"department": "AI漫剧二部", "group_path": ""},
            "一部项目": {"department": "AI漫剧一部海外", "group_path": ""},
            "未知部门": {"department": "AI漫剧七部", "group_path": ""},
            "无部门": {"department": "", "group_path": ""},
            "项目覆盖": {"department": "AI漫剧二部", "group_path": "",
                     "delivery_folder": "自定义交付"},
        })

    def test_dept2_uses_its_template(self):
        t = U.resolve_delivery_template(self.db, CFG, "二部项目")
        self.assertTrue(t["source"].endswith("二部_交片"), "二部没用自家模板")
        self.assertEqual(t["folder_name"], "二部_交片")

    def test_other_dept_uses_default(self):
        t = U.resolve_delivery_template(self.db, CFG, "一部项目")
        self.assertTrue(t["source"].endswith("000交付"))
        self.assertEqual(t["folder_name"], "000交付")

    def test_unknown_dept_falls_back(self):
        t = U.resolve_delivery_template(self.db, CFG, "未知部门")
        self.assertEqual(t["folder_name"], "000交付", "未知部门应走兜底项")

    def test_empty_dept_falls_back(self):
        t = U.resolve_delivery_template(self.db, CFG, "无部门")
        self.assertEqual(t["folder_name"], "000交付")

    def test_project_override_wins(self):
        t = U.resolve_delivery_template(self.db, CFG, "项目覆盖")
        self.assertEqual(t["folder_name"], "自定义交付", "项目级覆盖没生效")

    def test_dict_shorthand_supported(self):
        cfg = {"delivery_folder": r"C:\x\000交付",
               "delivery_templates": {"二部": r"C:\x\二部_交片", "": r"C:\x\000交付"}}
        t = U.resolve_delivery_template(self.db, cfg, "二部项目")
        self.assertEqual(t["folder_name"], "二部_交片", "字典简写格式未兼容")

    def test_no_config_default(self):
        t = U.resolve_delivery_template(self.db, {}, "二部项目")
        self.assertEqual(t["folder_name"], "000交付", "无配置时应回落 000交付")

    def test_all_names_collected(self):
        names = U.all_delivery_folder_names(CFG)
        self.assertIn("000交付", names)
        self.assertIn("二部_交片", names)


class KeepExistingTests(unittest.TestCase):
    """模板切换后不能出现两套交付目录。"""

    def test_prefers_existing_old_folder(self):
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "000交付"))
            db = FakeDB({"P": {"department": "AI漫剧二部", "group_path": d}})
            name = U.resolve_delivery_folder_name(db, CFG, "P")
            self.assertEqual(name, "000交付",
                             "项目下已有 000交付，却又算成 二部_交片 会出现两套")
        finally:
            import shutil
            shutil.rmtree(d, ignore_errors=True)

    def test_uses_template_name_when_none_exists(self):
        d = tempfile.mkdtemp()
        try:
            db = FakeDB({"P": {"department": "AI漫剧二部", "group_path": d}})
            name = U.resolve_delivery_folder_name(db, CFG, "P")
            self.assertEqual(name, "二部_交片", "干净项目应用部门模板名")
        finally:
            import shutil
            shutil.rmtree(d, ignore_errors=True)

    def test_prefers_new_when_new_exists(self):
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "二部_交片"))
            db = FakeDB({"P": {"department": "AI漫剧二部", "group_path": d}})
            self.assertEqual(U.resolve_delivery_folder_name(db, CFG, "P"), "二部_交片")
        finally:
            import shutil
            shutil.rmtree(d, ignore_errors=True)


class CopyGuardTests(unittest.TestCase):
    def test_copy_uses_resolved_template(self):
        src = read("backend/deliver.py")
        i = src.find("def _copy_delivery_folder")
        seg = src[i:i + 2600]
        self.assertIn("resolve_delivery_template", seg, "复制未按部门解析模板")
        self.assertIn("resolve_delivery_folder_name", seg, "未沿用已有目录名")

    def test_copy_does_not_overwrite(self):
        """目标已存在时不删不覆盖（以前是 rmtree 重建，会清掉用户交付物）。"""
        src = read("backend/deliver.py")
        i = src.find("def _copy_delivery_folder")
        seg = src[i:i + 2600]
        self.assertIn("已存在", seg, "缺少已存在判断")
        self.assertNotIn("rmtree(dst", seg, "仍在删除已有交付目录")

    def test_config_has_templates(self):
        yml = read("backend/config.yaml")
        self.assertIn("delivery_templates", yml, "config 缺部门模板配置")
        self.assertIn("二部", yml)


class SettingsApiTests(unittest.TestCase):
    def test_config_returns_text(self):
        src = read("backend/enhanced_routes.py")
        self.assertIn("delivery_templates_text", src, "设置接口未返回模板文本")

    def test_config_saves_text(self):
        src = read("backend/enhanced_routes.py")
        i = src.find("api_config_save")
        seg = src[i:i + 4000]
        self.assertIn("delivery_templates_text", seg, "设置接口未保存模板文本")
        self.assertIn("cfg[\"delivery_templates\"]", seg, "未写入 yaml 结构")

    def test_settings_ui(self):
        """设置页用下拉选部门 + 文件夹浏览，不让人手填。"""
        html = read("templates/index.html")
        self.assertIn("cfgDtList", html, "缺少交付模板行容器")
        self.assertIn("addDeliveryTemplateRow", html, "缺添加行按钮")
        self.assertIn("saveDeliveryTemplates", html, "缺保存按钮")
        self.assertNotIn("cfgDeliveryTemplates", html, "旧的手填 textarea 应已移除")

    def test_dept_dropdown_and_browse(self):
        js = read("static/js/team.js")
        self.assertIn("loadDeliveryTemplates", js)
        self.assertIn("dtBrowse", js, "缺少文件夹浏览")
        self.assertIn("/api/dialog/pick_folder", js, "未调用系统选目录接口")
        self.assertIn("dt-dept", js, "缺少部门下拉")

    def test_department_api(self):
        src = read("backend/enhanced_routes.py")
        self.assertIn("/api/departments", src, "缺少部门列表接口")

    def test_pick_folder_api(self):
        src = read("backend/enhanced_routes.py")
        self.assertIn("/api/dialog/pick_folder", src, "缺少文件夹选择接口")
        i = src.find("def api_pick_folder")
        seg = src[i:i + 2600]
        self.assertIn("-STA", seg, "FolderBrowserDialog 必须 STA 线程")
        self.assertIn("EncodedCommand", seg, "脚本应用 EncodedCommand 传，避免转义问题")
        self.assertIn("WriteAllText", seg, "结果应写 UTF-8 文件，防中文路径乱码")


if __name__ == "__main__":
    unittest.main()