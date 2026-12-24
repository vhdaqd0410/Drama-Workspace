# -*- coding: utf-8 -*-
"""提成/绩效全链路计算服务（功能1）。

从主应用的「分集数据(episode_plan)」出发，结合角色/提成规则配置，
计算出每人当月：集数 → 绩效(达标/未达标) → 提成（超额/缺集/组长组奖）。
口径：集数以分集数据为准（与统计一致），角色/规则来自提成工具 config.json。

纯函数设计，便于单测；/api/commission/monthly 等路由复用本模块。
"""
import json
import os
import logging

logger = logging.getLogger("commission_service")

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 提成工具配置文件（角色/规则），可被独立工具编辑；缺省回退到内置默认
_PLUGIN_CFG = os.path.join(_BASE, "plugins", "commission", "config.json")

DEFAULT_RULES = {
    "一卡剪辑": {"基准集数": 40, "超额每集": 20, "缺集每集扣": 50,
                "提成构成描述": "基本量40集/月，超出一集20元/集，缺一集-50元/集"},
    "二卡剪辑": {"基准集数": 120, "超额每集": 20, "缺集每集扣": 50,
                "提成构成描述": "基本量120集/月，超出一集20元/集，缺一集-50元/集"},
    "剪辑助理": {"基准集数": 120, "超额每集": 20, "缺集每集扣": 50,
                "提成构成描述": "基本量120集/月，超出一集20元/集，缺一集-50元/集"},
    "剪辑组长": {"每集单价": 20, "组内每部提成": 100,
                "提成构成描述": "20元/集，一部提成100元"},
}

# 缺省角色表（可在插件 config.json 覆盖）。统一三种角色：组长/卡前(一卡)/卡后(二卡)
DEFAULT_ROLES = {
    "张大强": "剪辑组长", "任显翔": "一卡剪辑", "陈陆杰": "一卡剪辑",
    "陈春阳": "一卡剪辑", "程梦": "一卡剪辑", "张靖杰": "一卡剪辑",
    "王田田": "二卡剪辑", "张淯升": "二卡剪辑",
    "金文龙": "二卡剪辑", "李钊琦": "二卡剪辑", "刘梦真": "二卡剪辑",
    "杨倩": "二卡剪辑", "陈浩博": "二卡剪辑", "袁绍杰": "二卡剪辑",
    "王傲雪": "二卡剪辑",
}


def load_config(cfg_path=None, db=None):
    """加载角色/提成规则配置。返回 (roles, rules, groups)。

    角色优先级：团队设置「称号」(team_members.title) > config.json「人员角色」> 内置默认。
    这样在团队成员设置里改卡前/卡后/组长会立即反映到提成报告。
    """
    path = cfg_path or _PLUGIN_CFG
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f) or {}
        roles = dict(DEFAULT_ROLES)
        roles.update({k: v for k, v in cfg.get("人员角色", {}).items() if v})
        # 团队设置「称号」最高优先级
        roles.update(_team_title_roles(db))
        rules = dict(DEFAULT_RULES)
        rules.update(cfg.get("rules", {}) or {})
        groups = cfg.get("小组", {}) or {}
        return roles, rules, groups
    except Exception as e:
        logger.warning("读取提成配置失败(%s)，使用内置默认: %s", path, e)
        return dict(DEFAULT_ROLES), dict(DEFAULT_RULES), {}


# 团队成员设置的「称号」→ 提成角色（最高优先级，覆盖 config.json 的人员角色）
# 统一三种：组长 / 卡前(一卡剪辑) / 卡后(二卡剪辑)
_TITLE_TO_ROLE = {
    "组长": "剪辑组长",
    "卡前": "一卡剪辑",
    "卡后": "二卡剪辑",
    # 兼容旧称号
    "小组长": "一卡剪辑",
    "助理": "二卡剪辑",
}


def _team_title_roles(db):
    """从 team_members.title 读取「称号」，映射成提成角色。返回 {姓名: 提成角色}。"""
    if db is None:
        return {}
    try:
        members = db.list_members() if hasattr(db, "list_members") else []
    except Exception:
        return {}
    out = {}
    for m in members:
        name = (m.get("name") or "").strip()
        title = (m.get("title") or "").strip()
        role = _TITLE_TO_ROLE.get(title)
        if name and role:
            out[name] = role
    return out


