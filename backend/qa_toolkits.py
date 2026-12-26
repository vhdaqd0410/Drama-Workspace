# -*- coding: utf-8 -*-
"""QA 板块后端工具函数集 — 完全照搬独立视频质检工具的功能：

  - 文件夹自动检测（auto_detect_folders）
  - 文件一致性校验（check_consistency）
  - 项目名自动填充（auto_fill_project_name）
  - 字幕区域帧提取（extract_preview_frame）
  - 断点续检的 checkpoint 读写（load_checkpoint / save_checkpoint / clear_checkpoint）
  - HTML 报告生成（generate_report_html）
  - JSON 数据导出（generate_report_json）
  - 检测项选项（detection options）

这些函数被 enhanced_routes.py 中新增的路由直接调用，作为 Web 版质检 Tab 的后端支撑。
"""

import os
import sys
import re
import json
import time
import tempfile
import logging
from pathlib import Path
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import detection
import episode_number
from output_dir_util import is_screenshot_folder, is_subtitle_folder, unique_subtitle_folder

logger = logging.getLogger("qa_toolkits")

VIDEO_EXTS = ('.mp4', '.mov', '.mkv', '.avi', '.flv', '.wmv')
SRT_EXTS = ('.srt', '.ass', '.ssa', '.vtt')

# ============================================================
# 报告模板 CSS（直接从独立工具 report_template.py 复制，保证视觉一致）
# ============================================================
REPORT_CSS = r"""
  :root {
    --bg: #f7f8fa;
    --card: #ffffff;
    --text: #1f2937;
    --text2: #6b7280;
    --border: #e5e7eb;
    --primary: #3b82f6;
    --success: #22c55e;
    --warning: #f59e0b;
    --danger: #ef4444;
    --shadow: 0 1px 3px rgba(0,0,0,0.08);
  }
  body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif; background: var(--bg); color: var(--text); margin: 0; padding: 24px; }
  .container { max-width: 1200px; margin: 0 auto; }
  h1 { color: var(--text); border-bottom: 3px solid var(--primary); padding-bottom: 12px; margin-bottom: 24px; }
  h2 { color: var(--text); margin-top: 32px; padding-left: 12px; border-left: 4px solid var(--primary); }
  .meta { color: var(--text2); font-size: 14px; margin-bottom: 16px; }
  .summary { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px; margin-bottom: 24px; }
  .stat-card { background: var(--card); border-radius: 8px; padding: 16px; box-shadow: var(--shadow); border-left: 4px solid var(--primary); }
  .stat-card.success { border-left-color: var(--success); }
  .stat-card.warning { border-left-color: var(--warning); }
  .stat-card.danger { border-left-color: var(--danger); }
  .stat-value { font-size: 28px; font-weight: 700; color: var(--text); }
  .stat-label { color: var(--text2); font-size: 13px; margin-top: 4px; }
  table { width: 100%; border-collapse: collapse; background: var(--card); border-radius: 8px; overflow: hidden; box-shadow: var(--shadow); margin-bottom: 24px; }
  thead { background: #f3f4f6; }
  th, td { padding: 10px 12px; text-align: left; border-bottom: 1px solid var(--border); font-size: 14px; }
  th { font-weight: 600; color: var(--text); }
  td { color: var(--text); }
  tr:hover { background: #f9fafb; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 12px; font-size: 12px; font-weight: 500; }
  .badge-success { background: #d1fae5; color: #065f46; }
  .badge-warning { background: #fef3c7; color: #92400e; }
  .badge-danger { background: #fee2e2; color: #991b1b; }
  .conclusion { background: linear-gradient(135deg, #d1fae5 0%, #a7f3d0 100%); border-left: 4px solid var(--success); padding: 16px 20px; border-radius: 8px; margin-bottom: 16px; }
  .conclusion.warning { background: linear-gradient(135deg, #fef3c7 0%, #fde68a 100%); border-left-color: var(--warning); }
  .conclusion.danger { background: linear-gradient(135deg, #fee2e2 0%, #fecaca 100%); border-left-color: var(--danger); }
  .conclusion strong { color: #064e3b; }
  .note { background: #eff6ff; border-left: 3px solid var(--primary); padding: 12px 16px; border-radius: 4px; margin: 12px 0; font-size: 14px; color: var(--text); }
  .video-num { font-family: monospace; font-weight: 600; }
  details { margin-bottom: 8px; }
  summary { cursor: pointer; padding: 10px 12px; background: #f9fafb; border-radius: 6px; font-weight: 500; }
  summary:hover { background: #f3f4f6; }
"""


# ============================================================
# 1. 文件夹自动检测（完全照搬 video_qa_tool.py auto_detect_folders）
# ============================================================
def scoped_files(path, extensions, limit):
    """按集号索引文件，保留同集多个候选，避免重复集抵消缺集。"""
    by_ep = {}
    try:
        scan = os.scandir(path)
    except FileNotFoundError:
        # 模板要求的目录缺失时在报告中逐集提示，不创建目录。
        return by_ep
    with scan as entries:
        for entry in entries:
            if not entry.name.lower().endswith(extensions):
                continue
            ep = episode_number.extract_episode_number(entry.name)
            if not ep or ep > limit or not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat(follow_symlinks=False)
            by_ep.setdefault(ep, []).append((entry.name, st.st_size, st.st_mtime_ns))
    return by_ep


def project_versions(db, project, base):
    """只为已登记的项目交付根目录补充版本。手选其他同名文件夹保持独立。"""
    if not project or not project.get('delivery_folder') or not project.get('id'):
        return ()
    root = project['delivery_folder']
    norm = lambda p: os.path.normcase(os.path.abspath(p))
    for key in ('group_path', 'production_path'):
        if project.get(key) and norm(os.path.join(project[key], root)) == norm(base):
            return db.get_delivery_versions(project, root)
    return ()


