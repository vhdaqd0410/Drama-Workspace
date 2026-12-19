# -*- coding: utf-8 -*-
"""回归：2026-12 一批 UI/体验改动。

覆盖：
  1. 分集同步后页面重置 + 切回不重复拉数据
  2. 质检完成全局 SSE 事件 + 弹窗 + 唤前
  3. 导航顺序（任务中心在设置左边，风险预警移除）
  4. 月度报告角色徽章 / 角色排序 / 项目清单改造
  5. 剪辑师视图并发扫盘 + 缓存校验节流 + 启动预热
  7. 通知中心完成事件流水
"""
import io
import os
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "backend"))


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class FenjiResetTests(unittest.TestCase):
    def test_reset_function_exists(self):
        js = read("static/js/fenji-assign.js")
        self.assertIn("function fjResetAfterSync()", js, "缺少同步后重置函数")
        for key in ("fjProject", "fjAllocBody", "fjPreview", "FJ_KEY_SESSION"):
            self.assertIn(key, js, "重置未清理 %s" % key)

    def test_reset_called_after_sync(self):
        js = read("static/js/fenji-assign.js")
        i = js.find("function fjSyncToWorkbench")
        seg = js[i:i + 3000]
        self.assertIn("fjResetAfterSync()", seg, "一键同步完没有重置页面")
        j = js.find("async function syncAssign")
        seg2 = js[j:j + 1600]
        self.assertIn("fjResetAfterSync()", seg2, "普通同步完没有重置页面")

    def test_switch_tab_reuses_loaded_list(self):
        js = read("static/js/core.js")
        i = js.find("if(name==='fenji')")
        seg = js[i:i + 1600]
        self.assertIn("_fjLastSwitchLoad", seg, "切回分集页仍会重复拉数据")


class QaDoneNotifyTests(unittest.TestCase):
    def test_backend_publishes_qa_done(self):
        py = read("backend/qa_engine.py")
        i = py.find("_auto_advance_workflow(project_name, passed, failed)")
        seg = py[i:i + 1200]
        self.assertIn('"qa_done"', seg, "质检完成没有广播 SSE 事件")

    def test_frontend_modal_and_focus(self):
        js = read("static/js/core.js")
        self.assertIn("_showQaDoneModal", js, "缺少质检完成弹窗")
        self.assertIn("/api/_self/focus", js, "弹窗未把窗口唤到前台")
        self.assertIn("playNotifySound", js, "缺少提示音")
        self.assertIn("payload.type==='qa_done'", js, "SSE 未接管 qa_done")

    def test_focus_route(self):
        py = read("main_desktop.py")
        self.assertIn("/api/_self/focus", py, "后端缺少唤前路由")
        i = py.find("/api/_self/focus")
        self.assertIn("_show_window", py[i:i + 900], "唤前路由没调 _show_window")


class NavOrderTests(unittest.TestCase):
    def test_tab_order(self):
        html = read("templates/index.html")
        self.assertNotIn('data-tab="nameplate"', html)
        self.assertNotIn('id="tab-nameplate"', html)
        order = ["dashboard", "fenji", "qa", "report", "editor",
                 "fenmiaozhen", "activity", "settings"]
        pos = []
        for t in order:
            k = html.find('data-tab="%s"' % t)
            self.assertGreater(k, 0, "缺少 tab %s" % t)
            pos.append(k)
        self.assertEqual(pos, sorted(pos), "tab 顺序不对")

    def test_risk_removed(self):
        html = read("templates/index.html")
        i = html.find('<div class="tabs"')
        seg = html[i:html.find("</div>", html.find('data-tab="settings"'))]
        self.assertNotIn('data-tab="risk"', seg, "风险预警 tab 还在")

    def test_activity_before_settings(self):
        html = read("templates/index.html")
        self.assertLess(html.find('data-tab="activity"'),
                        html.find('data-tab="settings"'),
                        "任务中心没在设置左边")


class MonthlyReportTests(unittest.TestCase):
    def test_role_badge_and_sort(self):
        js = read("static/js/tabs.js")
        self.assertIn("function _roleBadge", js, "角色列没有徽章")
        self.assertIn("TEAM_TITLE_STYLE", js, "徽章没有复用团队成员配色")
        i = js.find("if(key==='role')")
        seg = js[i:i + 500]
        self.assertIn("组长", seg, "角色排序没有按 组长/卡前/卡后")

    def test_project_list_columns(self):
        js = read("static/js/tabs.js")
        i = js.find("📋 项目清单")
        seg = js[i:i + 2200]
        self.assertIn("jumpToProject", seg, "项目名不可点击跳转")
        self.assertIn("_deptBadge", seg, "部门不是徽章")
        self.assertIn("_monthStatusBadge", seg, "状态不是徽章")
        self.assertNotIn(">交付</th>", seg, "交付列未删除")
        self.assertNotIn(">集数</th>", seg, "集数列未删除")


class EditorPerfTests(unittest.TestCase):
    def test_concurrent_scan(self):
        py = read("backend/schedule_api.py")
        i = py.find("def api_editor_view")
        seg = py[i:i + 2600]
        self.assertIn("ThreadPoolExecutor", seg, "剪辑师视图没有并发扫盘")

    def test_cache_check_throttle(self):
        py = read("backend/sync.py")
        i = py.find("def _find_output_dirs")
        seg = py[i:i + 1500]
        self.assertIn("_output_dir_check_ts", seg, "缓存命中仍逐个 isdir 校验（会很慢）")

    def test_startup_warm(self):
        py = read("main_desktop.py")
        self.assertIn("_warm_editor", py, "缺少启动预热剪辑师缓存")


class NotifyFeedTests(unittest.TestCase):
    def test_record_events(self):
        py = read("backend/sync.py")
        self.assertIn("def _record_notify_event", py, "没有记录完成事件")
        self.assertIn("def get_notify_events", py, "没有读取事件接口")
        i = py.find("def _sse_publish")
        seg = py[i:i + 400]
        self.assertIn("_record_notify_event", seg, "广播时没有记流水（页面没开就丢失）")

    def test_api_returns_events(self):
        py = read("backend/features.py")
        i = py.find("def features_notifications")
        seg = py[i:i + 4200]
        self.assertIn('"events"', seg, "通知中心接口没返回事件流水")

    def test_frontend_renders_events(self):
        js = read("static/js/notifications.js")
        self.assertIn("d.events", js, "通知中心未渲染完成事件")
        self.assertIn("openQaReportFor", js, "完成事件不能看报告")


if __name__ == "__main__":
    unittest.main()
