# -*- coding: utf-8 -*-
"""回归：设置保存交付模板后要立即生效（不再用启动时的旧快照）。

用户反馈（2026-11）：
  1. 设置里保存交付模板，切页回来就没了；
  2. 改「待交付」时只有二部模板，没有默认模板可选。

根因：config 是启动时传进 sync_engine 的 dict，保存只写文件，进程内一直是旧快照。
    → 选模板弹窗读 _se.config，永远看不到新配置。
修法：
    a) 保存设置后调 sync_engine.reload_config() 原地更新；
    b) 选模板接口优先读磁盘，即使重载失败也能拿到新值。
"""
import io
import os
import sys
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "backend"))


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class ReloadConfigTests(unittest.TestCase):
    def test_engine_has_reload(self):
        src = read("backend/sync_engine.py")
        self.assertIn("def reload_config", src, "缺少配置重载方法")

    def test_reload_updates_in_place(self):
        """必须原地更新 dict（其他地方持有同一个引用）。"""
        src = read("backend/sync_engine.py")
        i = src.find("def reload_config")
        seg = src[i:i + 1800]
        self.assertIn("self.config.clear()", seg, "未原地清空")
        self.assertIn("self.config.update(new)", seg, "未原地更新")
        for f in ("self.nas", "self._delivery_folder", "self._dept_labels"):
            self.assertIn(f + " =", seg, "派生字段 %s 未刷新" % f)

    def test_save_triggers_reload(self):
        src = read("backend/enhanced_routes.py")
        i = src.find("def api_config_save")
        seg = src[i:i + 5000]
        self.assertIn("reload_config", seg, "保存设置后没有重载配置")
        self.assertNotIn("import app as _app_mod", seg, "还留着无效的旧逻辑")

    def test_template_api_prefers_disk(self):
        """选模板接口优先读磁盘，避免重载失败时看不到新配置。"""
        src = read("backend/enhanced_routes.py")
        i = src.find("def project_delivery_templates")
        seg = src[i:i + 900]
        self.assertIn("_yaml_cfg()", seg, "模板接口未读磁盘配置")

    def test_frontend_reloads_after_save(self):
        js = read("static/js/team.js")
        i = js.find("async function saveDeliveryTemplates")
        seg = js[i:i + 900]
        self.assertIn("loadConfig()", seg, "保存后未重新读取")


class ConfigContentTests(unittest.TestCase):
    def test_has_dept2_and_default(self):
        """配置里要同时有二部模板和默认（兑底）模板。"""
        import yaml
        cfg = yaml.safe_load(read("backend/config.yaml"))
        tpls = cfg.get("delivery_templates") or []
        self.assertTrue(any(t.get("departments") for t in tpls),
                        "缺少部门专属模板")
        self.assertTrue(any(not t.get("departments") for t in tpls),
                        "缺少默认（兑底）模板")


class TemplateResolveAfterReloadTests(unittest.TestCase):
    def test_default_template_selectable(self):
        """二部项目选模板时，应能选到“二部_交片”和“000交付”两项。"""
        src = read("backend/enhanced_routes.py")
        i = src.find("def project_delivery_templates")
        seg = src[i:i + 3000]
        # 部门模板全部列出（不只匹配的那一条）
        self.assertIn("for it in normalize_delivery_templates(cfg)", seg,
                      "未列出全部模板")
        # 没有任何部门模板时，用全局 delivery_folder 当候选项
        self.assertIn("if not items", seg, "缺少全局兜底逻辑")


if __name__ == "__main__":
    unittest.main()