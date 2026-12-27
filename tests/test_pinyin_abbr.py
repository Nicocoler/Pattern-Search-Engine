# -*- coding: utf-8 -*-
"""拼音首字母缩写纯函数单测。"""

import unittest

from backend.app.core.pinyin_abbr import name_to_pinyin_abbr


class TestNameToPinyinAbbr(unittest.TestCase):
    def test_chinese_initials(self):
        self.assertEqual(name_to_pinyin_abbr("思源电气"), "sydq")
        self.assertEqual(name_to_pinyin_abbr("贵州茅台"), "gzmt")

    def test_keep_ascii_alnum_drop_symbols(self):
        self.assertEqual(name_to_pinyin_abbr("万科A"), "wka")
        self.assertEqual(name_to_pinyin_abbr("*ST宁科"), "stnk")
        self.assertEqual(name_to_pinyin_abbr("  茅台  "), "mt")

    def test_empty(self):
        self.assertEqual(name_to_pinyin_abbr(""), "")
        self.assertEqual(name_to_pinyin_abbr("***"), "")


if __name__ == "__main__":
    unittest.main()
