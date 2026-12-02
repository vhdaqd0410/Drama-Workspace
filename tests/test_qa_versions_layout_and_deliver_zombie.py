# -*- coding: utf-8 -*-
"""回归：质检识别交付结构里的版本 + 交付回传任务僵尸检测。

问题（2026-11）：
  1. 二部项目的版本文件夹在「000交付-二部/」下一层，
     而 auto_detect_folders 只扫项目根 → 一个版本都识别不到。
     修法：向下多看一层；并补「有码 / 上映单集版」关键词；
           同时排除素材/工程/人名条这类目录。
  2. 交付回传中途关掉系统复制窗口后，_deliver_tasks 仍是 running，
     再点回传一直提示「已有任务」，只能重启。
     修法：轮询线程写心跳 last_beat；检查时超过阈值判为中断并释放；
           另提供 reset_deliver_task 手动解卡。
"""
import io
import os
import sys
import tempfile
import shutil
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "backend"))

import qa_toolkits  # noqa: E402


def read(rel):
    with io.open(os.path.join(BASE, rel), encoding="utf-8") as f:
        return f.read()


class DeliveryLayoutDetectTests(unittest.TestCase):
    """模拟二部交付结构：项目根/000交付-二部/{各版本}"""

    VERSIONS = [
        "01上映单集版-有码版本",
        "02上映单集版-无码版本",
        "03有音乐有音效无字幕版本",
        "04无音乐无音效无字幕版本",
        "05无音乐无音效有字幕版本",
    ]

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.deliv = os.path.join(self.d, "000交付-二部")
        os.makedirs(self.deliv)
        for v in self.VERSIONS:
            os.makedirs(os.path.join(self.deliv, v))
            for i in range(1, 4):
                io.open(os.path.join(self.deliv, v, "%d.mp4" % i), "w").close()
        # 字幕目录
        srt = os.path.join(self.deliv, "06.字幕文件")
        os.makedirs(srt)
        for i in range(1, 4):
            io.open(os.path.join(srt, "%d.srt" % i), "w").close()
        # 素材/工程/人名条（应被排除）
        for junk in ("02_抽卡素材", "03_音频", "04_工程打包", "人名条", "03_交片"):
            os.makedirs(os.path.join(self.d, junk))
            io.open(os.path.join(self.d, junk, "x.mp4"), "w").close()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_versions_found_one_level_down(self):
        d = qa_toolkits.auto_detect_folders(self.d)
        avail = d["available_folders"]
        for v in self.VERSIONS:
            full = "000交付-二部/" + v
            self.assertIn(full, avail, "未识别交付目录下的版本: " + v)
        self.assertIn("000交付-二部/06.字幕文件", avail, "未识别字幕目录")

    def test_junk_folders_excluded(self):
        d = qa_toolkits.auto_detect_folders(self.d)
        avail = " | ".join(d["available_folders"])
        for junk in ("02_抽卡素材", "03_音频", "04_工程打包", "人名条", "03_交片"):
            self.assertNotIn(junk, avail, "素材/杂项目录被当成版本: " + junk)

    def test_cp_folder_and_counts(self):
        d = qa_toolkits.auto_detect_folders(self.d)
        self.assertEqual(d["cp_folder"], "000交付-二部/01上映单集版-有码版本",
                         "有码版应被认作成片")
        self.assertEqual(d["srt_count"], 3)
        self.assertTrue(d["consistent"])

    def test_has_code_and_banding_are_cp_like(self):
        d = qa_toolkits.auto_detect_folders(self.d)
        cp_like = d["cp_like_folders"]
        self.assertIn("000交付-二部/01上映单集版-有码版本", cp_like)
        self.assertIn("000交付-二部/02上映单集版-无码版本", cp_like)
        self.assertIn("000交付-二部/05无音乐无音效有字幕版本", cp_like,
                      "有字幕版本应算成片性质")
        self.assertIn("000交付-二部/03有音乐有音效无字幕版本", d["hardsub_folders"])
        self.assertIn("000交付-二部/04无音乐无音效无字幕版本", d["hardsub_folders"])

    def test_keyword_not_confused_by_parent_name(self):
        """父目录名（000交付-二部）不能干扰关键词判断。"""
        d = qa_toolkits.auto_detect_folders(self.d)
        # 若按完整相对路径判断 '00' 开头，会把每个版本都判成成片
        self.assertEqual(len(d["cp_like_folders"]), 3,
                         "疑似父目录名干扰了判断（成片性质项数量不对）")


class DeliverTaskZombieTests(unittest.TestCase):
    def test_helpers_exist(self):
        src = read("backend/deliver.py")
        for fn in ("_deliver_beat", "_deliver_task_active", "reset_deliver_task"):
            self.assertIn("def " + fn, src, "缺少 %s" % fn)

    def test_active_check_uses_heartbeat(self):
        src = read("backend/deliver.py")
        i = src.find("def _deliver_task_active")
        seg = src[i:i + 1400]
        self.assertIn("last_beat", seg, "未用心跳判断")
        self.assertIn("interrupted", seg, "超时后未标记中断")

    def test_pollers_write_heartbeat(self):
        src = read("backend/deliver.py")
        n = src.count('"last_beat"') + src.count("['last_beat']")
        self.assertGreaterEqual(n, 3, "心跳写入点太少（轮询可能没刷新）")

    def test_checks_use_active_helper(self):
        src = read("backend/deliver.py")
        self.assertGreaterEqual(src.count("_deliver_task_active("), 3,
                                "仍有地方直接用 status 判断，僵尸任务会卡住")

    def test_reset_api(self):
        src = read("backend/app.py")
        self.assertIn("/deliver_reset", src, "缺少强制重置接口")

    def test_frontend_reset_flow(self):
        js = read("static/js/deliver-events.js")
        self.assertIn("_maybeResetDeliverTask", js, "前端缺解卡流程")
        self.assertIn("/deliver_reset", js, "前端未调重置接口")
        # 文件夹回传必须判断 ok，否则失败也提示成功
        i = js.find("/api/deliver_folder/")
        seg = js[i - 200:i + 900]
        self.assertIn("r.ok === false", seg, "文件夹回传未判断失败")


if __name__ == "__main__":
    unittest.main()