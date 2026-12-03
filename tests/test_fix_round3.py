# -*- coding: utf-8 -*-
"""回归：分集彻底不恢复 / 工作量按角色排序 / 剪辑师骨架+扫光 / 自绘浮窗通知。"""
import io
import os
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class FenjiNoAutoRestoreTests(unittest.TestCase):
    def test_auto_restore_disabled(self):
        js = read("static/js/fenji-init.js")
        i = js.find("// 问题1：指定了目标项目时跳过 session 恢复")
        seg = js[i:i + 400]
        # 调用必须被注释掉，否则切回分集页仍会带回上一轮
        lines = [l.strip() for l in seg.split("\n")]
        self.assertIn("// if(!targetName) fjRestoreSession();", lines,
                      "自动恢复仍在生效，分集页会带出上一次内容")


class WorkloadRoleSortTests(unittest.TestCase):
    def test_sort_handler_accepts_role(self):
        js = read("static/js/core.js")
        i = js.find("function workloadSort")
        seg = js[i:i + 600]
        self.assertIn("'role'", seg, "workloadSort 不认识 role，选了下拉也不生效")

    def test_render_has_role_branch(self):
        js = read("static/js/core.js")
        i = js.find("function renderWorkloadBoard")
        seg = js[i:i + 6000]
        self.assertIn("if(sortKey === 'role')", seg, "渲染时没有 role 排序分支")
        self.assertIn("_roleBadge", seg, "工作量卡片缺角色徽章")


class EditorSkeletonTests(unittest.TestCase):
    def test_skeleton_on_load(self):
        js = read("static/js/wb-features.js")
        i = js.find("async load(){")
        seg = js[i:i + 1800]
        self.assertIn("sk-card", seg, "剪辑师加载时没有骨架轮廓")
        self.assertIn("sk-grid", seg, "骨架没有网格布局")

    def test_scan_animation(self):
        html = read("templates/index.html")
        self.assertIn("@keyframes wlScan", html, "缺少卡片入场扫光动画")
        self.assertIn("animation-delay:var(--d", html, "扫光没有逐张延迟")

    def test_card_delay_var(self):
        js = read("static/js/wb-features.js")
        self.assertIn("--d:", js, "卡片没有传扫光延迟变量")


class BubbleNotifyTests(unittest.TestCase):
    def test_popup_function(self):
        py = read("main_desktop.py")
        self.assertIn("def _bubble_popup", py, "缺少自绘浮窗")
        # 重构后：所有 Tk 操作收敛到单线程 worker + _spawn_bubble
        self.assertIn("def _bubble_worker", py, "没有单线程 worker（多线程建 Tk 会崩）")
        i = py.find("def _spawn_bubble")
        seg = py[i:i + 2000]
        self.assertIn("Toplevel", seg, "浮窗不是在常驻 root 下开 Toplevel")
        self.assertIn("overrideredirect", seg, "浮窗不是无边框")
        self.assertIn("-topmost", seg, "浮窗不是置顶")

    def test_hook_prefers_bubble(self):
        py = read("main_desktop.py")
        i = py.find("def _tray_bubble")
        seg = py[i:i + 900]
        self.assertIn("_win_toast", seg, "hook 没有发系统原生 toast")
        self.assertIn("_bubble_popup", seg, "hook 没有发自绘浮窗")

    def test_toast_is_isolated_process(self):
        py = read("main_desktop.py")
        i = py.find("def _win_toast")
        seg = py[i:i + 2000]
        self.assertIn("subprocess", seg, "系统 toast 没有用独立进程（崩溃会拖垮主程序）")

    def test_test_route(self):
        py = read("main_desktop.py")
        self.assertIn("/api/_self/bubble_test", py, "缺少浮窗测试入口")


if __name__ == "__main__":
    unittest.main()