def auto_detect_folders(base, scope_limit=0, *, preview=True, versions=()):
    """扫描项目目录，返回完整的文件夹布局与数量统计。

    返回:
        {
          "available_folders": ["成片","无字幕版",...],   # 所有含视频/srt的文件夹
          "cp_folder": "成片",                            # 识别到的成片文件夹
          "cp_match_auto": True,                          # 是否是关键字命中的
          "hardsub_folders": ["成片", "无字幕版"],         # 有视频的候选版本
          "hardsub_vars_default": {"成片": True, "无字幕版": True},  # 默认勾选
          "srt_folder": "字幕文件" 或 None,
          "srt_count": 3,
          "file_counts": {"成片": 10, "无字幕版": 10},
          "consistent": True,
          "episode_limit": 0,                           # 整剧为 0
          "invalid_folders": [],                        # 前段项目缺集或重复的版本目录
          "first_video_path": "D:/项目X/成片/01.mp4" 或 None,
          "first_video_info": {width, height, fps, duration, codec} 或 None,
        }
    """
    base = os.path.abspath(base)
    out = {
        "episode_limit": scope_limit,
        "invalid_folders": [],
        "available_folders": [],
        "cp_folder": None,
        "cp_match_auto": False,
        "hardsub_folders": [],
        "cp_like_folders": [],
        "hardsub_vars_default": {},
        "srt_folder": None,
        "srt_count": 0,
        "file_counts": {},
        "consistent": False,
        "first_video_path": None,
        "first_video_info": None,
    }
    if not base or not os.path.isdir(base):
        return out

    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return out

    # 不参与质检的目录关键词（素材/工程/人名条这类底下也有视频，但不是待审成片）
    SKIP_DIR_PARTS = ("素材", "剧本", "音频", "工程", "前期筹备",
                      "项目完成保存", "人名条", "交片")

    def _skip_dir(rel):
        # 只看目录名各部分，避免误伤交付版本目录
        for part in str(rel).replace("\\", "/").split("/"):
            if any(k in part for k in SKIP_DIR_PARTS):
                return True
        return False

    available = []
    for name in entries:
        full = os.path.join(base, name)
        if not os.path.isdir(full):
            continue
        if _skip_dir(name):
            continue
        try:
            files = os.listdir(full)
        except OSError:
            continue
        if any(f.lower().endswith(VIDEO_EXTS) for f in files) or any(f.lower().endswith(SRT_EXTS) for f in files):
            available.append(name)
            continue
        # 再向下看一层：交付目录结构（如 000交付-二部/01上映单集版-有码版本）
        # 版本文件夹在交付模板子目录里，只看项目根会漏掉整个交付结构。
        try:
            subs = sorted(os.listdir(full))
        except OSError:
            continue
        for sub in subs:
            subfull = os.path.join(full, sub)
            if not os.path.isdir(subfull):
                continue
            if _skip_dir(sub):
                continue
            try:
                sfiles = os.listdir(subfull)
            except OSError:
                continue
            if (any(x.lower().endswith(VIDEO_EXTS) for x in sfiles)
                    or any(x.lower().endswith(SRT_EXTS) for x in sfiles)):
                available.append(name + "/" + sub)
    out["available_folders"] = available

    cp_match = srt_match = None
    hardsub_matches = []
    cp_like_matches = []   # 成片性质版本（成片 + 无码版）：期望有硬字幕

    for f in available:
        fl = f.lower()
        # 关键词判断只看最末一段目录名，避免父目录名（如 000交付）干扰
        bname = os.path.basename(f)
        bn = bname.lower()
        full = os.path.join(base, f)
        try:
            files = os.listdir(full)
        except OSError:
            continue
        has_video = any(x.lower().endswith(VIDEO_EXTS) for x in files)
        has_srt = any(x.lower().endswith(SRT_EXTS) for x in files)

        # 字幕目录：目录里只有字幕（有 srt 且没视频），或名字明确叫字幕文件/srt。
        # 注意：不能再按「3 开头」粗暴归类——交付结构里「3.无音乐有字幕」
        # 这类版本也以 3 开头，会被误当成字幕目录而漏检。
        if (has_srt and not has_video) or '字幕文件' in bname or 'srt' in bn:
            srt_match = f
            continue
        if not has_video:
            continue   # 既无视频也无字幕，不参与
        # 成片性质关键词：先于「无字幕」判断，避免「无音乐有字幕」被误归无字幕类
        # （仅用于猜默认值，用户在界面上可改）
        if ('有字幕' in bname and '无字幕' not in bname) or '硬字幕' in bname:
            cp_like_matches.append(f)
            continue
        # 无码版：与成片同类，期望有硬字幕（必须在"无字幕"判断之前，避免误归无字幕版）
        if '无码' in bname or '去码' in bname or '无马' in bname:
            cp_like_matches.append(f)
            continue
        # 有码版 / 上映单集版：也是成片性质（二部交付模板就是这种叫法）
        if '有码' in bname or '上映单集版' in bname:
            cp_like_matches.append(f)
            continue
        if '成片' in bname or bn.startswith('00') or 'final' in bn:
            cp_match = f
            continue
        if '无字幕' in bname:
            hardsub_matches.append(f)
            continue

    if scope_limit and not cp_match and cp_like_matches:
        cp_match = cp_like_matches[0]

    def _has_candidate(folder):
        for filename in os.listdir(os.path.join(base, folder)):
            if not filename.lower().endswith(VIDEO_EXTS):
                continue
            if not scope_limit:
                return True
            number = episode_number.extract_episode_number(filename)
            if number and number <= scope_limit:
                return True
        return False

    if not cp_match:
        for f in available:
            try:
                if _has_candidate(f):
                    cp_match = f
                    break
            except OSError:
                continue
    else:
        out["cp_match_auto"] = True

    if not hardsub_matches and not versions:
        for f in available:
            if f != cp_match and f != srt_match:
                try:
                    # 未知目录仅有预告或范围外集数时，不自动把它当成缺整组文件的版本。
                    if _has_candidate(f):
                        hardsub_matches.append(f)
                except OSError:
                    continue

    if cp_match and not srt_match:
        # 无文件的字幕目录也有交付要求。只看成片同层，避免误用其他版本的目录。
        parent = os.path.dirname(cp_match)
        root = os.path.join(base, parent)
        try:
            selected = unique_subtitle_folder(root)
            if selected:
                srt_match = (parent + "/" if parent else "") + selected
        except OSError:
            pass

    unspecified = set()
    if versions:
        from deliver import _version_media
        real = {n.casefold(): n for n in entries}
        for requested in versions:
            f = real.get(requested.casefold(), requested)
            if is_screenshot_folder(f):
                continue
            if _version_media(f) == "subtitle":
                if not srt_match or (is_subtitle_folder(f) and not is_subtitle_folder(srt_match)):
                    srt_match = f
                continue
            if f == cp_match or f in cp_like_matches or f in hardsub_matches:
                continue
            if any(k in f for k in ("有字幕", "带字幕", "硬字幕", "成片", "无码", "有码")):
                cp_like_matches.append(f)
            else:
                hardsub_matches.append(f)
                if "无字幕" not in f:
                    # 自定义名称不能推断是否应有硬字幕。保留数量、黑帧和时长核对。
                    unspecified.add(f)
    out["cp_folder"] = cp_match
    out["srt_folder"] = srt_match

    # srt 数量
    if srt_match and not scope_limit:
        srt_dir = os.path.join(base, srt_match)
        try:
            out["srt_count"] = len([f for f in os.listdir(srt_dir) if f.lower().endswith(SRT_EXTS)])
        except OSError:
            pass

    # 文件数量
    all_video_folders = []
    if cp_match:
        all_video_folders.append(cp_match)
    for f in cp_like_matches:
        if f not in all_video_folders:
            all_video_folders.append(f)
    for f in hardsub_matches:
        if f not in all_video_folders:
            all_video_folders.append(f)

    file_counts = {}
    scoped = {}
    if scope_limit:
        for folder in all_video_folders + ([srt_match] if srt_match else []):
            ext = SRT_EXTS if folder == srt_match else VIDEO_EXTS
            try:
                scoped[folder] = scoped_files(os.path.join(base, folder), ext, scope_limit)
            except OSError:
                scoped[folder] = {}
        if srt_match:
            out["srt_count"] = len(scoped[srt_match])
        file_counts = {f: len(scoped[f]) for f in all_video_folders}
    else:
        for folder in all_video_folders:
            try:
                n = len([f for f in os.listdir(os.path.join(base, folder))
                         if f.lower().endswith(VIDEO_EXTS)])
            except OSError:
                n = 0
            file_counts[folder] = n

    # 成片性质版本 = 成片 + 无码版（去重，成片在前）
    cp_like = []
    if cp_match:
        cp_like.append(cp_match)
    for f in cp_like_matches:
        if f not in cp_like:
            cp_like.append(f)
    out["cp_like_folders"] = cp_like

    out["hardsub_folders"] = hardsub_matches
    out["hardsub_vars_default"] = {f: True for f in hardsub_matches}
    for f in cp_like:
        out["hardsub_vars_default"][f] = True
    out["file_counts"] = file_counts

    # 可编辑的版本清单：所有含视频的文件夹（按目录名自然顺序），
    # 每个版本带一个质检标准，前端可改、可增删。
    # 标准取值：
    #   'cp'       成片（应有硬字幕）
    #   'nohardsub' 无字幕（应无硬字幕）
    #   'none'     不判硬字幕（仅查黑帧/时长/文件数）
    # 默认值先按文件名猜，猜错了用户在前端改，不写死。
    order = {f: i for i, f in enumerate(available)}
    all_video_sorted = sorted(all_video_folders, key=lambda f: order.get(f, 999))
    rules = {}
    for f in all_video_sorted:
        if f in cp_like:
            rules[f] = "cp"
        else:
            rules[f] = "none" if f in unspecified else "nohardsub"
    out["version_rules_default"] = rules
    out["all_video_folders"] = all_video_sorted

    all_vals = list(file_counts.values()) + ([out["srt_count"]] if srt_match else [])
    out["consistent"] = (len(set(all_vals)) == 1) if all_vals else False

    if scope_limit:
        out["invalid_folders"] = [
            folder for folder, by_ep in scoped.items()
            if len(by_ep) != scope_limit or any(len(files) != 1 for files in by_ep.values())
        ]
        out["consistent"] = bool(cp_match) and not out["invalid_folders"]

    # 第一个视频信息（用于字幕区域框选预览）
    if cp_match and preview:
        cp_dir = os.path.join(base, cp_match)
        if scope_limit:
            vfiles = [files[0][0] for _, files in sorted(scoped[cp_match].items()) if len(files) == 1]
        else:
            try:
                vfiles = sorted(
                    [f for f in os.listdir(cp_dir) if f.lower().endswith(VIDEO_EXTS)],
                    key=detection.natural_sort_key
                )
            except OSError:
                vfiles = []
        if vfiles:
            first = os.path.join(cp_dir, vfiles[0])
            out["first_video_path"] = first
            info = detection.get_video_info(first)
            if info:
                out["first_video_info"] = {
                    "width": info.get("width"),
                    "height": info.get("height"),
                    "fps": info.get("fps"),
                    "duration": info.get("duration"),
                    "codec": info.get("codec"),
                }

    return out


