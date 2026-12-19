# -*- coding: utf-8 -*-
"""剪辑师个人视图 / 离线只读缓存 的统一数据接口。"""
import os
import json
from datetime import datetime
from flask import jsonify, request


def _completed_dir_names(sync_engine):
    """返回组内 NAS 00已完成 目录下的项目名集合。
    用于把"被手动归档（移入 00已完成 文件夹）但 DB 状态为空"的项目视为已完成。
    """
    try:
        if not sync_engine:
            return set()
        nas = sync_engine.config.get("nas", {}) if isinstance(sync_engine.config, dict) else {}
        gr = nas.get("group_root", "")
        if not gr:
            return set()
        comp_root = os.path.join(gr, "00已完成")
        if not os.path.isdir(comp_root):
            return set()
        return set(os.listdir(comp_root))
    except Exception:
        return set()


def register_routes(app, db, sync_engine=None):
    # ================================================================
    # 剪辑师个人视图
    # ================================================================
    @app.route("/api/editor/view", methods=["GET"])
    def api_editor_view():
        """返回按剪辑师聚合的项目 + 集数进度视图。
        结构: { ok, editors: [ { name, projects:[ {project, episodes(该剪辑师负责集), done, missing, status, total} ] } ] }
        若指定 ?editor= 只返回该剪辑师。
        """
        editor_filter = (request.args.get("editor") or "").strip()
        projects = db.get_all_projects()
        # 一次性获取 00已完成 目录下的项目名集合，用于把"被手动归档但状态为空"的项目显示为已完成
        completed_names = _completed_dir_names(sync_engine)

        # get_all_projects 已带分集，省去每个项目再读一次数据库。
        active_only = request.args.get('scope') == 'active'
        plans = {}
        for p in projects:
            name = p.get('name') or ''
            status = p.get('custom_status') or ('已完成' if name in completed_names else '')
            if active_only and status == '已完成':
                continue
            raw = p.get('episode_plan')
            try:
                plan = raw if isinstance(raw, dict) else json.loads(raw or '{}')
            except (TypeError, ValueError):
                continue
            if isinstance(plan, dict) and plan:
                plans[name] = plan

        # 2) 并发扫盘：每个项目都要读一次 NAS 成片目录，串行要 40s+，
        #    前端只会卡在「加载剪辑师视图」。DB 是 thread-local 连接 + WAL，可并发。
        st_map = {}
        if sync_engine:
            def _one_status(_n):
                try:
                    return _n, sync_engine.get_episode_status(_n)
                except Exception:
                    return _n, None
            try:
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=4) as _ex:
                    for _n, _st in _ex.map(_one_status, list(plans.keys())):
                        st_map[_n] = _st
            except Exception:
                st_map = {}

        by_editor = {}
        for p in projects:
            name = p.get("name") or ""
            plan = plans.get(name)
            if not plan:
                continue
            # 该剪辑师负责的集号
            eps_by_editor = {}
            for ep, ed in plan.items():
                ed = str(ed or "").strip()
                if not ed or not str(ep).isdigit() or len(str(ep)) > 10 or int(ep) < 1:
                    continue
                eps_by_editor.setdefault(ed, []).append(int(ep))
            # 已输出集号（来自上面的并发预扫描结果）
            present = set()
            _st = st_map.get(name)
            if _st and _st.get("ok"):
                present = set(_st.get("present") or [])
            # 状态：若项目在 00已完成 目录（被手动归档）但 DB 状态为空，则显示为已完成
            status = p.get("custom_status") or ""
            if not status and name in completed_names:
                status = "已完成"
            total = int(p.get("total_episodes") or 0)
            for ed, eps in eps_by_editor.items():
                eps_sorted = sorted(set(eps))
                done = [e for e in eps_sorted if e in present]
                missing = [e for e in eps_sorted if e not in present]
                item = {
                    "project": name,
                    "episodes": eps_sorted,
                    "done": done,
                    "missing": missing,
                    "verified": bool(_st and _st.get('ok')),
                    "due": p.get('delivered_date') or '',
                    "done_count": len(done),
                    "total_count": len(eps_sorted),
                    "status": status,
                    "project_total": total,
                }
                by_editor.setdefault(ed, []).append(item)
        editors = []
        for ed, items in by_editor.items():
            if editor_filter and ed != editor_filter:
                continue
            items.sort(key=lambda x: x["project"])
            editors.append({
                "name": ed,
                "project_count": len(items),
                "episode_count": sum(i["total_count"] for i in items),
                "done_count": sum(i["done_count"] for i in items),
                "projects": items,
            })

        # 附上称号（组长/卡前/卡后）与离职标记
        try:
            from features import team_meta_map, is_resigned_member
            _meta = team_meta_map(db)
        except Exception:
            _meta = {}
        if active_only and not editor_filter:
            assigned = {e['name'] for e in editors}
            for person, meta in _meta.items():
                if person not in assigned and not is_resigned_member(meta):
                    editors.append(dict(name=person, project_count=0, episode_count=0, done_count=0, projects=[]))
        for e in editors:
            m = _meta.get(e.get("name")) or {}
            e["title"] = m.get("title") or ""
            e["resign_date"] = m.get("resign_date") or ""
            if _meta:
                # 不在团队成员名单里的（历史分配遗留）一律视为已离职；
                # 在名单但填了离职日期的也算离职。
                if e.get("name") not in _meta:
                    e["resigned"] = True
                    e["not_in_team"] = True
                else:
                    e["resigned"] = is_resigned_member(m)
            else:
                e["resigned"] = False

        # 排序：在职在前、离职垫后；同组内按 组长→卡前→卡后；再按姓名
        _RANK = {"组长": 0, "卡前": 1, "卡后": 2}

        def _disp_role(t):
            s = str(t or "")
            if "组长" in s:
                return "组长"
            if "一卡" in s or "卡前" in s:
                return "卡前"
            if "二卡" in s or "卡后" in s or "助理" in s:
                return "卡后"
            return s

        editors.sort(key=lambda x: (
            1 if x.get("resigned") else 0,
            _RANK.get(_disp_role(x.get("title")), 9),
            x.get("name") or "",
        ))
        return jsonify({"ok": True, "editors": editors})

    @app.route("/api/editor/backfill_completed", methods=["POST"])
    def api_editor_backfill_completed():
        """一键补齐：把位于组内 NAS 00已完成 目录、但 DB custom_status 为空的项目，
        状态补写为「已完成」，使首页/剪辑师/看板口径一致。
        返回补齐的项目数。
        """
        completed_names = _completed_dir_names(sync_engine)
        if not completed_names:
            return jsonify({"ok": True, "updated": 0, "message": "00已完成 目录不存在或无项目"})
        projects = db.get_all_projects()
        updated = 0
        for p in projects:
            name = p.get("name") or ""
            if name not in completed_names:
                continue
            cur = (p.get("custom_status") or "").strip()
            if cur:
                continue
            # 仅当确实为空时补写为已完成
            db.update_project_status(name, custom_status="已完成")
            try:
                db.add_audit_log(name, "补齐已完成状态", "00已完成 目录项目状态补齐")
            except Exception:
                pass
            updated += 1
        return jsonify({"ok": True, "updated": updated,
                        "message": "已补齐 %d 个已完成项目状态" % updated})

    # ================================================================
    # 离线只读缓存
    # ================================================================
    @app.route("/api/offline/cache", methods=["GET"])
    def api_offline_cache():
        """返回用于离线只读缓存的打包数据：项目列表 + 待办 + 分集计划。"""
        projects = db.get_all_projects()
        proj_list = []
        for p in projects:
            name = p.get("name") or ""
            proj_list.append({
                "name": name,
                "custom_status": p.get("custom_status") or "",
                "delivery_status": p.get("delivery_status") or "",
                "department": p.get("department") or "",
                "project_month": p.get("project_month") or "",
                "total_episodes": p.get("total_episodes") or 0,
                "current_episodes": p.get("current_episodes") or 0,
                "episode_plan": db.get_episode_plan(name),
                "due_date": p.get("due_date") or "",
                "delivered_date": p.get("delivered_date") or "",
            })
        # 待办
        todos = db.get_all_todos(include_done=True) or []
        return jsonify({
            "ok": True,
            "cached_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "projects": proj_list,
            "todos": todos,
        })
