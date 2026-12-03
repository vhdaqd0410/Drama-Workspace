# -*- coding: utf-8 -*-
"""回归：成片检测必须排除「正在输出」的文件。"""
import io
import os
import sys
import time
import tempfile
import shutil
import threading
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "backend"))

from deliver import DeliverMixin  # noqa: E402


class FakeDB:
    def __init__(self, proj):
        self.proj = proj

    def get_project(self, name):
        return self.proj


def make_engine(proj, outdir_name="01上映单集版"):
    eng = DeliverMixin()
    eng.db = FakeDB(proj)
    eng._lock = threading.Lock()
    eng._output_dir_cache = {}
    eng._output_dir_check_ts = {}
    eng.output_dir_name = outdir_name
    eng.config = {}
    eng.special_projects = {}
    # 直接指定成片目录，跳过递归查找
    eng._find_output_dirs = lambda base, name: [os.path.join(base, outdir_name)]
    return eng


class SettledFilterTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.out = os.path.join(self.root, "01上映单集版")
        os.makedirs(self.out)
        self.proj = {"name": "T1", "group_path": self.root, "production_path": ""}

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _touch(self, name, age_sec=0, size=1024):
        p = os.path.join(self.out, name)
        with open(p, "wb") as f:
            f.write(b"0" * size)
        if age_sec:
            t = time.time() - age_sec
            os.utime(p, (t, t))
        return p

    def test_fresh_file_excluded(self):
        self._touch("01.mp4", age_sec=0)      # 刚写完，仍可能还在落盘
        eng = make_engine(self.proj)
        got = eng._collect_video_filenames("T1", settled_only=True, min_age=15)
        self.assertEqual(got, [], "刚生成的文件不应算已完成")

    def test_old_file_included(self):
        self._touch("01.mp4", age_sec=60)
        eng = make_engine(self.proj)
        got = eng._collect_video_filenames("T1", settled_only=True, min_age=15)
        self.assertEqual(got, ["01.mp4"], "写入完成超过阈值的文件应计入")

    def test_temp_and_empty_excluded(self):
        self._touch("02.mp4", age_sec=60, size=0)          # 空文件
        self._touch("03.tmp", age_sec=60)                   # 临时后缀
        self._touch("04.mp4.part", age_sec=60)              # 分片
        self._touch("05.mp4", age_sec=60)                   # 正常
        eng = make_engine(self.proj)
        got = eng._collect_video_filenames("T1", settled_only=True, min_age=15)
        self.assertEqual(got, ["05.mp4"], "空文件/临时文件/分片不应计入")

    def test_mixed_counts(self):
        self._touch("01.mp4", age_sec=60)
        self._touch("02.mp4", age_sec=60)
        self._touch("03.mp4", age_sec=0)   # 正在输出
        eng = make_engine(self.proj)
        got = eng._collect_video_filenames("T1", settled_only=True, min_age=15)
        self.assertEqual(len(got), 2, "正在输出的那集不能算进来")

    def test_unsettled_mode_returns_all(self):
        self._touch("01.mp4", age_sec=60)
        self._touch("02.mp4", age_sec=0)
        eng = make_engine(self.proj)
        got = eng._collect_video_filenames("T1", settled_only=False)
        self.assertEqual(len(got), 2, "非严格模式（算 pending 用）应返回全部视频")


if __name__ == "__main__":
    unittest.main()
