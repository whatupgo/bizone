# -*- coding: utf-8 -*-
"""datadir: 웹 밖 bizone-data 폴더가 있으면 NARA_DATA·NARA_PRESETS 로 쓰고, 이미 지정된 값은 건드리지 않음"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import datadir  # noqa: E402


class DataDirTest(unittest.TestCase):
    def run_apply(self, env, make=()):
        with tempfile.TemporaryDirectory() as tmp:
            for d in make:
                os.makedirs(os.path.join(tmp, d))
            with mock.patch.object(datadir, "SAFE", tmp), mock.patch.dict(os.environ, env, clear=True):
                datadir.apply()
                return tmp, os.environ.get("NARA_DATA"), os.environ.get("NARA_PRESETS")

    def test_uses_safe_dirs(self):
        tmp, data, presets = self.run_apply({}, ("nara", "bizone"))
        self.assertEqual(data, os.path.join(tmp, "nara"))
        self.assertEqual(presets, os.path.join(tmp, "bizone"))

    def test_missing_folder_keeps_old_location(self):
        _, data, presets = self.run_apply({})
        self.assertIsNone(data)
        self.assertIsNone(presets)

    def test_env_wins(self):
        _, data, presets = self.run_apply({"NARA_DATA": "x", "NARA_PRESETS": "y"}, ("nara", "bizone"))
        self.assertEqual((data, presets), ("x", "y"))

    def test_safe_is_outside_web_share(self):
        # .../web/blog/nara/datadir.py → SAFE 는 web 공유 폴더(.../web)와 나란히
        web = os.path.dirname(datadir.BLOG)
        self.assertEqual(os.path.dirname(datadir.SAFE), os.path.dirname(web))
        self.assertFalse(datadir.SAFE.startswith(web + os.sep))


if __name__ == "__main__":
    unittest.main()
