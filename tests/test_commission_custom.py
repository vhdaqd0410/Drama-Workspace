# -*- coding: utf-8 -*-
"""回归：提成表「自定义项目」。

需求（2026-11）：
  剪辑做了不在工作台的项目，也要算个人提成；
  但这种不计入组长的「部数提成」（全组去重项目数 × 每部提成）；
  在表格里跟在该剪辑所有正常项目之后（最后一行）。

设计：
  - 记录带 is_custom=True、项目ID 为空 → 天然不进 global_pids；
  - 排序 key 用 (is_custom, 结束日期) → 自定义永远排最后；
  - 存储按月份隔离（data/commission_custom.json）。
"""
import datetime
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "backend"))
# 注意：不要往 sys.path 加 plugins/commission/src，
# 那里也有个 utils.py，会抢掉 backend 的 utils，其他测试会 import 失败。

import commission_custom as CC  # noqa: E402


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = os.path.join(self.tmp, "custom.json")
        self.patcher = mock.patch.object(CC, "_STORE", self.store)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_save_and_load(self):
        ok = CC.save_custom_projects("2026-11", {
            "张大强": [{"name": "《某个项目》", "episodes": 10, "date": "2026-11-20",
                     "project_type": "AI海外真人", "note": "不在工作台"}]
        })
        self.assertTrue(ok)
        got = CC.load_custom_projects("2026-11")
        self.assertIn("张大强", got)
        self.assertEqual(got["张大强"][0]["episodes"], 10)
        self.assertEqual(got["张大强"][0]["name"], "《某个项目》")

    def test_months_isolated(self):
        CC.save_custom_projects("2026-11", {"A": [{"name": "X", "episodes": 5}]})
        CC.save_custom_projects("2026-12", {"B": [{"name": "Y", "episodes": 6}]})
        self.assertIn("A", CC.load_custom_projects("2026-11"))
        self.assertNotIn("A", CC.load_custom_projects("2026-12"))

    def test_invalid_rows_dropped(self):
        CC.save_custom_projects("2026-11", {
            "甲": [{"name": "", "episodes": 5},      # 无名字
                 {"name": "有名字", "episodes": 0},   # 0 集
                 {"name": "有效", "episodes": 3}],
        })
        got = CC.load_custom_projects("2026-11")["甲"]
        self.assertEqual(len(got), 1, "无效行应被过滤")
        self.assertEqual(got[0]["name"], "有效")

    def test_empty_clears_month(self):
        CC.save_custom_projects("2026-11", {"A": [{"name": "X", "episodes": 5}]})
        CC.save_custom_projects("2026-11", {})
        self.assertEqual(CC.load_custom_projects("2026-11"), {})


class FakeGC:
    NAME_ORDER = ["张大强", "程梦"]
    ROLE_MAP = {"张大强": "剪辑组长", "程梦": "一卡剪辑"}

    @staticmethod
    def normalize_role(r):
        return r


class AppendTests(unittest.TestCase):
    def test_appends_with_custom_flag(self):
        records = []
        n = CC.append_custom_records(
            records, {"程梦": [{"name": "《X》", "episodes": 8,
                              "date": "2026-11-10", "note": "手工补录"}]},
            FakeGC, 2026, 11)
        self.assertEqual(n, 1)
        r = records[0]
        self.assertTrue(r["is_custom"], "未标记自定义")
        self.assertEqual(r["项目ID"], "", "自定义项目不应有项目ID")
        self.assertEqual(r["单项目数/集数"], 8)
        self.assertEqual(r["身份证姓名"], "程梦")
        self.assertIn("手工补录", r["完成明细"])

    def test_skips_unknown_person(self):
        records = []
        n = CC.append_custom_records(
            records, {"查无此人": [{"name": "《X》", "episodes": 8}]},
            FakeGC, 2026, 11)
        self.assertEqual(n, 0, "不在花名册的人应跳过")

    def test_default_type(self):
        records = []
        CC.append_custom_records(records, {"程梦": [{"name": "《X》", "episodes": 3}]},
                                 FakeGC, 2026, 11)
        self.assertEqual(records[0]["项目类型"], CC.DEFAULT_PROJECT_TYPE)

    def test_custom_project_id_kept_but_still_flagged(self):
        """填了项目ID 也要保留 is_custom，否则会误算组长部数。"""
        records = []
        CC.append_custom_records(records, {"程梦": [{
            "name": "《X》", "episodes": 3, "project_id": "99999",
            "detail": "1-3集", "commission": 500}]}, FakeGC, 2026, 11)
        r = records[0]
        self.assertEqual(r["项目ID"], "99999")
        self.assertTrue(r["is_custom"], "填了ID也不能去掉 is_custom 标记")
        self.assertEqual(r["完成明细"], "1-3集")
        self.assertEqual(r["固定提成"], 500)

    def test_no_commission_key_when_auto(self):
        records = []
        CC.append_custom_records(records, {"程梦": [{"name": "《X》", "episodes": 3}]},
                                 FakeGC, 2026, 11)
        self.assertNotIn("固定提成", records[0], "未填提成时不应带固定提成字段")

    def test_missing_date_uses_month_start(self):
        records = []
        CC.append_custom_records(records, {"程梦": [{"name": "《X》", "episodes": 3}]},
                                 FakeGC, 2026, 11)
        self.assertEqual(records[0]["结束日期"].day, 1)

    def test_date_is_date_not_datetime(self):
        """日期必须是 date。混用 datetime 会在汇总页排序时报
        “can't compare datetime.datetime to datetime.date”。"""
        import datetime as _dt
        records = []
        CC.append_custom_records(records, {"程梦": [
            {"name": "《X》", "episodes": 3, "date": "2026-11-18"}]},
            FakeGC, 2026, 11)
        self.assertIsInstance(records[0]["结束日期"], _dt.date)
        self.assertNotIsInstance(records[0]["结束日期"], _dt.datetime)


class SortingAndGroupBonusTests(unittest.TestCase):
    def test_custom_sorted_last(self):
        """自定义项要排在该人最后一行。"""
        src = read("plugins/commission/src/generate_commission.py")
        i = src.find("for nm in NAME_ORDER:")
        seg = src[i:i + 420]
        self.assertIn("is_custom", seg, "排序未考虑自定义项")
        self.assertIn("bool(x.get('is_custom'))", seg, "排序 key 未把自定义放最后")

    def test_group_bonus_excludes_custom(self):
        """组长部数提成不计自定义项目。"""
        src = read("plugins/commission/src/generate_commission.py")
        i = src.find("global_pids = ")
        seg = src[i:i + 300]
        self.assertIn("not r.get('is_custom')", seg, "全组项目数未排除自定义项")

    def test_pid_column_shows_dash(self):
        """自定义项目在 E 列显示 — 而不是空白。"""
        src = read("plugins/commission/src/generate_commission.py")
        i = src.find("r.get('is_custom') and not _pid")
        self.assertGreater(i, 0, "E 列未对自定义项目做区分")


class BuildReportIntegrationTests(unittest.TestCase):
    def test_build_report_injects(self):
        src = read("backend/commission_report.py")
        self.assertIn("load_custom_projects", src, "build_report 未读自定义项目")
        self.assertIn("append_custom_records", src, "未把自定义项目追加进 records")

    def test_custom_module_used_gracefully(self):
        """读/写失败不能阻断主流程。"""
        src = read("backend/commission_report.py")
        i = src.find("load_custom_projects")
        seg = src[max(0, i - 300):i + 700]
        self.assertIn("except", seg, "自定义项目异常未兜底")


if __name__ == "__main__":
    unittest.main()