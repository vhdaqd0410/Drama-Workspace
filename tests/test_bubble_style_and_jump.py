# -*- coding: utf-8 -*-
"""回归：气泡点击跳转项目 + 四种气泡样式可配置。"""
import io
import os
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class BubbleJumpTests(unittest.TestCase):
    def test_jump_helper(self):
        py = read("main_desktop.py")
        self.assertIn("def _jump_to_project", py, "缺少点击跳转函数")
        i = py.find("def _jump_to_project")
        seg = py[i:i + 700]
        self.assertIn("/api/_self/jump", seg, "没有调跳转接口")

    def test_click_bound(self):
        py = read("main_desktop.py")
        i = py.find("def _spawn_bubble")
        seg = py[i:i + 6000]
        self.assertIn("_on_click", seg, "浮窗没有绑定点击")
        self.assertIn("_jump_to_project(project)", seg, "点击没触发跳转")

    def test_hook_passes_project(self):
        py = read("backend/sync.py")
        i = py.find("def _record_notify_event")
        seg = py[i:i + 7000]
        self.assertIn("_proj", seg, "hook 没把项目名传下去")


class BubbleStyleTests(unittest.TestCase):
    def test_styles_defined(self):
        py = read("main_desktop.py")
        self.assertIn("_BUBBLE_STYLES", py, "没有样式表")
        i = py.find("_BUBBLE_STYLES = {")
        seg = py[i:i + 7000]
        for st in ('"light"', '"luminous"', '"porcelain"', '"onyx"', '"slate"'):
            self.assertIn(st, seg, "缺少样式 %s" % st)

    def test_style_saved_and_read(self):
        py = read("main_desktop.py")
        i = py.find("def _load_sound_cfg")
        seg = py[i:i + 1200]
        self.assertIn('"style"', seg, "配置没读 style")
        j = py.find("def _api_notify_sound")
        seg2 = py[j:j + 2600]
        self.assertIn("cfg[\"style\"]", seg2, "保存时没写 style")
        self.assertIn("bubble_styles", seg2, "GET 没返回可选样式列表")

    def test_frontend_picker(self):
        js = read("static/js/team.js")
        self.assertIn("renderBubbleStyles", js, "前端没有样式选择器")
        self.assertIn("previewBubbleStyle", js, "没有样式预览")
        self.assertIn("bubbleStyleRows", js, "没渲染到容器")
        i = js.find("async function saveSoundConfig")
        seg = js[i:i + 900]
        self.assertIn("style:", seg, "保存时没带 style")


if __name__ == "__main__":
    unittest.main()
