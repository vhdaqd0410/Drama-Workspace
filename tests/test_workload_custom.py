# -*- coding: utf-8 -*-
"""回归：自定义项目要体现在「剪辑师工作量」和「提成/绩效」两处。

数据链路：
  /api/stats/dashboard ─┐
                        ├─> features.aggregate_editor_workload(db, month)
  /api/commission/monthly ─┘        ↓
                        commission_service.compute_commission_breakdown(workload)

所以注入点放在 aggregate_editor_workload：一处改动，两个界面都生效。
两条口径与提成表保持一致：
  assigned      = 展示用总集数（含自定义项目全部集数）
  billable      = 提成计算用（排除「填了固定提成」的项目的集数）
  custom_bonus  = 固定提成金额合计
"""
import io
import os
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "backend"))

import commission_custom as CC  # noqa: E402
import features  # noqa: E402
import commission_service as CS  # noqa: E402


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class FakeDB:
    def __init__(self, projects):
        self._p = projects

    def get_all_projects(self):
        return self._p


class WorkloadInjectTests(unittest.TestCase):
    def setUp(self):
        # conftest 已把 _STORE 指到临时文件；这里显式清空
        CC.save_custom_projects("2026-11", {})

    def _db(self):
        return FakeDB([{
            "name": "《正常项目》", "project_month": "2026-11",
            "episode_plan": '{"1":"张三","2":"张三","3":"李四"}',
        }])

    def test_custom_episodes_appear_in_workload(self):
        CC.save_custom_projects("2026-11", {
            "张三": [{"name": "《工作台外》", "episodes": 5}],
        })
        rows = features.aggregate_editor_workload(self._db(), month="2026-11")
        by = {r["name"]: r for r in rows}
        self.assertIn("张三", by, "自定义项目的人没进工作量")
        self.assertEqual(by["张三"]["assigned"], 2 + 5, "集数没叠加自定义项目")
        self.assertEqual(by["张三"]["billable"], 2 + 5, "未填固定提成时应全额计入")
        self.assertEqual(by["张三"]["custom_bonus"], 0)
        # 项目明细里应能看到自定义项目
        names = [d["project"] for d in by["张三"]["project_detail"]]
        self.assertIn("《工作台外》", names, "项目明细没列出自定义项目")

    def test_person_only_custom_still_appears(self):
        """只在自定义项目里出现的人，也要出现在工作量里。"""
        CC.save_custom_projects("2026-11", {
            "王五": [{"name": "《外部》", "episodes": 7}],
        })
        rows = features.aggregate_editor_workload(self._db(), month="2026-11")
        by = {r["name"]: r for r in rows}
        self.assertIn("王五", by, "只有自定义项目的人被漏掉了")
        self.assertEqual(by["王五"]["assigned"], 7)

    def test_fixed_commission_excluded_from_billable(self):
        CC.save_custom_projects("2026-11", {
            "张三": [{"name": "《固定提成项》", "episodes": 5, "commission": 900}],
        })
        rows = features.aggregate_editor_workload(self._db(), month="2026-11")
        by = {r["name"]: r for r in rows}
        self.assertEqual(by["张三"]["assigned"], 7, "展示集数应含全部")
        self.assertEqual(by["张三"]["billable"], 2, "固定提成项的集数不应进单价池")
        self.assertEqual(by["张三"]["custom_bonus"], 900)

    def test_month_isolation(self):
        """别的月份的自定义项目不能串进来。"""
        CC.save_custom_projects("2026-12", {
            "张三": [{"name": "《十二月》", "episodes": 9}],
        })
        rows = features.aggregate_editor_workload(self._db(), month="2026-11")
        by = {r["name"]: r for r in rows}
        self.assertEqual(by["张三"]["assigned"], 2, "串月了")


class CommissionBreakdownTests(unittest.TestCase):
    def test_billable_and_bonus_used(self):
        workload = [{
            "name": "张三", "assigned": 50, "billable": 44,
            "custom_bonus": 600, "projects": 1, "project_detail": [],
        }]
        rows, summary = CS.compute_commission_breakdown(workload, month="2026-11")
        r = rows[0]
        self.assertEqual(r["episodes"], 50, "展示集数应为 assigned")
        self.assertEqual(r["billable_episodes"], 44)
        self.assertEqual(r["custom_bonus"], 600)
        # 此人不在花名册里，默认按「二卡剪辑」规则（基准120）
        rule = CS.DEFAULT_RULES["二卡剪辑"]
        quota = rule["基准集数"]
        expect = -(quota - 44) * rule["缺集每集扣"] + 600
        self.assertEqual(r["commission"], expect,
                         "提成应为 按billable算的缺集扣款 + 固定提成")

    def test_summary_total_includes_bonus(self):
        workload = [{
            "name": "李四", "assigned": 10, "billable": 10,
            "custom_bonus": 300, "projects": 1, "project_detail": [],
        }]
        rows, summary = CS.compute_commission_breakdown(workload, month="2026-11")
        self.assertEqual(summary["total_commission"], rows[0]["commission"])


class WiringTests(unittest.TestCase):
    def test_dashboard_uses_aggregate(self):
        src = read("backend/bulk_api.py")
        i = src.find("/api/stats/dashboard")
        seg = src[i:i + 1600]
        self.assertIn("aggregate_editor_workload", seg, "看板未走统一聚合")

    def test_monthly_uses_aggregate(self):
        src = read("backend/commission.py")
        i = src.find("/api/commission/monthly")
        seg = src[i:i + 1400]
        self.assertIn("aggregate_editor_workload", seg)
        self.assertIn("compute_commission_breakdown", seg)

    def test_aggregate_loads_custom(self):
        src = read("backend/features.py")
        i = src.find("def aggregate_editor_workload")
        seg = src[i:i + 4000]
        self.assertIn("load_custom_projects", seg, "聚合未读自定义项目")
        self.assertIn("custom_bonus", seg)
        self.assertIn("billable", seg)


if __name__ == "__main__":
    unittest.main()