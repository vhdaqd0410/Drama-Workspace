# -*- coding: utf-8 -*-
"""把 revision_api 注册成 Flask 路由。"""
import json
import os

import revision_api as R


def _plan_getter(db):
    """从 projects.episode_plan 取「集号 -> 剪辑师」。"""
    def _get(project):
        try:
            p = db.get_project(project) or {}
        except Exception:
            return {}
        raw = p.get("episode_plan") or p.get("episode_plan_json") or ""
        if isinstance(raw, dict):
            return raw
        if not raw:
            return {}
        try:
            d = json.loads(raw)
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}
    return _get


def register_routes(app, db):
    from flask import jsonify, request, render_template_string

    db_path = getattr(db, "db_path", None) or getattr(db, "path", None)
    if not db_path:
        import os as _os
        db_path = _os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "data", "workbench.db")
    R.init_table(db_path)
    plan_get = _plan_getter(db)

    def _ok(**kw):
        d = {"ok": True}
        d.update(kw)
        return jsonify(d)

    def _err(msg, code=400):
        return jsonify({"ok": False, "message": msg}), code

    # ---------- 顶部统计 ----------
    @app.route("/api/revisions/summary")
    def rev_summary():
        return _ok(summary=R.summary(db_path))

    # ---------- 按人看板 ----------
    @app.route("/api/revisions/board")
    def rev_board():
        project = (request.args.get("project") or "").strip()
        return _ok(board=R.board(db_path, plan_get, project or None))

    # ---------- 列表 ----------
    @app.route("/api/revisions/list")
    def rev_list():
        project = (request.args.get("project") or "").strip() or None
        editor = (request.args.get("editor") or "").strip() or None
        status = (request.args.get("status") or "").strip() or None
        return _ok(items=R.list_items(db_path, project, editor, status))

    # ---------- 登记 ----------
    @app.route("/api/revisions", methods=["POST"])
    def rev_create():
        d = request.get_json(silent=True) or {}
        project = (d.get("project") or "").strip()
        if not project:
            return _err("缺少项目名")
        ep = d.get("episode")
        try:
            ep = int(ep) if ep not in (None, "") else None
        except Exception:
            ep = None
        rid = R.create_item(
            db_path, project, episode=ep,
            editor=(d.get("editor") or "").strip(),
            issue=(d.get("issue") or "").strip(),
            link=(d.get("link") or "").strip(),
            deadline=(d.get("deadline") or "").strip(),
            note=(d.get("note") or "").strip())
        return _ok(id=rid)

    # ---------- 状态流转 ----------
    @app.route("/api/revisions/<int:rid>/<action>", methods=["POST"])
    def rev_action(rid, action):
        mp = {"submit": "submitted", "verify": "verified", "rework": "rework",
              "reopen": "open"}
        if action not in mp:
            return _err("未知操作")
        d = request.get_json(silent=True) or {}
        ok, msg = R.set_status(db_path, rid, mp[action], note=d.get("note"))
        return _ok(message=msg) if ok else _err(msg, 404)

    # ---------- 删除 ----------
    @app.route("/api/revisions/<int:rid>", methods=["DELETE"])
    def rev_delete(rid):
        R.delete_item(db_path, rid)
        return _ok()

    # ---------- 有分集分配的项目（供下拉选择） ----------
    @app.route("/api/revisions/projects")
    def rev_projects():
        out = []
        try:
            import sqlite3 as _sq
            con = _sq.connect(db_path, timeout=10)
            try:
                rows = con.execute(
                    "SELECT name, episode_plan FROM projects "
                    "WHERE episode_plan IS NOT NULL AND episode_plan != '' "
                    "AND episode_plan != '{}' ORDER BY name").fetchall()
            finally:
                con.close()
            for nm, pl in rows:
                n = 0
                try:
                    n = len(json.loads(pl) or {})
                except Exception:
                    n = 0
                out.append({"name": nm, "episodes": n})
        except Exception as e:
            return _err("读取项目失败: %s" % e, 500)
        # 有修改单的项目也补进来
        try:
            have = {x["name"] for x in out}
            for it in R.list_items(db_path):
                p = it.get("project")
                if p and p not in have:
                    have.add(p)
                    out.append({"name": p, "episodes": 0})
        except Exception:
            pass
        return _ok(projects=out)

    # ---------- 进行中项目（卡片列表用） ----------
    IN_PROGRESS = ("分集中", "分集", "待分集",
                   "剪辑中", "审核中", "审中",
                   "修改中", "待质检", "质检中",
                   "待交付", "交付中")

    @app.route("/api/revisions/inprogress")
    def rev_inprogress():
        """只返回进行中的项目，带分集分配和已有修改单统计。"""
        import sqlite3 as _sq
        out = []
        try:
            con = _sq.connect(db_path, timeout=10)
            con.row_factory = _sq.Row
            try:
                rows = con.execute(
                    "SELECT name, department, project_month, custom_status, "
                    "total_episodes, episode_plan FROM projects").fetchall()
            finally:
                con.close()
        except Exception as e:
            return _err("查询项目失败: %s" % e, 500)

        # 每个项目的修改单统计 + 每集状态索引
        stat = {}
        ep_stat = {}          # {project: {episode: {id, status}}}
        for it in R.list_items(db_path):
            p = it.get("project")
            if not p:
                continue
            d = stat.setdefault(p, {"open": 0, "submitted": 0, "verified": 0})
            s = it.get("status")
            if s in ("open", "rework"):
                d["open"] += 1
            elif s == "submitted":
                d["submitted"] += 1
            elif s == "verified":
                d["verified"] += 1
            ep = it.get("episode")
            if ep is not None:
                m = ep_stat.setdefault(p, {})
                # 同一集可能有多条，未完成优先显示
                cur = m.get(ep)
                if cur is None or (s in ("open", "rework") and cur.get("status") != "open"):
                    m[ep] = {"id": it.get("id"), "status": s,
                             "issue": it.get("issue") or "",
                             "editor": it.get("editor") or ""}

        for r in rows:
            st = str(r["custom_status"] or "").strip()
            if st not in IN_PROGRESS:
                continue
            plan = {}
            raw = r["episode_plan"] or ""
            if raw:
                try:
                    pj = json.loads(raw) if isinstance(raw, str) else raw
                    if isinstance(pj, dict):
                        plan = pj
                except Exception:
                    plan = {}
            s = stat.get(r["name"], {"open": 0, "submitted": 0, "verified": 0})
            out.append({
                "name": r["name"],
                "department": r["department"] or "",
                "month": r["project_month"] or "",
                "status": st,
                "total": int(r["total_episodes"] or 0),
                "plan": plan,
                "plan_count": len(plan),
                "rev_open": s["open"],
                "rev_submitted": s["submitted"],
                "rev_verified": s["verified"],
                "ep_status": ep_stat.get(r["name"], {}),
            })
        # 欠修改的排前面
        out.sort(key=lambda x: (-(x["rev_open"] + x["rev_submitted"]), x["name"]))
        return _ok(projects=out)

    # ---------- 批量登记（勾选多集一次提交） ----------
    @app.route("/api/revisions/batch", methods=["POST"])
    def rev_batch_create():
        d = request.get_json(silent=True) or {}
        project = (d.get("project") or "").strip()
        eps = d.get("episodes") or []
        if not project:
            return _err("缺少项目名")
        if not isinstance(eps, list) or not eps:
            return _err("没有勾选集数")
        editor_map = d.get("editors") or {}
        issue = (d.get("issue") or "").strip()
        deadline = (d.get("deadline") or "").strip()
        made = 0
        skipped = 0
        # 已在库里的（open/submitted）不重复登记
        exist = set()
        for it in R.list_items(db_path, project=project):
            if it.get("status") in ("open", "rework", "submitted"):
                exist.add(it.get("episode"))
        for ep in eps:
            try:
                epn = int(ep)
            except Exception:
                continue
            if epn in exist:
                skipped += 1
                continue
            ed = editor_map.get(str(epn)) or editor_map.get(epn) or d.get("editor") or ""
            R.create_item(db_path, project, episode=epn, editor=ed,
                          issue=issue, link=(d.get("link") or "").strip(),
                          deadline=deadline)
            made += 1
        return _ok(created=made, skipped=skipped)

    # ---------- 剪辑师侧（内网访问） ----------
    @app.route("/api/revisions/my/<path:editor>")
    def rev_my(editor):
        items = R.list_items(db_path, editor=editor)
        return _ok(items=items, editor=editor)

    @app.route("/api/revisions/editors")
    def rev_editors():
        """剪辑师名单（供 /me 页选择名字）。"""
        import sqlite3 as _sq
        names = set()
        # 1) 团队表
        try:
            con = _sq.connect(db_path, timeout=10)
            try:
                for (nm,) in con.execute("SELECT name FROM team_members"):
                    if nm:
                        names.add(str(nm).strip())
            finally:
                con.close()
        except Exception as e:
            print("[rev] 读 team_members 失败:", e)
        # 2) 分集分配里出现过的人（更权威，一定有活）
        try:
            con = _sq.connect(db_path, timeout=10)
            try:
                rows = con.execute(
                    "SELECT episode_plan FROM projects "
                    "WHERE episode_plan IS NOT NULL AND episode_plan != ''").fetchall()
            finally:
                con.close()
            for (raw,) in rows:
                try:
                    pj = json.loads(raw)
                except Exception:
                    continue
                if isinstance(pj, dict):
                    for v in pj.values():
                        if v:
                            names.add(str(v).strip())
        except Exception as e:
            print("[rev] 读 episode_plan 失败:", e)
        # 3) 修改单里出现过的人
        try:
            for it in R.list_items(db_path):
                if it.get("editor"):
                    names.add(str(it["editor"]).strip())
        except Exception:
            pass
        names.discard("")
        return _ok(editors=sorted(names))

    @app.route("/api/revisions/host")
    def rev_host():
        """当前对外访问地址（给剪辑师发的那个）。"""
        import socket as _sk
        ip = ""
        try:
            s = _sk.socket(_sk.AF_INET, _sk.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
        except Exception:
            pass
        port = "8089"
        try:
            host = request.host or ""
            if ":" in host:
                port = host.rsplit(":", 1)[1]
        except Exception:
            pass
        return _ok(ip=ip, port=port, url=("http://%s:%s/me" % (ip, port)) if ip else "")

    # ---------- 剪辑师页面 ----------
    @app.route("/me")
    def rev_me_page():
        return render_template_string(_ME_HTML)

    return True


_ME_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>我的修改任务</title>
<style>
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
     background:#f5f5f7;color:#1d1d1f;padding-bottom:40px}
.hd{position:sticky;top:0;background:#fff;border-bottom:1px solid #e5e5ea;
    padding:14px 18px;display:flex;align-items:center;gap:12px;z-index:10}
.hd h1{font-size:16px;margin:0;font-weight:600;flex:1}
select,button{font-family:inherit;font-size:13px}
select{padding:6px 10px;border:1px solid #d2d2d7;border-radius:8px;background:#fff}
.wrap{max-width:720px;margin:0 auto;padding:16px}
.tip{background:#fff;border-radius:12px;padding:16px;color:#86868b;font-size:13px;line-height:1.6}
.card{background:#fff;border-radius:12px;padding:14px 16px;margin-bottom:10px;
      border:1px solid #e5e5ea;display:flex;gap:12px;align-items:flex-start}
.dot{width:8px;height:8px;border-radius:50%;margin-top:7px;flex:0 0 auto}
.dot.red{background:#ff3b30}.dot.orange{background:#ff9500}.dot.gray{background:#c7c7cc}
.body{flex:1;min-width:0}
.proj{font-size:13px;color:#86868b;margin-bottom:3px}
.ep{font-size:15px;font-weight:600;margin-right:8px}
.issue{font-size:14px;line-height:1.5;margin:4px 0 6px}
.meta{font-size:12px;color:#86868b}
.tag{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;margin-left:6px}
.tag.open{background:#ffe5e5;color:#c62828}
.tag.rework{background:#ffe0e0;color:#c62828}
.tag.submitted{background:#fff3e0;color:#e65100}
.tag.verified{background:#e8f5e9;color:#2e7d32}
.btn{border:0;background:#0071e3;color:#fff;padding:7px 16px;border-radius:8px;cursor:pointer}
.btn:disabled{opacity:.5;cursor:default}
.btn.ghost{background:#f5f5f7;color:#1d1d1f;border:1px solid #d2d2d7}
.empty{text-align:center;color:#86868b;padding:60px 20px;font-size:14px}
</style></head><body>
<div class="hd">
  <h1>我的修改任务</h1>
  <select id="who" onchange="load()"><option value="">选择你的名字</option></select>
</div>
<div class="wrap" id="list"><div class="tip">请先在右上角选择你的名字。</div></div>
<script>
var CUR = '';
function el(id){return document.getElementById(id)}
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function loadEditors(){
  fetch('/api/revisions/editors').then(function(r){return r.json()}).then(function(d){
    var s=el('who');
    (d.editors||[]).forEach(function(n){
      var o=document.createElement('option'); o.value=n; o.textContent=n; s.appendChild(o);
    });
    var saved=localStorage.getItem('rev_editor');
    if(saved){ s.value=saved; CUR=saved; load(); }
  });
}
function load(){
  CUR = el('who').value;
  if(!CUR){ el('list').innerHTML='<div class="tip">请先在右上角选择你的名字。</div>'; return; }
  localStorage.setItem('rev_editor', CUR);
  fetch('/api/revisions/my/'+encodeURIComponent(CUR)).then(function(r){return r.json()}).then(function(d){
    var items=(d.items||[]).filter(function(x){return x.status!=='verified'});
    if(!items.length){ el('list').innerHTML='<div class="empty">🎉 你手上没有待处理的修改</div>'; return; }
    el('list').innerHTML = items.map(function(it){
      var canSubmit = (it.status==='open'||it.status==='rework');
      return '<div class="card">'
        + '<span class="dot '+(canSubmit?'red':'orange')+'"></span>'
        + '<div class="body">'
        +   '<div class="proj">'+esc(it.project)+'</div>'
        +   '<div><span class="ep">第 '+esc(it.episode)+' 集</span>'
        +     '<span class="tag '+it.status+'">'+esc(it.status_label)+'</span></div>'
        +   '<div class="issue">'+esc(it.issue||'（未填写问题描述）')+'</div>'
        +   '<div class="meta">'+(it.deadline?('截止 '+esc(it.deadline)+'　'):'')
        +     (it.rework_count?('已返工 '+it.rework_count+' 次'):'')+'</div>'
        +   (it.link?('<div class="meta" style="margin-top:4px">参考：<a href="'+esc(it.link)+'" target="_blank">'+esc(it.link)+'</a></div>'):'')
        + '</div>'
        + (canSubmit? '<button class="btn" onclick="submitOne('+it.id+',this)">标记已改完</button>' : '<span class="meta">等待验收</span>')
        + '</div>';
    }).join('');
  });
}
function submitOne(id, btn){
  btn.disabled=true; btn.textContent='提交中…';
  fetch('/api/revisions/'+id+'/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})
    .then(function(r){return r.json()}).then(function(d){
      if(d.ok){ load(); } else { btn.disabled=false; btn.textContent='标记已改完'; alert(d.message||'提交失败'); }
    }).catch(function(e){ btn.disabled=false; btn.textContent='标记已改完'; alert('提交失败: '+e); });
}
loadEditors();
</script></body></html>"""
