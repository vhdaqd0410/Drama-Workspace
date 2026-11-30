# -*- coding: utf-8 -*-
"""提成表「自定义项目」支持。

场景（用户需求）：
  有的剪辑做了不在工作台里的项目，但这些集数也要算进提成。
  这类项目：
    - 参与个人集数/提成计算；
    - 不计入组长的「全组去重项目数 × 每部提成」（因为不在工作台、无法核实项目数）；
    - 在表格里跟在该剪辑所有正常项目之后（最后一行）。

存储：data/commission_custom.json，按月份隔离，避免上月记录串到本月。
结构：
  {
    "2026-11": {
      "张大强": [
        {"name": "《某个项目》", "episodes": 10, "date": "2026-11-20",
         "project_type": "AI海外真人", "note": "不在工作台"}
      ]
    }
  }
"""
import datetime
import json
import logging
import os

logger = logging.getLogger("commission_custom")

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_STORE = os.path.join(_BASE, "data", "commission_custom.json")

DEFAULT_PROJECT_TYPE = "AI海外真人"


def _load_all():
    try:
        with open(_STORE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        logger.warning("读取自定义项目失败: %s", e)
        return {}


def _save_all(data):
    try:
        os.makedirs(os.path.dirname(_STORE), exist_ok=True)
        tmp = _STORE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, _STORE)
        return True
    except Exception as e:
        logger.warning("保存自定义项目失败: %s", e)
        return False


def load_custom_projects(month):
    """取某月配置：{人名: [项目...]}。"""
    if not month:
        return {}
    data = _load_all().get(str(month)) or {}
    return data if isinstance(data, dict) else {}


def save_custom_projects(month, mapping):
    """整体覆盖某月配置。mapping: {人名: [{name, episodes, date, project_type, note}]}"""
    if not month:
        return False
    all_data = _load_all()
    clean = {}
    for person, items in (mapping or {}).items():
        person = str(person or "").strip()
        if not person or not isinstance(items, list):
            continue
        rows = []
        for it in items:
            if not isinstance(it, dict):
                continue
            name = str(it.get("name") or "").strip()
            try:
                eps = int(it.get("episodes") or 0)
            except Exception:
                eps = 0
            if not name or eps <= 0:
                continue
            rows.append({
                "name": name,
                "episodes": eps,
                "date": str(it.get("date") or "").strip(),
                "project_type": str(it.get("project_type") or "").strip() or DEFAULT_PROJECT_TYPE,
                "note": str(it.get("note") or "").strip(),
            })
        if rows:
            clean[person] = rows
    if clean:
        all_data[str(month)] = clean
    else:
        all_data.pop(str(month), None)
    return _save_all(all_data)


def _parse_date(s, year, month_num):
    raw = str(s or "").strip()
    if raw:
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
            try:
                return datetime.datetime.strptime(raw, fmt)
            except Exception:
                continue
    # 没填日期就用当月 1 号占位（排序用，不影响金额）
    try:
        return datetime.datetime(int(year), int(month_num), 1)
    except Exception:
        return datetime.datetime.now()


def append_custom_records(records, custom_map, gc, year, month_num):
    """把自定义项目追加进 records（就地修改），返回新增条数。

    字段结构与 parse_projects/_records_from_db 的输出保持一致，
    额外带 is_custom=True 以便：
      1) 排序时排到该人最后；
      2) 计算组长部数提成时排除。
    """
    if not custom_map:
        return 0

    name_order = getattr(gc, "NAME_ORDER", []) or []
    role_map = getattr(gc, "ROLE_MAP", {}) or {}
    added = 0

    for person, items in custom_map.items():
        person = str(person or "").strip()
        if person not in name_order:
            logger.warning("自定义项目：%s 不在提成花名册中，已跳过", person)
            continue
        try:
            role = gc.normalize_role(role_map.get(person, "一卡剪辑"))
        except Exception:
            role = "一卡剪辑"

        for it in (items or []):
            name = str(it.get("name") or "").strip()
            try:
                eps = int(it.get("episodes") or 0)
            except Exception:
                eps = 0
            if not name or eps <= 0:
                continue
            end_date = _parse_date(it.get("date"), year, month_num)
            records.append({
                "身份证姓名": person,
                "角色": role,
                # 空 ID：不计入全组去重项目数（组长部数提成），
                # 也避免和真实项目 ID 冲突
                "项目ID": "",
                "项目类型": str(it.get("project_type") or "").strip() or DEFAULT_PROJECT_TYPE,
                "AI项目名称": name,
                "开始日期": end_date - datetime.timedelta(days=1),
                "结束日期": end_date,
                "完成明细": "自定义项目" + ("：" + str(it.get("note")).strip()
                                       if str(it.get("note") or "").strip() else ""),
                "单项目数/集数": eps,
                "原始集数": eps,
                "超时集数": 0,
                "超时明细": [],
                "参与剪辑": True,
                "is_custom": True,
            })
            added += 1

    return added