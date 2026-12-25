from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from typing import Any, Mapping, Sequence

from .models import ProbeResult, Stream
from .util import decode_bytes, encode_url, run_parallel, short


DEFAULT_CMS_QUERIES = [
    "ac=videolist&pg=1",
    "ac=detail&pg=1",
]


def _sniff_stream(body: bytes, content_type: str, url: str) -> tuple[bool, str]:
    ctype = (content_type or "").lower()
    head = body[:2048]
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    text_head = stripped[:1024].decode("utf-8", "ignore").lower()
    if not stripped:
        return False, "空响应"
    if text_head.startswith("#extm3u"):
        return True, "hls"
    if text_head.startswith(("<html", "<!doctype", "<head", "<body")):
        return False, "返回了 HTML 页面"
    if text_head.startswith("{") or text_head.startswith("["):
        return False, "返回了 JSON，不是视频流"
    if "text/html" in ctype:
        return False, "Content-Type 为 text/html"
    if "mpegurl" in ctype:
        return True, "hls"
    if ctype.startswith(("video/", "audio/")):
        return True, "media"
    path = url.split("?", 1)[0].lower()
    if ctype in ("", "application/octet-stream", "binary/octet-stream"):
        if path.endswith((".ts", ".flv", ".mp4", ".m4s", ".mp3", ".aac", ".ogg")):
            return True, "media"
        if b"\x00" in head or b"\x47" in head[:188]:
            return True, "media"
        return False, "无法识别的二进制响应"
    if ctype.startswith("text/"):
        return False, "文本响应但不是 m3u8"
    if "json" in ctype or "xml" in ctype:
        return False, f"Content-Type 为 {short(ctype, 40)}"
    return False, f"无法识别的 Content-Type: {short(ctype, 40)}"


def probe_stream(
    url: str,
    *,
    timeout: float = 8.0,
    headers: Mapping[str, str] | None = None,
    user_agent: str = "Mozilla/5.0",
) -> ProbeResult:
    hdrs = {
        "User-Agent": user_agent,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    if headers:
        hdrs.update({str(k): str(v) for k, v in headers.items()})
    start = time.perf_counter()
    try:
        req = urllib.request.Request(encode_url(url), headers=hdrs)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 0) or resp.getcode() or 0)
            content_type = resp.headers.get("Content-Type", "")
            body = resp.read(2048)
            elapsed = int(round((time.perf_counter() - start) * 1000))
            ok, note = _sniff_stream(body, content_type, url)
            return ProbeResult(
                ok=ok,
                latency_ms=elapsed,
                status=status,
                content_type=content_type,
                error="" if ok else note,
                note=note,
                bytes_read=len(body),
            )
    except urllib.error.HTTPError as exc:
        status = int(exc.code or 0)
        try:
            exc.close()
        except Exception:
            pass
        return ProbeResult(
            ok=False,
            status=status,
            error=f"HTTP {status}",
            latency_ms=int(round((time.perf_counter() - start) * 1000)),
        )
    except Exception as exc:  # noqa: BLE001
        return ProbeResult(
            ok=False,
            error=f"{type(exc).__name__}: {short(exc, 120)}",
            latency_ms=int(round((time.perf_counter() - start) * 1000)),
        )


def probe_streams(
    streams: Sequence[Stream],
    *,
    timeout: float = 8.0,
    concurrency: int = 32,
    user_agent: str = "Mozilla/5.0",
    logger: Any = None,
) -> list[ProbeResult]:
    def one(stream: Stream) -> ProbeResult:
        return probe_stream(
            stream.url,
            timeout=timeout,
            headers=stream.headers,
            user_agent=user_agent,
        )

    return run_parallel(
        one,
        streams,
        workers=concurrency,
        logger=logger,
        description="探测直播流",
    )


