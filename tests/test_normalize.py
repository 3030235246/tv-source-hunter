import unittest

from tvsrc.normalize import canonical_name, infer_group, quality_score


class NormalizeTests(unittest.TestCase):
    def test_cctv_names(self):
        cases = {
            "CCTV1综合": "CCTV-1",
            "CCTV-1 综合高清": "CCTV-1",
            "中央一台高清": "CCTV-1",
            "央视一套": "CCTV-1",
            "CCTV5+体育赛事": "CCTV-5+",
            "CCTV-4K超高清": "CCTV-4K",
            "CCTV-8K": "CCTV-8K",
            "CCTV 4K": "CCTV-4K",
            "CCTV-13新闻": "CCTV-13",
            "CCTV-17 农业农村": "CCTV-17",
            "CCTV-5PLUS": "CCTV-5+",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(canonical_name(raw), expected)

    def test_other_names(self):
        cases = {
            "湖南卫视高清": "湖南卫视",
            "湖南卫视频道": "湖南卫视",
            "翡翠台（高清）": "翡翠台",
            "CCTV-5+ 50FPS": "CCTV-5+",
            "HBO HD": "HBO",
            "中国国际电视台": "CGTN",
            "Channel 5 [IPV6]": "Channel 5",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(canonical_name(raw), expected)

    def test_aliases_override(self):
        self.assertEqual(canonical_name("测试高清", {"测试高清": "CCTV-1"}), "CCTV-1")
        self.assertEqual(canonical_name("测试高清", {"测试": "测试频道"}), "测试频道")

    def test_groups(self):
        self.assertEqual(infer_group("CCTV-1"), "央视频道")
        self.assertEqual(infer_group("湖南卫视"), "卫视频道")
        self.assertEqual(infer_group("凤凰卫视中文台"), "港澳台")
        self.assertEqual(infer_group("CCTV-5+体育赛事"), "央视频道")
        self.assertEqual(infer_group("广东体育"), "体育")
        self.assertEqual(infer_group("某频道", "News"), "新闻")
        self.assertEqual(infer_group("某频道", "自定义分组"), "自定义分组")
        self.assertEqual(infer_group("某频道", "Undefined"), "其他频道")
        self.assertEqual(infer_group("某频道", "General;News"), "综合")
        self.assertEqual(infer_group("某频道", "•咪咕「移动」"), "其他频道")

    def test_quality_score(self):
        self.assertEqual(quality_score("CCTV-1 1080P"), 3)
        self.assertEqual(quality_score("CCTV-1 高清"), 2)
        self.assertEqual(quality_score("CCTV-1 4K"), 4)
        self.assertEqual(quality_score("CCTV-1"), 1)
        self.assertEqual(quality_score("CCTV-1 标清"), 0)


if __name__ == "__main__":
    unittest.main()
