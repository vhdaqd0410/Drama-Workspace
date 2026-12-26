import json
import tempfile
import unittest
import sys, os
from datetime import date
from pathlib import Path
from unittest.mock import patch

# 确保能找到 src/ 下的模块
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

import pandas as pd
from openpyxl import Workbook, load_workbook

import config_loader

# 工具会在导入时读取配置。用示例角色验证计算，避免依赖本机花名册。
EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.json"
with patch.object(config_loader, "load_config", return_value=config_loader.load_config(EXAMPLE)):
    import generate_commission as gc


class RegressionTests(unittest.TestCase):
    def test_parser_does_not_reuse_previous_project_state(self):
        frame = pd.DataFrame([
            ["1111-甲", None, None, "7.1下午18点交"],
            [None, None, "示例剪辑师：1-2", None],
            ["无效项目标题", None, None, None],
            [None, None, "示例剪辑师：3", None],
            ["2222-乙", None, None, "7.2下午18点交"],
            [None, None, "示例剪辑师：4", None],
        ])
        records, _ = gc.parse_projects(frame, default_year=2025)
        editor_records = [r for r in records if r["身份证姓名"] == "示例剪辑师"]
        self.assertEqual([(r["项目ID"], r["AI项目名称"]) for r in editor_records],
                         [("1111", "甲"), ("2222", "乙")])
        self.assertEqual(editor_records[0]["结束日期"], date(2025, 7, 1))

    def test_leader_gets_all_projects_without_episode_commission(self):
        frame = pd.DataFrame([
            ["3333-组内项目", None, None, "7.3下午18点交"],
            [None, None, "示例剪辑师：1-2", None],
        ])
        records, groups = gc.parse_projects(frame, default_year=2025)
        leader = next(
            name for name in gc.NAME_ORDER
            if gc.normalize_role(gc.ROLE_MAP[name]) == "剪辑组长"
        )
        leader_record = next(r for r in records if r["身份证姓名"] == leader)
        self.assertFalse(leader_record["参与剪辑"])
        self.assertEqual(leader_record["项目ID"], "3333")
        self.assertEqual(leader_record["单项目数/集数"], 0)

        with tempfile.TemporaryDirectory() as tmp:
            template = Path(tmp) / "template.xlsx"
            output = Path(tmp) / "output.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.cell(1, 2, "2025年07月提成表")
            for col in range(1, 21):
                sheet.cell(3, col, col)
            workbook.save(template)

            commission = gc.compute_commission(records, groups)
            with patch.object(gc, "generate_html_dashboard", return_value=""), \
                 patch.object(gc.os, "startfile", create=True):
                gc.generate_excel(records, commission, str(template), str(output))

            sheet = load_workbook(output).active
            leader_row = next(
                row for row in range(4, sheet.max_row + 1)
                if sheet.cell(row, 2).value == leader
            )
            self.assertIsNone(sheet.cell(leader_row, 11).value)
            self.assertIsNone(sheet.cell(leader_row, 12).value)

    def test_config_rejects_unknown_role_and_completes_order(self):
        raw = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        raw["人员角色"] = {"甲": "一卡剪辑", "乙": "未知角色"}
        raw["人员排序"] = ["甲"]
        raw["小组"] = {"测试组": {"组长": "甲", "成员": ["甲", "乙"]}}
        with self.assertRaises(ValueError):
            config_loader._parse_config_dict(raw)

        raw["人员角色"]["乙"] = "二卡剪辑"
        config = config_loader._parse_config_dict(raw)
        self.assertEqual(config.person_order, ["甲", "乙"])

    def test_single_record_writes_summary_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            template = tmp_path / "template.xlsx"
            output = tmp_path / "output.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.cell(1, 2, "2025年07月提成表")
            for col in range(1, 21):
                sheet.cell(3, col, col)
            workbook.save(template)

            record = {
                "身份证姓名": "示例剪辑师", "角色": "一卡剪辑", "项目ID": "1111",
                "项目类型": "AI海外真人", "AI项目名称": "甲",
                "开始日期": date(2025, 7, 1), "结束日期": date(2025, 7, 2),
                "完成明细": "1-80", "单项目数/集数": 80,
                "原始集数": 80, "超时集数": 0, "超时明细": [],
            }
            commission = gc.compute_commission([record], {})
            with patch.object(gc, "generate_html_dashboard", return_value=""), \
                 patch.object(gc.os, "startfile", create=True):
                gc.generate_excel([record], commission, str(template), str(output))

            sheet = load_workbook(output).active
            self.assertEqual(sheet["M4"].value, 80)
            # 新模板口径：P列（任务超额提成金额）= 计算过程，R列（提成合计）= 数值
            self.assertEqual(sheet["P4"].value, "(80-40)×20=800")
            self.assertEqual(sheet["R4"].value, 800)

    def test_people_without_records_are_not_charged_shortage(self):
        """本月无任何记录的人不应被按缺集扣款（否则汇总会出现幽灵负数）。"""
        frame = pd.DataFrame([
            ["3333-甲", None, None, "7.3下午18点交"],
            [None, None, "示例剪辑师：1-80", None],
        ])
        records, groups = gc.parse_projects(frame, default_year=2025)
        commission = gc.compute_commission(records, groups)
        # 只有示例剪辑师有记录
        self.assertIn("示例剪辑师", commission)
        idle = [n for n in gc.NAME_ORDER if n not in commission]
        self.assertTrue(idle, "应有人本月无记录")
        for n in idle:
            self.assertNotIn(n, commission, "%s 本月无记录，不应被计入缺集扣款" % n)
        # 所有人合计 = 本月实得（组长含组内项目提成）
        total = sum(c["total_commission"] for c in commission.values())
        self.assertEqual(total, 900)  # 示例剪辑师 800 + 组长 1部×100

    def test_leader_desc_says_first_10_episodes(self):
        """组长提成构成文案：'20元/集，一部提成100元（只能剪前10集）'。"""
        desc = gc.commission_desc("剪辑组长")
        self.assertIn("只能剪前10集", desc)
        self.assertNotIn("前十集", desc)

    def test_mid_month_resignee_not_penalized_when_below_quota(self):
        """当月中途离职且未达标：不扣缺集款（total=0, shortage=0）。"""
        frame = pd.DataFrame([
            ["4444-丙", None, None, "9.1下午18点交"],
            [None, None, "示例剪辑师：1-2", None],
        ])
        records, groups = gc.parse_projects(frame, default_year=2026)
        # 示例剪辑师本月只剪 2 集（远低于一卡 40 集基准）
        resigned = {"示例剪辑师": "2026-09-22"}
        comm = gc.compute_commission(records, groups, resigned=resigned, month="2026-09")
        self.assertEqual(comm["示例剪辑师"]["total_commission"], 0)
        self.assertEqual(comm["示例剪辑师"]["shortage_penalty"], 0)
        self.assertTrue(comm["示例剪辑师"].get("mid_month_resigned"))
        # 对照：非当月离职（往月）仍按缺集扣
        comm2 = gc.compute_commission(records, groups,
                                      resigned={"示例剪辑师": "2026-08-10"}, month="2026-09")
        self.assertLess(comm2["示例剪辑师"]["total_commission"], 0)

    def test_overtime_is_explicit_input(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", encoding="utf-8", delete=False) as f:
            json.dump({"1111": [1, 2]}, f)
            path = f.name
        try:
            self.assertEqual(gc.load_overtime_map(path), {"1111": {1, 2}})
        finally:
            Path(path).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
