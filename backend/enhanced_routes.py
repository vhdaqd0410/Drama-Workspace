"""Additional routes for workbench enhancements."""
import os as _os
import re as _re
import io as _io
import base64 as _b64
import json as _j
import yaml as _y
import logging as _logging
from flask import request, jsonify, send_file, send_from_directory, abort
from utils import scan_dir
from fm_store import UploadLinks, UploadStorageError, is_upload_url
import episode_number
from fenji_exporter import _replace_workbook, export_from_template, export_upsert, backup_template, list_templates as _list_templates

_logger = _logging.getLogger(__name__)

# =====================================================================
# 配置收敛：统一以 backend/config.yaml 为唯一配置源。
# 旧实现通过 config.py 读写 data/config.json（与 app.py 使用的 config.yaml
# 不一致，导致设置页面改动对主流程无效）。这里新增 yaml 读写封装并替换
# NAS 路径相关读取，使 enhanced_routes 与 app.py / sync_engine 同源。
# =====================================================================
_CONFIG_YAML = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "config.yaml")


def _yaml_cfg():
    """读取 config.yaml 全量 dict（失败返回空 dict）。"""
    try:
        with open(_CONFIG_YAML, "r", encoding="utf-8") as f:
            return _y.safe_load(f) or {}
    except Exception:
        return {}


def _editable_config():
    """禁止在读取失败时用空配置覆盖原文件。"""
    conf = _yaml_cfg()
    if not isinstance(conf, dict) or not conf:
        raise ValueError('原设置读取失败，请检查配置文件，未进行覆盖')
    return conf


def _yaml_get(dotted, default=None):
    """按 a.b.c 点路径读取 yaml 配置。"""
    cur = _yaml_cfg()
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def _yaml_save(new_cfg):
    """整体写回 config.yaml（保留未知键，仅更新给定结构）。"""
    merged = _editable_config()
    merged.update(new_cfg)
    tmp = _CONFIG_YAML + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        _y.dump(merged, f, allow_unicode=True, default_flow_style=False,
                sort_keys=False)
    _os.replace(tmp, _CONFIG_YAML)


# 模板/备份存放目录（相对于 backend/ 父目录的 data/fenji_templates 和 data/fenji_backups）
_DATA_DIR = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), 'data')
_TEMPLATE_DIR = _os.path.join(_DATA_DIR, 'fenji_templates')
_BACKUP_DIR = _os.path.join(_DATA_DIR, 'fenji_backups')


def _nas_search_roots():
    """Build [(root, path_key), ...] from config.yaml NAS section."""
    group_root = _yaml_get("nas.group_root", "")
    production_roots = _yaml_get("nas.production_roots", []) or []
    roots = []
    if group_root:
        roots.append((group_root, "group_path"))
    for p in production_roots:
        roots.append((p, "production_path"))
    if group_root:
        roots.append((_os.path.join(group_root, "00已完成"), "group_path"))
    return roots


def _production_labels():
    """Return path -> label map from config."""
    return _yaml_get("nas.production_labels", {}) or {}


# episode_summary 扫描参数：key = 部门标签（production_labels 的 value 或 "group_root"）
_EPISODE_SCAN_OVERRIDES = {
    "group_root": {"skip": ["00已完成", "0000新人"], "depth": 0},
    "AI漫剧二部": {"skip": ["00序列_ID_剧名"], "depth": 0},
    "AI漫剧一部海外": {"skip": ["AAA《xxxxxxxx》文件夹模板", "00序列_ID_剧名"], "depth": 0},
    "AI漫剧九部海外": {"skip": [], "depth": 1},
    "AI漫剧六部中转": {"skip": [], "depth": 0},
}


def _episode_summary_scan_tasks():
    """Build [(path, skip_names, depth), ...] from config NAS + scan overrides."""
    tasks = []
    group_root = _yaml_get("nas.group_root", "")
    production_roots = _yaml_get("nas.production_roots", []) or []
    labels = _production_labels()

    if group_root:
        o = _EPISODE_SCAN_OVERRIDES["group_root"]
        tasks.append((group_root, o["skip"], o["depth"]))

    for root in production_roots:
        label = labels.get(root, "")
        o = _EPISODE_SCAN_OVERRIDES.get(label, {"skip": [], "depth": 0})
        tasks.append((root, o["skip"], o["depth"]))
    return tasks


def _parse_assign_line(plan, line):
    """解析一行 '剪辑师：1-3，44-45' 加入 plan（统一委托 fenji_parser，避免多份漂移）。"""
    from fenji_parser import parse_assign_line
    parse_assign_line(plan, line)


def _assignment_plan(project):
    raw = project.get("episode_plan") or "{}"
    plan = _j.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(plan, dict):
        raise ValueError("原有分集格式异常，请核对后再同步")
    return plan


def _assignment_limits(project, body):
    """返回整剧总数写入值及本次可分配上限，0 表示保留已有总数。"""
    from fenji_parser import check_total
    requested = check_total(body.get("total_episodes"))
    if "expected_scope" not in body:
        # 旧请求缺少确认信息，不能把前段集数写成整剧长度或清掉后段的原分配。
        limit = episode_number.scope_limit(project)
        if limit:
            if any(int(ep) > limit for ep in _assignment_plan(project) if str(ep).isdecimal()):
                raise LookupError("原分集含范围外任务，请重新读取并确认替换")
            return 0, limit
        return requested, requested or check_total((project or {}).get("total_episodes")) or 100000
    scope = body["expected_scope"]
    if not episode_number.valid_scope(scope):
        raise ValueError("请选择整剧或输入 1 到 999 的整数")
    if not project or project["leader_partial_episodes"] != scope:
        raise LookupError("项目已移除或计奖范围已变化，请重新读取后再同步")
    if scope or "previous_plan" in body:
        if body.get("previous_plan") != _assignment_plan(project):
            raise LookupError("请重新读取并核对当前分集后再同步")
    original = check_total(project.get("total_episodes"))
    if scope:
        # 已知整剧总数时不能被本次只剪的集数覆盖。
        return (0 if original else requested), min(scope, original or requested or scope)
    return requested, requested or original or 100000


def _auto_sync_delivery_dates(target_path):
    """分集导出写入目标文件后，自动从表格读取胶片日期更新项目交付日期。"""
    try:
        import features as _feat
        from db import db as _db
        updated = _feat.sync_delivery_dates_from_target(target_path, _db)
        _logger.info("自动同步交付日期完成: %d 个项目", len(updated))
    except Exception as e:
        _logger.warning("自动同步交付日期失败: %s", e)


