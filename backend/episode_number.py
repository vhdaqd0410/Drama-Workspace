# -*- coding: utf-8 -*-
"""集号识别（episode number extraction）单源模块。

从成片文件名中稳健地提取集号，供 deliver.py / preview.py 等多处共用。
此前该逻辑散落在 DeliverMixin 里，与大量文件回传方法混在一起；抽离后
集号识别规则只此一处，避免正则/口径漂移（对应 ROADMAP：统一集号解析）。

纯函数、无文件系统副作用，便于单元测试。
"""
import os
import re
import unicodedata

# 集号识别优先级（索引越小越优先）：
#   EP12 / EP_12 / EP-12 / ep12        → 显式 EP 前缀
#   S01E12 / s1e12                      → 季集
#   第12集 / 第12话                      → 中文"第X集"
#   独立数字（_12_ / -12- / .12. / 12$） → 兜底纯数字
EP_PATTERNS = [
    re.compile(r'(?i)(?:^|[^a-z0-9])EP[_\s\-]?(\d{1,3})(?!\d)'),
    re.compile(r'(?i)(?:^|[^a-z0-9])S\d{1,2}E[_\s\-]?(\d{1,3})(?!\d)'),
    re.compile(r'第[_\s\-]*(\d{1,3})[集话]'),
    re.compile(r'(?:[_\-\s]|^)(\d{1,3})(?:[_\-\s\.]|$)'),
]


# 明确标注的物料不能仅凭文件名中的序号算作某一集成片。
_AUXILIARY = re.compile(r"(?:^|[\s._\-【(])(?:片头|片尾|预告(?:片)?|花絮|先导片)(?:$|[\s._\-】)])")


def extract_episode_number(filename):
    """从单个文件名里提取集号，失败返回 None。

    按 EP_PATTERNS 优先级取第一个命中；同 pattern 一个文件名只取一次，
    避免一个文件名里出现多个独立数字时误判。
    """
    base = os.path.splitext(filename)[0]
    if _AUXILIARY.search(base):
        return None
    hits = []
    for idx, pat in enumerate(EP_PATTERNS):
        for m in pat.finditer(base):
            try:
                n = int(m.group(1))
            except (TypeError, ValueError):
                continue
            if 1 <= n <= 999:
                hits.append((idx, n))
                break  # 每个 pattern 最多取一次匹配
    if not hits:
        return None
    # 优先级：pattern 索引越小越优先
    hits.sort(key=lambda x: x[0])
    return hits[0][1]


def editor_for_filename(filename, editor_map):
    """根据文件名提取集号，并从 {集号:剪辑师} 映射中返回该集剪辑师。
    集号匹配失败或无映射时返回 ''。editor_map 为空时跳过，避免无谓计算。"""
    if not editor_map:
        return ""
    n = extract_episode_number(filename)
    if n is None:
        return ""
    return editor_map.get(str(n), "")


def valid_scope(value):
    # 文件名解析支持 1–999 集。0 专用于整剧。
    return type(value) is int and 0 <= value <= 999


def scope_limit(project):
    """前段项目的实际上限，整剧为 0。未知整剧长度时仍能按指定范围工作。"""
    project = project or {}
    limit = int(project.get('leader_partial_episodes') or 0)
    total = int(project.get('total_episodes') or 0)
    return min(total, limit) if total > 0 else limit


def required_total(project):
    """交付、输出进度与质检共同使用的应剪集数，不改素材总数。"""
    return scope_limit(project) or int((project or {}).get('total_episodes') or 0)

def qa_matches_scope(project, run):
    """旧版报告没有范围字段，只能作为整剧报告使用。"""
    summary = run.get('summary_json') or {}
    return isinstance(summary, dict) and (summary.get('episode_limit') or 0) == scope_limit(project)


# 审阅/修改对账必须唯一命中。保留原有成片、质检和交付的宽松解析口径。
REVIEW_VIDEO = re.compile(r"\.\s*(?:mp4|mov|mkv|avi|wmv|webm|m4v|flv|mxf|mpg|mpeg|ts|3gp)$", re.I)
_REVIEW_LABEL = re.compile(
    r"第\s*([0-9]{1,3})\s*[集话]|(?<![a-z])(?:s[0-9]{1,3}[\s._-]*e|ep(?:isode)?|e)"
    r"[\s._-]*([0-9]{1,3})(?![0-9])|(?<![0-9])([0-9]{1,3})\s*[集话]", re.I)
_RANGE_GLUE = r"\s*[-~到至、–—+,/]\s*"


def review_episode(filename):
    """对分秒帧文件和本轮修改文件应用相同的严格规则，合集或版本号交给人核对。"""
    if not filename or len(filename) > 1024:
        return None
    name = REVIEW_VIDEO.sub("", unicodedata.normalize("NFKC", filename.strip())).strip()
    if _AUXILIARY.search(name):
        return None
    labels = list(_REVIEW_LABEL.finditer(name))
    if labels:
        match = labels[0]
        if (len(labels) > 1
                or re.match(_RANGE_GLUE + r"[0-9]{1,3}(?![0-9])", name[match.end():])
                or re.search(r"(?<![0-9])[0-9]{1,3}" + _RANGE_GLUE + "$", name[:match.start()])):
            return None
        return int(next(s for s in match.groups() if s)) or None
    if re.fullmatch("[0-9]{1,3}", name):
        return int(name) or None
    first = re.match(r"^([0-9]{1,3})(?=[\s._\-、【(《\u4e00-\u9fff])", name)
    last = re.search(r"[\s._-]([0-9]{1,3})$", name)
    if bool(first) == bool(last):
        return None
    if first and re.match(r"^[0-9]{1,3}(?:[\s._、~–—到至+-]+[0-9]|[年月日版分秒])", name):
        return None
    if last and re.search(r"(?:[0-9]|版本|修订|版|(?<![a-z])v(?:er(?:sion)?)?)[\s._-]+[0-9]{1,3}$", name, re.I):
        return None
    value = int((first or last)[1])
    return value if value not in (0, 720, 480, 360) else None
