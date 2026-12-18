# -*- coding: utf-8 -*-
"""端到端契约测试：任务表 → 完成事件 → 按钮，全链路用隔离数据验证。

覆盖用户要求的完整状态流：
  同步素材 → 剪辑完成 → 回传 → 交付完成
每一步验证三件事：
  1) task_registry 的任务状态是否正确（悬浮窗靠它显示进度）
  2) 完成事件是否带全字段（title/detail/path/project）
  3) 按钮 actions 是否根据事件正确生成（不再靠标题猜）
"""
import io
import os
import sys
import time
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "backend"))


def fresh_registry():
    """每次拿一个干净的注册表实例（模块级单例，测完清理）。"""
    import task_registry as tr
    tr.clear()
    return tr


class TaskRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tr = fresh_registry()

    def tearDown(self):
        self.tr.clear()

    def test_lifecycle(self):
        tid = self.tr.start("delivery", "测试项目A", total=70, message="开始复制")
        act = self.tr.active()
        self.assertEqual(len(act), 1)
        self.assertEqual(act[0]["status"], "running")
        self.assertEqual(act[0]["project"], "测试项目A")
        self.assertEqual(act[0]["kind"], "delivery")

        self.tr.update(tid, current=35)
        act = self.tr.active()
        self.assertEqual(act[0]["current"], 35)
        self.assertEqual(act[0]["pct"], 50)

        self.tr.finish(tid, "done", message="完成", path=r"D:\dst")
        self.assertEqual(len(self.tr.active()), 0, "完成后不应再出现在进行中列表")
        snap = self.tr.get(tid)
        self.assertEqual(snap["status"], "done")
        self.assertEqual(snap["pct"], 100)
        self.assertEqual(snap["path"], r"D:\dst")

    def test_fail(self):
        tid = self.tr.start("deliver", "测试项目B", total=10)
        self.tr.finish(tid, "error", message="复制失败")
        self.assertEqual(len(self.tr.active()), 0)
        self.assertEqual(self.tr.get(tid)["status"], "error")

    def test_multiple_tasks(self):
        self.tr.start("qa", "项目1", total=70)
        self.tr.start("delivery", "项目2", total=70)
        self.assertEqual(len(self.tr.active()), 2, "多任务应同时可见（悬浮窗要都显示）")

    def test_stale_running_task_auto_interrupted(self):
        """长时间没更新的 running 任务应被判中断，不会永远占着悬浮窗。"""
        import task_registry as tr
        tid = tr.start("deliver", "僵尸任务", total=10)
        with tr._LOCK:
            tr._TASKS[tid]["updated_at"] = time.time() - (tr.STALE_SECONDS + 60)
        self.assertEqual(len(tr.active()), 0, "超时任务不应再算进行中")
        self.assertEqual(tr.get(tid)["status"], "interrupted")