def sync_team_titles_to_commission(db):
    """把团队称号同步写回提成工具 config.json 的「人员角色」。

    工作台报告以团队称号(team_members.title)为准，但独立的提成工具 GUI
    生成 Excel 时读的是 config.json「人员角色」。此函数让两者口径一致：
    把有称号的成员按团队称号写入 config.json 的「人员角色」。

    采用「合并」而非整体重建：只覆盖/新增团队里有称号的人，保留
    config.json 原有角色（包括已不在团队但被「小组/人员排序/模板」引用的
    成员），避免破坏配置完整性导致校验失败。
    在团队增/删/改成员后调用。返回写入的角色数。
    """
    roles = _team_title_roles(db)
    if not roles:
        return 0
    try:
        with open(_PLUGIN_CFG, "r", encoding="utf-8") as f:
            cfg = json.load(f) or {}
        person_roles = cfg.get("人员角色", {}) or {}
        if not isinstance(person_roles, dict):
            person_roles = {}
        # 合并：团队称号覆盖同名人，保留其他人（不删）
        person_roles.update(roles)
        cfg["人员角色"] = person_roles
        dir_path = os.path.dirname(_PLUGIN_CFG)
        import tempfile as _tf
        with _tf.NamedTemporaryFile("w", encoding="utf-8", suffix=".json",
                                    dir=dir_path, delete=False) as tmp:
            json.dump(cfg, tmp, ensure_ascii=False, indent=2)
            tmp_path = tmp.name
        os.replace(tmp_path, _PLUGIN_CFG)
        return len(roles)
    except Exception as e:
        logger.warning("同步团队称号到提成配置失败: %s", e)
        return 0


def _normalize_role(role):
    """统一为三种内部角色：剪辑组长 / 一卡剪辑(卡前) / 二卡剪辑(卡后)。"""
    if role == "剪辑组长" or role == "组长":
        return "剪辑组长"
    if role in ("一卡剪辑", "卡前", "小组长"):
        return "一卡剪辑"
    return "二卡剪辑"


def editor_quota_map(cfg_path=None, db=None):
    """返回 {剪辑师姓名: {'role': 角色, 'quota': 基准集数}}，用于工作量看板标注卡点。
    组长无基准(0)；其余按角色基准。"""
    roles, rules, groups = load_config(cfg_path, db=db)
    out = {}
    for name, role_raw in roles.items():
        role = _normalize_role(role_raw)
        if role == "剪辑组长":
            out[name] = {"role": role, "quota": 0}
        else:
            rule = rules.get(role, rules.get("二卡剪辑", DEFAULT_RULES["二卡剪辑"]))
            _dft = DEFAULT_RULES.get(role, {}).get("基准集数", 120)
            out[name] = {"role": role, "quota": int(rule.get("基准集数", _dft) or _dft)}
    return out


