from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import unquote

from .models import Stream
from .util import tolerant_json_loads


URL_PREFIXES = (
    "http://",
    "https://",
    "rtmp://",
    "rtmps://",
    "rtsp://",
    "udp://",
    "rtp://",
    "mms://",
    "mmsh://",
)
_M3U_ATTR_RE = re.compile(
    r'([A-Za-z0-9_-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s,]+))'
)


def looks_like_url(value: str) -> bool:
    return value.strip().lower().startswith(URL_PREFIXES)


def split_url_headers(url: str) -> tuple[str, dict[str, str]]:
    """拆分 TVBox 风格的 url|User-Agent=...&Referer=... 写法。"""
    url = url.strip()
    if "|" not in url:
        return url, {}
    base, _, rest = url.partition("|")
    headers: dict[str, str] = {}
    for part in rest.split("&"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip()
        low = key.lower()
        if low in ("user-agent", "user_agent", "ua"):
            key = "User-Agent"
        elif low == "referer":
            key = "Referer"
        elif low == "origin":
            key = "Origin"
        else:
            continue
        headers[key] = unquote(value.strip())
    return base.strip(), headers


def _parse_extinf(line: str) -> dict[str, str]:
    match = re.match(r"^#EXTINF:\s*-?\d+(?:\.\d+)?\s*(.*)$", line, re.I)
    tail = match.group(1) if match else ""
    quote: str | None = None
    comma = -1
    for i, ch in enumerate(tail):
        if quote:
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
        elif ch == ",":
            comma = i
            break
    if comma >= 0:
        attr_region = tail[:comma]
        name = tail[comma + 1 :].strip()
    else:
        attr_region = tail
        name = ""
    attrs: dict[str, str] = {}
    for m in _M3U_ATTR_RE.finditer(attr_region):
        key = m.group(1).strip().lower()
        value = m.group(2)
        if value is None:
            value = m.group(3)
        if value is None:
            value = m.group(4)
        attrs[key] = html.unescape(value or "")
    if not name:
        name = attrs.get("tvg-name", "")
    attrs["name"] = name
    return attrs


def parse_m3u(text: str) -> list[Stream]:
    streams: list[Stream] = []
    pending: dict[str, str] | None = None
    pending_headers: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line:
            continue
        if line.upper().startswith("#EXTINF"):
            pending = _parse_extinf(line)
            pending_headers = {}
            continue
        if line.upper().startswith("#EXTGRP:"):
            if pending is not None:
                pending["group-title"] = line.split(":", 1)[1].strip()
            continue
        if line.upper().startswith("#EXTVLCOPT:"):
            option = line.split(":", 1)[1].strip()
            if "=" in option:
                key, value = option.split("=", 1)
                key_low = key.strip().lower()
                if key_low in ("http-user-agent", "http-referrer", "http-origin"):
                    header = {
                        "http-user-agent": "User-Agent",
                        "http-referrer": "Referer",
                        "http-origin": "Origin",
                    }[key_low]
                    pending_headers[header] = value.strip()
            continue
        if line.startswith("#"):
            continue
        if pending is None or not looks_like_url(line):
            continue
        url, headers = split_url_headers(line)
        merged_headers = dict(pending_headers)
        merged_headers.update(headers)
        name = pending.get("name") or pending.get("tvg-name") or ""
        streams.append(
            Stream(
                name=name,
                url=url,
                group=pending.get("group-title", ""),
                tvg_id=pending.get("tvg-id", ""),
                tvg_name=pending.get("tvg-name", ""),
                logo=pending.get("tvg-logo", ""),
                headers=merged_headers,
            )
        )
        pending = None
        pending_headers = {}
    return streams


def parse_txt(text: str) -> list[Stream]:
    streams: list[Stream] = []
    group = ""
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line:
            continue
        group_match = re.match(r"^(.+?),\s*#genre#\s*$", line)
        if group_match:
            group = group_match.group(1).strip()
            continue
        if line.startswith("#"):
            continue
        if "," not in line:
            continue
        name, rest = line.split(",", 1)
        name = name.strip()
        if not name or not rest.strip():
            continue
        for piece in rest.split("#"):
            piece = piece.strip()
            if "$" in piece:
                base, label = piece.rsplit("$", 1)
                if looks_like_url(base.split("|", 1)[0]) and label:
                    piece = base
            if not looks_like_url(piece):
                continue
            url, headers = split_url_headers(piece)
            streams.append(Stream(name=name, url=url, group=group, headers=headers))
    return streams


def detect_live_format(text: str) -> str:
    t = text.lstrip("\ufeff \t\r\n")
    if t.upper().startswith("#EXTM3U") or re.search(r"^#EXTINF", t, re.M | re.I):
        return "m3u"
    if re.search(r"^\s*[^,\n]+,\s*#genre#", t, re.M) or re.search(
        r"^\s*[^,\n]+,\s*(?:https?|rtmp|rtsp|udp|rtp)://", t, re.M | re.I
    ):
        return "txt"
    return "unknown"


def parse_live_text(text: str, fmt: str = "auto") -> list[Stream]:
    fmt = (fmt or "auto").lower()
    if fmt == "auto":
        fmt = detect_live_format(text)
    if fmt == "m3u":
        return parse_m3u(text)
    if fmt == "txt":
        return parse_txt(text)
    raise ValueError(f"不支持的直播源格式: {fmt}")


def _normalize_site(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    site = dict(value)
    for key in ("key", "name", "api"):
        if key not in site or site[key] is None:
            return None
        site[key] = str(site[key]).strip()
        if not site[key]:
            return None
    raw_type = site.get("type")
    if isinstance(raw_type, bool):
        return None
    if isinstance(raw_type, float) and raw_type.is_integer():
        raw_type = int(raw_type)
    if isinstance(raw_type, str) and re.fullmatch(r"-?\d+", raw_type.strip()):
        raw_type = int(raw_type.strip())
    if not isinstance(raw_type, int):
        return None
    site["type"] = raw_type
    return site


def parse_tvbox_config(text: str) -> dict[str, Any]:
    obj = tolerant_json_loads(text)
    if not isinstance(obj, dict):
        raise ValueError("TVBox 配置根节点不是 JSON 对象")
    cfg: dict[str, Any] = dict(obj)
    video = cfg.get("video")
    if isinstance(video, dict):
        for key in (
            "sites",
            "parses",
            "flags",
            "lives",
            "spider",
            "wallpaper",
            "logo",
            "ads",
            "rules",
            "hosts",
            "doh",
        ):
            if key not in cfg and key in video:
                cfg[key] = video[key]

    raw_sites = cfg.get("sites")
    sites: list[dict[str, Any]] = []
    if isinstance(raw_sites, list):
        for item in raw_sites:
            site = _normalize_site(item)
            if site is not None:
                sites.append(site)
    cfg["sites"] = sites

    urls: list[str] = []
    raw_urls = cfg.get("urls")
    if isinstance(raw_urls, list):
        for item in raw_urls:
            url = ""
            if isinstance(item, str):
                url = item.strip()
            elif isinstance(item, dict):
                url = str(item.get("url") or item.get("api") or "").strip()
            if url:
                urls.append(url)
    cfg["urls"] = urls

    for key in ("parses", "flags", "lives"):
        if not isinstance(cfg.get(key), list):
            cfg[key] = []
    return cfg
