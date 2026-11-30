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
    """整体覆盖某月配置。

    每条字段：
      name       项目名称（必填）
      episodes   集数（必填，>0）
      project_id 项目ID（可选，仅用于表格显示，不参与组长部数统计）
      detail     完成明细（可选，不填写“自定义项目”）
      commission 固定提成金额（可选；填了就不按集数单价算，直接用这个金额）
      date / project_type / note
    """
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
            # 固定提成：空/非法则视为未填
            comm = it.get("commission")
            fixed = None
            if comm not in (None, ""):
                try:
                    fixed = round(float(comm), 2)
                except Exception:
                    fixed = None
            rows.append({
                "name": name,
                "episodes": eps,
                "project_id": str(it.get("project_id") or "").strip(),
                "detail": str(it.get("detail") or "").strip(),
                "commission": fixed,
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
    """解析日期，返回 datetime.date（与 _records_from_db 保持一致）。

    注意：正常记录用的是 date，不是 datetime。混用会在排序/汇总时报
    “can't compare datetime.datetime to datetime.date”。
    """
    raw = str(s or "").strip()
    if raw:
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
            try:
                return datetime.datetime.strptime(raw, fmt).date()
            except Exception:
                continue
    # 没填日期就用当月 1 号占位（排序用，不影响金额）
    try:
        return datetime.date(int(year), int(month_num), 1)
    except Exception:
        return datetime.date.today()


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

            # 完成明细：优先用户填的，否则默认文案
            detail = str(it.get("detail") or "").strip()
            if not detail:
                _note = str(it.get("note") or "").strip()
                detail = "自定义项目" + (("：" + _note) if _note else "")

            # 固定提成：填了就按这个金额，不再按集数单价算
            fixed = it.get("commission")
            if fixed in (None, ""):
                fixed_val = None
            else:
                try:
                    fixed_val = round(float(fixed), 2)
                except Exception:
                    fixed_val = None

            rec = {
                "身份证姓名": person,
                "角色": role,
                # 项目ID：用户填的仅用于表格显示。
                # is_custom=True 保证它不会计入组长的全组去重项目数。
                "项目ID": str(it.get("project_id") or "").strip(),
                "项目类型": str(it.get("project_type") or "").strip() or DEFAULT_PROJECT_TYPE,
                "AI项目名称": name,
                "开始日期": end_date - datetime.timedelta(days=1),
                "结束日期": end_date,
                "完成明细": detail,
                "单项目数/集数": eps,
                "原始集数": eps,
                "超时集数": 0,
                "超时明细": [],
                "参与剪辑": True,
                "is_custom": True,
            }
            if fixed_val is not None:
                rec["固定提成"] = fixed_val
            records.append(rec)
            added += 1

    return added