def compute_commission_breakdown(editor_workload, month=None, cfg_path=None,
                                 group_completed_count=None, db=None, leader_ledger=None, config=None):
    """从剪辑师集数计算每人绩效+提成。

    editor_workload: [{'name','assigned','projects'}]（来自 aggregate_editor_workload）
    group_completed_count: 兼容旧调用。月报传入 leader_ledger，按明确的项目范围折算组奖。
                          若不传，组长按"有分集的项目数"计。
    返回:
      rows: [{'name','role','episodes','quota','is_complete','overtime_bonus',
              'shortage_penalty','group_bonus','commission','desc'}]
      summary: {'total_commission','total_people','met_quota','unmet_quota','total_episodes'}
    """
    roles, rules, groups = config or load_config(cfg_path, db=db)
    rows = []
    workload = list(editor_workload)
    if leader_ledger is not None:
        # 组长可能本人本月没有剪辑任务，但组内仍有项目。
        present = {ed.get("name") for ed in workload}
        workload.extend({"name": name, "assigned": 0}
                        for name, items in leader_ledger.items() if items and name not in present)
    for ed in workload:
        name = ed.get("name") or ""
        # assigned = 展示用总集数；billable = 提成计算用（有固定提成项目时小于 assigned）
        total_all = int(ed.get("assigned") or 0)
        _b = ed.get("billable")
        total = int(_b) if _b is not None else total_all
        custom_bonus = float(ed.get("custom_bonus") or 0)
        role = _normalize_role(roles.get(name, "二卡剪辑"))
        rule = rules.get(role, rules.get("二卡剪辑", DEFAULT_RULES["二卡剪辑"]))
        if role == "剪辑组长":
            entries = (leader_ledger or {}).get(name, [])
            if leader_ledger is not None:
                project_count = len(entries)
                half_count = sum(item["units"] == 0.5 for item in entries)
                units = sum(item["units"] for item in entries)
            else:
                project_count = (group_completed_count or {}).get(name, ed.get("projects") or 0)
                half_count, units = 0, project_count
            rate = int(rule.get("组内每部提成", 100) or 0)
            group_bonus = units * rate
            commission = total * int(rule.get("每集单价", 20) or 0) + group_bonus + custom_bonus
            rows.append({
                "name": name, "role": role, "episodes": total_all,
                "billable_episodes": total, "custom_bonus": custom_bonus,
                "quota": 0, "is_complete": True,
                "overtime_bonus": 0, "shortage_penalty": 0,
                "group_bonus": group_bonus, "project_count": project_count,
                "group_units": units, "group_rate": rate, "half_count": half_count,
                "full_count": project_count - half_count, "group_projects": entries,
                "commission": commission, "desc": rule.get("提成构成描述", ""),
            })
        else:
            _dft = DEFAULT_RULES.get(role, {}).get("基准集数", 120)
            quota = int(rule.get("基准集数", _dft) or _dft)
            if total >= quota:
                overtime = (total - quota) * int(rule.get("超额每集", 20) or 0)
                rows.append({
                    "name": name, "role": role, "episodes": total_all,
                    "billable_episodes": total, "custom_bonus": custom_bonus,
                    "quota": quota, "is_complete": True,
                    "overtime_bonus": overtime, "shortage_penalty": 0,
                    "group_bonus": 0, "project_count": 0,
                    "commission": overtime + custom_bonus,
                    "desc": rule.get("提成构成描述", ""),
                })
            else:
                shortage = (quota - total) * int(rule.get("缺集每集扣", 50) or 0)
                rows.append({
                    "name": name, "role": role, "episodes": total_all,
                    "billable_episodes": total, "custom_bonus": custom_bonus,
                    "quota": quota, "is_complete": False,
                    "overtime_bonus": 0, "shortage_penalty": shortage,
                    "group_bonus": 0, "project_count": 0,
                    "commission": -shortage + custom_bonus,
                    "desc": rule.get("提成构成描述", ""),
                })
    rows.sort(key=lambda r: -r["commission"])
    summary = {
        "total_commission": sum(r["commission"] for r in rows),
        "total_people": len(rows),
        "met_quota": sum(1 for r in rows if r["is_complete"]),
        "unmet_quota": sum(1 for r in rows if not r["is_complete"]),
        "total_episodes": sum(r["episodes"] for r in rows),
    }
    return rows, summary


def leader_project_ledger(projects, month, groups, roles=None):
    """按完整项目名、组长去重，限定项目月份及实际分集。仅组奖折算，个人集数不变。"""
    teams = {}
    for group in (groups or {}).values():
        leader = (group.get("组长") or "").strip()
        if not leader or (roles is not None and _normalize_role(roles.get(leader)) != "剪辑组长"):
            continue
        members = teams.setdefault(leader, {leader})
        members.update(str(m).strip() for m in group.get("成员") or [] if m)
    for name, role in (roles or {}).items():
        if _normalize_role(role) == "剪辑组长":
            teams.setdefault(name, {name})
    ledger = {leader: [] for leader in teams}
    seen = set()
    for p in projects:
        name = p.get("name")
        if not name or name in seen or p.get("project_month") != month:
            continue
        seen.add(name)
        plan = p.get("episode_plan") or {}
        if isinstance(plan, str):
            try:
                plan = json.loads(plan)
            except ValueError:
                continue
        if not isinstance(plan, dict):
            continue
        assigned = [str(v).strip() for v in plan.values() if v and str(v).strip()]
        if not assigned:
            continue
        limit = int(p.get("leader_partial_episodes") or 0)
        for leader, members in teams.items():
            if not members.isdisjoint(assigned):
                ledger[leader].append({"name": name, "leader_partial_episodes": limit,
                                       "total_episodes": int(p.get("total_episodes") or 0),
                                       "units": 0.5 if limit else 1, "assigned": len(assigned)})
    return ledger


