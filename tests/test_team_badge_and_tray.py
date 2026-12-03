# -*- coding: utf-8 -*-
"""回归：分集重置（第二版）、工作量/剪辑师徽章与离职、托盘气泡。"""
import io
import os
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "backend"))


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class FenjiResetV2Tests(unittest.TestCase):
    def test_restore_has_time_lock(self):
        js = read("static/js/fenji-assign.js")
        i = js.find("function fjRestoreSession")
        seg = js[i:i + 700]
        self.assertIn("_fjNoRestoreUntil", seg, "恢复函数没有时间锁，切回仍会带回上一轮")

    def test_reset_sets_lock_and_clears_key(self):
        js = read("static/js/fenji-assign.js")
        i = js.find("function fjResetAfterSync")
        seg = js[i:i + 2600]
        self.assertIn("_fjNoRestoreUntil", seg, "重置后没有上锁")
        self.assertIn("wb_fj_session", seg, "重置没有清会话键（未用字面量，可能拿不到常量）")
        self.assertIn("_fjLastSwitchLoad", seg, "重置没有让下次进入重新拉列表")


class TeamMetaTests(unittest.TestCase):
    def test_helper_exists(self):
        py = read("backend/features.py")
        self.assertIn("def team_meta_map", py, "缺少团队成员元信息 helper")
        self.assertIn("def is_resigned_member", py, "缺少离职判定")

    def test_editor_view_fields(self):
        py = read("backend/schedule_api.py")
        i = py.find("def api_editor_view")
        seg = py[i:i + 6000]
        for k in ('"title"', '"resigned"', "not_in_team", "_RANK"):
            self.assertIn(k, seg, "剪辑师视图缺 %s" % k)

    def test_dashboard_fields(self):
        py = read("backend/bulk_api.py")
        i = py.find("def api_stats_dashboard")
        seg = py[i:i + 6000]
        self.assertIn('e["title"]', seg, "工作量看板没有称号")
        self.assertIn("resigned", seg, "工作量看板没有离职标记")


class WorkloadBadgeTests(unittest.TestCase):
    def test_role_sort_option(self):
        js = read("static/js/core.js")
        i = js.find("function renderWorkloadBoard")
        seg = js[i:i + 5200]
        self.assertIn("['role','按角色'", seg, "工作量看板没有按角色排序选项")
        self.assertIn("_roleBadge", seg, "工作量看板卡片没有角色徽章")

    def test_editor_cards(self):
        js = read("static/js/wb-features.js")
        self.assertIn("wl-card", js, "剪辑师卡片没有用扫光样式类")
        self.assertIn("已离职", js, "剪辑师卡片没有离职标注")
        self.assertIn("_roleBadge", js, "剪辑师卡片没有角色徽章")

    def test_shine_css(self):
        html = read("templates/index.html")
        for k in (".wl-card::before", "@keyframes wlAngleSpin", ".wl-card.resigned"):
            self.assertIn(k, html, "缺少样式 %s" % k)


class TrayBubbleTests(unittest.TestCase):
    def test_hook(self):
        py = read("backend/sync.py")
        i = py.find("def _record_notify_event")
        seg = py[i:i + 3000]
        self.assertIn("notify_hook", seg, "完成事件没有调托盘气泡 hook")

    def test_hook_mounted(self):
        py = read("main_desktop.py")
        self.assertIn("notify_hook", py, "主程序没有挂载托盘气泡")
        self.assertIn("tray.notify", py, "没有实际调用托盘气泡")


if __name__ == "__main__":
    unittest.main()