# -*- coding: utf-8 -*-
"""回归：交付模板选择器 + 选文件夹接口的别名问题。

用户反馈（2026-11）：
  1. 点「浏览」报 500。
     根因：enhanced_routes.py 顶部是 `import os as _os`、`_logger`，我写成了裸 `os`/`logger`，
     直接 NameError。这是同一个模块第二次踩这个坑（上次是僵尸检测），所以加模块级检查。
  2. 不同项目/部门模板不同，希望改「待交付」时弹窗自己选，而不是死按部门规则。

设计要点：
  - 弹窗列出所有模板，把按部门匹配到的那项标为「推荐」但默认不强制；
  - 已存在于项目下的目录标「已存在」；
  - 用户取消 = 不改状态（而不是改了状态却没复制）。
"""
import io
import os
import re
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class AliasHygieneTests(unittest.TestCase):
    """enhanced_routes.py 用 _os / _logger 别名，写裸名会 NameError 且被 500 吞掉。"""

    def test_no_bare_os(self):
        src = read("backend/enhanced_routes.py")
        # 排除注释行里的
        bad = []
        for i, line in enumerate(src.split("\n"), 1):
            code = line.split("#", 1)[0]
            if re.search(r"(?<![_\w])os\.", code):
                bad.append((i, line.strip()[:90]))
        self.assertEqual(bad, [], "出现裸 os.（应为 _os）：%s" % bad[:5])

    def test_no_bare_logger(self):
        src = read("backend/enhanced_routes.py")
        bad = []
        for i, line in enumerate(src.split("\n"), 1):
            code = line.split("#", 1)[0]
            if re.search(r"(?<![_\w])logger\.", code):
                bad.append((i, line.strip()[:90]))
        self.assertEqual(bad, [], "出现裸 logger.（应为 _logger）：%s" % bad[:5])

    def test_uses_alias_import(self):
        src = read("backend/enhanced_routes.py")
        self.assertIn("import os as _os", src, "别名约定变了，请同步调整")
        self.assertIn("_logger = ", src)


class PickFolderApiTests(unittest.TestCase):
    def test_route_exists(self):
        src = read("backend/enhanced_routes.py")
        self.assertIn("/api/dialog/pick_folder", src)

    def test_sta_and_encoded_command(self):
        src = read("backend/enhanced_routes.py")
        i = src.find("def api_pick_folder")
        seg = src[i:i + 2800]
        self.assertIn("-STA", seg, "FolderBrowserDialog 必须 STA")
        self.assertIn("EncodedCommand", seg)
        self.assertIn("WriteAllText", seg, "结果应写 UTF-8 文件防乱码")
        self.assertIn("_os.path.isfile", seg, "应用 _os 别名")

    def test_returns_path_or_cancelled(self):
        src = read("backend/enhanced_routes.py")
        i = src.find("def api_pick_folder")
        seg = src[i:i + 2800]
        self.assertIn("cancelled", seg)


class ProjectTemplatesApiTests(unittest.TestCase):
    def test_route(self):
        src = read("backend/enhanced_routes.py")
        self.assertIn("/delivery_templates", src)

    def test_marks_default_and_exists(self):
        src = read("backend/enhanced_routes.py")
        i = src.find("def project_delivery_templates")
        seg = src[i:i + 2600]
        self.assertIn("is_default", seg, "未标推荐项")
        self.assertIn("exists", seg, "未标项目下是否已存在")
        self.assertIn("matched", seg, "未按部门匹配")


class PassTemplateThroughTests(unittest.TestCase):
    def test_status_api_accepts_template(self):
        src = read("backend/app.py")
        i = src.find("def api_project_custom_status")
        seg = src[i:i + 700]
        self.assertIn("delivery_template", seg, "状态接口未接收模板参数")

    def test_set_custom_status_signature(self):
        src = read("backend/deliver.py")
        i = src.find("def set_custom_status")
        seg = src[i:i + 300]
        self.assertIn("delivery_template=None", seg)

    def test_copy_accepts_template_source(self):
        src = read("backend/deliver.py")
        i = src.find("def _copy_delivery_folder")
        seg = src[i:i + 400]
        self.assertIn("template_source=None", seg)
        # 指定模板时应跳过“沿用已有”逻辑
        seg2 = src[i:i + 2600]
        self.assertIn("if not specified", seg2, "指定模板时不应再沿用旧目录")


class PickerUiTests(unittest.TestCase):
    def test_script_included(self):
        html = read("templates/index.html")
        self.assertIn("delivery-template-picker.js", html, "选择器脚本未引入")

    def test_picker_api(self):
        src = read("static/js/delivery-template-picker.js")
        self.assertIn("window.pickDeliveryTemplate", src)
        self.assertIn("/delivery_templates", src, "未调用模板列表接口")

    def test_cancel_means_no_change(self):
        """取消选择应不改状态。"""
        src = read("static/js/project.js")
        i = src.find("async function onStatusChange")
        seg = src[i:i + 2400]
        self.assertIn("pickDeliveryTemplate", seg, "未接弹窗")
        self.assertIn("已取消交付，状态未修改", seg, "取消后未回退")

    def test_template_sent_with_status(self):
        src = read("static/js/project.js")
        i = src.find("async function onStatusChange")
        seg = src[i:i + 2400]
        self.assertIn("delivery_template", seg, "未把模板传给状态接口")

    def test_prev_status_recorded(self):
        """取消时要能回退下拉框，所以 select 上要记原值。"""
        src = read("static/js/core.js")
        self.assertIn("data-prev", src, "状态下拉未记录原值")


if __name__ == "__main__":
    unittest.main()