def _find_media_list(obj: Any) -> int:
    """在 JSON 中寻找非空的影视条目列表，返回条目数；找不到返回 0。"""
    queue: list[Any] = [obj]
    while queue:
        current = queue.pop(0)
        if isinstance(current, dict):
            for key, value in current.items():
                if isinstance(value, list) and value:
                    first = value[0]
                    if isinstance(first, dict) and any(
                        k in first for k in ("name", "vod_name", "title", "vod_id")
                    ):
                        return len(value)
                    if isinstance(first, dict):
                        queue.append(first)
                elif isinstance(value, (dict, list)):
                    queue.append(value)
        elif isinstance(current, list):
            for value in current:
                if isinstance(value, (dict, list)):
                    queue.append(value)
    return 0


def _cms_query_urls(api: str, queries: Sequence[str]) -> list[str]:
    api = api.strip()
    if "ac=" in api:
        url = api
        if not any(token in url for token in ("pg=", "wd=")):
            url += ("&" if "?" in url else "?") + "pg=1"
        return [url]
    result: list[str] = []
    for query in queries:
        if api.endswith(("?", "&")):
            result.append(api + query)
        else:
            result.append(api + ("&" if "?" in api else "?") + query)
    return result


def probe_cms(
    api: str,
    *,
    timeout: float = 8.0,
    queries: Sequence[str] = DEFAULT_CMS_QUERIES,
    user_agent: str = "Mozilla/5.0",
    max_bytes: int = 2 * 1024 * 1024,
) -> ProbeResult:
    hdrs = {
        "User-Agent": user_agent,
        "Accept": "application/json,text/plain,*/*",
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    last = ProbeResult(error="未发起请求")
    for url in _cms_query_urls(api, queries):
        start = time.perf_counter()
        try:
            req = urllib.request.Request(encode_url(url), headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = int(getattr(resp, "status", 0) or resp.getcode() or 0)
                content_type = resp.headers.get("Content-Type", "")
                raw = resp.read(max_bytes + 1)
                elapsed = int(round((time.perf_counter() - start) * 1000))
            if len(raw) > max_bytes:
                last = ProbeResult(
                    ok=False,
                    status=status,
                    content_type=content_type,
                    latency_ms=elapsed,
                    error="响应过大",
                )
                continue
            text = decode_bytes(raw, content_type).lstrip("\ufeff \t\r\n")
            if not text:
                last = ProbeResult(
                    ok=False,
                    status=status,
                    content_type=content_type,
                    latency_ms=elapsed,
                    error="空响应",
                )
                continue
            json_like = text[:1] in ("{", "[") or re.match(
                r"^[A-Za-z_$][\w$.]*\s*\(", text
            )
            if json_like:
                try:
                    obj = _loads_lenient(text)
                except ValueError:
                    last = ProbeResult(
                        ok=False,
                        status=status,
                        content_type=content_type,
                        latency_ms=elapsed,
                        error="JSON 解析失败",
                    )
                    continue
                count = _find_media_list(obj)
                if count:
                    return ProbeResult(
                        ok=True,
                        status=status,
                        content_type=content_type,
                        latency_ms=elapsed,
                        note=f"json:{count}",
                    )
                last = ProbeResult(
                    ok=False,
                    status=status,
                    content_type=content_type,
                    latency_ms=elapsed,
                    error="接口返回空列表",
                )
                continue
            lower = text[:4096].lower()
            if "<video" in lower and "<name" in lower:
                return ProbeResult(
                    ok=True,
                    status=status,
                    content_type=content_type,
                    latency_ms=elapsed,
                    note="xml",
                )
            last = ProbeResult(
                ok=False,
                status=status,
                content_type=content_type,
                latency_ms=elapsed,
                error="响应不是影视接口",
            )
        except urllib.error.HTTPError as exc:
            status = int(exc.code or 0)
            try:
                exc.close()
            except Exception:
                pass
            last = ProbeResult(
                ok=False,
                status=status,
                error=f"HTTP {status}",
                latency_ms=int(round((time.perf_counter() - start) * 1000)),
            )
            if 400 <= status < 500:
                break
        except Exception as exc:  # noqa: BLE001
            last = ProbeResult(
                ok=False,
                error=f"{type(exc).__name__}: {short(exc, 120)}",
                latency_ms=int(round((time.perf_counter() - start) * 1000)),
            )
    return last


def _loads_lenient(text: str) -> Any:
    from .util import tolerant_json_loads

    return tolerant_json_loads(text)