def compute_group_completed(db, month=None, cfg_path=None):
    """兼容旧接口，仍返回每位组长的实际项目数，不折算半部。"""
    from datetime import datetime
    roles, _, groups = load_config(cfg_path, db=db)
    ledger = leader_project_ledger(db.get_all_projects(), month or datetime.now().strftime("%Y-%m"),
                                   groups, roles)
    return {name: len(entries) for name, entries in ledger.items()}


def _custom_card_rows(month):
    """补录只有工作量和可选明细，不能从总集数推断实际集号。"""
    from commission_custom import load_custom_projects

    for person, rows in (load_custom_projects(month) or {}).items():
        name = str(person or "").strip()
        if not name or not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            project = row.get("name")
            if not isinstance(project, str) or not project.strip():
                continue
            try:
                count = int(str(row.get("episodes", "")).strip())
            except ValueError:
                continue
            if count <= 0:
                continue
            detail = row.get("detail")
            yield name, project.strip(), count, detail if isinstance(detail, str) else ""


def compute_person_cards(db, year=None, cfg_path=None, month=None, *, projects=None):
    """个人工作量卡片（功能2）：每人年度逐月集数 + 角色 + 汇总。

    db: 项目数据库
    year: 如 '2026'；未传时优先从所选月份取年份，否则用当前年。
    month: 如 '2026-10'；指定时只统计该月（月度报告页选中某月时）。
    返回 {'year','month','cards':[{'name','role','annual_total','custom_episodes','month_count',
           'best_month','best_eps','monthly':{'2026-01':n,...}}]}
    """
    from datetime import datetime
    from collections import defaultdict
    if month:
        month = str(month).strip()
    if not year and month and len(month) == 7 and month[4] == "-":
        year = month[:4]
    year = str(year or datetime.now().year)
    if month and len(month) <= 2:
        month = year + "-" + month.zfill(2)
    roles, _rules, _groups = load_config(cfg_path, db=db)
    details = defaultdict(list)
    # 逐月集数
    monthly = defaultdict(lambda: defaultdict(int))  # name -> month -> eps
    try:
        projs = (db.get_all_projects() or []) if projects is None else projects
    except Exception:
        projs = []
    for p in projs:
        pm = (p.get("project_month") or "").strip()
        if not pm.startswith(year):
            continue
        if month and pm != month:
            continue
        plan = p.get("episode_plan") or ""
        if not plan or plan == "{}":
            continue
        try:
            plan = json.loads(plan) if isinstance(plan, str) else plan
        except Exception:
            continue
        if not isinstance(plan, dict):
            continue
        by_editor = defaultdict(list)
        for _ep, ed in plan.items():
            if ed and str(ed).strip():
                name = str(ed).strip()
                monthly[name][pm] += 1
                by_editor[name].append(str(_ep))
        if month:
            for name, episodes in by_editor.items():
                details[name].append({"project": p.get("name") or "未命名项目", "episodes": episodes})
    # 固定提成项目同样算工作量。按原始记录逐条展示，同名补录不能合并或冲掉正常分集。
    custom_episodes = defaultdict(int)
    for number in range(1, 13):
        pm = f"{year}-{number:02d}"
        if month and pm != month:
            continue
        for name, project, count, detail in _custom_card_rows(pm):
            monthly[name][pm] += count
            custom_episodes[name] += count
            if month:
                details[name].append({"project": project, "is_custom": True,
                                      "count": count, "detail": detail})
    # 汇总
    cards = []
    for name, by_month in monthly.items():
        total = sum(by_month.values())
        best_month = max(by_month, key=lambda m: by_month[m]) if by_month else None
        cards.append({
            "name": name,
            "role": _normalize_role(roles.get(name, "二卡剪辑")),
            "annual_total": total,
            "custom_episodes": custom_episodes[name],
            "details": details[name],
            "month_count": len(by_month),
            "best_month": best_month,
            "best_eps": by_month.get(best_month, 0) if best_month else 0,
            "monthly": dict(by_month),
        })
    cards.sort(key=lambda c: -c["annual_total"])
    return {"year": year, "month": month, "cards": cards}
