import unittest

from tvsrc.util import encode_url, mirror_candidates, tolerant_json_loads


class UtilTests(unittest.TestCase):
    def test_tolerant_json_keeps_urls_and_allows_control_chars(self):
        text = """
        /* config */
        {
          "url": "https://example.com/a//b?x=1",
          "note": "line1
line2",
          "sites": [
            {"key": "a", "type": 1,},
          ],
        }
        """
        obj = tolerant_json_loads(text)
        self.assertEqual(obj["url"], "https://example.com/a//b?x=1")
        self.assertIn("\n", obj["note"])
        self.assertEqual(obj["sites"][0]["key"], "a")

    def test_encode_url_handles_chinese_domain_and_path(self):
        encoded = encode_url("http://例子.测试/直播/测试 流.m3u8?name=中央 1")
        self.assertIn("xn--", encoded)
        self.assertIn("%E7%9B%B4%E6%92%AD", encoded)
        self.assertNotIn(" ", encoded)
        self.assertNotIn("例子", encoded)

    def test_mirror_candidates(self):
        url = "https://raw.githubusercontent.com/owner/repo/main/path/a.json"
        templates = [
            "https://cdn.jsdelivr.net/gh/{owner}/{repo}@{ref}/{path}",
            "https://gh-proxy.com/{url}",
        ]
        result = mirror_candidates(url, templates, mirrors_first=True)
        self.assertEqual(result[0], "https://cdn.jsdelivr.net/gh/owner/repo@main/path/a.json")
        self.assertEqual(result[1], "https://gh-proxy.com/" + url)
        self.assertEqual(result[-1], url)
        self.assertEqual(len(result), len(set(result)))

        result = mirror_candidates(url, [], mirrors_first=True)
        self.assertEqual(result, [url])

    def test_mirror_candidates_non_github(self):
        url = "https://iptv-org.github.io/iptv/countries/cn.m3u"
        self.assertEqual(mirror_candidates(url, ["https://cdn.jsdelivr.net/gh/{owner}"]), [url])

    def test_mirror_candidates_refs_heads(self):
        url = "https://raw.githubusercontent.com/owner/repo/refs/heads/main/a/b.json"
        result = mirror_candidates(
            url,
            ["https://cdn.jsdelivr.net/gh/{owner}/{repo}@{ref}/{path}"],
            mirrors_first=True,
        )
        self.assertEqual(result[0], "https://cdn.jsdelivr.net/gh/owner/repo@main/a/b.json")
        self.assertEqual(result[-1], url)


if __name__ == "__main__":
    unittest.main()
