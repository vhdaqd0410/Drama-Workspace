"""分秒帧审阅链接和批注。上传用的项目页不参与这里的任何读写。"""
import json
import re

from episode_number import required_total, review_episode

_CANDIDATE = re.compile(r"""(?<![a-zA-Z0-9._/@=?&%+-])https://[^\s<>"'“”‘’「」【】（）。，、：；！？()\[\]\u200b\ufeff\u3400-\u9fff]+""", re.I)
_SHARE = re.compile(
    r"(?i:https://(?P<host>mdl\.ink|app\.mediatrack\.cn))(?::443)?/"
    r"(?P<review>reviews/)?(?P<key>[A-Za-z0-9_-]+)/?(?P<params>[?#][^\s\\\x00-\x1f]*)?"
)


def extract_links(text):
    """只接受原始 HTTPS 分享地址，保留区分大小写的 key 和查询参数。"""
    if not isinstance(text, str) or len(text) > 16384:
        raise ValueError("文案过长，请直接粘贴分秒帧审阅链接")
    text = text.replace(r"\:", ":").replace(r"\/", "/")
    links = {}
    for hit in _CANDIDATE.finditer(text):
        value = hit.group().rstrip(".,;!)]}")
        match = _SHARE.fullmatch(value)
        if not match or len(value) > 8192:
            continue
        host = match["host"].lower()
        if (host == "mdl.ink") != (match["review"] is None):
            continue
        path = (match["review"] or "") + match["key"]
        if match["params"] and value.split(match["params"], 1)[0].endswith("/"):
            path += "/"
        links[f"https://{host}/{path}{match['params'] or ''}"] = None
    return list(links)


def snapshot(files):
    """丢弃未标注的视频，不保存评论正文、作者、文案或页面内容。"""
    if not isinstance(files, list) or not files:
        raise ValueError("未读到可核对的视频，请检查链接和分享权限")
    pending, done, uncertain = set(), set(), []
    for file in files:
        if not isinstance(file, dict) or not isinstance(file.get("name"), str):
            raise ValueError("文件信息不完整，请重新读取批注")
        state = file.get("state")
        if state == "none":
            continue
        name = file["name"]
        number = review_episode(name)
        if state not in ("pending", "done") or number is None:
            uncertain.append({"file": name[:256], "reason": "集号不明" if number is None else "状态不明"})
        elif state == "pending":
            pending.add(number)
        else:
            done.add(number)
    return {"videos": len(files), "pending": sorted(pending), "done": sorted(done - pending),
            "uncertain": uncertain}


def summarize(project, snap, received):
    """按最新分集和前 N 集范围生成本轮明细，不回写项目、分集或绩效。"""
    plan = project.get("episode_plan")
    if isinstance(plan, str):
        try:
            plan = json.loads(plan)
        except ValueError:
            plan = {}
    if not isinstance(plan, dict):
        plan = {}
    limit = required_total(project)
    outside, groups = [], {}
    expected = set()
    for number in snap["pending"]:
        if limit and number > limit:
            outside.append(number)
            continue
        expected.add(number)
        editor = plan.get(str(number))
        editor = editor.strip() if isinstance(editor, str) else ""
        groups.setdefault(editor, []).append(number)
    missing = sorted(expected.difference(received))
    return {
        "groups": [{"editor": name, "episodes": numbers} for name, numbers in groups.items()],
        "total": len(expected), "received": sorted(expected.intersection(received)), "missing": missing,
        "unassigned": groups.get("", []), "outside": outside, "limit": limit,
        "done": snap["done"], "uncertain": snap["uncertain"], "videos": snap["videos"],
        "ready": bool(expected and not missing and not snap["uncertain"] and not outside),
    }
