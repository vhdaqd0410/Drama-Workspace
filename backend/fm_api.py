"""已鉴权的逐轮审核接口。分享文案只经请求体传输，不进入访问日志。"""
from flask import jsonify, request

from fm_review import extract_links
from fm_monitor import CheckInProgress
from fm_rounds import STALE


def register(app, engine):
    @app.after_request
    def no_review_cache(response):
        if request.endpoint in ("parse_review", "project_review"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/fm-review/parse")
    def parse_review():
        body = request.get_json(silent=True)
        try:
            return jsonify(ok=True, links=extract_links(body.get("text") if isinstance(body, dict) else ""))
        except ValueError as exc:
            return jsonify(ok=False, message=str(exc)), 400

    @app.route("/api/project/<path:name>/fm-review", methods=["GET", "POST"])
    def project_review(name):
        service = engine().reviews
        try:
            if request.method == "GET":
                if request.args.get("summary") == "1":
                    return jsonify(ok=True, card=service.card(service.engine.db.get_project(name)))
                return jsonify(ok=True, review=service.view(name))
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                return jsonify(ok=False, message="请求格式无效"), 400
            token, action = body.get("token"), body.get("action")
            if action == "preview_upload":
                return jsonify(ok=True, message=service.preview_upload(name, body.get("folder")))
            if action == "link":
                row = service.save_link(name, token, body.get("text"))
            elif action == "folders":
                return jsonify(ok=True, folders=service.folders(name, token))
            elif action == "bind":
                row = service.bind(name, token, body.get("folder"))
            elif action == "create":
                row = service.create_folder(name, token)
            elif action == "auto":
                row = service.set_auto(name, token, body.get("enabled"))
            elif action == "refresh":
                service.monitor.refresh(name, token)
                row = service.view(name)
            elif action == "check":
                row = service.monitor.check(name, token)
            elif action in ("open", "upload") and set(body) == {"action", "token"}:
                return jsonify(ok=True, message=service.open_folder(name, token, action == "upload"))
            else:
                return jsonify(ok=False, message="不支持的审核操作"), 400
            return jsonify(ok=True, review=row)
        except ValueError as exc:
            return jsonify(ok=False, message=str(exc)), 409 if isinstance(exc, CheckInProgress) or str(exc) == STALE else 400
        except OSError:
            return jsonify(ok=False, message="无法读写本轮记录或修改文件夹，请检查组盘连接和权限"), 503
