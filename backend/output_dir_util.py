# -*- coding: utf-8 -*-
"""成片/交付目录名的统一解析工具。

此前成片输出目录名（01上映单集版）的解析逻辑在 sync.py(SyncMixin) 与 watcher.py(Watcher)
各有一份拷贝，且新增"项目级 output_dir_name 覆盖"后需两处同步修改，容易漂移。
本模块作为唯一事实来源，两个 Mixin / Watcher 均改为调用这里的函数。

优先级（成片输出目录名）：
    1. 项目级 projects.output_dir_name（成片详情里单独指定）
    2. special_projects[项目].output_dir_name
    3. 全局 config.output_dir_name（默认 01上映单集版）

交付目录名（delivery_folder）：
    1. 项目级 projects.delivery_folder（交付目录项目级覆盖，空 = 用全局）
    2. 部门模板 delivery_templates（按部门关键词匹配，决定模板源与文件夹名）
    3. 全局 config.delivery_folder

关于「沿用已有」：
    不同部门用了不同模板后，同一项目可能同时存在「000交付」和「二部_交片」两套目录。
    为避免错乱，解析时先看项目下已存在哪个候选目录，存在就沿用，
    只在都没有时才按部门模板新建。
"""
import hashlib
import json
import os
import re
import stat
from pathlib import PureWindowsPath

DEFAULT_DELIVERY_NAME = "000交付"


# 只认通用的外挂字幕目录。语种、硬字幕视频和其他指定版本独立交付。
_SUBTITLE_ALIAS = re.compile(r"(?:\d+[\s.．、_-]*)?(?P<kind>字幕(?:文件)?|srt|subtitles?)", re.I)
_FOLDER_METADATA = {"desktop.ini", "thumbs.db", ".ds_store"}


def is_subtitle_folder(name):
    return bool(_SUBTITLE_ALIAS.fullmatch(name.strip()))


def is_screenshot_folder(name):
    return any(key in name.lower() for key in ("截图", "screenshot", "thumbnail", "thumb"))


def empty_subtitle_aliases(root, names):
    """仅返回可忽略的同级空占位。两边均空时沿用模板的字幕文件夹，仍核对一份。"""
    candidates = {n for n in names if is_subtitle_folder(n)}
    if len(candidates) < 2:
        return set()
    empty, found_srt, named = set(), False, False
    for name in candidates:
        try:
            folder = os.path.join(root, name)
            st = os.stat(folder, follow_symlinks=False)
            if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                continue
            with os.scandir(folder) as entries:
                occupied = False
                for entry in entries:
                    if entry.name.casefold() in _FOLDER_METADATA and entry.is_file(follow_symlinks=False):
                        continue
                    occupied = True
                    if found_srt:
                        break
                    if (entry.name.lower().endswith(".srt") and entry.is_file(follow_symlinks=False)
                            and entry.stat(follow_symlinks=False).st_size > 0):
                        found_srt = True
                        break
                if not occupied:
                    empty.add(name)
                if _SUBTITLE_ALIAS.fullmatch(name.strip()).group("kind").casefold() != "srt":
                    named = True
        except OSError:
            # 不可读目录不能当成空目录，留给后续检查报告。
            continue
    if found_srt:
        return empty
    if named:
        return {n for n in empty if n.strip().casefold().endswith("srt")}
    return set()


def unique_subtitle_folder(root):
    """确定同级唯一的通用字幕目录。有多份实际内容时不替用户选择。"""
    with os.scandir(root) as entries:
        names = {e.name for e in entries if is_subtitle_folder(e.name)
                 and e.is_dir(follow_symlinks=False)
                 and not getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0) & 0x400}
    active = names - empty_subtitle_aliases(root, names)
    return next(iter(active)) if len(active) == 1 else None


def _folder_name_of(path):
    """从路径取文件夹名；空路径返回空。"""
    p = str(path or "").strip().rstrip("\\/")
    return os.path.basename(p) if p else ""


