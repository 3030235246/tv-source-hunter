import hashlib
import http.server
import io
import json
import logging
import os
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from tvsrc.config import normalize_config
from tvsrc.http import HttpClient
from tvsrc.live import run_live
from tvsrc.probe import probe_cms, probe_stream
from tvsrc.vod import run_vod

os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"


def make_jar() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("classes.dex", b"dex\n035\x00dummy")
    return buf.getvalue()


JAR = make_jar()
JAR_MD5 = hashlib.md5(JAR).hexdigest()


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args, **kwargs):
        pass

    def _send(self, status: int, body: bytes, content_type: str = "text/plain"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        path = urlsplit(self.path).path
        base = self._base()
        if path == "/live.m3u":
            body = f"""#EXTM3U
#EXTINF:-1 tvg-id="CCTV1" tvg-name="CCTV1" group-title="央视频道",CCTV1综合
{base}/s1.m3u8
#EXTINF:-1 tvg-id="CCTV1" group-title="央视频道",CCTV-1 高清
{base}/s4.m3u8
#EXTINF:-1 tvg-id="湖南卫视" group-title="卫视频道",湖南卫视高清
{base}/s2.m3u8
#EXTINF:-1 group-title="卫视频道",湖南卫视
{base}/s2.m3u8
#EXTINF:-1 group-title="央视频道",CCTV1
{base}/bad.html
"""
            self._send(200, body.encode(), "audio/x-mpegurl")
        elif path == "/tv.txt":
            body = f"""央视频道,#genre#
CCTV-1,{base}/s1.m3u8
CCTV-13,{base}/s3.m3u8
"""
            self._send(200, body.encode(), "text/plain; charset=utf-8")
        elif path in ("/s1.m3u8", "/s2.m3u8", "/s3.m3u8", "/s4.m3u8"):
            self._send(200, b"#EXTM3U\n#EXT-X-VERSION:3\n", "application/vnd.apple.mpegurl")
        elif path == "/bad.html":
            self._send(200, b"<html><body>not a stream</body></html>", "text/html")
        elif path == "/spider.jar":
            self._send(200, JAR, "application/java-archive")
        elif path == "/tvbox-config.json":
            cfg = {
                "spider": f"./spider.jar;md5;{JAR_MD5}",
                "logo": f"{base}/logo.png",
                "sites": [
                    {
                        "key": "cms1",
                        "name": "测试 CMS",
                        "type": 1,
                        "api": f"{base}/cms",
                        "ext": "./ext.json",
                    },
                    {
                        "key": "bad",
                        "name": "坏站点",
                        "type": 1,
                        "api": f"{base}/badcms",
                    },
                    {
                        "key": "spider1",
                        "name": "爬虫站点",
                        "type": 3,
                        "api": "csp_Test",
                        "ext": "./ext.json",
                    },
                ],
                "lives": [{"name": "测试直播", "url": f"{base}/live.m3u", "type": 0}],
                "parses": [{"name": "测试解析", "type": 1, "url": f"{base}/parse"}],
                "flags": [{"name": "testflag", "type": 1}],
            }
            self._send(200, json.dumps(cfg, ensure_ascii=False).encode(), "application/json")
        elif path == "/multi.json":
            body = '{"urls": ["%s/tvbox-config.json"]}' % base
            self._send(200, body.encode(), "application/json")
        elif path == "/cms":
            body = {
                "code": 1,
                "page": 1,
                "list": [
                    {
                        "vod_id": 1,
                        "vod_name": "测试影片",
                        "vod_pic": "",
                        "vod_remarks": "HD",
                    }
                ],
            }
            self._send(200, json.dumps(body, ensure_ascii=False).encode(), "application/json")
        elif path == "/cmsjsonp":
            body = 'cb({"code": 1, "list": [{"vod_name": "jsonp"}]});'
            self._send(200, body.encode(), "application/javascript")
        elif path == "/parse":
            self._send(200, b"", "text/plain")
        elif path == "/badcms":
            self._send(200, b"<html><body>bad cms</body></html>", "text/html")
        else:
            self._send(404, b"not found")


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        cls.logger = logging.getLogger("tvsrc.tests")
        cls.logger.setLevel(logging.ERROR)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def test_live_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = normalize_config(
                {
                    "output_dir": tmp,
                    "http": {
                        "timeout": 2,
                        "retries": 0,
                        "auto_mirrors": [],
                        "source_concurrency": 2,
                    },
                    "live": {
                        "sources": [
                            {"name": "m3u", "url": f"{self.base}/live.m3u"},
                            {"name": "txt", "url": f"{self.base}/tv.txt"},
                        ],
                        "probe": {"timeout": 2, "concurrency": 4, "max_per_channel": 3},
                    },
                    "vod": {"enabled": False},
                }
            )
            http = HttpClient.from_settings(config["http"])
            result = run_live(config, self.logger, http)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["summary"]["channels"], 3)
            m3u = Path(tmp, "live", "iptv.m3u").read_text(encoding="utf-8")
            self.assertIn(",CCTV-1", m3u)
            self.assertIn(",CCTV-13", m3u)
            self.assertIn(",湖南卫视", m3u)
            self.assertNotIn("bad.html", m3u)
            self.assertEqual(m3u.count("#EXTINF"), 4)  # CCTV-1 有两路
            txt = Path(tmp, "live", "iptv.txt").read_text(encoding="utf-8")
            self.assertIn("央视频道,#genre#", txt)
            self.assertIn("CCTV-1,http://127.0.0.1", txt)
            self.assertIn("卫视频道,#genre#", txt)
            payload = json.loads(Path(tmp, "live", "channels.json").read_text(encoding="utf-8"))
            names = [ch["name"] for ch in payload["channels"]]
            self.assertEqual(names, ["CCTV-1", "CCTV-13", "湖南卫视"])
            report = json.loads(Path(tmp, "live", "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["summary"]["unique_streams"], 5)

    def test_probe_helpers(self):
        self.assertTrue(probe_cms(f"{self.base}/cmsjsonp", timeout=2).ok)
        self.assertTrue(probe_stream(f"{self.base}/s1.m3u8", timeout=2).ok)
        self.assertFalse(probe_stream(f"{self.base}/bad.html", timeout=2).ok)

    def test_vod_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = normalize_config(
                {
                    "output_dir": tmp,
                    "http": {
                        "timeout": 2,
                        "retries": 0,
                        "auto_mirrors": [],
                        "source_concurrency": 2,
                    },
                    "live": {"enabled": False},
                    "vod": {
                        "sources": [{"name": "test", "url": f"{self.base}/multi.json"}],
                        "include_spider_sites": True,
                        "max_jar_candidates": 1,
                        "max_sites": 20,
                        "filters": {"exclude": []},
                        "probe": {"timeout": 2, "concurrency": 2},
                        "self_live": {"enabled": False},
                    },
                }
            )
            http = HttpClient.from_settings(config["http"])
            result = run_vod(config, self.logger, http)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["summary"]["cms_valid"], 1)
            self.assertEqual(result["summary"]["sites_written"], 2)
            output = json.loads(Path(tmp, "vod", "tvbox.json").read_text(encoding="utf-8"))
            names = [s["name"] for s in output["sites"]]
            self.assertIn("测试 CMS", names)
            self.assertIn("爬虫站点", names)
            self.assertNotIn("坏站点", names)
            self.assertEqual(output["spider"], f"{self.base}/spider.jar;md5;{JAR_MD5}")
            by_name = {s["name"]: s for s in output["sites"]}
            self.assertEqual(by_name["测试 CMS"]["ext"], f"{self.base}/ext.json")
            self.assertEqual(by_name["爬虫站点"]["ext"], f"{self.base}/ext.json")
            self.assertEqual(by_name["爬虫站点"]["api"], "csp_Test")
            self.assertEqual(output["lives"][0]["name"], "测试直播")
            self.assertEqual(output["parses"][0]["url"], f"{self.base}/parse")
            self.assertEqual(result["summary"]["configs"], 2)


if __name__ == "__main__":
    unittest.main()