def auto_fill_project_name(base):
    """从目录路径智能提取项目名（与独立工具 _auto_fill_project_name 一致）。"""
    base_name = os.path.basename(os.path.abspath(base))
    if '交付' in base_name or base_name.startswith('000'):
        parent = os.path.basename(os.path.dirname(os.path.abspath(base)))
        if parent:
            return parent
    return base_name


# ============================================================
# 2. 字幕区域帧提取 + Pillow JPEG 编码（为 Web 框选 UI 提供预览图）
# ============================================================
def extract_preview_frame(video_path, timestamp_fraction=0.25):
    """提取视频指定时刻的一帧，返回 (rgb_ndarray, width, height)。

    timestamp_fraction=0.25 对应独立工具 25% 时刻（避开片头黑屏）。
    """
    info = detection.get_video_info(video_path)
    if not info:
        return None, 0, 0
    duration = info.get('duration', 0) or 10
    ts = min(duration * timestamp_fraction, max(duration - 1, 0))
    frame = detection._extract_full_rgb_frame(
        video_path, ts,
        width=info.get('width'),
        height=info.get('height')
    )
    if frame is None:
        return None, 0, 0
    h, w = frame.shape[:2]
    return frame, w, h


def encode_frame_to_jpeg(frame, quality=85, max_width=None):
    """把 RGB numpy 数组编码成 JPEG 字节串（供 Web 端 <img src="data:image/jpeg;base64,...">）。

    max_width 不为 None 时等比缩放（加速前端框选预览）。
    """
    try:
        import cv2
    except ImportError:
        return None
    h, w = frame.shape[:2]
    if max_width and w > max_width:
        scale = max_width / w
        new_h, new_w = max(1, int(h * scale)), max_width
        out = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_AREA)
    else:
        out = frame
    # RGB -> BGR (cv2.imencode 期望 BGR)
    bgr = cv2.cvtColor(out, cv2.COLOR_RGB2BGR)
    ok, buf = cv2.imencode('.jpg', bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        return None
    return buf.tobytes()


# ============================================================
# 3. Checkpoint（断点续检）读写
# ============================================================
def checkpoint_path(project_path):
    return os.path.join(os.path.abspath(project_path), '.qa_checkpoint.json')


def load_checkpoint(project_path, opts=None):
    """加载断点，返回 {video_name_without_ext: result_dict}。

    如果 opts 与 checkpoint 中保存的 options 不一致，丢弃 checkpoint（保证结果正确性）。
    """
    path = checkpoint_path(project_path)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    # options 不匹配 → 丢弃
    if data.get('options') and not isinstance(data['options'], dict):
        return {}
    if opts is not None and data.get('options') and not _opts_match(data.get('options'), opts):
        logger.info("断点 options 不匹配，丢弃断点: %s", path)
        return {}
    results = data.get('results')
    if not isinstance(results, dict):
        return {}
    if opts and opts.get("episode_limit"):
        # 仅复用范围、主成片和参与检查各版本均相同的结果（含文件名、大小、修改时间）。
        saved = data.get("file_signatures") or {}
        if not isinstance(saved, dict) or not data.get('options'):
            return {}
        current = opts.get("file_signatures") or {}
        return {name: row for name, row in results.items()
                if name in current and current[name] == saved.get(name)
                and isinstance(row, dict) and row.get("video") == name
                and row.get("status") in ("pass", "warn", "fail")}
    return results


def save_checkpoint(project_path, results, opts=None):
    """把 {video_name: result_dict} 写入 checkpoint。"""
    path = checkpoint_path(project_path)
    payload = {
        'saved_at': datetime.now().isoformat(timespec='seconds'),
        'options': _sanitize_opts(opts) if opts else None,
        'results': {r.get('video', ''): r for r in results},
    }
    if opts and opts.get('episode_limit'):
        payload['file_signatures'] = opts.get('file_signatures') or {}
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return True
    except OSError as e:
        logger.error("保存 checkpoint 失败: %s", e)
        return False


def clear_checkpoint(project_path):
    path = checkpoint_path(project_path)
    try:
        if os.path.isfile(path):
            os.remove(path)
            return True
    except OSError as e:
        logger.error("清除 checkpoint 失败: %s", e)
    return False


def _sanitize_opts(opts):
    """只保留与检测结果相关的关键字段，用于对比 checkpoint 一致性。"""
    keys = ('cp_folder', 'hardsub_folders', 'srt_folder',
            'opt_blackframes', 'opt_hardsubs', 'opt_duration',
            'sub_region', 'skip_hardsub_folders')
    if opts.get('episode_limit'):
        keys += ('episode_limit', 'cp_like_folders')
    return {k: opts.get(k) for k in keys if k in opts}


def _opts_match(saved, current):
    return _sanitize_opts(saved) == _sanitize_opts(current)


# ============================================================
# 4. HTML 报告生成（完全照搬 video_qa_tool._generate_report 逻辑）
# ============================================================
def generate_report_html(project_path, project_name, results, total,
                         extra_data=None, workers=4, output_path=None):
    """生成完整 HTML 报告。返回报告的最终保存路径。"""
    if not output_path:
        output_path = os.path.join(
            tempfile.gettempdir(),
            f"质检报告_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.html"
        )

    extra_data = extra_data or {}
    limit = int(extra_data.get('episode_limit') or 0)
    scope_text = f' · 仅检前 {limit} 集' if limit else ''
    file_counts = extra_data.get('file_counts', {})
    srt_count = extra_data.get('srt_count', 0)
    consistent = extra_data.get('consistent', True)
    folder_info = extra_data.get('folder_info', {})
    srt_folder = extra_data.get('srt_folder', '')
    cp_folder = extra_data.get('cp_folder') or folder_info.get('cp_folder', '')
    # 成片性质版本（成片 + 无码版等）：期望有硬字幕
    cp_like_folders = (extra_data.get('cp_like_folders')
                       or folder_info.get('cp_like_folders')
                       or ([cp_folder] if cp_folder else []))
    cp_like_set = set(cp_like_folders) or {cp_folder}

    all_video_folders = folder_info.get('all_video_folders') or ([cp_folder] if cp_folder else [])
    if not all_video_folders:
        # 兜底：根据 results 推
        all_video_folders = sorted({
            f for r in results for f in (r.get('hard_sub') or {}).keys()
        })
        if cp_folder and cp_folder not in all_video_folders:
            all_video_folders.insert(0, cp_folder)

    width = folder_info.get('width') or '?'
    height = folder_info.get('height') or '?'
    fps = folder_info.get('fps') or '?'
    sub_y = folder_info.get('sub_y') if folder_info.get('sub_y') is not None else '?'
    sub_h = folder_info.get('sub_h') if folder_info.get('sub_h') is not None else 0

    pass_n = sum(1 for r in results if r.get('status') == 'pass')
    warn_n = sum(1 for r in results if r.get('status') == 'warn')
    fail_n = sum(1 for r in results if r.get('status') == 'fail')

    # 硬字幕按版本统计
    hs_total = sum(1 for r in results if r.get('hard_sub'))
    hs_pass = sum(
        1 for r in results if r.get('hard_sub')
        and all(bool(v.get('has_hardsub')) == (folder in cp_like_set)
                for folder, v in r['hard_sub'].items())
    )
    hs_fail = hs_total - hs_pass

    hs_by_version = {}  # folder -> {pass, fail, data}
    for r in results:
        for folder, hs in (r.get('hard_sub') or {}).items():
            if folder not in hs_by_version:
                hs_by_version[folder] = {'pass': 0, 'fail': 0, 'data': []}
            has = bool(hs.get('has_hardsub', False))
            is_cp = (folder in cp_like_set)
            ok = has if is_cp else not has
            if ok:
                hs_by_version[folder]['pass'] += 1
            else:
                hs_by_version[folder]['fail'] += 1
            hs_by_version[folder]['data'].append(
                (r.get('video', ''), hs.get('avg_density', 0),
                 hs.get('max_density', 0), has, is_cp)
            )

    # 黑帧
    bf_videos = [r for r in results if r.get('black_frames', {}).get(cp_folder)]
    bf_count = len(bf_videos)

    bf_consistent = True
    for r in bf_videos:
        bfs = r.get('black_frames', {})
        versions_with_bf = [f for f in all_video_folders if bfs.get(f)]
        if len(versions_with_bf) < len(all_video_folders):
            bf_consistent = False
            break

    durations = [r.get('duration', 0) for r in results if r.get('duration', 0) > 0]
    dur_min = min(durations) if durations else 0
    dur_max = max(durations) if durations else 0

    # === 文件清单核对 HTML ===
    file_rows = ""
    for folder in all_video_folders:
        count = file_counts.get(folder, 0)
        file_rows += (
            f"<tr><td>{folder}/</td><td>{count}</td><td>.mp4</td>"
            f"<td>{width}x{height}</td><td>{fps}fps</td>"
            f"<td>{dur_min:.1f}s ~ {dur_max:.1f}s</td></tr>\n"
        )
    if srt_folder:
        file_rows += (
            f"<tr><td>{srt_folder}/</td><td>{srt_count}</td><td>.srt</td>"
            f"<td colspan='3'>与成片一一对应</td></tr>\n"
        )

    # === 黑帧表 HTML ===
    bf_rows = ""
    for r in sorted(bf_videos, key=lambda x: detection.natural_sort_key(x.get('video', ''))):
        bfs_all = r.get('black_frames', {})
        first_bf = bfs_all.get(cp_folder, [])
        total_dur = sum(b.get('duration', 0) for b in first_bf)
        per_version_cells = []
        for folder in all_video_folders:
            bf_folder = bfs_all.get(folder, [])
            if bf_folder:
                pos = ", ".join([f"{b['start']:.1f}-{b['end']:.1f}s" for b in bf_folder[:2]])
                if len(bf_folder) > 2:
                    pos += "..."
                per_version_cells.append(f"{folder}: {pos}")
            else:
                per_version_cells.append(f"{folder}: —")
        per_version_html = '<br>'.join(per_version_cells)
        badge_cls = 'warning' if bf_consistent else 'danger'
        badge = (f'<span class="badge badge-{badge_cls}">'
                 f'{"结尾黑帧·场景转场" if bf_consistent else "跨版本不一致·需检查"}</span>')
        bf_rows += (
            f'<tr><td class="video-num">{r["video"]}</td><td>{len(first_bf)}</td>'
            f'<td>{total_dur:.2f}s</td>'
            f'<td style="font-size:13px; line-height:1.7;">{per_version_html}</td>'
            f'<td>{badge}</td></tr>\n'
        )

    # === 问题清单 ===
    from html import escape
    issues = {
        'hardsub_cp_missing': [],
        'hardsub_version_present': [],
        'black_frame': [],
        'count_mismatch': [],
        'episode_files': [r.get('details') or r.get('video') or '' for r in results
                          if 'EPISODE_FILES' in (r.get('issues') or [])],
        'duration_mismatch': [],
        'fps_mismatch': [],
    }
    cp_like_set = set(cp_like_folders or [cp_folder])
    # 不参与硬字幕判定的版本（用户设为「仅查黑帧/时长」）
    skip_hs_set = set(extra_data.get('skip_hardsub_folders') or [])
    for r in results:
        vname = r.get('video', '')
        for folder, hs in (r.get('hard_sub') or {}).items():
            if folder in skip_hs_set:
                continue   # 该版本不判硬字幕
            has_hs = bool(hs.get('has_hardsub', False))
            is_cp_like = (folder in cp_like_set)
            if is_cp_like and not has_hs:
                issues['hardsub_cp_missing'].append((vname, folder))
            elif not is_cp_like and has_hs:
                issues['hardsub_version_present'].append((vname, folder))
        dc = r.get('duration_check') or {}
        if dc.get('status') == 'fail':
            issues['duration_mismatch'].append(vname)
        fc = r.get('fps_check') or {}
        if fc.get('status') == 'fail':
            issues['fps_mismatch'].append(vname)
    for r in sorted(bf_videos, key=lambda x: detection.natural_sort_key(x.get('video', ''))):
        vname = r.get('video', '')
        bfs_all = r.get('black_frames', {})
        versions_with_bf = [f for f in all_video_folders if bfs_all.get(f)]
        is_c = len(versions_with_bf) == len(all_video_folders)
        label = ("场景转场（各版本一致）" if is_c
                 else f"仅{','.join(versions_with_bf)}有（需检查）")
        issues['black_frame'].append((vname, label))
    if not consistent:
        for folder in all_video_folders:
            cnt = file_counts.get(folder, 0)
            if cnt != total:
                issues['count_mismatch'].append(f"{folder}: {cnt}个（期望{total}）")

    issue_html = ""
    has_any = any(len(v) > 0 for v in issues.values())
    if has_any:
        issue_html += (
            '<div class="issues-box" style="background:#fff7ed; border-left:4px solid var(--warning); '
            'border-radius:8px; padding:16px 20px; margin-bottom:24px;">\n'
            '<h2 style="margin-top:0; border-left:none; padding-left:0; color:#92400e;">🚨 问题清单（必看）</h2>\n'
        )
        cats = [
            ('hardsub_cp_missing', '成片缺硬字幕（需要字幕但没有）', 'danger'),
            ('hardsub_version_present', '无字幕版本有硬字幕（不该有但有）', 'danger'),
            ('black_frame', '结尾黑帧（按版本列出）', 'warning'),
            ('duration_mismatch', '时长跨版本不一致', 'danger'),
            ('fps_mismatch', '帧率异常', 'danger'),
            ('episode_files', '缺少文件或集号重复', 'danger'),
            ('count_mismatch', '文件数量不一致', 'danger'),
        ]
        for cat_key, title, cls in cats:
            items = issues.get(cat_key, [])
            if not items:
                continue
            badge_cls = 'badge-danger' if cls == 'danger' else 'badge-warning'
            issue_html += (
                f'<h3 style="margin:16px 0 8px; font-size:16px;">• {title} '
                f'<span class="badge {badge_cls}">{len(items)}项</span></h3>\n'
                '<ul style="margin:4px 0; padding-left:24px; font-size:14px; line-height:1.9;">\n'
            )
            if cat_key == 'hardsub_cp_missing':
                for vname, folder in items:
                    issue_html += f'<li>第 <strong>{vname}</strong> 集（版本：<code>{folder}</code>）— 缺少硬字幕，请重新烧录字幕</li>\n'
            elif cat_key == 'hardsub_version_present':
                for vname, folder in items:
                    issue_html += f'<li>第 <strong>{vname}</strong> 集（版本：<code>{folder}</code>）— 检测到硬字幕，请确认导出是否忘记关掉字幕轨</li>\n'
            elif cat_key == 'black_frame':
                for vname, label in items:
                    issue_html += f'<li>第 <strong>{vname}</strong> 集 — {label}</li>\n'
            elif cat_key == 'duration_mismatch':
                for vname in items:
                    r = next((x for x in results if x.get('video') == vname), None)
                    if r and r.get('duration_check'):
                        durs = (r['duration_check'] or {}).get('durations', {})
                        dur_s = ' ｜ '.join([f"{f}:{d:.2f}s" for f, d in durs.items()])
                        issue_html += f'<li>第 <strong>{vname}</strong> 集 — {dur_s}</li>\n'
                    else:
                        issue_html += f'<li>第 <strong>{vname}</strong> 集 — 时长不一致</li>\n'
            elif cat_key == 'fps_mismatch':
                for vname in items:
                    r = next((x for x in results if x.get('video') == vname), None)
                    if r and r.get('fps_check'):
                        fps_map = (r['fps_check'] or {}).get('fps_values', {})
                        fps_s = ' ｜ '.join([f"{f}:{v:.1f}fps" for f, v in fps_map.items()])
                        issue_html += f'<li>第 <strong>{vname}</strong> 集 — {fps_s}</li>\n'
                    else:
                        issue_html += f'<li>第 <strong>{vname}</strong> 集 — 帧率异常</li>\n'
            elif cat_key in ('count_mismatch', 'episode_files'):
                for d in items:
                    issue_html += f'<li>{escape(d)}</li>\n'
            issue_html += '</ul>\n'
        issue_html += '</div>\n'
    elif not fail_n and not warn_n and consistent:
        issue_html = (
            '<div class="issues-box" style="background:#ecfdf5; border-left:4px solid var(--success); '
            'border-radius:8px; padding:16px 20px; margin-bottom:24px;">\n'
            '<h2 style="margin-top:0; border-left:none; padding-left:0; color:#065f46;">✅ 没有发现问题</h2>\n'
            '<p style="color:#065f46; margin:0;">所有版本的所有视频均通过检测。</p>\n</div>\n'
        )

    # 报告与工作台使用相同的逐文件结论，包括分类清单尚未涵盖的解码等异常。
    problem_links, problem_rows = [], []
    for severity, label in (("fail", "失败"), ("warn", "警告")):
        for i, row in enumerate(results):
            if row.get("status") != severity:
                continue
            video = escape(str(row.get("video") or "未命名文件"))
            detail = row.get("details") or "，".join(map(str, row.get("issues") or [])) or "查看下方按类型列出的检测结果"
            problem_links.append(f'<a class="file-{severity}" href="#problem-{i}">{label} · {video}</a>')
            problem_rows.append(
                f'<tr id="problem-{i}"><td class="file-{severity}">{label}</td>'
                f'<td><b>{video}</b></td><td>{escape(str(detail))}</td></tr>')
    problem_index = ""
    if problem_rows:
        if "没有发现问题" in issue_html:
            issue_html = ""
        problem_index = (
            f'<section class="file-problems"><h2>异常文件　失败 {fail_n}　警告 {warn_n}</h2>'
            + "".join(problem_links)
            + '<table><thead><tr><th>结论</th><th>文件 / 集号</th><th>原因</th></tr></thead><tbody>'
            + "".join(problem_rows) + '</tbody></table></section>')

    # === 按版本硬字幕表格 ===
    hs_sec_html = ""
    if hs_by_version:
        for folder in all_video_folders:
            vd = hs_by_version.get(folder)
            if not vd:
                continue
            v_pass, v_fail = vd['pass'], vd['fail']
            v_total = v_pass + v_fail
            is_cp = (folder in cp_like_set)
            cls2 = 'success' if v_fail == 0 else 'danger'
            if is_cp:
                label = '有硬字幕（正常）' if v_fail == 0 else f'{v_fail}个缺硬字幕'
            else:
                label = '无硬字幕（正常）' if v_fail == 0 else f'{v_fail}个有硬字幕'
            hs_sec_html += (
                f'<h3 style="margin-top:20px;">{folder} '
                f'<span class="badge badge-{cls2}">{v_pass}/{v_total} {label}</span></h3>\n'
            )
            sorted_data = sorted(vd['data'], key=lambda x: -x[1])
            if v_fail > 0:
                show = [d for d in sorted_data if not (d[4] == is_cp and d[3] == is_cp)][:10]
                if len(show) < 5:
                    show = sorted_data[:10]
            else:
                show = sorted_data[:5]
            hs_sec_html += (
                '<table>\n<thead><tr><th>视频</th><th>边缘密度</th>'
                '<th>最大密度</th><th>判定</th></tr></thead>\n<tbody>\n'
            )
            for vname, avg_d, max_d, has_hs, is_cp_v in show:
                if is_cp_v:
                    if has_hs:
                        badge = '<span class="badge badge-success">有硬字幕（正常）</span>'
                    elif avg_d > 1.0:
                        badge = '<span class="badge badge-warning">边缘异常</span>'
                    else:
                        badge = '<span class="badge badge-danger">缺硬字幕</span>'
                else:
                    if has_hs:
                        badge = '<span class="badge badge-danger">有硬字幕（异常）</span>'
                    elif avg_d > 1.0:
                        badge = '<span class="badge badge-warning">轻微异常</span>'
                    else:
                        badge = '<span class="badge badge-success">无硬字幕（正常）</span>'
                hs_sec_html += (
                    f'<tr><td class="video-num">{vname}</td>'
                    f'<td>{avg_d:.2f}%</td><td>{max_d:.2f}%</td><td>{badge}</td></tr>\n'
                )
            hs_sec_html += '  </tbody>\n</table>\n'
    else:
        hs_sec_html = '<p style="color:var(--text2); font-size:14px;">未检测硬字幕（未选择检测选项）。</p>'

    has_fail = fail_n > 0 or not consistent
    has_warn = warn_n > 0
    if has_fail:
        conclusion_cls = 'danger'
        conclusion_text = '✗ 质检结论：有失败项'
    elif has_warn:
        conclusion_cls = 'warning'
        conclusion_text = '⚠ 质检结论：有警告项'
    else:
        conclusion_cls = ''
        conclusion_text = '✅ 质检结论：通过'

    conclusion_details = []
    if hs_by_version:
        for folder in all_video_folders:
            vd = hs_by_version.get(folder)
            if not vd:
                continue
            vp, vf = vd['pass'], vd['fail']
            vt = vp + vf
            is_cp = (folder in cp_like_set)
            if is_cp:
                if vf > 0:
                    conclusion_details.append(f"- {folder}：{vp}/{vt} 有硬字幕，{vf}个缺硬字幕（需检查）")
                else:
                    conclusion_details.append(f"- {folder}：{vp}/{vt} 全部有硬字幕（正常）")
            else:
                if vf > 0:
                    conclusion_details.append(f"- {folder}：{vp}/{vt} 无硬字幕，{vf}个有硬字幕（需检查）")
                else:
                    conclusion_details.append(f"- {folder}：{vp}/{vt} 全部无硬字幕（正常）")
    if bf_count:
        c_str = "一致" if bf_consistent else "不一致"
        conclusion_details.append(
            f"- 结尾黑帧：{bf_count}个视频存在黑帧，各版本位置{c_str}"
            + ("，属于源文件固有特征（场景转场）" if bf_consistent else "，需检查")
        )
    conclusion_details.append(
        f"- 文件数量：{'一致' if consistent else '不一致，请检查'}"
        + (f"（{' / '.join(f'{k}={v}' for k, v in file_counts.items())}"
           + (f' / 字幕={srt_count}' if srt_folder else '') + '）' if not consistent else '')
    )

    END_CHECK_SECONDS = getattr(detection, 'END_CHECK_SECONDS', 5.0)
    BLACK_FRAME_PIX_TH = getattr(detection, 'BLACK_FRAME_PIX_TH', 0.10)
    BLACK_FRAME_DUR = getattr(detection, 'BLACK_FRAME_DUR', 0.08)
    HARD_SUB_SAMPLE_FRAMES = getattr(detection, 'HARD_SUB_SAMPLE_FRAMES', 8)
    EDGE_DENSITY_HIGH = getattr(detection, 'EDGE_DENSITY_HIGH', 2.5)

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>{project_name} — 视频质检报告</title>
<style>
{REPORT_CSS}
.file-problems a{{display:inline-block;margin:0 6px 6px 0;padding:5px 9px;border-radius:6px;font-weight:600;text-decoration:none}}
.file-fail{{color:#ab2028;background:#ffe3e5}} .file-warn{{color:#8a4800;background:#fff0d3}}
.file-problems tr:target{{outline:3px solid #2974dc;background:#e3f0ff;scroll-margin:100px}}
</style>
</head>
<body>
<div class="container">
<h1>{project_name} — 视频质检报告{scope_text}</h1>
<p class="meta">生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | 视频总数：{total} | 检测版本：{', '.join(all_video_folders) if all_video_folders else '—'} | 并行线程：{workers}</p>

<div class="summary">
  <div class="stat-card {'warning' if bf_count else 'success'}">
    <div class="stat-value">{bf_count}</div>
    <div class="stat-label">结尾黑帧{'（场景转场）' if bf_consistent else '（需检查）'}</div>
  </div>
  <div class="stat-card {'success' if hs_fail == 0 else 'danger'}">
    <div class="stat-value">{f'{hs_pass}/{hs_total}' if hs_total else '—'}</div>
    <div class="stat-label">硬字幕检测（各版本）</div>
  </div>
  <div class="stat-card {'success' if consistent else 'danger'}">
    <div class="stat-value">{'一致' if consistent else '不一致'}</div>
    <div class="stat-label">文件数量一致性</div>
  </div>
  <div class="stat-card {'success' if pass_n == total else ('warning' if fail_n == 0 else 'danger')}">
    <div class="stat-value">{pass_n}/{total}</div>
    <div class="stat-label">通过 / 警告 {warn_n} / 失败 {fail_n}</div>
  </div>
</div>

{problem_index}
{issue_html}

<div class="conclusion {conclusion_cls}">
  <strong>{conclusion_text}</strong><br>
  {'<br>'.join(conclusion_details)}
</div>

<h2>一、文件清单核对</h2>
<table>
  <thead><tr><th>目录</th><th>文件数</th><th>格式</th><th>分辨率</th><th>帧率</th><th>时长范围</th></tr></thead>
  <tbody>
{file_rows}  </tbody>
</table>

<h2>二、结尾黑帧检测</h2>
<div class="note">
  仅检测视频结尾 {END_CHECK_SECONDS} 秒，使用 ffmpeg <code>blackdetect</code> 滤镜，阈值：亮度&lt;{BLACK_FRAME_PIX_TH}，持续&gt;{BLACK_FRAME_DUR}秒。
  {'检测到' + str(bf_count) + '个视频结尾存在黑帧，各版本黑帧位置' + ('一致，属于源文件固有特征（场景转场），非编码问题。' if bf_consistent else '不一致，需进一步检查。') if bf_count else '未检测到结尾黑帧。'}
</div>
{f'''<table>
  <thead><tr><th>视频</th><th>黑帧段数</th><th>总时长</th><th>位置（秒）</th><th>判定</th></tr></thead>
  <tbody>
{bf_rows}  </tbody>
</table>''' if bf_count else ''}

<h2>三、硬字幕检测（各版本对比）</h2>
<div class="note">
  对所有版本在字幕区域（Y={sub_y}~{sub_y + sub_h if isinstance(sub_y, int) else '?'}）采样 {HARD_SUB_SAMPLE_FRAMES} 帧计算平均边缘密度。正常无字幕视频该值应&lt;1.0%；含硬字幕通常&gt;{EDGE_DENSITY_HIGH}%。以下按版本分别列出检测结果。
</div>
{hs_sec_html}

<h2>四、检测结果总表</h2>
<table>
  <thead><tr><th>视频</th><th>结尾黑帧</th><th>硬字幕（各版本）</th><th>状态</th><th>详情</th></tr></thead>
  <tbody>
"""
    for r in results:
        status_cls = {'pass': 'badge-success', 'warn': 'badge-warning', 'fail': 'badge-danger'}.get(
            r.get('status', 'pass'), 'badge-success')
        status_text = {'pass': '✓ 通过', 'warn': '⚠ 警告', 'fail': '✗ 失败'}.get(
            r.get('status', 'pass'), '—')
        cp_bf = (r.get('black_frames') or {}).get(cp_folder, [])
        bf = f"{len(cp_bf)}段" if cp_bf else "—"
        hs_parts = []
        if r.get('hard_sub'):
            for folder, hs in r['hard_sub'].items():
                has_hs = bool(hs.get('has_hardsub', False))
                is_cp = (folder in cp_like_set)
                ok = has_hs if is_cp else not has_hs
                expect = "（应有字幕）" if is_cp else "（应无字幕）"
                b = (f'<span style="color:var(--success); font-weight:600;">✓ 正常</span>'
                     if ok else
                     f'<span style="color:var(--danger); font-weight:700;">✗ 异常</span>')
                hs_parts.append(
                    f'<div style="padding:3px 0;"><code style="background:#f3f4f6; padding:1px 6px; '
                    f'border-radius:4px; font-size:12px;">{folder}</code>{expect} → {b}</div>'
                )
        hs = "".join(hs_parts) if hs_parts else "—"
        html += (
            f'<tr><td class="video-num">{r.get("video", "")}</td><td>{bf}</td>'
            f'<td style="font-size:13px;">{hs}</td>'
            f'<td><span class="badge {status_cls}">{status_text}</span></td>'
            f'<td>{escape(str(r.get("details") or ""))}</td></tr>\n'
        )

    html += f"""  </tbody>
</table>
</div>
</body>
</html>
"""
    try:
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(html)
        logger.info("HTML 报告已生成: %s", output_path)
    except OSError as e:
        logger.error("写 HTML 报告失败: %s", e)
        return None
    return output_path


def generate_report_json(project_path, project_name, results, extra_data=None):
    """以独立工具 export_json 完全一致的格式生成 JSON（dict），不写入文件。"""
    extra_data = extra_data or {}
    return {
        'project': project_path,
        'project_name': project_name,
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'total': len(results),
        'episode_limit': extra_data.get('episode_limit', 0),
        'file_counts': extra_data.get('file_counts', {}),
        'srt_count': extra_data.get('srt_count', 0),
        'consistent': extra_data.get('consistent', True),
        'folder_info': extra_data.get('folder_info', {}),
        'results': results,
    }


def generate_batch_report_html(runs, output_path=None):
    """生成跨项目的质检批量汇总报告（基于各项目的最近一次质检 summary）。

    Args:
        runs: list[dict]，每个含 project_name / total / passed / warnings /
              failed / started_at / status / summary_json。
        output_path: 保存路径，缺省用临时目录。

    Returns:
        str — 报告 HTML 保存路径。
    """
    import html as _html
    if not output_path:
        output_path = os.path.join(
            tempfile.gettempdir(),
            f"质检批量汇总_{datetime.now().strftime('%Y%m%d_%H%M%S')}.html"
        )

    # 只取每个项目最近一次正常完成的质检
    by_project = {}
    for r in runs:
        if r.get("status") not in ("done", "completed"):
            continue
        name = r.get("project_name") or ""
        if not name:
            continue
        item = by_project.get(name)
        if not item or str(r.get("started_at") or "") > str(item.get("started_at") or ""):
            by_project[name] = r

    items = sorted(by_project.values(), key=lambda x: str(x.get("started_at") or ""), reverse=True)

    total_videos = sum(int(x.get("total") or 0) for x in items)
    total_pass = sum(int(x.get("passed") or 0) for x in items)
    total_warn = sum(int(x.get("warnings") or 0) for x in items)
    total_fail = sum(int(x.get("failed") or 0) for x in items)
    pass_rate = round(total_pass * 100.0 / total_videos, 1) if total_videos else 0

    rows = ""
    for it in items:
        total = int(it.get("total") or 0)
        passed = int(it.get("passed") or 0)
        warn = int(it.get("warnings") or 0)
        failed = int(it.get("failed") or 0)
        rate = round(passed * 100.0 / total, 1) if total else 0
        color = "#2E7D32" if rate >= 90 else ("#b8860b" if rate >= 70 else "#c5221f")
        status_badge = ""
        if failed > 0:
            status_badge = '<span style="background:#fdecea;color:#c5221f;padding:2px 8px;border-radius:4px;font-weight:600">未通过</span>'
        elif warn > 0:
            status_badge = '<span style="background:#fff8e6;color:#9a6b00;padding:2px 8px;border-radius:4px;font-weight:600">警告</span>'
        else:
            status_badge = '<span style="background:#e2efda;color:#2E7D32;padding:2px 8px;border-radius:4px;font-weight:600">通过</span>'
        # 失败明细
        fail_detail = ""
        summary = it.get("summary_json") if isinstance(it.get("summary_json"), dict) else {}
        limit = summary.get("episode_limit")
        scope_text = f' · 仅检前 {_html.escape(str(limit))} 集' if limit else ''
        videos = summary.get("videos")
        if videos:
            fail_vids = [v for v in videos if v.get("status") == "fail"]
            if fail_vids:
                names = "、".join(_html.escape(str(v.get("video") or "")) for v in fail_vids[:5])
                fail_detail = f'<div style="font-size:12px;color:#c5221f;margin-top:4px">失败: {names}{" 等" if len(fail_vids)>5 else ""}</div>'

        rows += f"""<tr>
            <td style="padding:10px 12px;border-bottom:1px solid #eee">{_html.escape(str(it.get("project_name") or ""))}{scope_text}</td>
            <td style="text-align:center;border-bottom:1px solid #eee">{_html.escape(str(it.get("started_at") or ""))[:16]}</td>
            <td style="text-align:center;border-bottom:1px solid #eee">{total}</td>
            <td style="text-align:center;color:#2E7D32;border-bottom:1px solid #eee">{passed}</td>
            <td style="text-align:center;color:#b8860b;border-bottom:1px solid #eee">{warn}</td>
            <td style="text-align:center;color:#c5221f;border-bottom:1px solid #eee">{failed}</td>
            <td style="text-align:center;border-bottom:1px solid #eee"><b style="color:{color}">{rate}%</b></td>
            <td style="text-align:center;border-bottom:1px solid #eee">{status_badge}</td>
        </tr>
        <tr><td colspan="8" style="padding:0 12px;border-bottom:1px solid #eee">{fail_detail}</td></tr>"""

    html = f"""<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8"><title>质检批量汇总报告</title>
<style>
body{{font-family:'Microsoft YaHei',sans-serif;margin:0;padding:24px;background:#f5f6f8;color:#333}}
.wrap{{max-width:1000px;margin:0 auto;background:#fff;border-radius:10px;padding:24px;box-shadow:0 1px 4px rgba(0,0,0,.08)}}
h1{{font-size:22px;margin:0 0 4px}} .sub{{color:#86868b;font-size:13px;margin-bottom:20px}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px}}
.card{{flex:1;min-width:120px;background:#f8fafc;border:1px solid #e5e8ee;border-radius:8px;padding:14px;text-align:center}}
.card .num{{font-size:24px;font-weight:700}} .card .lbl{{font-size:12px;color:#86868b;margin-top:2px}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th{{background:#f0f3f8;padding:10px 12px;text-align:left;border-bottom:2px solid #ddd}}
th.c{{text-align:center}}
.summary{{margin-bottom:16px;padding:12px 16px;background:#f8fafc;border-radius:8px;font-size:13px}}
</style></head><body><div class="wrap">
<h1>🔍 质检批量汇总报告</h1>
<div class="sub">生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ｜ 覆盖 {len(items)} 个项目</div>
<div class="summary">总通过率：<b style="color:{'#2E7D32' if pass_rate>=90 else ('#b8860b' if pass_rate>=70 else '#c5221f')}">{pass_rate}%</b>
｜ 共检测视频 <b>{total_videos}</b> 个 ｜ 通过 <b style="color:#2E7D32">{total_pass}</b> ｜ 警告 <b style="color:#b8860b">{total_warn}</b> ｜ 失败 <b style="color:#c5221f">{total_fail}</b></div>
<table>
<tr><th>项目</th><th class="c">质检时间</th><th class="c">总数</th><th class="c">通过</th><th class="c">警告</th><th class="c">失败</th><th class="c">通过率</th><th class="c">状态</th></tr>
{rows}
</table>
</div></body></html>"""

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    return output_path