def delivery_name(value, label="目录名"):
    """只接受一个 Windows 目录名，不允许路径、驱动器、设备别名或隐藏目录。"""
    if (not isinstance(value, str) or not value or value != value.strip() or value.startswith(".")
            or value.endswith(".") or len(value.encode("utf-16-le")) > 510
            or re.search(r'[/\\:*?"<>|\x00-\x1f]', value) or PureWindowsPath(value).is_reserved()):
        raise ValueError(f"{label}无效，请填写单层文件夹名")
    return value


def delivery_versions(raw):
    """短格式用字符串，设置页另存启用状态，关闭的版本可再次勾选。"""
    if not isinstance(raw, list) or not raw:
        raise ValueError("请至少添加一个交付版本")
    seen, result = set(), []
    for i, item in enumerate(raw, 1):
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict) or not isinstance(item.get("enabled", True), bool):
            raise ValueError(f"第 {i} 个版本格式无效")
        name = delivery_name(item.get("name"), f"第 {i} 个版本名称")
        if name.casefold() in seen:
            raise ValueError(f"版本名重复「{name}」")
        seen.add(name.casefold())
        result.append({"name": name, "enabled": item.get("enabled", True)})
    enabled = [item["name"] for item in result if item["enabled"]]
    if not enabled:
        raise ValueError("请至少勾选一个交付版本")
    if sum(is_subtitle_folder(n) for n in enabled) > 1:
        raise ValueError("字幕文件和 SRT 只需启用一个。如需分语种，请填写具体语种。")
    return result


def delivery_layout(name, versions):
    return {"folder_name": delivery_name(name, "交付根目录"), "versions": delivery_versions(versions)}


# 旧版随桌面两套模板使用的目录结构。只比较旧配置中的名称，不访问桌面。
DELIVERY_PRESETS = {
    "000交付": ("00成片", "1.有音乐无字幕版本", "2.无音乐无字幕无bgm", "3.无音乐有字幕",
                "4.字幕文件", "5.工程截图"),
    "000交付-二部": ("01上映单集版-有码版本", "02上映单集版-无码版本", "03有音乐有音效无字幕版本",
                     "04无音乐无音效无字幕版本", "05无音乐无音效有字幕版本", "06.字幕文件", "07.工程截图"),
}


def legacy_desktop_layout(source):
    path = PureWindowsPath(source)
    if path.parent.name.casefold() in ("desktop", "桌面") and path.name in DELIVERY_PRESETS:
        return delivery_layout(path.name, list(DELIVERY_PRESETS[path.name]))
    return {}


def normalize_delivery_templates(config):
    """按部门整理版本目录定义，兼容历史路径模板。

    新版列表用 departments、folder_name 和 versions。兼容两种旧写法：
      - 列表：[{departments: ["二部"], source: "D:\\二部_交片"}, ...]
      - 字典：{"二部": "D:\\二部_交片", "": "D:\\000交付"}   （空键 = 兜底）
    """
    if not isinstance(config, dict):
        return []
    raw = config.get("delivery_templates")
    items = []
    if isinstance(raw, list):
        for e in raw:
            if not isinstance(e, dict):
                continue
            src = str(e.get("source") or "").strip()
            depts = e.get("departments")
            if depts is None:
                depts = e.get("keywords")
            if isinstance(depts, str):
                depts = [depts]
            if not isinstance(depts, (list, tuple)):
                depts = []
            depts = [str(d).strip() for d in depts if str(d or "").strip()]
            if "versions" in e:
                layout = delivery_layout(e.get("folder_name"), e["versions"])
                items.append({"departments": depts, "source": src, **layout})
            elif src or depts:
                items.append({"departments": depts, "source": src, **legacy_desktop_layout(src)})
    elif isinstance(raw, dict):
        for k, v in raw.items():
            src = str(v or "").strip()
            key = str(k or "").strip()
            if src or key:
                items.append({"departments": [key] if key else [], "source": src, **legacy_desktop_layout(src)})
    if not items:
        src = str(config.get("delivery_folder") or "").strip()
        layout = legacy_desktop_layout(src) if src else {}
        if layout:
            items.append({"departments": [], "source": src, **layout})
    return items


