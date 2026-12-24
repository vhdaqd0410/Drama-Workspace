"""按个人卡片口径生成临时名单。筛选不写入项目、补录或绩效数据。"""
from hashlib import sha256
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import re
import time

from flask import jsonify, request, send_file

from commission_service import compute_person_cards

_ROLES = {"剪辑组长": "组长", "一卡剪辑": "卡前", "二卡剪辑": "卡后"}
_TYPES = {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          "png": "image/png"}


def build_summary(db, month, excluded=None, include_leader=False):
    """同一项目按完整名称跨人员排除。普通项目与同名补录分开，补录不伪造集号。"""
    if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", month):
        raise ValueError("请选择有效月份")
    if excluded is not None and (not isinstance(excluded, list) or not all(isinstance(k, str) for k in excluded)):
        raise ValueError("请重新选择排除的项目")
    if not isinstance(include_leader, bool):
        raise ValueError("组长选项无效")
    # 空列表表示用户主动「全部计入」。未传清单才使用默认值。
    source = [p for p in db.get_all_projects() if (p.get("project_month") or "").strip() == month]
    states = {p["name"]: (p.get("custom_status") or "").strip() for p in source}
    cards = compute_person_cards(db, year=month[:4], month=month, projects=source)["cards"]
    skip = set(excluded or [])
    buckets = {label: [] for label in _ROLES.values()}
    projects = {}
    total = removed = 0
    for card in cards:
        role = _ROLES[card["role"]]
        include = role != "组长" or include_leader
        count = 0
        for row in card["details"]:
            custom = bool(row.get("is_custom"))
            name = row["project"]
            key = ("custom:" if custom else "project:") + name
            status = "自定义" if custom else states.get(name, "")
            if excluded is None and status == "剪辑中":
                skip.add(key)
            item = projects.setdefault(key, dict(key=key, name=name, custom=custom, status=status, episodes=0))
            if not include:
                continue
            n = row["count"] if custom else len(row["episodes"])
            item["episodes"] += n
            if key in skip:
                removed += n
            else:
                count += n
        if count:
            buckets[role].append(dict(name=card["name"], role=role, episodes=count))
            total += count
    if skip.difference(projects):
        raise ValueError("项目清单已变化，请重新打开导出窗口")
    groups = []
    for role, rows in buckets.items():
        if rows:
            rows.sort(key=lambda r: (-r["episodes"], r["name"]))
            groups.append(dict(label=role, rows=rows))
    text = "\n\n".join(g["label"] + "\n" + "\n".join(
        f'{r["name"]}-{r["episodes"]}' for r in g["rows"]) for g in groups)
    project_list = sorted(projects.values(), key=lambda p: (p["status"] != "剪辑中", not p["custom"], p["name"]))
    result = dict(month=month, groups=groups, projects=project_list, excluded=sorted(skip), total=total, removed=removed,
                  people=sum(len(g["rows"]) for g in groups), text=text)
    # 生成文件前重新核对工作量。排除项和统计以用户最后一次看到的预览为准。
    snapshot = json.dumps([result, sorted(skip), include_leader], ensure_ascii=False, sort_keys=True)
    result["version"] = sha256(snapshot.encode()).hexdigest()
    return result


def _save_desktop(filename, content):
    """仅接收本模块生成的文件名，绝不替换用户的同名文件。"""
    path = Path.home() / "Desktop" / filename
    for i in range(1, 1001):
        dest = path if i == 1 else path.with_name(f"{path.stem} ({i}){path.suffix}")
        try:
            file = dest.open("xb")
        except FileExistsError:
            continue
        try:
            with file:
                file.write(content)
        except OSError:
            dest.unlink(missing_ok=True)
            raise
        return dest
    raise OSError("同名导出文件过多，请先整理桌面")


def _put_image(clipboard, owner, png, dib):
    """同时提供标准位图和 PNG。仅在打开时短暂重试，不重复清空剪贴板。"""
    for attempt in range(5):
        try:
            clipboard.OpenClipboard(owner)
            break
        except Exception:
            if attempt == 4:
                raise
            time.sleep(0.05)
    try:
        clipboard.EmptyClipboard()
        clipboard.SetClipboardData(clipboard.CF_DIB, dib)
        try:
            clipboard.SetClipboardData(clipboard.RegisterClipboardFormat("PNG"), png)
        except Exception:
            # 已提供通用位图，额外的 PNG 格式不影响粘贴。
            logging.getLogger(__name__).debug("剪贴板仅写入位图", exc_info=True)
    finally:
        clipboard.CloseClipboard()


def _copy_png(png):
    """仅写入程序本次生成的图片，不接受来自请求的文件路径。"""
    import win32clipboard
    import win32con
    import win32gui
    from PIL import Image

    # 在占用剪贴板前完成全部转换。CF_DIB 不含 BMP 的 14 字节文件头。
    with Image.open(BytesIO(png)) as image, BytesIO() as bmp:
        image.convert("RGB").save(bmp, format="BMP")
        dib = bmp.getvalue()[14:]
    # 导出由后台线程执行，创建本线程的消息窗口作为剪贴板所有者。
    owner = win32gui.CreateWindowEx(0, "STATIC", "", 0, 0, 0, 0, 0, win32con.HWND_MESSAGE, 0, 0, None)
    try:
        _put_image(win32clipboard, owner, png, dib)
    finally:
        win32gui.DestroyWindow(owner)


def register_person_export(app, db):
    @app.post("/api/commission/person_cards/export")
    def person_cards_export():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(ok=False, message="导出参数无效"), 400
        fmt = body.get("format", "preview")
        if fmt not in ("preview", "png", "xlsx"):
            return jsonify(ok=False, message="导出格式无效"), 400
        try:
            result = build_summary(db, body.get("month"), body.get("excluded"),
                                   body.get("include_leader", False))
        except ValueError as exc:
            return jsonify(ok=False, message=str(exc)), 400
        if fmt == "preview":
            return jsonify(ok=True, **result)
        if not result["people"]:
            return jsonify(ok=False, message="没有可导出的集数，请调整排除范围"), 400
        if body.get("version") != result["version"]:
            return jsonify(ok=False, message="分集或补录已变化，请核对最新预览后重新导出"), 409
        desktop = body.get("desktop") is True
        if desktop and (os.environ.get("DRAMA_DESKTOP") != "1" or
                        request.remote_addr not in ("127.0.0.1", "::1")):
            return jsonify(ok=False, message="请在本机桌面版中保存，或使用浏览器下载"), 403
        try:
            from person_sheet import render_sheet
            data = render_sheet(result["month"], result["groups"], fmt)
            filename = f'个人集数明细-{result["month"]}.{fmt}'
            if desktop:
                path = _save_desktop(filename, data)
                copied = False
                if fmt == "png":
                    try:
                        _copy_png(data)
                        copied = True
                    except Exception:
                        app.logger.warning("个人集数图片已保存，写入剪贴板失败", exc_info=True)
                return jsonify(ok=True, path=str(path), filename=path.name, copied=copied)
            response = send_file(BytesIO(data), mimetype=_TYPES[fmt], as_attachment=True,
                                 download_name=filename, conditional=False)
            response.headers["Cache-Control"] = "no-store"
            return response
        except Exception as exc:
            app.logger.exception("个人集数明细导出失败")
            return jsonify(ok=False, message="导出失败，请检查保存位置及权限。" + str(exc)), 500
