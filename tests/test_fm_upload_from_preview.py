# -*- coding: utf-8 -*-
"""回归：修改预览 → 上传到分秒帧（打开窗口 + 复制选中文件夹路径）。"""
import io
import os
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class FmUploadTests(unittest.TestCase):
    def test_backend_accepts_folder_abs_with_guard(self):
        py = read("main_desktop.py")
        i = py.find('folder_abs = (body.get("folder_abs") or "").strip()')
        self.assertGreater(i, 0, "后端没有接收 folder_abs")
        seg = py[i:i + 1400]
        self.assertIn("group_path", seg, "没有取项目根目录")
        self.assertIn("production_path", seg, "没有取制作部目录")
        self.assertIn("startswith", seg, "没有做路径前缀校验（越权风险）")

    def test_frontend_button(self):
        js = read("static/js/deliverables.js")
        self.assertIn("delivUploadToFenmiaozhen", js, "没有上传到分秒帧的函数")
        self.assertIn("📤 上传到分秒帧", js, "文件夹列表没加上传按钮")
        i = js.find("async function delivUploadToFenmiaozhen")
        seg = js[i:i + 2600]
        self.assertIn("abs_path", seg, "没有取文件夹绝对路径")
        self.assertIn("/api/_self/fenmiaozhen", seg, "没有调打开窗口接口")
        self.assertIn("folder_abs", seg, "没有把 folder_abs 传给后端")

    def test_requires_selection(self):
        js = read("static/js/deliverables.js")
        i = js.find("async function delivUploadToFenmiaozhen")
        seg = js[i:i + 900]
        self.assertIn("selectedFolders", seg, "没有检查勾选")
        self.assertIn("请先勾选", seg, "没有勾选时未提示")


if __name__ == "__main__":
    unittest.main()