def delivery_choice(item):
    """用当前目录定义标识一次选择，避免设置变动后套用同位置的其他模板。"""
    if "versions" not in item:
        return item.get("source", "")
    definition = [item["folder_name"], item["versions"], item["departments"]]
    return "tree:" + hashlib.sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest()[:24]


def pick_delivery_template(config, department):
    """按部门关键词选模板。第一个匹配的优先；无匹配时用无部门限制的兜底项。"""
    items = normalize_delivery_templates(config)
    dept = str(department or "")
    fallback = None
    for it in items:
        depts = it.get("departments") or []
        if not depts:
            if fallback is None:
                fallback = it
            continue
        if any(d in dept for d in depts):
            return it
    return fallback


def all_delivery_folder_names(config):
    """所有可能的交付目录名（全局名 + 各模板名），用于判断“已存在哪个”。"""
    names = []
    if isinstance(config, dict):
        g = _folder_name_of(config.get("delivery_folder"))
        if g:
            names.append(g)
    for it in normalize_delivery_templates(config):
        n = it.get("folder_name") or _folder_name_of(it.get("source"))
        if n:
            names.append(n)
    if DEFAULT_DELIVERY_NAME not in names:
        names.append(DEFAULT_DELIVERY_NAME)
    # 去重保序
    out = []
    for n in names:
        if n and n not in out:
            out.append(n)
    return out


def suggest_renamed_template(old_source):
    """配置的模板目录被改名/移走后，在同级目录里找名字相近的目录。

    场景：用户把 C:\\...\\二部_交片 改成了 C:\\...\\000交付-二部，
    配置里还指着旧名，只会在下一次「待交付」时报错。
    这里给一个候选项让她确认（不擅自替换，避免选错目录）。
    """
    import re as _re
    old_source = str(old_source or "").strip()
    if not old_source:
        return ""
    parent = os.path.dirname(old_source.rstrip("\\/"))
    if not parent or not os.path.isdir(parent):
        return ""
    old_name = os.path.basename(old_source.rstrip("\\/")).lower()
    if not old_name:
        return ""
    # 中文不会被 split 切开，按常见分隔符拆成可比较的片段
    toks = [t for t in _re.split(r"[-_\s.（）()]+", old_name) if len(t) >= 2]
    best, best_score = "", 0
    for e in os.listdir(parent):
        full = os.path.join(parent, e)
        if not os.path.isdir(full):
            continue
        el = e.lower()
        score = sum(1 for t in toks if t in el)
        # 必须有片段真正对上（如“二部”）；不能只靠“含交付”就乱猜，
        # 否则「六部_交片」会被错误地指到「000交付」。
        if score == 0:
            continue
        # 带「交付 / 交片」字样的更可能是模板，仅作同分时的加分
        if "交付" in el or "交片" in el:
            score += 1
        if score > best_score:
            best, best_score = full, score
    # 至少要有一个片段对得上，否则不乱猜
    return best if best_score >= 1 else ""


def resolve_delivery_template(db, config, project_name):
    """返回项目应使用的交付模板：{source: 模板源路径, folder_name: 项目内文件夹名}。

    优先级：项目级 delivery_folder > 部门模板 > 全局 delivery_folder。
    """
    proj = {}
    if project_name:
        try:
            proj = (db.get_project(project_name) if db else None) or {}
        except Exception:
            proj = {}

    # 1. 项目级覆盖：只覆盖文件夹名，模板源仍用全局交付模板
    custom = str(proj.get("delivery_folder") or "").strip()
    tpl = pick_delivery_template(config, proj.get("department"))
    if tpl and "versions" in tpl:
        return dict(tpl, folder_name=custom or tpl["folder_name"])
    if custom:
        g = str((config or {}).get("delivery_folder") or "").strip() if isinstance(config, dict) else ""
        return {"source": g, "folder_name": custom}

    # 2. 旧版部门模板
    if tpl and tpl.get("source"):
        name = _folder_name_of(tpl.get("source")) or DEFAULT_DELIVERY_NAME
        return {"source": tpl["source"], "folder_name": name}

    # 3. 全局
    g = str((config or {}).get("delivery_folder") or "").strip() if isinstance(config, dict) else ""
    return {"source": g, "folder_name": _folder_name_of(g) or DEFAULT_DELIVERY_NAME, **legacy_desktop_layout(g)}