class NotifyActionsTests(unittest.TestCase):
    """完成事件 → 按钮，四种业务类型逐个验证。"""

    def _make_engine(self):
        from sync_engine import SyncEngine
        from db import Database
        import tempfile
        tmp = tempfile.mkdtemp(prefix="wb_e2e_")
        cfg = {
            "nas": {"group_root": os.path.join(tmp, "group"),
                    "production_roots": [os.path.join(tmp, "prod")],
                    "production_labels": {}, "unc_map": {}},
            "sync": {"mode": "full", "exclude_patterns": []},
            "output_dir_name": "01上映单集版",
            "delivery_folder": os.path.join(tmp, "000交付"),
            "watcher": {"enabled": False},
            "special_projects": {},
            "web": {"host": "127.0.0.1", "port": 8089, "api_secret": "t"},
            "logging": {"level": "ERROR"},
            "fenmiaozhen": {"enabled_departments": []},
        }
        db = Database(db_path=os.path.join(tmp, "e2e.db"))
        eng = SyncEngine(cfg, db)
        self._tmp = tmp
        self._db = db
        return eng

    def setUp(self):
        self.eng = self._make_engine()
        self.captured = []
        eng = self.eng

        def _hook(title, msg, proj="", path="", actions=None):
            self.captured.append({"title": title, "msg": msg, "project": proj,
                                  "path": path, "actions": actions or []})
        eng.notify_hook = _hook

    def _fire(self, event):
        """把事件喂给通知记录器（等价于业务完成时 _sse_publish 的效果）。"""
        self.eng._record_notify_event(event)

    # ---------- 1. 同步素材完成 ----------
    def test_sync_done(self):
        self._fire({"type": "notify", "title": "✅ 素材同步完成",
                    "message": "测试项目 已同步到组内"})
        self.assertEqual(len(self.captured), 1)
        c = self.captured[0]
        self.assertIn("同步", c["title"])
        kinds = [a["kind"] for a in c["actions"]]
        self.assertIn("goto_fenji", kinds, "同步完成后应有『去分集』按钮")

    # ---------- 2. 剪辑完成 ----------
    def test_edit_complete(self):
        self._fire({"type": "done", "project": "测试项目C",
                    "title": "✂️ 项目已剪辑完成",
                    "detail": "已产出 70/70 集"})
        c = self.captured[0]
        kinds = [a["kind"] for a in c["actions"]]
        self.assertIn("open_deliver", kinds, "剪辑完成后应有『去回传』")
        self.assertIn("fm", kinds, "剪辑完成后应有『上传到分秒帧』")
        self.assertNotIn("goto_fenji", kinds, "剪辑完成不该再指向分集")

    # ---------- 3. 回传完成（带路径） ----------
    def test_deliver_done_with_path(self):
        self._fire({"type": "deliver", "project": "测试项目D",
                    "status": "done", "path": r"D:\prod\测试项目D"})
        c = self.captured[0]
        self.assertEqual(c["path"], r"D:\prod\测试项目D")
        kinds = [a["kind"] for a in c["actions"]]
        self.assertIn("copy", kinds, "回传完成应有『复制路径』")
        self.assertIn("open", kinds, "回传完成应有『打开路径』")

    # ---------- 4. 交付完成 ----------
    def test_delivery_done(self):
        self._fire({"type": "deliver", "project": "测试项目E", "status": "done",
                    "mode": "delivery", "path": r"D:\prod\000交付"})
        c = self.captured[0]
        kinds = [a["kind"] for a in c["actions"]]
        self.assertIn("copy", kinds)
        self.assertIn("open", kinds)

    # ---------- 5. 质检完成 ----------
    def test_qa_done(self):
        self._fire({"type": "qa_done", "project": "测试项目F",
                    "passed": 68, "warnings": 2, "failed": 0, "has_report": True})
        c = self.captured[0]
        kinds = [a["kind"] for a in c["actions"]]
        self.assertIn("goto_qa", kinds, "质检完成应有『去质检页』")

    # ---------- 6. 无路径时不应出现复制/打开按钮 ----------
    def test_deliver_done_without_path_has_no_path_buttons(self):
        self._fire({"type": "deliver", "project": "测试项目G", "status": "done"})
        c = self.captured[0]
        kinds = [a["kind"] for a in c["actions"]]
        self.assertNotIn("copy", kinds, "没有路径时不该出现『复制路径』死按钮")
        self.assertNotIn("open", kinds, "没有路径时不该出现『打开路径』死按钮")

    # ---------- 7. 失败事件 ----------
    def test_deliver_error(self):
        self._fire({"type": "deliver", "project": "测试项目H", "status": "error"})
        c = self.captured[0]
        self.assertIn("失败", c["title"])

    # ---------- 8. 无标题事件不应弹 ----------
    def test_no_title_skipped(self):
        self._fire({"type": "notify", "title": "", "message": "空"})
        self.assertEqual(len(self.captured), 0, "无标题事件不应触发气泡")


class BubbleRenderTests(unittest.TestCase):
    """浮窗渲染：通过运行中的服务验证 actions 真被画成按钮。"""

    def _render(self, title, actions, style="light"):
        # 仅加载桌面渲染函数和路由，不导入含有单实例及窗口初始化的入口。
        import ast
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from flask import Flask
        src = Path(__file__).resolve().parents[1] / "main_desktop.py"
        tree = ast.parse(src.read_text(encoding="utf-8-sig"))
        names = {"_strip_emoji", "_bubble_style", "_accent_for", "_lerp_rgb",
                 "_fit_text", "_theme_for", "_diag_gradient", "_draw_badge",
                 "_load_app_icon_pil", "_paste_icon", "_accent_hex_for",
                 "_render_bubble_image", "_api_self_bubble_render"}
        constants = {"_BUBBLE_STYLES", "_FONT_REG", "_FONT_BOLD", "_EMOJI_RE",
                     "_LIGHT_THEMES", "_ICON_SIZES"}
        nodes = [n for n in tree.body if isinstance(n, ast.Assign)
                 and getattr(n.targets[0], "id", "") in constants]
        nodes += [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                  and n.name in names]
        with TemporaryDirectory() as temp:
            app = Flask(__name__)
            scope = dict(os=os, BASE_DIR=temp, flask_app=app)
            exec(compile(ast.Module(nodes, []), str(src), "exec"), scope)
            return app.test_client().get("/api/_self/bubble_render", query_string={
                "style": style, "title": title, "actions": actions, "progress": 0.5
            }).get_json()

    def test_deliver_buttons(self):
        d = self._render("📦 回传完成", "copy,open")
        self.assertTrue(d.get("ok"))
        self.assertEqual(d.get("buttons"), ["复制路径", "打开路径"],
                         "回传完成应渲染出两个路径按钮")

    def test_qa_button(self):
        d = self._render("🔍 质检完成", "goto_qa")
        self.assertEqual(d.get("buttons"), ["去质检页"])

    def test_edit_complete_buttons(self):
        d = self._render("✂️ 项目已剪辑完成", "open_deliver,fm")
        self.assertEqual(d.get("buttons"), ["去回传", "上传到分秒帧"])

    def test_no_actions(self):
        d = self._render("📦 回传完成", "")
        self.assertEqual(d.get("buttons"), [], "不传 actions 时不应有按钮")


if __name__ == "__main__":
    unittest.main()
