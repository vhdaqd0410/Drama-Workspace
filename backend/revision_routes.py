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

        try:
            _links_all = R.all_links(db_path)
        except Exception:
            _links_all = {}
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
                "rev_link": _links_all.get(r["name"], ""),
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

    # ---------- 单项目分集分配（状态改「修改中」时弹窗用） ----------
    @app.route("/api/revisions/project_plan/<path:project>")
    def rev_project_plan(project):
        import sqlite3 as _sq
        plan = {}
        try:
            con = _sq.connect(db_path, timeout=10)
            con.row_factory = _sq.Row
            try:
                r = con.execute("SELECT episode_plan FROM projects WHERE name = ?",
                                (project,)).fetchone()
            finally:
                con.close()
            if r and r["episode_plan"]:
                pj = json.loads(r["episode_plan"])
                if isinstance(pj, dict):
                    plan = pj
        except Exception as e:
            print("[rev] 读分集分配失败:", e)
        # 已有的修改单状态
        ep_st = {}
        for it in R.list_items(db_path, project=project):
            ep = it.get("episode")
            if ep is not None:
                s = it.get("status")
                if ep not in ep_st or s in ("open", "rework"):
                    ep_st[str(ep)] = {"id": it.get("id"), "status": s}
        return _ok(project=project, plan=plan,
                   ep_status=ep_st, link=R.get_link(db_path, project))

    # ---------- 按项目汇总（首页卡片角标用） ----------
    @app.route("/api/revisions/by_project")
    def rev_by_project():
        """返回 {项目: {open, submitted, total, episodes:[...]}}，供卡片角标与分集标记。"""
        out = {}
        try:
            items = R.list_items(db_path)
        except Exception as e:
            return _err("读取修改单失败: %s" % e, 500)
        for it in items:
            p = it.get("project")
            if not p:
                continue
            d = out.setdefault(p, {"open": 0, "submitted": 0, "total": 0,
                                   "episodes": {}, "link": ""})
            s = it.get("status")
            d["total"] += 1
            if s in ("open", "rework"):
                d["open"] += 1
            elif s in ("submitted", "verified"):
                d["submitted"] += 1
            ep = it.get("episode")
            if ep is not None:
                old = d["episodes"].get(str(ep))
                if old is None or s in ("open", "rework"):
                    d["episodes"][str(ep)] = s
        try:
            for k, v in R.all_links(db_path).items():
                if k in out:
                    out[k]["link"] = v
        except Exception:
            pass
        return _ok(projects=out)

    # ---------- 短链解析 ----------
    @app.route("/api/revisions/resolve_link", methods=["POST"])
    def rev_resolve_link():
        """把分享短链解析成可打开的真实地址。

        mdl.ink 这类是标准 302 跳转，跟一下就拿到 mediatrack 的 review 地址。
        只允许 http/https，且最终域名必须是我们认可的站点，避免被当跳板。
        """
        import urllib.request as _ur
        import urllib.parse as _up

        d = request.get_json(silent=True) or {}
        raw = (d.get("url") or "").strip()
        if not raw:
            return _err("缺少链接")
        if not raw.lower().startswith(("http://", "https://")):
            raw = "https://" + raw

        ALLOW_HOSTS = ("mediatrack.cn",)
        MAX_HOPS = 6

        class _NoRedirect(_ur.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        cur = raw
        final = raw
        try:
            for _ in range(MAX_HOPS):
                op = _ur.build_opener(_NoRedirect())
                op.addheaders = [
                    ("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"),
                    ("Accept", "text/html,application/xhtml+xml"),
                ]
                try:
                    r = op.open(cur, timeout=12)
                    final = r.geturl() or cur
                    r.read(64)
                    break
                except Exception as he:
                    code = getattr(he, "code", None)
                    loc = None
                    try:
                        loc = he.headers.get("Location")
                    except Exception:
                        loc = None
                    if code in (301, 302, 303, 307, 308) and loc:
                        cur = _up.urljoin(cur, loc)
                        final = cur
                        continue
                    # 200 但没跳，就是这个地址
                    final = cur
                    break
        except Exception as e:
            print("[rev] 解析链接失败:", e)
            return _err("解析失败: %s" % e, 500)

        # 校验最终域名
        try:
            host = (_up.urlparse(final).hostname or "").lower()
        except Exception:
            host = ""
        trusted = any(host == h or host.endswith("." + h) for h in ALLOW_HOSTS)
        if not trusted:
            return _ok(url=final, original=raw, trusted=False,
                       message="解析到非分秒帧站点，已保留原样")

        return _ok(url=final, original=raw, trusted=True,
                   changed=(final != raw))

    # ---------- 项目修改链接 ----------
    @app.route("/api/revisions/link/<path:project>", methods=["GET", "POST"])
    def rev_link(project):
        if request.method == "GET":
            return _ok(project=project, url=R.get_link(db_path, project))
        d = request.get_json(silent=True) or {}
        url = (d.get("url") or "").strip()
        R.set_link(db_path, project, url)
        return _ok(project=project, url=url)

    @app.route("/api/revisions/links")
    def rev_links():
        return _ok(links=R.all_links(db_path))

    # ---------- 修改口令 ----------
    @app.route("/api/revisions/passcode", methods=["GET", "POST"])
    def rev_passcode():
        if request.method == "GET":
            pc = _get_passcode()
            return _ok(passcode=pc, is_default=(pc == "1234"))
        d = request.get_json(silent=True) or {}
        new = (d.get("passcode") or "").strip()
        old = (d.get("old") or "").strip()
        if old and old != _get_passcode():
            return _err("\u539f\u53e3\u4ee4\u4e0d\u5bf9")
        if len(new) < 2:
            return _err("\u53e3\u4ee4\u81f3\u5c11 2 \u4f4d")
        try:
            p = _auth_file()
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"passcode": new}, f, ensure_ascii=False, indent=1)
            return _ok(passcode=new)
        except Exception as e:
            return _err("\u4fdd\u5b58\u5931\u8d25: %s" % e, 500)

    # ---------- 剪辑师登录 ----------
    def _auth_file():
        return os.path.join(os.path.dirname(db_path), "revision_auth.json")

    def _get_passcode():
        try:
            p = _auth_file()
            if os.path.isfile(p):
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                pc = str(d.get("passcode") or "").strip()
                if pc:
                    return pc
        except Exception:
            pass
        return "1234"

    @app.route("/api/revisions/login", methods=["POST"])
    def rev_login():
        d = request.get_json(silent=True) or {}
        name = (d.get("name") or "").strip()
        pwd = (d.get("passcode") or "").strip()
        if not name:
            return _err("请选择你的名字")
        if not pwd:
            return _err("请输入口令")
        if pwd != _get_passcode():
            return _err("口令不对")
        # 名字必须在名单里
        import sqlite3 as _sq
        names = set()
        try:
            con = _sq.connect(db_path, timeout=10)
            try:
                for (nm,) in con.execute("SELECT name FROM team_members"):
                    if nm:
                        names.add(str(nm).strip())
            finally:
                con.close()
        except Exception:
            pass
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
        except Exception:
            pass
        if name not in names:
            return _err("名单里没有这个人，请联系管理员")
        return _ok(name=name)

    # ---------- 剪辑师侧（内网访问） ----------
    @app.route("/api/revisions/my/<path:editor>")
    def rev_my(editor):
        items = R.list_items(db_path, editor=editor)
        links = R.all_links(db_path)
        for it in items:
            it["project_link"] = links.get(it.get("project"), "")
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
.who{font-size:13px;color:#0071e3;font-weight:600}
.out{border:1px solid #d2d2d7;background:#fff;border-radius:8px;padding:5px 12px;
     font-size:12px;cursor:pointer;color:#1d1d1f;font-family:inherit}
.wrap{max-width:720px;margin:0 auto;padding:16px}
/* 登录 */
.login{background:#fff;border-radius:14px;padding:26px 22px;max-width:380px;
  margin:60px auto;box-shadow:0 4px 20px rgba(0,0,0,.07)}
.login h2{font-size:17px;margin:0 0 4px;font-weight:600}
.login p{font-size:12px;color:#86868b;margin:0 0 18px;line-height:1.6}
.login label{font-size:12px;color:#86868b;display:block;margin:12px 0 5px}
.login input{width:100%;padding:10px 12px;border:1px solid #d2d2d7;
  border-radius:9px;font-size:14px;font-family:inherit;outline:none}
.login input:focus{border-color:#0071e3}
.login .btn{width:100%;margin-top:20px;padding:11px;border:0;border-radius:9px;
  background:#0071e3;color:#fff;font-size:14px;cursor:pointer;font-family:inherit}
.login .btn:disabled{opacity:.5}
.err{color:#c62828;font-size:12px;margin-top:12px;min-height:16px}
/* 任务卡 */
.card{background:#fff;border-radius:12px;padding:14px 16px;margin-bottom:10px;
      border:1px solid #e5e5ea;display:flex;gap:12px;align-items:flex-start}
.dot{width:8px;height:8px;border-radius:50%;margin-top:7px;flex:0 0 auto;background:#ff3b30}
.dot.sub{background:#ff9500}
.body{flex:1;min-width:0}
.proj{font-size:13px;color:#86868b;margin-bottom:3px}
.ep{font-size:15px;font-weight:600;margin-right:8px}
.tag{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;margin-left:6px}
.tag.open{background:#ffe5e5;color:#c62828}
.tag.rework{background:#ffe0e0;color:#c62828}
.tag.submitted{background:#fff3e0;color:#e65100}
.btn2{border:0;background:#0071e3;color:#fff;padding:8px 18px;border-radius:9px;
  cursor:pointer;font-size:13px;font-family:inherit;flex:0 0 auto}
.btn2:disabled{opacity:.5;cursor:default}
.empty{text-align:center;color:#86868b;padding:60px 20px;font-size:14px}
.hint{font-size:12px;color:#a1a1a6;text-align:center;margin-top:14px}
</style></head><body>
<div class="hd">
  <h1>我的修改任务</h1>
  <span class="who" id="whoLabel"></span>
  <button class="out" id="btnOut" style="display:none" onclick="logout()">退出</button>
</div>
<div class="wrap" id="list"></div>

<div class="login" id="loginBox">
  <h2>登录</h2>
  <p>输入团队口令后，只能看到你自己的修改任务。</p>
  <label>你的名字</label>
  <input id="who" placeholder="输入你的名字（和团队表一致）" oninput="checkReady()"
         onkeydown="if(event.key==='Enter')doLogin()">
  <label>团队口令</label>
  <input id="pwd" type="password" placeholder="向管理员索取" oninput="checkReady()"
         onkeydown="if(event.key==='Enter')doLogin()">
  <div class="err" id="err"></div>
  <button class="btn" id="btnLogin" onclick="doLogin()" disabled>进入</button>
</div>

<script>
var CUR = '';
function el(id){return document.getElementById(id)}
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function api2(m,u,b){
  var o={method:m,headers:{'Content-Type':'application/json'}};
  if(b) o.body=JSON.stringify(b);
  return fetch(u,o).then(function(r){return r.json()});
}
function checkReady(){
  el('btnLogin').disabled = !(el('who').value && el('pwd').value);
}
function loadEditors(){
  var saved=localStorage.getItem('rev_me_name');
  if(saved) el('who').value=saved;
  checkReady();
}
function doLogin(){
  var name=el('who').value, pwd=el('pwd').value;
  if(!name||!pwd) return;
  el('btnLogin').disabled=true; el('btnLogin').textContent='登录中…'; el('err').textContent='';
  api2('POST','/api/revisions/login',{name:name,passcode:pwd}).then(function(d){
    if(d && d.ok){
      CUR=name;
      localStorage.setItem('rev_me_name', name);
      el('loginBox').style.display='none';
      el('whoLabel').textContent=name;
      el('btnOut').style.display='';
      load();
    } else {
      el('err').textContent=(d && d.message)||'登录失败';
      el('btnLogin').disabled=false; el('btnLogin').textContent='进入';
    }
  }).catch(function(e){
    el('err').textContent='网络错误：'+e;
    el('btnLogin').disabled=false; el('btnLogin').textContent='进入';
  });
}
function logout(){
  localStorage.removeItem('rev_me_name');
  CUR='';
  el('whoLabel').textContent='';
  el('btnOut').style.display='none';
  el('loginBox').style.display='';
  el('pwd').value='';
  el('list').innerHTML='';
  checkReady();
}
function load(){
  if(!CUR) return;
  api2('GET','/api/revisions/my/'+encodeURIComponent(CUR)).then(function(d){
    var items=(d.items||[]).filter(function(x){return x.status!=='verified'});
    if(!items.length){
      el('list').innerHTML='<div class="empty">🎉 你手上没有待处理的修改</div>';
      return;
    }
    el('list').innerHTML = items.map(function(it){
      var canSubmit=(it.status==='open'||it.status==='rework');
      return '<div class="card">'
        + '<span class="dot'+(canSubmit?'':' sub')+'"></span>'
        + '<div class="body">'
        +   '<div class="proj">'+esc(it.project)+'</div>'
        +   '<div><span class="ep">第 '+esc(it.episode)+' 集</span>'
        +     '<span class="tag '+it.status+'">'+(canSubmit?'待改':'已修改')+'</span></div>'
        +   (it.issue?('<div style="font-size:12px;color:#86868b;margin-top:4px">'+esc(it.issue)+'</div>'):'')
        +   (it.project_link?('<div style="margin-top:6px"><a href="'+esc(it.project_link)+'" target="_blank" style="font-size:12px;color:#0071e3;text-decoration:none">🔗 打开修改链接</a></div>'):'')
        + '</div>'
        + (canSubmit? '<button class="btn2" onclick="submitOne('+it.id+',this)">改完了</button>' : '<span style="font-size:12px;color:#e65100">待确认</span>')
        + '</div>';
    }).join('');
  });
}
function submitOne(id, btn){
  btn.disabled=true; btn.textContent='提交中…';
  fetch('/api/revisions/'+id+'/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})
    .then(function(r){return r.json()}).then(function(d){
      if(d.ok){ load(); } else { btn.disabled=false; btn.textContent='改完了'; alert(d.message||'提交失败'); }
    }).catch(function(e){ btn.disabled=false; btn.textContent='改完了'; alert('提交失败: '+e); });
}
loadEditors();
</script></body></html>"""
