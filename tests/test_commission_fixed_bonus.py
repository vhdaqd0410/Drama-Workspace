# -*- coding: utf-8 -*-
"""回归：固定提成（自定义项目指定金额）与名单排序。"""
import io
import json
import os
import subprocess
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(BASE, "plugins", "commission", "src")


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


def run_gc(code):
    """在子进程里跑 generate_commission，避免 plugins/src/utils.py 污染 tests 的 sys.path。"""
    full = (
        "import sys, json\n"
        "sys.path.insert(0, r'%s')\n"
        "sys.path.insert(0, r'%s')\n"
        "from pathlib import Path\n"
        "from unittest.mock import patch\n"
        "import config_loader\n"
        "example = Path(config_loader.__file__).resolve().parents[1] / 'config.example.json'\n"
        "sample = config_loader.load_config(example)\n"
        "with patch.object(config_loader, 'load_config', return_value=sample):\n"
        "    import generate_commission as gc\n"
        "%s\n"
    ) % (SRC, os.path.join(BASE, "backend"), code)
    r = subprocess.run([sys.executable, "-c", full], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=120)
    if r.returncode != 0:
        raise AssertionError("子进程失败:\n" + (r.stderr or "")[:1200])
    lines = [l for l in (r.stdout or "").split("\n") if l.startswith("RESULT:")]
    if not lines:
        raise AssertionError("没有结果输出:\n" + (r.stdout or "")[:800])
    return json.loads(lines[-1][len("RESULT:"):])


def _recs_literal(recs):
    """把 records 变成子进程里可执行的 Python 字面量（不能直接用 JSON，有 null）。"""
    return "recs = json.loads(r'''" + json.dumps(recs, ensure_ascii=False) + "''')"


class FixedBonusTests(unittest.TestCase):
    """填了提成的自定义项目：集数不参与单价计算，直接加金额。"""

    def _records(self, extra):
        base = [
            {"身份证姓名": "示例剪辑师", "角色": "一卡剪辑", "项目ID": "10001",
             "项目类型": "AI海外真人", "AI项目名称": "《正常A》",
             "开始日期": None, "结束日期": None, "完成明细": "1-45",
             "单项目数/集数": 45, "原始集数": 45, "超时集数": 0,
             "超时明细": [], "参与剪辑": True},
        ]
        return base + extra

    def test_auto_mode_unchanged(self):
        """不填提成：按集数算，和原来一致（45集/基准40/超额20 = 100）。"""
        code = (
            _recs_literal(self._records([])) + "\n"
            "cd = gc.compute_commission(recs, {})\n"
            "print('RESULT:' + json.dumps(cd['示例剪辑师'], ensure_ascii=False, default=str))\n"
        )
        d = run_gc(code)
        self.assertEqual(d["total_episodes"], 45)
        self.assertEqual(d["billable_episodes"], 45)
        self.assertEqual(d["fixed_bonus"], 0)
        self.assertEqual(d["total_commission"], (45 - 40) * 20)

    def test_fixed_commission_replaces_per_episode(self):
        """填了 800：该项目 5 集不进单价池，提成 = 正常45集的100 + 800。"""
        extra = [{"身份证姓名": "示例剪辑师", "角色": "一卡剪辑", "项目ID": "",
                  "项目类型": "AI海外真人", "AI项目名称": "《自定义》",
                  "开始日期": None, "结束日期": None, "完成明细": "自定义项目",
                  "单项目数/集数": 5, "原始集数": 5, "超时集数": 0,
                  "超时明细": [], "参与剪辑": True, "is_custom": True,
                  "固定提成": 800}]
        code = (
            _recs_literal(self._records(extra)) + "\n"
            "cd = gc.compute_commission(recs, {})\n"
            "print('RESULT:' + json.dumps(cd['示例剪辑师'], ensure_ascii=False, default=str))\n"
        )
        d = run_gc(code)
        self.assertEqual(d["total_episodes"], 50, "M 列展示应含全部集数")
        self.assertEqual(d["billable_episodes"], 45, "计费集数应排除固定提成项")
        self.assertEqual(d["fixed_bonus"], 800)
        self.assertEqual(d["total_commission"], (45 - 40) * 20 + 800)

    def test_only_fixed_no_shortage_penalty(self):
        """只有固定提成项目的人，不能被按缺集扣钱。"""
        extra = [{"身份证姓名": "示例剪辑师", "角色": "一卡剪辑", "项目ID": "",
                  "项目类型": "AI海外真人", "AI项目名称": "《自定义》",
                  "开始日期": None, "结束日期": None, "完成明细": "自定义项目",
                  "单项目数/集数": 5, "原始集数": 5, "超时集数": 0,
                  "超时明细": [], "参与剪辑": True, "is_custom": True,
                  "固定提成": 600}]
        code = (
            _recs_literal(extra) + "\n"
            "cd = gc.compute_commission(recs, {})\n"
            "print('RESULT:' + json.dumps(cd['示例剪辑师'], ensure_ascii=False, default=str))\n"
        )
        d = run_gc(code)
        self.assertEqual(d["shortage_penalty"], 0, "只有固定提成时不该缺集扣款")
        self.assertEqual(d["total_commission"], 600)

    def test_custom_not_in_group_project_count(self):
        """组长部数提成不计自定义项目。"""
        recs = [
            {"身份证姓名": "示例组长", "角色": "剪辑组长", "项目ID": "10001",
             "项目类型": "AI海外真人", "AI项目名称": "《A》",
             "开始日期": None, "结束日期": None, "完成明细": "",
             "单项目数/集数": 10, "原始集数": 10, "超时集数": 0,
             "超时明细": [], "参与剪辑": True},
            {"身份证姓名": "示例剪辑师", "角色": "一卡剪辑", "项目ID": "10002",
             "项目类型": "AI海外真人", "AI项目名称": "《B》",
             "开始日期": None, "结束日期": None, "完成明细": "",
             "单项目数/集数": 45, "原始集数": 45, "超时集数": 0,
             "超时明细": [], "参与剪辑": True},
            {"身份证姓名": "示例剪辑师", "角色": "一卡剪辑", "项目ID": "99999",
             "项目类型": "AI海外真人", "AI项目名称": "《自定义》",
             "开始日期": None, "结束日期": None, "完成明细": "自定义项目",
             "单项目数/集数": 5, "原始集数": 5, "超时集数": 0,
             "超时明细": [], "参与剪辑": True, "is_custom": True},
        ]
        code = (
            _recs_literal(recs) + "\n"
            "cd = gc.compute_commission(recs, {})\n"
            "print('RESULT:' + json.dumps(cd['示例组长'], ensure_ascii=False, default=str))\n"
        )
        d = run_gc(code)
        self.assertEqual(d["project_count"], 2, "自定义项目不应计入全组项目数（应为 2 而非 3）")