def find_delivery_dir(base, config, preferred=""):
    """在项目根目录下找出实际存在的「交付目录」名（不包含完整路径）。

    为什么不能只认固定几个名字：
      历史命名很杂乱，同一个组里会出现 000交付 / 000交付-二部 / 二部_交片。
      硬编码候选名一旦对不上，交付预览与交付统计就会看不到任何文件。
    匹配优先级：
      1. 首选名（按部门模板算出的）精确存在；
      2. 其他已知候选名精确存在；
      3. 前缀宽容：目录名以候选名开头或反之（如“000交付-二部”）；
      4. 最后兼底：名字含“交付”且不像素材/工程/剧本目录。
    """
    base = str(base or "").strip()
    if not base or not os.path.isdir(base):
        return ""

    names = all_delivery_folder_names(config)
    pref = str(preferred or "").strip()

    # 1. 首选名
    if pref and os.path.isdir(os.path.join(base, pref)):
        return pref
    # 2. 候选名
    for n in names:
        if n and os.path.isdir(os.path.join(base, n)):
            return n

    try:
        entries = [x for x in os.listdir(base)
                   if os.path.isdir(os.path.join(base, x))]
    except OSError:
        return ""

    # 3. 前缀宽容
    for n in names:
        for e in entries:
            if e.startswith(n) or n.startswith(e):
                return e
    for n in ([pref] if pref else []):
        for e in entries:
            if e.startswith(n) or n.startswith(e):
                return e

    # 4. 兼底：含“交付”的非素材目录
    _SKIP = ("素材", "工程", "剧本", "音频", "人物条", "剪辑")
    for e in entries:
        if "交付" in e and not any(k in e for k in _SKIP):
            return e
    return ""


def resolve_delivery_folder_name(db, config, project_name):
    """返回项目实际生效的交付目录名，含「沿用已有」与宽容匹配。

    先按优先级算出候选名；再在项目根下找实际存在的交付目录（兼容历史命名）。
    """
    tpl = resolve_delivery_template(db, config, project_name)
    name = tpl.get("folder_name") or DEFAULT_DELIVERY_NAME

    try:
        proj = (db.get_project(project_name) if (db and project_name) else None) or {}
        gp = str(proj.get("group_path") or "").strip()
        if gp and os.path.isdir(gp):
            actual = find_delivery_dir(gp, config, preferred=name)
            if actual:
                return actual
    except Exception:
        pass

    return name


def get_output_dir_name(db, config, project_name):
    """返回项目实际生效的成片输出目录名（目录名，非路径）。"""
    # 1. 项目级
    if project_name:
        try:
            proj = db.get_project(project_name) if db else None
            if proj:
                custom = (proj.get("output_dir_name") or "").strip()
                if custom:
                    return custom
        except Exception:
            pass
    # 2. special_projects 配置
    special_projects = {}
    if isinstance(config, dict):
        special_projects = config.get("special_projects", {}) or {}
    sp = special_projects.get(project_name) if project_name else None
    if isinstance(sp, dict) and (sp.get("output_dir_name") or "").strip():
        return sp.get("output_dir_name").strip()
    # 3. 全局默认
    if isinstance(config, dict):
        g = (config.get("output_dir_name") or "").strip()
        if g:
            return g
    return "01上映单集版"


def get_delivery_folder_name(db, config, project_name):
    """返回项目实际生效的交付目录名（含部门模板与沿用已有）。"""
    try:
        return resolve_delivery_folder_name(db, config, project_name)
    except Exception:
        pass
    if project_name:
        try:
            proj = db.get_project(project_name) if db else None
            if proj:
                custom = (proj.get("delivery_folder") or "").strip()
                if custom:
                    return custom
        except Exception:
            pass
    g = ""
    if isinstance(config, dict):
        g = (config.get("delivery_folder") or "").strip()
    if not g:
        return DEFAULT_DELIVERY_NAME
    return os.path.basename(g.rstrip("\\/")) or DEFAULT_DELIVERY_NAME
