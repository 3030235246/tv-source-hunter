import unittest

from tvsrc.parsers import (
    detect_live_format,
    parse_live_text,
    parse_m3u,
    parse_tvbox_config,
)


M3U = """#EXTM3U
#EXTINF:-1 tvg-id="CCTV1" tvg-name="CCTV-1" tvg-logo="http://logo/1.png" group-title="央视",CCTV-1 综合
#EXTVLCOPT:http-user-agent=TestUA
#EXTVLCOPT:http-referrer=http://ref/
http://a/1.m3u8|User-Agent=PipeUA&Referer=http://pipe/
#EXTINF:-1 group-title="卫视",湖南卫视
#EXTGRP:卫视频道
http://b/2.m3u8
#EXTINF:-1,Name,with,comma
http://b/3.m3u8
#EXTINF:-1 group-title="测试",CCTV-1 = HD
http://b/4.m3u8
#EXTINF:-1,No URL
"""

TXT = """# comment
央视频道,#genre#
CCTV-1,http://a/1.m3u8#http://a/2.m3u8
CCTV-2,http://a/3.m3u8|User-Agent=UA$线路A
卫视频道,#genre#
湖南卫视,http://b/1.m3u8
"""


class ParserTests(unittest.TestCase):
    def test_parse_m3u(self):
        streams = parse_m3u(M3U)
        self.assertEqual(len(streams), 4)
        first = streams[0]
        self.assertEqual(first.name, "CCTV-1 综合")
        self.assertEqual(first.group, "央视")
        self.assertEqual(first.tvg_id, "CCTV1")
        self.assertEqual(first.logo, "http://logo/1.png")
        self.assertEqual(first.url, "http://a/1.m3u8")
        self.assertEqual(first.headers["User-Agent"], "PipeUA")
        self.assertEqual(first.headers["Referer"], "http://pipe/")

        second = streams[1]
        self.assertEqual(second.name, "湖南卫视")
        self.assertEqual(second.group, "卫视频道")
        self.assertEqual(streams[2].name, "Name,with,comma")
        self.assertEqual(streams[3].name, "CCTV-1 = HD")
        self.assertEqual(streams[3].group, "测试")

    def test_parse_txt(self):
        streams = parse_live_text(TXT, "auto")
        self.assertEqual(len(streams), 4)
        self.assertEqual(streams[0].name, "CCTV-1")
        self.assertEqual(streams[0].group, "央视频道")
        self.assertEqual(streams[0].url, "http://a/1.m3u8")
        self.assertEqual(streams[1].url, "http://a/2.m3u8")
        self.assertEqual(streams[2].headers["User-Agent"], "UA")
        self.assertEqual(streams[3].group, "卫视频道")
        self.assertEqual(streams[3].name, "湖南卫视")

    def test_detect_format(self):
        self.assertEqual(detect_live_format(M3U), "m3u")
        self.assertEqual(detect_live_format(TXT), "txt")
        self.assertEqual(detect_live_format("random text"), "unknown")
        with self.assertRaises(ValueError):
            parse_live_text("random text", "auto")

    def test_parse_tvbox_config(self):
        text = """
        {
          // comment with https://inside.string
          "spider": "https://example.com/spider.jar;md5;abc",
          "sites": [
            {"key": "a", "name": "A", "type": "1", "api": "https://a/api",},
            {"key": "b", "name": "B", "type": 3, "api": "csp_B"},
            {"key": "bad", "name": "Bad", "type": 1,},
            {"key": "bad2", "name": "Bad2", "type": true, "api": "https://b/api"},
          ],
          "urls": ["https://x/a.json", {"name": "x", "url": "https://x/b.json"}],
          "lives": [{"name": "live", "url": "https://x/live.m3u"}],
        }
        """
        cfg = parse_tvbox_config(text)
        self.assertEqual([s["key"] for s in cfg["sites"]], ["a", "b"])
        self.assertEqual(cfg["sites"][0]["type"], 1)
        self.assertEqual(cfg["urls"], ["https://x/a.json", "https://x/b.json"])
        self.assertEqual(len(cfg["lives"]), 1)

    def test_parse_tvbox_video_wrapper(self):
        text = '{"video": {"sites": [{"key": "a", "name": "A", "type": 1, "api": "https://a"}]}}'
        cfg = parse_tvbox_config(text)
        self.assertEqual(len(cfg["sites"]), 1)


if __name__ == "__main__":
    unittest.main()