class RosterSourceTests(unittest.TestCase):
    def test_api_uses_team_members(self):
        src = read("backend/commission.py")
        i = src.find("def commission_custom_projects_get")
        seg = src[i:i + 2600]
        self.assertIn("list_members", seg, "名单未从团队表读")
        # 不能再读 config.json（注释里提到旧名单不算）
        self.assertNotIn("cfg_path", seg, "仍在读 config.json 旧名单")
        self.assertNotIn("pcfg", seg, "仍在读 config.json 旧名单")

    def test_roster_sorted_by_title(self):
        src = read("backend/commission.py")
        i = src.find("def commission_custom_projects_get")
        seg = src[i:i + 2600]
        self.assertIn("_ORDER", seg, "未按角色排序")
        self.assertIn("组长", seg)
        self.assertIn("卡前", seg)
        self.assertIn("卡后", seg)

    def test_frontend_color_by_title(self):
        js = read("static/js/custom-projects.js")
        self.assertIn("TITLE_COLOR", js, "前端未按角色配色")
        for t in ("组长", "卡前", "卡后"):
            self.assertIn(t, js)

    def test_frontend_new_fields(self):
        js = read("static/js/custom-projects.js")
        for f in ("cpPid", "cpDetail", "cpComm"):
            self.assertIn(f, js, "缺少字段输入 %s" % f)


class TeamBadgeTests(unittest.TestCase):
    def test_team_page_distinguishes_titles(self):
        """团队成员页也要用徽章区分组长/卡前/卡后，不能用同一种颜色。"""
        js = read("static/js/team.js")
        self.assertIn("TEAM_TITLE_STYLE", js, "缺少称号配色表")
        i = js.find("TEAM_TITLE_STYLE")
        seg = js[i:i + 1200]
        for t in ("组长", "卡前", "卡后"):
            self.assertIn(t, seg, "缺少 %s 配色" % t)

    def test_badge_has_border_and_bar(self):
        js = read("static/js/team.js")
        i = js.find("function teamCardHTML")
        seg = js[i:i + 2200]
        self.assertIn("border-left:4px solid", seg, "卡片缺少左侧角色色条")
        self.assertIn("ts.grad", seg, "头像未按角色变色")
        self.assertIn("未设称号", seg, "未处理无称号成员")


if __name__ == "__main__":
    unittest.main()