def _register_enhanced_routes(app, db, qa_engine=None, sync_engine=None):
    @app.route("/api/project/<path:project_name>", methods=["GET"])
    def api_project_detail(project_name):
        p = None
        try:
            p = db.get_project(project_name)
        except Exception:
            pass
        if p:
            return jsonify({"ok": True, "project": p})
        search_roots = _nas_search_roots()
        for root, path_key in search_roots:
            candidate = _os.path.join(root, project_name)
            if _os.path.isdir(candidate):
                proj = {
                    "name": project_name,
                    "production_path": candidate if path_key == "production_path" else "",
                    "group_path": candidate if path_key == "group_path" else "",
                    "custom_status": "",
                    "delivery_status": "",
                    "total_episodes": 0,
                    "current_episodes": 0,
                }
                return jsonify({"ok": True, "project": proj})
        return jsonify({"ok": False, "message": "项目不存在"}), 404

    @app.route("/api/project", methods=["POST"])
    def api_project_create():
        data = request.get_json(silent=True) or {}
        name = (data.get("name") or "").strip()
        if not name:
            return jsonify({"ok": False, "message": "项目名不能为空"}), 400
        try:
            db.upsert_project(
                name,
                production_path=data.get("production_path", ""),
                group_path=data.get("group_path", ""),
                source_root=data.get("source_root", ""),
            )
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 500
        return jsonify({"ok": True, "project": name})

    @app.route("/api/project/<path:project_name>/void", methods=["POST"])
    def void_project(project_name):
        from task_status import live_tasks
        if (request.get_json(silent=True) or {}).get("name") != project_name:
            return jsonify(ok=False, message="项目名称不匹配"), 400
        if any(t["project"] == project_name for t in live_tasks(sync_engine, qa_engine)):
            return jsonify(ok=False, message="项目有正在执行的任务，请结束后再作废"), 409
        try:
            db.set_project_void(project_name)
        except ValueError as exc:
            return jsonify(ok=False, message=str(exc)), 409
        if sync_engine:
            sync_engine.invalidate_projects_cache()
        return jsonify(ok=True, message="已作废，所有分集已退出绩效统计")

    @app.route("/api/project/<path:project_name>", methods=["DELETE"])
    def api_project_delete(project_name):
        """删除项目。body 可选 { mode: "soft"|"hard" }。
        - soft（默认）：软移除，删数据库记录 + 加入忽略列表，保留 NAS 文件夹
        - hard：彻底删除，删数据库记录 + 忽略列表 + 组内 NAS 项目文件夹
        """
        data = request.get_json(silent=True) or {}
        mode = (data.get("mode") or "soft").lower()
        # 审计：高危删除项目
        try:
            db.add_audit_log(project_name, "删除项目",
                             "软移除" if mode == "soft" else "彻底删除(含NAS文件夹)")
        except Exception:
            pass

        deleted_nas = False
        nas_error = ""
        if mode == "hard":
            # 彻底删除：删除组内 NAS 项目文件夹
            proj = db.get_project(project_name)
            group_path = (proj.get("group_path") or "") if proj else ""
            if not group_path:
                # 回退：从 group_root 拼
                group_root = sync_engine.nas.get("group_root", "") if sync_engine else ""
                if group_root:
                    group_path = _os.path.join(group_root, project_name)
            if group_path and _os.path.isdir(group_path):
                import shutil
                try:
                    shutil.rmtree(group_path)
                    deleted_nas = True
                except Exception as _e:
                    # NAS 文件夹删除失败（权限/占用/网络盘），记录但继续删数据库记录
                    nas_error = str(_e)

        # 删除数据库记录 + 加入忽略列表（防止扫描重新加入）
        # 但有一个重要例外：如果本次要求「彻底删除」但 NAS 文件夹没删成（
        # 权限/被占用/网络盘异常），就不能加忽略清单。
        # 否则目录还在 NAS 上，项目却被永久屏蔽，刷多少次都刷不出来。
        db.delete_project(project_name)
        if mode == "hard" and not deleted_nas:
            # NAS 没删掉：不加忽略，下次扫描会重新把它扫回来
            try:
                db.remove_ignored_project(project_name)
            except Exception:
                pass
            _logger.warning(
                "彻底删除未清理 NAS 目录（%s），已跳过忽略标记，"
                "避免项目在 NAS 上残留却无法被扫描到: %s",
                nas_error or "未知原因", project_name)
        else:
            db.add_ignored_project(project_name)

        return jsonify({"ok": True, "deleted_nas": deleted_nas,
                        "nas_error": nas_error,
                        "ignored": not (mode == "hard" and not deleted_nas)})

    @app.route("/api/project/<path:project_name>/unignore", methods=["POST"])
    def api_project_unignore(project_name):
        """把一个被加入忽略清单的项目重新放回扫描范围。

        场景：删项目时 NAS 目录没真删掉（权限/占用），但项目已进忽略清单，
        导致目录还在 NAS 上、工作台却刷多少次都看不到。用这个接口恢复。
        """
        try:
            was_ignored = project_name in (db.get_ignored_projects() or [])
            if project_name in db.voided_names():
                db.set_project_void(project_name, restore=True)
                if sync_engine:
                    sync_engine.invalidate_projects_cache()
                return jsonify(ok=True, message="项目与原分集已恢复，重新计入绩效")
            db.remove_ignored_project(project_name)
            # 让项目列表缓存立即失效，刷新即可看到
            try:
                sync_engine.invalidate_projects_cache()
            except Exception:
                pass
            db.add_audit_log(project_name, "恢复项目", "从忽略清单移除")
            return jsonify({"ok": True, "project": project_name, "was_ignored": was_ignored,
                            "message": "已解除忽略，刷新后即可看到"})
        except Exception as e:
            _logger.error("unignore failed: %s", e)
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/ignored_projects", methods=["GET"])
    def api_ignored_projects():
        """列出当前被忽略（软删除）的项目名，供前端展示与恢复。"""
        try:
            names = db.get_ignored_projects()
            voided = db.voided_names()
            group_root = (sync_engine.nas.get("group_root") or "") if sync_engine else ""
            items = []
            for n in names:
                if n in voided:
                    items.append({"name": n, "voided": True})
                    continue
                exists = False
                try:
                    if group_root:
                        exists = _os.path.isdir(_os.path.join(group_root, n))
                except Exception:
                    exists = False
                items.append({"name": n, "on_nas": exists})
            return jsonify({"ok": True, "items": items})
        except Exception as e:
            _logger.error("ignored_projects failed: %s", e)
            return jsonify({"ok": False, "message": str(e)}), 500

    # ============================================================
    # 新版 QA 路由（完全照搬独立视频质检工具的功能）
    # ============================================================

    def _qa_project_directory(name, selected=""):
        """卡片、单项质检和批量质检必须与回传使用同一交付目录。"""
        from deliver import DeliverMixin
        if not DeliverMixin._delivery_leaf(name):
            return None
        project = db.get_project(name) or {}
        group, prod = project.get("group_path") or "", project.get("production_path") or ""
        roots = [(group, "group"), (prod, "production")]
        if selected or not (group or prod):
            roots.extend((_os.path.join(root, name), "group" if key == "group_path" else "production")
                         for root, key in _nas_search_roots())
        resolve = getattr(sync_engine, "get_delivery_folder_name", None)
        folder = resolve(name) if callable(resolve) else project.get("delivery_folder") or "000交付"
        if not DeliverMixin._delivery_leaf(folder):
            return None
        key = lambda path: _os.path.normcase(_os.path.normpath(path))
        for base, source in roots:
            if not base or (selected and key(selected) != key(base)) or not _os.path.isdir(base):
                continue
            delivery = _os.path.join(base, folder)
            found = _os.path.isdir(delivery)
            return dict(ok=True, project_path=delivery if found else base, project_name=name,
                        source="delivery" if found else source, group_path=group, production_path=prod,
                        inspection_only=source == "production" and bool(group))
        return None

    @app.route("/api/qa/project_dir", methods=["GET"])
    def api_qa_project_dir():
        """按项目和可选的已点选根目录定位，禁止切换到另一个同名项目。"""
        name = request.args.get("name", "").strip()
        if not name:
            return jsonify(ok=False, message="项目名不能为空"), 400
        result = _qa_project_directory(name, request.args.get("selected", ""))
        if result:
            return jsonify(result)
        return jsonify(ok=False, message="未找到项目目录，请重新选择"), 404

    @app.route("/api/qa/browse_dirs", methods=["GET"])
    def api_qa_browse_dirs():
        """新版浏览器只列目录，用户点选后再检查模板，避免逐项访问 NAS。"""
        group = request.args.get("root", "group") == "group"
        lazy = request.args.get("lazy") == "1"
        dirs = []
        for root, key in _nas_search_roots():
            if group != (key == "group_path"):
                continue
            try:
                with _os.scandir(root) as entries:
                    for entry in entries:
                        if not entry.is_dir() or (group and entry.name == "00已完成"):
                            continue
                        item = dict(name=entry.name, path=entry.path)
                        if not lazy:
                            target = _qa_project_directory(entry.name, entry.path)
                            item["has_delivery"] = bool(target and target["source"] == "delivery")
                        dirs.append(item)
            except OSError:
                continue
            if group:
                break
        return jsonify(ok=True, dirs=sorted(dirs, key=lambda d: d["name"]))

    @app.route("/api/qa/scan_dir", methods=["POST"])
    def api_qa_scan_dir():
        """POST JSON {project_path: "..."} → 返回文件夹布局（完全对应视频质检工具 auto_detect_folders）。

        body 字段:
            project_path (必填): 项目目录绝对路径
        """
        import qa_toolkits
        data = request.get_json(silent=True) or {}
        p = data.get("project_path") or ""
        if not p or not _os.path.isdir(p):
            return jsonify({"ok": False, "message": "路径不存在"}), 400
        suggested_name = data.get("project_name") or qa_toolkits.auto_fill_project_name(p)
        project = db.get_project(suggested_name)
        limit = episode_number.scope_limit(project)
        versions = qa_toolkits.project_versions(db, project, p)
        layout = qa_toolkits.auto_detect_folders(p, scope_limit=limit, versions=versions)
        return jsonify({"ok": True, "layout": layout, "project_name_suggest": suggested_name})

    @app.route("/api/qa/preview_frame", methods=["POST"])
    def api_qa_preview_frame():
        """POST JSON {video_path: "...", max_width: 720} → 返回 JPEG base64 + 尺寸。

        用于 Web 端字幕区域框选预览图（独立工具 SubRegionPicker 的等价物）。
        """
        import qa_toolkits
        data = request.get_json(silent=True) or {}
        vp = data.get("video_path") or ""
        if not vp or not _os.path.isfile(vp):
            return jsonify({"ok": False, "message": "视频文件不存在"}), 400
        frame, w, h = qa_toolkits.extract_preview_frame(vp, timestamp_fraction=0.25)
        if frame is None:
            return jsonify({"ok": False, "message": "无法提取帧，请检查 ffmpeg"}), 500
        maxw = int(data.get("max_width") or 960)
        jpeg_bytes = qa_toolkits.encode_frame_to_jpeg(frame, quality=85, max_width=maxw)
        if jpeg_bytes is None:
            return jsonify({"ok": False, "message": "JPEG 编码失败"}), 500
        import base64
        return jsonify({
            "ok": True,
            "video_width": int(w),
            "video_height": int(h),
            "jpeg": base64.b64encode(jpeg_bytes).decode("ascii"),
            "mime": "image/jpeg",
        })

    @app.route("/api/project/<path:project_name>/qa_start", methods=["POST"])
    def api_qa_start(project_name):
        """新版质检启动接口（对应独立工具 开始检测 按钮）。

        body 字段:
            project_path (必填): 项目目录绝对路径
            cp_folder, hardsub_folders[], srt_folder: 版本选择（通常来自 /api/qa/scan_dir 返回）
            opt_blackframes / opt_hardsubs / opt_duration: 检测项开关
            workers: 线程数
            sub_region: [x, y, w, h] 或 null（字幕区域框选）
            folder_layout: 可选，预扫描的 layout 数据
        """
        data = request.get_json(silent=True) or {}
        project_path = data.get("project_path") or ""
        project = db.get_project(project_name) or {}
        expected = _qa_project_directory(project_name) if project or not project_path else None
        if not project_path and expected:
            project_path = expected["project_path"]
        if not project_path or not _os.path.isdir(project_path):
            return jsonify(ok=False, message="找不到选择的目录，请重新扫描"), 404
        inspection = False
        if project.get("group_path") or project.get("production_path"):
            norm = lambda path: _os.path.normcase(_os.path.abspath(path))
            if not expected or norm(project_path) != norm(expected["project_path"]):
                prod = project.get("production_path")
                alternate = _qa_project_directory(project_name, prod) if prod else None
                if not alternate or norm(project_path) != norm(alternate["project_path"]):
                    return jsonify(ok=False, message="目录与项目不匹配，请从项目卡进入质检，或另填名称单独检测"), 409
                inspection = True
            else:
                inspection = expected["inspection_only"]
        if qa_engine is None:
            return jsonify({"ok": False, "message": "QA引擎未初始化"}), 500

        opts = {
            'inspection_only': inspection,
            'cp_folder': data.get('cp_folder'),
            # 成片性质版本（成片 + 无码版等）：期望有硬字幕
            'cp_like_folders': data.get('cp_like_folders') or [],
            # 兜底：前端可能不传 hardsub_folders（data.get 返回 None），
            # 若为 None 让 qa_engine 用扫描出的默认值，避免遍历 None 崩溃
            'hardsub_folders': data.get('hardsub_folders') or [],
            'skip_hardsub_folders': data.get('skip_hardsub_folders') or [],
            'srt_folder': data.get('srt_folder'),
            'opt_blackframes': bool(data.get('opt_blackframes', True)),
            'opt_hardsubs': bool(data.get('opt_hardsubs', True)),
            'opt_duration': bool(data.get('opt_duration', True)),
            'workers': int(data.get('workers', 4)),
            'sub_region': data.get('sub_region'),
        }
        folder_layout = data.get('folder_layout') or None
        # 重检模式：只强制重检指定文件（前端从上次结果里取失败项传上来）
        only_files = data.get('only_files') or None
        if isinstance(only_files, str):
            only_files = [only_files]

        if folder_layout and (folder_layout.get('episode_limit') or 0) != episode_number.scope_limit(db.get_project(project_name)):
            return jsonify(ok=False, message="剪辑范围已变，请重新扫描质检目录"), 409
        ok = qa_engine.run(project_path, project_name,
                           workers=opts['workers'],
                           opts=opts, folder_layout=folder_layout,
                           only_files=only_files, mark_running=not inspection)
        return jsonify(ok=ok, inspection_only=inspection)

    @app.route("/api/project/<path:project_name>/qa_cancel", methods=["POST"])
    def api_qa_cancel(project_name):
        if qa_engine:
            qa_engine.cancel(project_name)
        return jsonify({"ok": True})

    @app.route("/api/project/<path:project_name>/qa_checkpoint_clear", methods=["POST"])
    def api_qa_checkpoint_clear(project_name):
        """清除项目目录下的断点续检 checkpoint（对应独立工具 清除缓存 按钮）。"""
        import qa_toolkits
        data = request.get_json(silent=True) or {}
        p = data.get("project_path") or ""
        if not p or not _os.path.isdir(p):
            for root, _pk in _nas_search_roots():
                candidate = _os.path.join(root, project_name)
                if _os.path.isdir(candidate):
                    p = candidate
                    break
        if not p or not _os.path.isdir(p):
            return jsonify({"ok": False, "message": "找不到项目路径"}), 404
        qa_toolkits.clear_checkpoint(p)
        return jsonify({"ok": True})

    @app.route("/api/project/<path:project_name>/qa_status", methods=["GET"])
    def api_qa_status(project_name):
        if qa_engine is None:
            return jsonify({"ok": False, "message": "QA引擎未初始化"}), 500
        # get_status 返回 {is_running, progress, current_video, total, done,
        # passed, warnings, failed, results, log, report_html, qa_result_file}
        status = qa_engine.get_status(project_name)
        return jsonify({"ok": True, **status})

    def _current_qa_runs():
        """汇总只取当前范围的记录，单项目历史报告仍可单独查看。"""
        runs = db.list_all_qa_runs(limit=200) or []
        scopes = {}
        if hasattr(db, "get_conn"):
            with db.get_conn() as conn:
                scopes = {row[0]: {"total_episodes": row[1], "leader_partial_episodes": row[2]}
                          for row in conn.execute("SELECT name,total_episodes,leader_partial_episodes "
                                                  "FROM projects WHERE leader_partial_episodes>0")}
        elif hasattr(db, "get_project"):
            scopes = {name: db.get_project(name) for name in {r.get("project_name") for r in runs} if name}

        # 记录按 id 倒序。若曾改成其他范围再改回，不把更早的同范围报告当成本次通过。
        current, previous = [], set()
        for run in runs:
            name = run.get("project_name")
            if name in previous:
                continue
            if not episode_number.qa_matches_scope(scopes.get(name), run):
                previous.add(name)
                continue
            current.append(run)
        return current

    @app.route("/api/qa/summary", methods=["GET"])
    def api_qa_summary():
        """质检结果统计：各部门/项目质检通过率、最近质检记录、运行中任务。"""
        try:
            runs = _current_qa_runs()
            # 只统计已完成的质检
            done_runs = [r for r in runs if r.get("status") in ("done", "completed")]
            total_run = len(done_runs)
            total_videos = sum(int(r.get("total") or 0) for r in done_runs)
            total_pass = sum(int(r.get("passed") or 0) for r in done_runs)
            total_warn = sum(int(r.get("warnings") or 0) for r in done_runs)
            total_fail = sum(int(r.get("failed") or 0) for r in done_runs)
            pass_rate = round(total_pass * 100.0 / total_videos, 1) if total_videos else 0

            by_project = {}
            for r in runs:
                name = r.get("project_name") or ""
                if not name:
                    continue
                item = by_project.setdefault(name, {
                    "project_name": name, "last_total": 0, "last_pass": 0,
                    "last_warn": 0, "last_fail": 0, "last_time": "", "status": "done",
                })
                # 保留最近一次（按 started_at 排序）
                last = item["last_time"]
                if r.get("status") in ("done", "completed") and (not last or str(r.get("started_at") or "") > last):
                    item.update({
                        "last_total": int(r.get("total") or 0),
                        "last_pass": int(r.get("passed") or 0),
                        "last_warn": int(r.get("warnings") or 0),
                        "last_fail": int(r.get("failed") or 0),
                        "last_time": str(r.get("started_at") or ""),
                    })

            # 闪退留下的 running 记录只保留为历史，不能冒充当前进程的活动任务。
            active_names = {name for name in by_project if qa_engine and qa_engine.is_running(name)}

            # 按状态归类项目
            by_status = {"pass": [], "warn": [], "fail": [], "running": []}
            for name, item in by_project.items():
                if name in active_names:
                    by_status["running"].append(item)
                elif not item["last_time"]:
                    continue  # 没有完成记录的中断任务也不算通过
                elif item["last_fail"] > 0:
                    by_status["fail"].append(item)
                elif item["last_warn"] > 0:
                    by_status["warn"].append(item)
                else:
                    by_status["pass"].append(item)

            return jsonify({
                "ok": True,
                "summary": {
                    "total_run": total_run,
                    "total_videos": total_videos,
                    "total_pass": total_pass,
                    "total_warn": total_warn,
                    "total_fail": total_fail,
                    "pass_rate": pass_rate,
                },
                "by_status": {
                    "pass": by_status["pass"],
                    "warn": by_status["warn"],
                    "fail": by_status["fail"],
                    "running": by_status["running"],
                },
                "running_count": len(active_names),
            })
        except Exception as e:
            _logger.exception("质检统计失败")
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/qa/batch_report", methods=["GET"])
    def api_qa_batch_report():
        """生成跨项目的质检批量汇总报告，并下载 HTML。

        Query:
            dl: 1 时强制下载，否则内联显示。
        """
        import qa_toolkits
        force_dl = request.args.get("dl") == "1"
        try:
            runs = _current_qa_runs()
            html_path = qa_toolkits.generate_batch_report_html(runs)
            if not _os.path.isfile(html_path):
                return jsonify({"ok": False, "message": "批量报告生成失败"}), 500
            directory = _os.path.dirname(html_path)
            filename = _os.path.basename(html_path)
            return send_from_directory(directory, filename, as_attachment=force_dl)
        except Exception as e:
            _logger.exception("生成批量质检报告失败")
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/qa/batch_start", methods=["POST"])
    def api_qa_batch_start():
        """批量启动质检：接收项目名列表，对每个项目定位目录并启动质检。

        body: { projects: ["项目A", "项目B", ...], workers: 4 }
        返回: { ok, started: [已启动项目], skipped: [跳过项目及原因] }
        """
        data = request.get_json(silent=True) or {}
        projects = data.get("projects") or []
        workers = int(data.get("workers") or 4)
        if not projects:
            return jsonify({"ok": False, "message": "未选择项目"}), 400
        if qa_engine is None:
            return jsonify({"ok": False, "message": "QA引擎未初始化"}), 500

        started, skipped = [], []
        for name in projects:
            name = str(name or "").strip()
            if not name:
                continue
            try:
                target = _qa_project_directory(name)
                if not target:
                    skipped.append({"name": name, "reason": "找不到项目目录"})
                    continue
                path = target["project_path"]
                if target["inspection_only"]:
                    skipped.append({"name": name, "reason": "组内目录不可用，请单独核对"})
                    continue
                ok = qa_engine.run(path, name, workers=workers, mark_running=True)
                if ok:
                    started.append(name)
                else:
                    skipped.append({"name": name, "reason": "质检已在运行或启动失败"})
            except Exception as e:
                skipped.append({"name": name, "reason": str(e)})

        return jsonify({
            "ok": True,
            "started": started,
            "skipped": skipped,
            "started_count": len(started),
            "skipped_count": len(skipped),
        })

    @app.route("/api/project/<path:project_name>/qa_report", methods=["GET"])
    def api_qa_report_download(project_name):
        """下载 / 预览上一次质检生成的 HTML 报告或 JSON 数据。

        Query:
            fmt: 'html'（默认，返回 HTML 并内联浏览器显示） | 'json'（下载 JSON）
            dl:  1 时强制下载（Content-Disposition: attachment）
        """
        import qa_toolkits
        fmt = request.args.get('fmt', 'html').lower()
        force_dl = request.args.get('dl') == '1'
        if qa_engine is None:
            return jsonify({"ok": False, "message": "QA引擎未初始化"}), 500

        cached = qa_engine.get_last_result(project_name)
        if not cached:
            return jsonify({"ok": False, "message": "暂无质检结果，请先运行质检"}), 404

        if fmt == 'json':
            payload = qa_toolkits.generate_report_json(
                cached['project_path'], cached['project_name'],
                cached['results'], cached.get('extra_data'),
            )
            # 用 BytesIO 包装，文件名自动加时间戳
            from datetime import datetime as _dt
            fname = f"质检数据_{project_name}_{_dt.now().strftime('%Y%m%d_%H%M%S')}.json"
            buf = _io.BytesIO(_j.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
            buf.seek(0)
            return send_file(buf, as_attachment=force_dl or True,
                             download_name=fname, mimetype="application/json")

        # 默认 html
        html_path = cached.get('html_path')
        if not html_path or not _os.path.isfile(html_path):
            return jsonify({"ok": False, "message": "HTML 报告不存在或未生成"}), 404
        directory = _os.path.dirname(html_path)
        filename = _os.path.basename(html_path)
        return send_from_directory(directory, filename, as_attachment=force_dl)

    @app.route("/api/project/<path:project_name>/qa_lastresult", methods=["GET"])
    def api_qa_lastresult(project_name):
        """取上一次质检结果缓存（含 raw results / extra_data / 报告路径）。"""
        if qa_engine is None:
            return jsonify({"ok": False, "message": "QA引擎未初始化"}), 500
        cached = qa_engine.get_last_result(project_name)
        if not cached:
            return jsonify({"ok": False, "message": "暂无缓存结果"}), 404
        previous = cached.get("episode_limit") or (cached.get("extra_data") or {}).get("episode_limit") or 0
        if previous != episode_number.scope_limit(db.get_project(project_name)):
            return jsonify(ok=False, message="剪辑范围已变，请按当前范围重新质检"), 409
        # results 可能很大：只保留摘要 + 报告路径 + 统计
        summary = {
            'total': len(cached['results']),
            'passed': sum(1 for r in cached['results'] if r.get('status') == 'pass'),
            'warnings': sum(1 for r in cached['results'] if r.get('status') == 'warn'),
            'failed': sum(1 for r in cached['results'] if r.get('status') == 'fail'),
        }
        return jsonify({
            "ok": True,
            "summary": summary,
            "html_path": cached.get('html_path'),
            "qa_result_file": cached.get('qa_result_file'),
            "extra_data": cached.get('extra_data'),
            "timestamp": cached.get('timestamp'),
            "results": cached['results'],
        })

    @app.route("/api/project/<path:project_name>/qa_history", methods=["GET"])
    def api_qa_history(project_name):
        try:
            runs = db.list_qa_runs_for_project(project_name, limit=20)
            return jsonify({"ok": True, "runs": runs})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/projects/episode_summary", methods=["GET"])
    def api_episode_summary():
        result = {"ok": True, "projects": []}
        all_names = set()
        for path, skip, depth in _episode_summary_scan_tasks():
            for it in scan_dir(path, skip_names=skip, recursive_depth=depth):
                all_names.add(it["name"])
        for name in all_names:
            try:
                p = db.get_project(name)
                if not p:
                    continue
                total = episode_number.required_total(p)
                current = p.get("current_episodes") or 0
                if episode_number.scope_limit(p) and sync_engine:
                    status = sync_engine.get_episode_status(name)
                    current = status.get("current_count", 0)
                if total > 0 and current < total:
                    result["projects"].append({
                        "name": name, "total": total, "current": current,
                        "missing": total - current,
                    })
            except Exception:
                pass
        result["projects"].sort(key=lambda x: -x["missing"])
        return jsonify(result)

    def _sync_team_roles_to_commission():
        """团队称号变化后，同步写回提成工具 config.json 的「人员角色」，
        让工作台(读团队称号)与提成工具 GUI(读 config.json)口径一致。"""
        try:
            from commission_service import sync_team_titles_to_commission
            sync_team_titles_to_commission(db)
        except Exception:
            pass

    @app.route("/api/team/members", methods=["GET"])
    def api_team_members_get():
        try:
            if hasattr(db, 'list_team_members'):
                members = db.list_team_members()
            elif hasattr(db, 'list_members'):
                members = db.list_members()
            else:
                members = []
            return jsonify({"ok": True, "members": members})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/team", methods=["GET"])
    def api_team_alias():
        """简洁别名，返回团队成员列表"""
        return api_team_members_get()

    @app.route("/api/team/members", methods=["POST"])
    def api_team_members_add():
        """添加成员"""
        data = request.get_json(silent=True) or {}
        name = (data.get("name") or "").strip()
        role = data.get("role") or "editor"
        title = data.get("title") or ""
        department = data.get("department") or ""
        hire_date = data.get("hire_date") or ""
        resign_date = data.get("resign_date") or ""
        if not name:
            return jsonify({"ok": False, "message": "姓名不能为空"}), 400
        try:
            db.add_member(name=name, role=role, title=title, department=department)
            if hire_date or resign_date:
                db.update_member(name, hire_date=hire_date, resign_date=resign_date)
            _sync_team_roles_to_commission()
            return jsonify({"ok": True, "message": f"已添加 {name}"})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/team/members/<int:mid>", methods=["PUT"])
    def api_team_members_update(mid):
        """编辑成员：改名、改角色、改称号、改部门"""
        data = request.get_json(silent=True) or {}
        try:
            with db.get_conn() as conn:
                row = conn.execute("SELECT * FROM team_members WHERE id=?", (mid,)).fetchone()
                if not row:
                    return jsonify({"ok": False, "message": "成员不存在"}), 404
                old_name = row["name"]
            if "name" in data and data["name"].strip():
                new_name = data["name"].strip()
                with db.get_conn() as conn:
                    conn.execute("UPDATE team_members SET name=? WHERE id=?", (new_name, mid))
                old_name = new_name
            kwargs = {}
            if "role" in data and data["role"] in ("editor", "reviewer", "pm"):
                kwargs["role"] = data["role"]
            if "title" in data:
                kwargs["title"] = data["title"] or ""
            if "department" in data:
                kwargs["department"] = data["department"] or ""
            if "hire_date" in data:
                kwargs["hire_date"] = (data.get("hire_date") or "").strip()
            if "resign_date" in data:
                kwargs["resign_date"] = (data.get("resign_date") or "").strip()
            if kwargs:
                db.update_member(old_name, **kwargs)
            _sync_team_roles_to_commission()
            return jsonify({"ok": True, "message": "已更新"})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/team/members/<int:mid>", methods=["DELETE"])
    def api_team_members_delete(mid):
        """删除成员（按 id）"""
        try:
            with db.get_conn() as conn:
                row = conn.execute("SELECT name FROM team_members WHERE id=?", (mid,)).fetchone()
                if not row:
                    return jsonify({"ok": False, "message": "成员不存在"}), 404
                conn.execute("DELETE FROM team_members WHERE id=?", (mid,))
            _sync_team_roles_to_commission()
            return jsonify({"ok": True, "message": "已删除"})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/departments", methods=["GET"])
    def api_departments():
        """返回实际存在的部门列表（供交付模板下拉选择）。"""
        try:
            from backend.app import sync_engine as _se
            rows = _se.db.get_all_projects() or []
            depts = sorted({(r.get("department") or "").strip() for r in rows
                            if (r.get("department") or "").strip()})
            return jsonify({"ok": True, "departments": depts})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/project/<path:name>/delivery_templates", methods=["GET"])
    def project_delivery_templates(name):
        """按部门推荐，直接返回目录定义的选择标识。手动模式同时返回可选项。"""
        from output_dir_util import (delivery_choice, legacy_desktop_layout, normalize_delivery_templates,
                                     suggest_renamed_template)
        proj = db.get_project(name) or {}
        cfg = _yaml_cfg() or getattr(sync_engine, "config", {})
        gp = (proj.get("group_path") or "").strip()
        dept = (proj.get("department") or "").strip()
        items = []

        def option(it):
            src = it.get("source", "")
            folders = [v["name"] for v in it.get("versions", []) if v["enabled"]]
            depts = it.get("departments", [])
            matched = any(d in dept for d in depts)
            title = it.get("folder_name") or _os.path.basename(src.rstrip("\\/"))
            exists = bool(folders) or bool(src and _os.path.isdir(src))
            item = dict(folder_name=title, versions=folders, departments=depts, matched=matched,
                        is_default=False, source_exists=exists, choice=delivery_choice(it),
                        source="" if folders else src, exists=False)
            if not exists and src:
                suggested = suggest_renamed_template(src)
                if suggested:
                    item.update(suggest_source=suggested,
                                suggest_folder_name=_os.path.basename(suggested.rstrip("\\/")))
            return item

        try:
            for it in normalize_delivery_templates(cfg):
                if it.get("source") or it.get("versions"):
                    items.append(option(it))
            if not items:
                src = str(cfg.get("delivery_folder") or "").strip()
                if src:
                    items.append(option(dict(departments=[], source=src, **legacy_desktop_layout(src))))
        except (ValueError, OSError) as exc:
            return jsonify(ok=False, message=str(exc)), 400
        selected = next((x for x in items if x["matched"]), None)
        if selected is None:
            selected = next((x for x in items if not x["departments"]), None)
        auto = ""
        if selected:
            selected["is_default"] = True
            if selected["versions"] and not cfg.get("delivery_template_prompt"):
                auto = selected["choice"]
        if not auto and gp:
            for item in items:
                item["exists"] = _os.path.isdir(_os.path.join(gp, item["folder_name"]))
        return jsonify(ok=True, project=name, department=dept, group_path=gp, items=items, auto_choice=auto)

    @app.route("/api/dialog/pick_folder", methods=["POST"])
    def api_pick_folder():
        """弹出系统文件夹选择框，返回所选目录。

        实现要点（踩过的坑）：
          1. FolderBrowserDialog 必须跑在 STA 线程，否则直接报错；
          2. 中文路径不能从 PowerShell stdout 读（控制台是 GBK，回来就乱码），
             改为让 PowerShell 把结果写成 UTF-8 临时文件，Python 再读；
          3. 脚本用 -EncodedCommand 传，绕开命令行引号/反斜杠转义地狱。
        """
        import base64
        import subprocess as _sp
        import tempfile as _tf
        import uuid as _uuid

        data = request.get_json(silent=True) or {}
        initial = (data.get("initial") or "").strip()
        title = (data.get("title") or "选择文件夹").strip()

        out_file = _os.path.join(_tf.gettempdir(), "picked_%s.txt" % _uuid.uuid4().hex)

        def _ps_quote(s):
            # PowerShell 单引号字符串：内部单引号用两个单引号转义
            return "'" + str(s).replace("'", "''") + "'"

        script = (
            "Add-Type -AssemblyName System.Windows.Forms | Out-Null\n"
            "$d = New-Object System.Windows.Forms.FolderBrowserDialog\n"
            "$d.Description = %s\n"
            "$init = %s\n"
            "if ($init -and (Test-Path -LiteralPath $init)) { $d.SelectedPath = $init }\n"
            "$r = $d.ShowDialog()\n"
            "$out = ''\n"
            "if ($r -eq [System.Windows.Forms.DialogResult]::OK) { $out = $d.SelectedPath }\n"
            "[System.IO.File]::WriteAllText(%s, $out, (New-Object System.Text.UTF8Encoding($false)))\n"
        ) % (_ps_quote(title), _ps_quote(initial), _ps_quote(out_file))

        try:
            encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
            _sp.run(["powershell", "-NoProfile", "-STA", "-EncodedCommand", encoded],
                    capture_output=True, timeout=300)
            picked = ""
            if _os.path.isfile(out_file):
                try:
                    with open(out_file, "r", encoding="utf-8") as f:
                        picked = (f.read() or "").strip()
                finally:
                    try:
                        _os.remove(out_file)
                    except Exception:
                        pass
            return jsonify({"ok": True, "path": picked, "cancelled": not picked})
        except Exception as e:
            _logger.warning("选择文件夹失败: %s", e)
            return jsonify({"ok": False, "message": "打开选择框失败: %s" % e}), 500

    @app.route("/api/config", methods=["GET"])
    def api_config_get():
        """返回扁平化配置（yaml 视角）。前端设置页按此读取。"""
        try:
            cfg = _editable_config()
            flat = {
                "group_root": (cfg.get("nas", {}) or {}).get("group_root", ""),
                "qa_workers": ((cfg.get("qa", {}) or {}).get("workers", 4)),
                "ffmpeg_path": ((cfg.get("qa", {}) or {}).get("ffmpeg_path", "")
                                or (cfg.get("paths", {}) or {}).get("ffmpeg", "")),
                "ffprobe_path": ((cfg.get("qa", {}) or {}).get("ffprobe_path", "")
                                 or (cfg.get("paths", {}) or {}).get("ffprobe", "")),
                "suggested_names": (cfg.get("fenji", {}) or {}).get("suggested_names", []),
            }
            # 部门交付模板：展成多行文本「部门关键词=模板路径」，部门为空 = 兜底
            _tpls = cfg.get("delivery_templates") or []
            _lines = []
            if isinstance(_tpls, list):
                for it in _tpls:
                    if not isinstance(it, dict):
                        continue
                    _ds = it.get("departments") or []
                    if isinstance(_ds, str):
                        _ds = [_ds]
                    _lines.append("%s=%s" % ("、".join([str(d) for d in _ds if d]),
                                              (it.get("source") or "").strip()))
            elif isinstance(_tpls, dict):
                for _k, _v in _tpls.items():
                    _lines.append("%s=%s" % (_k or "", _v or ""))
            flat["delivery_templates_text"] = "\n".join(_lines)
            # 结构化返回，给设置页的下拉式编辑器用（比文本更好操作）
            from output_dir_util import (DELIVERY_PRESETS, normalize_delivery_templates,
                                         suggest_renamed_template)
            _struct = []
            for it in normalize_delivery_templates(cfg):
                src = it["source"]
                if "versions" in it:
                    _row = {**it, "exists": True, "source": ""}
                else:
                    _row = {**it, "exists": bool(src and _os.path.isdir(src))}
                    if src and not _row["exists"]:
                        _row["suggest"] = suggest_renamed_template(src)
                _struct.append(_row)
            flat["delivery_template_prompt"] = bool(cfg.get("delivery_template_prompt"))
            flat["delivery_presets"] = DELIVERY_PRESETS
            flat["delivery_templates"] = _struct
            flat["delivery_folder"] = cfg.get("delivery_folder") or ""
            return jsonify({"ok": True, "config": flat})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/config", methods=["POST"])
    def api_config_save():
        """把扁平设置写回 config.yaml 的嵌套结构，与 app.py 读取同源。"""
        data = request.get_json(silent=True) or {}
        try:
            cfg = _editable_config()
            if "delivery_template_prompt" in data:
                if not isinstance(data["delivery_template_prompt"], bool):
                    raise ValueError("请选择交付模板匹配方式")
                cfg["delivery_template_prompt"] = data["delivery_template_prompt"]
            if "group_root" in data:
                cfg.setdefault("nas", {})
            if any(key in data for key in ("qa_workers", "ffmpeg_path", "ffprobe_path")):
                cfg.setdefault("qa", {})
            if "suggested_names" in data:
                cfg.setdefault("fenji", {})

            if "group_root" in data:
                cfg["nas"]["group_root"] = (data.get("group_root") or "").strip()
            if "qa_workers" in data:
                try:
                    cfg["qa"]["workers"] = int(data.get("qa_workers") or 4)
                except (TypeError, ValueError):
                    cfg["qa"]["workers"] = 4
            if "ffmpeg_path" in data:
                cfg["qa"]["ffmpeg_path"] = (data.get("ffmpeg_path") or "").strip()
            if "ffprobe_path" in data:
                cfg["qa"]["ffprobe_path"] = (data.get("ffprobe_path") or "").strip()
            if "suggested_names" in data:
                names = data.get("suggested_names")
                if isinstance(names, list):
                    cfg["fenji"]["suggested_names"] = [str(n).strip() for n in names if str(n).strip()]
                elif isinstance(names, str):
                    cfg["fenji"]["suggested_names"] = [n.strip() for n in names.split("\n") if n.strip()]

            # 部门交付模板：优先收结构化的（设置页下拉形式），兼容旧的多行文本
            if "delivery_templates" in data:
                from output_dir_util import delivery_layout
                if not isinstance(data["delivery_templates"], list):
                    raise ValueError("交付模板格式无效")
                if not data["delivery_templates"]:
                    raise ValueError("请至少配置一个交付模板")
                items, assigned = [], set()
                for it in data["delivery_templates"]:
                    if not isinstance(it, dict):
                        raise ValueError("交付模板格式无效")
                    depts = it.get("departments") or []
                    if isinstance(depts, str):
                        depts = [depts]
                    if not isinstance(depts, list) or any(not isinstance(d, str) for d in depts):
                        raise ValueError("请检查适用部门")
                    depts = list(dict.fromkeys(d.strip() for d in depts if d.strip()))
                    for dept in depts or [""]:
                        if dept in assigned:
                            raise ValueError(f"「{dept or '通用'}」已有交付模板，请检查适用部门")
                        assigned.add(dept)
                    if "versions" in it:
                        tree = delivery_layout(it.get("folder_name"), it["versions"])
                        items.append({"departments": depts, **tree})
                    elif isinstance(it.get("source"), str) and it["source"].strip():
                        items.append({"departments": depts, "source": it["source"].strip()})
                    else:
                        raise ValueError("请配置交付版本")
                cfg["delivery_templates"] = items
            elif "delivery_templates_text" in data:
                txt = str(data.get("delivery_templates_text") or "")
                items = []
                for line in txt.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
                    line = line.strip()
                    if not line:
                        continue
                    if "=" in line:
                        dept_s, src = line.split("=", 1)
                    else:
                        dept_s, src = "", line
                    src = src.strip().strip('"').strip("'")
                    if not src:
                        continue
                    dept_s = dept_s.replace("，", ",").replace("、", ",").replace(";", ",")
                    depts = [d.strip() for d in dept_s.split(",") if d.strip()]
                    items.append({"departments": depts, "source": src})
                cfg["delivery_templates"] = items
            if "delivery_folder" in data:
                cfg["delivery_folder"] = (data.get("delivery_folder") or "").strip()

            _yaml_save(cfg)
            # 关键：config 是启动时传进 sync_engine 的 dict，不重载就会一直用旧快照。
            # 不重载的后果：设置页保存交付模板后，选模板弹窗仍只显示旧模板；
            # 复制交付模板也会用旧路径。
            try:
                if sync_engine is not None and hasattr(sync_engine, "reload_config"):
                    sync_engine.reload_config()
                    _logger.info("保存设置后已重载 sync_engine 配置")
            except Exception as _re:
                _logger.warning("重载配置失败（重启软件后可恢复）: %s", _re)
            return jsonify({"ok": True})
        except ValueError as exc:
            return jsonify(ok=False, message=str(exc)), 400
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/project/<path:project_name>/episodes_status", methods=["GET"])
    def api_episodes_status(project_name):
        try:
            if sync_engine is None:
                return jsonify({"ok": False, "message": "sync_engine 不可用"}), 500
            # force=1：手动刷新时跳过缓存，必须重新扫盘（否则拿到 10 分钟前的旧集数）
            _force = str(request.args.get("force") or "").strip().lower() in ("1", "true", "yes")
            result = sync_engine.get_episode_status(project_name, force=_force)
            return jsonify(result)
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 500


    @app.route("/api/projects/episodes_status_batch", methods=["POST"])
    def api_episodes_status_batch():
        """批量返回多个项目的集数进度，避免前端逐个请求（N+1 优化）。
        body: { names: [项目名, ...] }
        返回: { ok: true, results: { 项目名: {...episode_status}, ... } }
        """
        body = request.get_json(silent=True) or {}
        names = body.get("names") or []
        # force=true：手动刷新，跳过缓存重新扫盘
        _force = bool(body.get("force"))
        if not names or sync_engine is None:
            return jsonify({"ok": False, "message": "参数缺失"}), 400
        results = {}
        for n in names:
            try:
                r = sync_engine.get_episode_status(n, force=_force)
                if r and r.get("ok"):
                    results[n] = r
            except Exception:
                results[n] = {"ok": False, "project_name": n}
        return jsonify({"ok": True, "results": results})


    def _commission_project_file():
        """解析提成工具读取的项目文件路径（与工作台目标文件一致）。
        优先 db setting fj_target_path，回退 plugins/commission/config.json 的
        app_settings.project_file。"""
        try:
            p = (db.get_setting('fj_target_path', '') or '').strip()
            if p:
                return p
        except Exception:
            pass
        try:
            _cfg_path = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
                                      'plugins', 'commission', 'config.json')
            with open(_cfg_path, 'r', encoding='utf-8') as f:
                _c = _j.load(f) or {}
            return ((_c.get('app_settings') or {}).get('project_file') or '').strip()
        except Exception:
            return ''

    @app.route("/api/bulk/import_episodes", methods=["POST"])
    def api_bulk_import_episodes():
        """接收前端分集结果，保存到 DB（并同步写回提成工具的项目文件，保证口径一致）。"""
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return jsonify(ok=False, message="分集数据格式有误"), 400
        project_name = body.get("project_name") or ""
        assign = body.get("assign") or {}
        if not isinstance(project_name, str) or not project_name:
            return jsonify({"ok": False, "message": "缺少 project_name"}), 400
        if not isinstance(assign, dict) or len(assign) == 0:
            return jsonify({"ok": False, "message": "assign 为空"}), 400
        try:
            project = db.get_project(project_name)
            total, upper = _assignment_limits(project, body)
            clean = {}
            for key, person in assign.items():
                if not key.isdecimal() or len(key) > 10 or not 1 <= int(key) <= upper:
                    return jsonify(ok=False, message=f'第 {key} 集超出范围'), 400
                ep = str(int(key))
                if ep in clean or not isinstance(person, str) or not person.strip():
                    return jsonify(ok=False, message=f'第 {ep} 集重复或未填写人员'), 400
                clean[ep] = person.strip()
            assign = clean
            start_editing = body.get("start_editing") is True
            if start_editing and not project:
                raise LookupError("项目已移除，请重新选择后再同步")
            check = start_editing or "expected_scope" in body or episode_number.scope_limit(project)
            updated = db.replace_episode_assignment(
                project_name, assign, total, previous=project if check else None, start_editing=start_editing)
        except ValueError as e:
            return jsonify(ok=False, message=str(e)), 400
        except LookupError as e:
            return jsonify(ok=False, message=str(e)), 409
        except Exception as e:
            return jsonify(ok=False, message=str(e)), 500
        # 提交后先使卡片缓存失效，写表较慢时也能读到最新分集。
        for key in ("_episode_status_cache", "_delivery_stats_cache"):
            cache = getattr(sync_engine, key, None)
            if isinstance(cache, dict):
                cache.pop(project_name, None)
        file_synced = False
        try:
            path = _commission_project_file() if updated else ""
            if path:
                from fenji_exporter import update_project_assign_in_file, assign_dict_to_list
                ok, _ = update_project_assign_in_file(path, project_name, assign_dict_to_list(assign))
                file_synced = bool(ok)
        except Exception as e:
            _logger.warning('同步分集到项目文件失败: %s', e)
        return jsonify({"ok": True, "message": "已保存 " + str(len(assign)) + " 集分集",
                        "count": len(assign), "file_synced": file_synced})

    @app.route("/api/project/<path:project_name>/episodes_plan", methods=["GET"])
    def api_episodes_plan(project_name):
        """读取项目的分集 plan。"""
        try:
            p = db.get_project(project_name) or {}
            total = int(p.get("total_episodes") or 0)
            return jsonify({"ok": True, "plan": _assignment_plan(p), "total_episodes": total,
                            "leader_partial_episodes": p.get("leader_partial_episodes") or 0, "summary": {}})
        except Exception as e:
            return jsonify({"ok": False, "message": str(e)}), 500

    @app.route("/api/fenji/suggest", methods=["GET"])
    def api_fenji_suggest():
        """自动建议均分方案。"""
        total = int(request.args.get("total") or 0)
        count = int(request.args.get("count") or 0)
        if total <= 0 or count <= 0:
            return jsonify({"ok": False, "message": "参数错误"}), 400
        per = total // count
        rem = total % count
        ranges = []
        cur = 1
        for i in range(count):
            sz = per + (1 if i < rem else 0)
            ranges.append({"start": cur, "end": cur + sz - 1})
            cur += sz

    # ===========================
    # 分秒帧上传相关路由
    # ===========================
    _FM_LINKS_FILE = _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
        'data', 'fenmiaozhen_links.json'
    )

    uploads = UploadLinks(_FM_LINKS_FILE)

    @app.errorhandler(UploadStorageError)
    def fm_storage_error(error):
        return jsonify(ok=False, msg=str(error), message=str(error)), 409

    @app.route('/api/fenmiaozhen/config', methods=['GET'])
    def fenmiaozhen_config():
        _cp = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'config.yaml')
        with open(_cp, 'r', encoding='utf-8') as _f:
            _cfg = _y.safe_load(_f) or {}
        fm = _cfg.get('fenmiaozhen', {}) or {}
        excl, active_statuses = _fm_policy()
        return jsonify(
            ok=True,
            enabled_departments=fm.get('enabled_departments', []),
            web_url=fm.get('web_url', 'https://app.mediatrack.cn/'),
            exclude_dept_keywords=excl,
            active_statuses=active_statuses,
        )

    def _fm_policy():
        """读分秒帧传送规则（部门排除关键词 + 进行中状态）。配置缺失用内置默认值。"""
        try:
            _cp = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'config.yaml')
            with open(_cp, 'r', encoding='utf-8') as _f:
                _cfg = _y.safe_load(_f) or {}
            fm = _cfg.get('fenmiaozhen', {}) or {}
        except Exception:
            fm = {}
        excl = fm.get('exclude_dept_keywords')
        if not isinstance(excl, list) or not excl:
            excl = ['二部']
        active = fm.get('active_statuses')
        if not isinstance(active, list) or not active:
            active = ['分集中', '剪辑中', '待提交审核', '审核中', '修改中',
                      '待交付', '待质检', '质检中']
        return [str(x) for x in excl], [str(x) for x in active]

    def _fm_dept_excluded(dept):
        """部门是否被排除（关键词命中即排除，空部门视为不排除）。"""
        d = str(dept or '')
        if not d.strip():
            return False
        excl, _ = _fm_policy()
        return any(k and k in d for k in excl)

    @app.route('/api/fenmiaozhen/board', methods=['GET'])
    def fenmiaozhen_board():
        """分秒帧待办清单：需传分秒帧的项目（进行中 / 已完成分组）。

        用户口径：除二部以外的项目全部要传分秒帧。
        默认只看「进行中」的项目（按 active_statuses 判定），已完成单独放折叠区。
        """
        links = uploads.load()
        excl, active_statuses = _fm_policy()

        try:
            all_projects = db.review_board_projects()
            reviews = getattr(sync_engine, 'reviews', None)
            cards = reviews.cards() if reviews else {}
        except Exception as _e:
            return jsonify(ok=False, msg='读取项目失败: %s' % _e), 500

        active, completed = [], []
        missing = 0
        _path_map = {}   # name -> [production_path, group_path]（僵尸检测用）
        for p in all_projects:
            # 只要制作部项目（有 source_root）
            if not (p.get('source_root') or '').strip():
                continue
            dept = p.get('department') or ''
            if any(k and k in dept for k in excl):
                continue
            status = (p.get('custom_status') or '').strip()
            if status == '修改中' and reviews and not reviews.active(p):
                continue
            name = p.get('name') or ''
            url = links.get(name, '') or ''
            _path_map[name] = [x for x in ((p.get('production_path') or '').strip(),
                                           (p.get('group_path') or '').strip()) if x]
            item = {
                'name': name,
                'review_round': cards.get(name, {}).get('number', 0),
                'department': dept,
                'custom_status': status,
                'has_link': bool(url),
                'url': url,
                'current_episodes': p.get('current_episodes') or 0,
                'total_episodes': p.get('total_episodes') or 0,
                'project_month': p.get('project_month') or '',
            }
            if status == '已完成':
                completed.append(item)
            elif (status in active_statuses) or ('审' in status):
                # '审' 包含判定用于盖住二审中/三审中/四审中等动态状态，
                # 否则那些项目会被漏出清单，造成漏传分秒帧。
                active.append(item)
                if not url:
                    missing += 1

        # 排序：未填链接优先，再按状态/项目名
        active.sort(key=lambda x: (0 if not x['has_link'] else 1,
                                   x['custom_status'] or '', x['name']))
        completed.sort(key=lambda x: x['name'])

        # 僵尸记录检测：只查「进行中」的项目（已完成是历史项目，不查，省 NAS 往返）。
        # 背景：DB 里会残留已删/改名目录的记录（如 H0168-10492），状态还卡在剪辑中，
        # 会伪造成“待传分秒帧”的项目。这里把目录失效的单拎出来，不污染主清单。
        for item in active:
            _cands = _path_map.get(item['name']) or []
            if not _cands:
                # 无任何路径记录，无法判定，按正常项目处理
                item['stale'] = False
                continue
            try:
                # 注意：本模块 import os as _os，不能写成 os
                # （曾因此抛 NameError 被 except 吞掉，导致僵尸检测静默失效）
                item['stale'] = not any(_os.path.isdir(_c) for _c in _cands)
            except OSError as _oe:
                # 网络盘偶发错误：宁可当正常项目，也不要把真实项目藏起来
                item['stale'] = False
                _logger.warning('分秒帧清单路径检查失败(OSError) %s: %s', item['name'], _oe)
            except Exception as _e2:
                item['stale'] = False
                _logger.warning('分秒帧清单路径检查异常 %s: %s', item['name'], _e2)

        stale_items = [x for x in active if x.get('stale')]
        active = [x for x in active if not x.get('stale')]
        missing = sum(1 for x in active if not x['has_link'])

        return jsonify(ok=True,
                       active=active,
                       stale=stale_items,
                       completed=completed,
                       stats={'active': len(active),
                              'missing': missing,
                              'stale': len(stale_items),
                              'completed': len(completed),
                              'exclude_keywords': excl,
                              'active_statuses': active_statuses})

    @app.route('/api/fenmiaozhen/links', methods=['GET'])
    def fenmiaozhen_all_links():
        """一次返回全部项目的分秒帧链接（板块清单用，避免 N 次请求）。"""
        links = uploads.load()
        items = [{"name": k, "url": v} for k, v in links.items() if v]
        items.sort(key=lambda x: x["name"])
        return jsonify(ok=True, count=len(items), items=items)

    @app.route('/api/fenmiaozhen/link/<path:name>', methods=['GET'])
    def fenmiaozhen_get_link(name):
        links = uploads.load()
        url = links.get(name, '')
        return jsonify(ok=True, url=url, has_link=bool(url))

    @app.route('/api/fenmiaozhen/link/<path:name>', methods=['DELETE'])
    def fenmiaozhen_delete_link(name):
        uploads.update(name, None)
        return jsonify(ok=True)

    @app.route('/api/fenmiaozhen/link/<path:name>', methods=['POST'])
    def fenmiaozhen_save_link(name):
        body = request.get_json(silent=True)
        url = body.get('url') if isinstance(body, dict) else None
        url = url.strip() if isinstance(url, str) else ''
        if not is_upload_url(url):
            msg = '请填分秒帧上传项目页地址。审阅分享链接请在项目的本轮审阅中填写'
            return jsonify(ok=False, msg=msg, message=msg), 400
        uploads.update(name, url)
        return jsonify(ok=True, url=url)

    # ===========================
    # 状态右键菜单：按状态定位文件
    # ===========================
    @app.route('/api/project/<path:name>/state_paths', methods=['POST'])
    def project_state_paths(name):
        """返回该项目在指定状态下最相关的目录清单（供状态按钮右键菜单用）。

        body: { status }
        返回 { ok, status, sections: [{title, items: [{label, path, exists}]}] }
        目的：不同状态关心的目录不同，不能只给一个“项目根”。
        """
        body = request.get_json(silent=True) or {}
        status = (body.get('status') or '').strip()
        try:
            from backend.app import sync_engine as _se
        except Exception as _e:
            return jsonify(ok=False, msg='引擎不可用: %s' % _e), 500

        proj = _se.db.get_project(name) or {}
        gp = (proj.get('group_path') or '').strip()
        pp = (proj.get('production_path') or '').strip()

        sections = []

        def _item(label, path):
            p = (path or '').strip()
            return {'label': label, 'path': p,
                    'exists': bool(p and _os.path.isdir(p))}

        def _add(title, items):
            items = [x for x in items if x.get('path')]
            if items:
                sections.append({'title': title, 'items': items})

        # 交付目录名（如 000交付）
        deliv_name = ''
        try:
            deliv_name = _se.get_delivery_folder_name(name) or ''
        except Exception:
            deliv_name = ''

        # 组内NAS 成片目录（01上映单集版 等）
        outs = []
        if gp and _os.path.isdir(gp):
            try:
                outs = _se._find_output_dirs(gp, name) or []
            except Exception:
                outs = []
        # 制作部成片目录（不能把组盘的路径当制作部用，否则标签与内容不符）
        outs_prod = []
        if pp and _os.path.isdir(pp):
            try:
                outs_prod = _se._find_output_dirs(pp, name) or []
            except Exception:
                outs_prod = []

        group_deliv = _os.path.join(gp, deliv_name) if (gp and deliv_name) else ''
        prod_deliv = _os.path.join(pp, deliv_name) if (pp and deliv_name) else ''

        # ---- 按状态组织 ----
        if status == '待交付':
            _add('组内NAS 交付目录', [_item(deliv_name or '000交付', group_deliv)])
            _add('组内NAS 成片目录', [_item(_os.path.basename(d), d) for d in outs])
            _add('制作部交付目录', [_item(deliv_name or '000交付', prod_deliv)])
            _add('组内NAS 项目根', [_item('项目根', gp)])

        elif status == '修改中':
            revs = []
            try:
                revs = _se.list_all_revision_folders(name) or []
            except Exception:
                revs = []
            _add('组内NAS 修改目录',
                 [_item(r.get('name') or '修改目录', r.get('path')) for r in revs])
            try:
                revs_d = _se.list_all_revision_folders_on_destination(name) or []
            except Exception:
                revs_d = []
            _add('制作部修改目录',
                 [_item(r.get('name') or '修改目录', r.get('path')) for r in revs_d])
            _add('组内NAS 成片目录', [_item(_os.path.basename(d), d) for d in outs])
            _add('组内NAS 项目根', [_item('项目根', gp)])

        elif status and '审' in status:
            # 审核中 / 二审中 / 三审中……：审的是成片，另外会用到分秒帧
            _add('组内NAS 成片目录', [_item(_os.path.basename(d), d) for d in outs])
            _add('制作部成片目录', [_item(_os.path.basename(d), d) for d in outs_prod])
            _add('制作部项目根', [_item('制作部项目根', pp)])
            _add('组内NAS 项目根', [_item('项目根', gp)])

        elif status in ('剪辑中', '分集中'):
            _add('制作部项目根', [_item('制作部项目根', pp)])
            _add('制作部成片目录', [_item(_os.path.basename(d), d) for d in outs_prod])
            _add('组内NAS 成片目录', [_item(_os.path.basename(d), d) for d in outs])
            _add('组内NAS 项目根', [_item('项目根', gp)])

        elif status == '已完成':
            _add('组内NAS 交付目录', [_item(deliv_name or '000交付', group_deliv)])
            _add('制作部交付目录', [_item(deliv_name or '000交付', prod_deliv)])
            _add('组内NAS 项目根', [_item('项目根', gp)])

        elif status in ('待质检', '质检中'):
            _add('组内NAS 成片目录', [_item(_os.path.basename(d), d) for d in outs])
            _add('组内NAS 交付目录', [_item(deliv_name or '000交付', group_deliv)])
            _add('组内NAS 项目根', [_item('项目根', gp)])

        else:
            # 未设置状态等：给最基础的几个入口
            _add('组内NAS 项目根', [_item('项目根', gp)])
            _add('制作部项目根', [_item('制作部项目根', pp)])

        if not sections:
            return jsonify(ok=True, status=status, sections=[],
                           msg='该项目没有可用的目录记录')

        return jsonify(ok=True, status=status, sections=sections)

    # ============================================================
    # 分集导出到 Excel 模板（从独立分集程序搬过来）
    # ============================================================
    @app.route('/api/fenji/templates', methods=['GET'])
    def fenji_list_templates():
        names = _list_templates(_TEMPLATE_DIR)
        return jsonify(ok=True, templates=names, dir=_TEMPLATE_DIR)

    @app.route('/api/fenji/upload_template', methods=['POST'])
    def fenji_upload_template():
        _os.makedirs(_TEMPLATE_DIR, exist_ok=True)
        if 'file' not in request.files:
            return jsonify(ok=False, msg='无文件'), 400
        f = request.files['file']
        if not f.filename:
            return jsonify(ok=False, msg='文件名为空'), 400
        safe_name = _os.path.basename(f.filename)  # 防路径穿越
        save_path = _os.path.join(_TEMPLATE_DIR, safe_name)
        f.save(save_path)
        size = _os.path.getsize(save_path)
        return jsonify(ok=True, name=safe_name, size=size, dir=_TEMPLATE_DIR)

    # ============ Excel 分集表同步到项目 ============
    @app.route('/api/fenji/sync_from_excel', methods=['POST'])
    def fenji_sync_from_excel():
        """解析用户上传的分集 Excel（项目名 + 每行'剪辑师：集数范围'），
        把每个项目的分集 plan 同步到数据库 episode_plan，供工作量统计。"""
        import openpyxl
        if 'file' not in request.files:
            return jsonify(ok=False, msg='无文件'), 400
        f = request.files['file']
        if not f.filename:
            return jsonify(ok=False, msg='文件名为空'), 400

        projects_plan = {}   # 项目名 -> {集号: 剪辑师}
        try:
            wb = openpyxl.load_workbook(_io.BytesIO(f.read()), data_only=True)
            ws = wb.active if wb.sheetnames else None
            if ws is None:
                return jsonify(ok=False, msg='Excel 无工作表'), 400

            cur_project = None
            for row in ws.iter_rows(min_row=1, values_only=True):
                if not row or not any(row):
                    continue
                proj_name = str(row[0] or '').strip() if row[0] else ''
                assign_str = str(row[2] or '').strip() if len(row) > 2 else ''
                if proj_name in ('项目', '项目名称', '项目名') and not _re.search(r'\d', assign_str):
                    continue
                if proj_name:
                    cur_project = proj_name
                    projects_plan.setdefault(cur_project, {})
                elif not cur_project:
                    continue
                if assign_str and cur_project:
                    from fenji_parser import add_checked_range
                    parts = _re.split('[:：]', assign_str, maxsplit=1)
                    if len(parts) == 2:
                        try:
                            add_checked_range(projects_plan[cur_project], *parts)
                        except ValueError as conflict:
                            return jsonify(ok=False, msg=f'{cur_project} 未导入，{conflict}'), 400
        except Exception as e:
            return jsonify(ok=False, msg='Excel 解析失败: ' + str(e)), 400

        if not projects_plan:
            return jsonify(ok=False, msg='未解析到任何分集数据'), 400

        # 双向同步：是否应用"Excel 里删掉的行"到工作台（精确同步）。
        # 默认 False（向后兼容：只追加合并，不删除）；传 true 时做整体差异同步。
        # 通过 body/form 参数 apply_removals 控制，避免误删累积目标文件里其他来源的集号。
        form_apply = request.form.get('apply_removals') if hasattr(request, 'form') else None
        apply_removals = (form_apply or '').strip().lower() in ('1', 'true', 'yes', 'on')

        synced, skipped = [], []
        diff_summary = {'added': 0, 'modified': 0, 'removed': 0}
        diff_detail = []   # 每个项目：{name, added_n, modified_n, removed_n, removed_eps:[...]}
        for name, plan in projects_plan.items():
            if not plan:
                skipped.append({'name': name, 'episodes': 0, 'reason': '无分集数据'})
                continue
            proj = db.get_project(name)
            if not proj:
                all_proj = db.get_all_projects()
                match = None
                for ap in all_proj:
                    an = ap.get('name') or ''
                    if an == name or an.startswith(name[:15]) or name.startswith(an[:15]):
                        match = ap
                        break
                proj = match
            if not proj:
                skipped.append({'name': name, 'episodes': len(plan), 'reason': '未找到对应项目'})
                continue

            existing = db.get_episode_plan(proj['name'])
            # 计算差异（用于反馈 + 精确同步）
            added = {k: v for k, v in plan.items() if existing.get(k) != v}
            removed_eps = [k for k in existing if k not in plan] if apply_removals else []
            # added 里再细分：新增 vs 修改
            add_new = {k for k in added if k not in existing}
            add_mod = {k for k in added if k in existing}
            diff_summary['added'] += len(add_new)
            diff_summary['modified'] += len(add_mod)
            diff_summary['removed'] += len(removed_eps)
            diff_detail.append({
                'name': proj['name'],
                'added': len(add_new), 'modified': len(add_mod), 'removed': len(removed_eps),
                'removed_eps': removed_eps,
            })

            if apply_removals:
                # 精确同步：以 Excel 为准整体替换该项目分集
                existing = dict(plan)
            else:
                # 默认：追加合并（Excel 里的值覆盖同名集号，但保留工作台里 Excel 没覆盖的）
                existing.update(plan)
            db.set_episode_plan(proj['name'], existing)
            total = int(proj.get('total_episodes') or 0)
            if total < len(existing):
                db.set_episodes(proj['name'], len(existing), len(existing))
            synced.append({'name': proj['name'], 'episodes': len(plan)})

        _added, _mod, _removed = diff_summary['added'], diff_summary['modified'], diff_summary['removed']
        _msg = '同步完成: {} 个项目，{} 集'.format(len(synced), sum(s['episodes'] for s in synced))
        if _added or _mod or _removed:
            _msg += '（新增 {} 集，修改 {} 集'.format(_added, _mod)
            if _removed:
                _msg += '，删除 {} 集'.format(_removed)
            _msg += '）'
        return jsonify({
            'ok': True,
            'message': _msg,
            'synced': synced,
            'skipped': skipped,
            'diff_summary': diff_summary,
            'diff_detail': diff_detail,
            'apply_removals': apply_removals,
        })

    # ============ 从权威目标文件重建各项目分集工作量 ============
    @app.route('/api/fenji/sync_episode_plan', methods=['POST'])
    def fenji_sync_episode_plan():
        """以当前分集数据(episode_plan)为准，重建/统一各项目工作量统计。
        统计口径始终以分集数据为准：从每个项目的 episode_plan 聚合每人集数，
        写入 editor_workload（供统计使用），不读取目标 Excel、不覆盖分集数据。
        返回 {ok, synced, total_projects, total_episodes}
        """
        try:
            from features import sync_workload_from_episode_plan
            res = sync_workload_from_episode_plan(db)
            return jsonify(ok=True, mode='分集数据', **res)
        except Exception as e:
            import traceback; traceback.print_exc()
            return jsonify(ok=False, msg='同步失败: ' + str(e)), 500

    # ============ 用户设置持久化（模板选择/目标文件路径等） ============
    @app.route('/api/settings', methods=['GET'])
    def api_get_settings():
        """读取全部用户设置（模板选择、目标文件路径等），重开软件自动恢复。"""
        return jsonify(ok=True, settings=db.get_all_settings())

    @app.route('/api/settings', methods=['PUT'])
    def api_set_settings():
        """批量保存用户设置。body: { key: value, ... }"""
        data = request.get_json(silent=True) or {}
        saved = {}
        for k, v in data.items():
            if k.startswith("delivery-layout/"):
                continue
            db.set_setting(k, v)
            saved[k] = v
        return jsonify(ok=True, saved=saved)

    # ============ 「我参与的项目」（供 CEP 插件标记/筛选） ============
    @app.route('/api/my/projects', methods=['GET'])
    def api_my_projects():
        """返回「我参与」的项目及其集数。

        「我」= 设置里的 my_editor_name；参与 = 该项目 episode_plan 里有我。
        返回 { ok, editor, mine: { 项目名: {eps: N, total: M} } }
        这是个轻量端点（不返回大字段），给插件做标记与筛选用。
        """
        try:
            me = (db.get_setting('my_editor_name', '') or '').strip()
            if not me:
                return jsonify(ok=True, editor='', mine={})
            mine = {}
            for p in db.get_all_projects():
                name = p.get('name') or ''
                if not name:
                    continue
                raw = p.get('episode_plan') or ''
                if not raw or raw == '{}':
                    continue
                try:
                    plan = _j.loads(raw) if isinstance(raw, str) else (raw or {})
                except Exception:
                    continue
                if not isinstance(plan, dict):
                    continue
                mine_eps = sorted(int(k) for k, v in plan.items()
                                  if str(v).strip() == me and str(k).strip().isdigit())
                if mine_eps:
                    mine[name] = {'eps': len(mine_eps), 'total': len(plan),
                                  'list': mine_eps}
            return jsonify(ok=True, editor=me, mine=mine)
        except Exception as e:
            return jsonify(ok=False, msg=str(e)), 500

    # ============ 分集人员模板（勾选人员保存为模板） ============
    @app.route('/api/fenji/person_templates', methods=['GET'])
    def fenji_list_person_templates():
        """列出已保存的人员模板。存储为 JSON: {"模板名": ["人员1", "人员2", ...]}"""
        raw = db.get_setting('fenji_person_templates', '{}')
        try:
            tpls = _j.loads(raw) if isinstance(raw, str) and raw.strip() else {}
        except Exception:
            tpls = {}
        return jsonify(ok=True, templates=tpls)

    @app.route('/api/fenji/person_templates', methods=['POST'])
    def fenji_save_person_template():
        """保存人员模板。body: { name: "模板名", persons: ["A","B",...] }"""
        data = request.get_json(silent=True) or {}
        name = (data.get('name') or '').strip()
        persons = data.get('persons') or []
        if not name or not isinstance(persons, list) or not persons:
            return jsonify(ok=False, msg='模板名或人员列表不能为空'), 400
        raw = db.get_setting('fenji_person_templates', '{}')
        try:
            tpls = _j.loads(raw) if isinstance(raw, str) and raw.strip() else {}
        except Exception:
            tpls = {}
        tpls[name] = [str(p).strip() for p in persons if str(p).strip()]
        db.set_setting('fenji_person_templates', _j.dumps(tpls, ensure_ascii=False))
        return jsonify(ok=True, templates=tpls)

    @app.route('/api/fenji/person_templates', methods=['DELETE'])
    def fenji_delete_person_template():
        """删除人员模板。body: { name: "模板名" }"""
        data = request.get_json(silent=True) or {}
        name = (data.get('name') or '').strip()
        raw = db.get_setting('fenji_person_templates', '{}')
        try:
            tpls = _j.loads(raw) if isinstance(raw, str) and raw.strip() else {}
        except Exception:
            tpls = {}
        if name in tpls:
            del tpls[name]
            db.set_setting('fenji_person_templates', _j.dumps(tpls, ensure_ascii=False))
        return jsonify(ok=True, templates=tpls)

    # ============ 目标文件上传（选择本地 Excel 作为累积目标） ============
    _TARGET_DIR = _os.path.join(_DATA_DIR, 'fenji_targets')

    @app.route('/api/fenji/targets', methods=['GET'])
    def fenji_list_targets():
        """列出已上传的目标文件（累积汇总 Excel）。"""
        try:
            names = []
            if _os.path.isdir(_TARGET_DIR):
                for fn in sorted(_os.listdir(_TARGET_DIR)):
                    if fn.endswith(('.xlsx', '.xls', '.xlsm')):
                        names.append(fn)
            return jsonify(ok=True, targets=names, dir=_TARGET_DIR)
        except Exception as e:
            return jsonify(ok=False, msg=str(e)), 500

    @app.route('/api/fenji/upload_target', methods=['POST'])
    def fenji_upload_target():
        """上传一个本地 Excel 作为目标汇总文件，返回其服务端路径（供导出追加）。"""
        _os.makedirs(_TARGET_DIR, exist_ok=True)
        if 'file' not in request.files:
            return jsonify(ok=False, msg='无文件'), 400
        f = request.files['file']
        if not f.filename:
            return jsonify(ok=False, msg='文件名为空'), 400
        safe_name = _os.path.basename(f.filename)
        save_path = _os.path.join(_TARGET_DIR, safe_name)
        f.save(save_path)
        return jsonify(ok=True, name=safe_name, path=save_path)

    @app.route('/api/fenji/targets', methods=['DELETE'])
    def fenji_delete_target():
        """删除已上传的目标文件。body: { name: "文件名" }"""
        data = request.get_json(silent=True) or {}
        name = (data.get('name') or '').strip()
        safe = _os.path.basename(name)
        p = _os.path.join(_TARGET_DIR, safe)
        if _os.path.isfile(p):
            try:
                _os.remove(p)
            except Exception:
                pass
        return jsonify(ok=True)

    @app.route('/api/fenji/export_excel', methods=['POST'])
    def fenji_export_excel():
        """
        前端传 JSON:
        {
          template_b64: "...",        // 二选一：base64 编码的模板内容
          template_name: "xxx.xlsx",  // 二选一：已上传到服务端的模板文件名
          originalTemplateName: "xxx.xlsx",  // 备份时用的原始文件名
          projectName: "溯回时光见旧人",
          path: "O:\\...\\溯回时光见旧人",
          timeText: "8.15下午18点交",
          statusText: "已分集",
          assign: [{"person": "张三", "range": "1-25"}, ...]
        }
        返回: {ok, file_b64, fileName, backup: {name, saved}}
        """
        body = request.get_json(silent=True) or {}
        assign = body.get('assign') or []
        if not assign:
            return jsonify(ok=False, msg='assign 为空'), 400

        from fenji_parser import add_checked_range, check_total
        try:
            if not isinstance(assign, list) or not all(isinstance(row, dict) for row in assign):
                raise ValueError('分集格式有误')
            seen = {}
            project = None
            if "expected_scope" in body:
                name = body.get("projectName")
                if not isinstance(name, str) or not name:
                    raise ValueError("缺少项目名称")
                project = db.get_project(name)
                _, total = _assignment_limits(project, body)
            else:
                total = check_total(body.get("total_episodes"))
            for row in assign:
                row['range'] = add_checked_range(seen, row.get('person'), row.get('range'), total)
        except ValueError as e:
            return jsonify(ok=False, msg=str(e)), 400
        except LookupError as e:
            return jsonify(ok=False, msg=str(e)), 409

        # 1. 获取基准 bytes
        target_path = (body.get('target_path') or '').strip()
        use_target = bool(target_path)
        # 安全加固：target_path 只允许 Excel 文件，且必须落在 fenji_targets 或已配置的目标目录内，
        # 防止被用于任意写盘（任意路径写文件风险）。
        if use_target:
            _ext = _os.path.splitext(target_path)[1].lower()
            if _ext not in ('.xlsx', '.xlsm', '.xls'):
                return jsonify(ok=False, msg='目标文件必须为 Excel (.xlsx/.xlsm/.xls)'), 400
            _abs_tgt = _os.path.abspath(target_path)
            _allowed_dirs = []
            try:
                _s = db.get_all_settings() or {}
                _fj_tp = (_s.get('fj_target_path') or '').strip()
                _fj_mp = (_s.get('fj_master_path') or '').strip()
                if _fj_tp: _allowed_dirs.append(_os.path.abspath(_os.path.dirname(_fj_tp)))
                if _fj_mp: _allowed_dirs.append(_os.path.abspath(_os.path.dirname(_fj_mp)))
            except Exception:
                pass
            _allowed_dirs.append(_os.path.abspath(_TARGET_DIR))
            _in_allowed = any(_abs_tgt.startswith(d + _os.sep) or _abs_tgt == d
                              for d in _allowed_dirs if d)
            if not _in_allowed:
                # 不在白名单目录内：拒绝，避免任意路径写盘
                return jsonify(ok=False, msg='目标文件需位于分集目标目录内'), 400
        tpl_bytes = None
        original_name = (body.get('originalTemplateName')
                         or body.get('template_name')
                         or '模板.xlsx')

        tpl_b64 = body.get('template_b64') or body.get('template')
        if tpl_b64:
            try:
                tpl_bytes = _b64.b64decode(tpl_b64)
            except Exception as e:
                return jsonify(ok=False, msg=f'template_b64 解码失败: {e}'), 400
        else:
            tpl_name = body.get('template_name') or ''
            if not tpl_name:
                return jsonify(ok=False, msg='必须提供 template_b64 或 template_name'), 400
            safe = _os.path.basename(tpl_name)
            tpl_path = _os.path.join(_TEMPLATE_DIR, safe)
            if not _os.path.isfile(tpl_path):
                return jsonify(ok=False, msg=f'模板文件不存在: {safe}'), 404
            with open(tpl_path, 'rb') as f:
                tpl_bytes = f.read()

        # 1.5 关键改进: 如果指定了 target_path 且目标文件已存在, 从目标文件读取 (它是累积源)
        #     只有目标文件不存在时才用干净模板启动
        actually_read_from = 'template'
        if use_target:
            if _os.path.isfile(target_path):
                try:
                    with open(target_path, 'rb') as f:
                        tpl_bytes = f.read()
                    actually_read_from = 'target'
                    _logger.info('从目标文件读取 (已有数据): %s', target_path)
                except Exception as e:
                    return jsonify(ok=False, msg=f'读取目标文件失败，已停止写入。{e}'), 409
            else:
                _logger.info('目标文件不存在, 从模板启动: %s', target_path)

        # 2. 备份 (备份的是实际读取的那个)
        backup_name, backup_path = '', ''
        try:
            backup_name, backup_path = backup_template(tpl_bytes, original_name, _BACKUP_DIR)
        except Exception as e:
            _logger.warning('备份模板失败: %s', e)

        # 2.5 国内标记传导：项目标记了 is_domestic 但名字不含「国内」，写表时追加（国内）
        _proj_name = (body.get('projectName') or '').strip()
        _proj_path = (body.get('path') or '').strip()
        try:
            _p = db.get_project(_proj_name)
            if _p and int(_p.get("is_domestic") or 0) == 1:
                if '国内' not in _proj_name and '国内' not in _proj_path:
                    # 在项目名尾部追加（国内），让提成工具 project_type_for 正确判为 AI真人
                    if '（' not in _proj_name and '(' not in _proj_name:
                        _proj_name = _proj_name + '（国内）'
                    _proj_path = _proj_path + '（国内）'
        except Exception:
            pass

        # 3. 生成结果：有目标文件时用 upsert（同名项目原地更新，否则追加到末尾）
        updated = False
        try:
            if use_target:
                new_bytes, updated = export_upsert(
                    tpl_bytes,
                    project_name=_proj_name,
                    path=_proj_path,
                    assign_list=assign,
                    time_text=body.get('timeText', ''),
                    status_text=body.get('statusText', '已分集'),
                )
            else:
                new_bytes = export_from_template(
                    tpl_bytes,
                    project_name=_proj_name,
                    path=_proj_path,
                    assign_list=assign,
                    time_text=body.get('timeText', ''),
                    status_text=body.get('statusText', '已分集'),
                )
        except Exception as e:
            _logger.exception('export_excel 失败')
            return jsonify(ok=False, msg=f'导出失败: {e}'), 500

        # 4. 写回策略:
        #    - 有 target_path: 只写目标文件, 不动模板 (模板保持干净, 目标才是累积源)
        #    - 没 target_path: 写回模板 (累积效果, 兼容"导出预览"里也保留旧数据)
        actually_saved = ''
        if use_target:
            if project is not None:
                # 生成工作簿耗时较长，写目标前再次核对生成所依据的分集。
                latest = db.get_project(project["name"]) or {}
                if any(latest.get(k) != project[k] for k in
                       ("id", "episode_plan", "total_episodes", "leader_partial_episodes")):
                    return jsonify(ok=False, msg="项目或分集已变化，请重新读取后再追加"), 409
            try:
                safe_tgt = _os.path.abspath(target_path)
                _os.makedirs(_os.path.dirname(safe_tgt), exist_ok=True)
                # 写前占用检测：若目标文件已存在且正被 Excel/WPS 锁定，
                # 预先给出明确提示，避免静默覆盖或 write 时才抛晦涩的 PermissionError
                if _os.path.isfile(safe_tgt):
                    try:
                        _probe = open(safe_tgt, 'r+b')
                        _probe.close()
                    except PermissionError:
                        return jsonify(
                            ok=False,
                            msg=f'目标文件正被占用，无法写入：{safe_tgt}\n（可能原因：目标表格正被 Excel/WPS 打开，请关闭后重试）',
                        ), 409
                _replace_workbook(safe_tgt, new_bytes, tpl_bytes if actually_read_from == 'target' else None)
                actually_saved = safe_tgt
                _logger.info('✅ 已追加到目标: %s (读取源=%s)', safe_tgt, actually_read_from)
            except Exception as e:
                _logger.exception('写目标文件失败')
                hint = ''
                # 常见原因：目标 Excel 正被 Excel/WPS 打开占用（PermissionError）
                if isinstance(e, PermissionError):
                    hint = '（可能原因：目标表格正被 Excel 打开，请关闭后重试）'
                return jsonify(ok=False, msg=f'保存目标文件失败: {e}{hint}'), 500
            # 自动同步：写入目标后，自动从表格读取胶片日期更新项目交付日期（不阻塞响应）
            try:
                import threading as _th
                import features as _feat
                _th.Thread(
                    target=_auto_sync_delivery_dates,
                    args=(safe_tgt,),
                    daemon=True,
                ).start()
            except Exception as e:
                _logger.warning('自动同步交付日期失败: %s', e)
        else:
            # 只在没有 target_path 时才写回模板 (保持旧行为兼容)
            if tpl_name and not tpl_b64:
                try:
                    _replace_workbook(tpl_path, new_bytes, tpl_bytes)
                    _logger.info('已写回模板 %s (大小 %d 字节)', tpl_name, len(new_bytes))
                except Exception as e:
                    _logger.warning('写回模板失败: %s', e)

        # 5. 自动打开 Excel
        open_excel = bool(body.get('open_excel'))
        if open_excel and actually_saved:
            try:
                import subprocess
                subprocess.Popen(['start', '', actually_saved], shell=True)
                _logger.info('已用 Excel 打开 %s', actually_saved)
            except Exception as e:
                _logger.warning('打开 Excel 失败: %s', e)

        out_name = _re.sub(r'\.[^.]+$', '', original_name) + '_已分集.xlsx'
        resp = {
            'ok': True,
            'updated': updated,
            'file_b64': _b64.b64encode(new_bytes).decode('ascii'),
            'fileName': out_name,
            'backup': {'name': backup_name, 'saved': backup_path},
        }
        if actually_saved:
            resp['target_saved'] = actually_saved
        return jsonify(resp)

    @app.route('/api/fenji/save_to_folder', methods=['POST'])
    def fenji_save_to_folder():
        """把已生成的 Excel 文件保存到指定文件夹。"""
        body = request.get_json(silent=True) or {}
        folder = (body.get('folder') or '').strip()
        file_b64 = body.get('fileB64') or body.get('file_b64') or ''
        fname = body.get('fileName') or '分集结果.xlsx'
        open_excel = bool(body.get('open'))

        if not folder:
            return jsonify(ok=False, msg='未指定文件夹'), 400
        if not file_b64:
            return jsonify(ok=False, msg='无文件内容'), 400
        if not _os.path.isdir(folder):
            return jsonify(ok=False, msg=f'文件夹不存在: {folder}'), 400

        # 安全加固：仅允许写入 Excel 文件，且禁止直接写入系统/软件关键目录
        safe_fname = _os.path.basename(fname or '')
        if _os.path.splitext(safe_fname)[1].lower() not in ('.xlsx', '.xlsm', '.xls'):
            return jsonify(ok=False, msg='仅允许保存 Excel (.xlsx/.xlsm/.xls)'), 400
        _abs_dir = _os.path.normpath(_os.path.abspath(folder))
        _app_root = _os.path.normpath(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
        _forbidden = {_os.path.normpath(_os.path.abspath(_os.environ.get('SystemRoot', r'C:\Windows'))),
                      _app_root}
        if _abs_dir in _forbidden:
            return jsonify(ok=False, msg='不允许直接保存到系统或软件根目录'), 400

        try:
            file_bytes = _b64.b64decode(file_b64)
        except Exception as e:
            return jsonify(ok=False, msg=f'base64 解码失败: {e}'), 400

        safe_fname = _os.path.basename(fname)
        save_path = _os.path.join(folder, safe_fname)
        with open(save_path, 'wb') as f:
            f.write(file_bytes)

        if open_excel:
            try:
                import subprocess
                subprocess.Popen(['start', save_path], shell=True)
            except Exception:
                pass
        return jsonify(ok=True, saved=save_path)

