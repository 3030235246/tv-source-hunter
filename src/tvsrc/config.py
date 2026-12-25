from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any, Mapping

from .normalize import DEFAULT_CHANNEL_ORDER, DEFAULT_GROUP_ORDER
from .util import tolerant_json_loads


class ConfigError(ValueError):
    pass


DEFAULT_NETDISK_EXCLUDE = [
    r"(网盘|云盘|夸克|天翼|115|阿里云盘|百度网盘|迅雷|小雅|Alist|Emby|WebDAV|Plex|Jellyfin)",
    r"csp_.*(Pan|Quark|AList|AliYun|Uc|Baidu|Tianyi|115|Xiaoya)",
    r"(quark\.cn|aliyundrive|cloud\.189|115\.com|pan\.baidu)",
]

DEFAULTS: dict[str, Any] = {
    "output_dir": "dist",
    "http": {
        "timeout": 15,
        "retries": 1,
        "user_agent": "Mozilla/5.0 (Linux; Android 12) tvsrc/1.0",
        "max_bytes": 30 * 1024 * 1024,
        "source_concurrency": 8,
        "mirrors_first": True,
        "auto_mirrors": [
            "https://cdn.jsdelivr.net/gh/{owner}/{repo}@{ref}/{path}",
            "https://gh-proxy.com/https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}",
        ],
    },
    "live": {
        "enabled": True,
        "sources": [],
        "filters": {
            "include": [],
            "exclude": [],
            "group_include": [],
            "group_exclude": [],
        },
        "probe": {
            "timeout": 8,
            "concurrency": 64,
            "max_per_channel": 6,
        },
        "max_channels": 0,
        "aliases": {},
        "group_map": {},
        "group_order": list(DEFAULT_GROUP_ORDER),
        "channel_order": list(DEFAULT_CHANNEL_ORDER),
        "logo_template": "",
        "x_tvg_url": "",
        "output": {
            "m3u": "live/iptv.m3u",
            "txt": "live/iptv.txt",
            "channels_json": "live/channels.json",
            "report": "live/report.json",
        },
    },
    "vod": {
        "enabled": True,
        "sources": [],
        "include_spider_sites": True,
        "spider_source": "",
        "max_jar_candidates": 4,
        "max_sites": 200,
        "max_parses": 60,
        "max_flags": 60,
        "max_lives": 12,
        "max_configs": 30,
        "max_probe_sites": 400,
        "max_sub_depth": 1,
        "filters": {"exclude": list(DEFAULT_NETDISK_EXCLUDE)},
        "probe": {
            "timeout": 8,
            "concurrency": 16,
            "queries": ["ac=videolist&pg=1", "ac=detail&pg=1"],
        },
        "self_live": {
            "enabled": True,
            "name": "tvsrc 直播聚合",
            "url": "",
            "type": 0,
            "playerType": 2,
            "epg": "",
            "logo": "",
        },
        "output": {
            "config": "vod/tvbox.json",
            "report": "vod/report.json",
        },
    },
}


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = copy.deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _compile_patterns(patterns: Any, where: str) -> list[re.Pattern[str]]:
    if patterns is None:
        return []
    if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
        raise ConfigError(f"{where} 必须是字符串数组")
    compiled = []
    for pattern in patterns:
        try:
            compiled.append(re.compile(pattern, re.I))
        except re.error as exc:
            raise ConfigError(f"{where} 中的正则无效 {pattern!r}: {exc}") from exc
    return compiled


def _validate_sources(cfg: dict[str, Any], where: str, live: bool) -> None:
    sources = cfg.get("sources")
    if not isinstance(sources, list):
        raise ConfigError(f"{where}.sources 必须是数组")
    for i, source in enumerate(sources):
        if not isinstance(source, dict):
            raise ConfigError(f"{where}.sources[{i}] 必须是对象")
        if not str(source.get("url") or "").strip():
            raise ConfigError(f"{where}.sources[{i}].url 不能为空")
        source.setdefault("name", source["url"])
        source.setdefault("enabled", True)
        if live:
            fmt = str(source.get("format", "auto")).lower()
            if fmt not in ("auto", "m3u", "txt"):
                raise ConfigError(f"{where}.sources[{i}].format 只能是 auto/m3u/txt")
            source["format"] = fmt
        mirrors = source.get("mirrors", [])
        if not isinstance(mirrors, list) or not all(isinstance(m, str) for m in mirrors):
            raise ConfigError(f"{where}.sources[{i}].mirrors 必须是字符串数组")


def normalize_config(data: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ConfigError("配置根节点必须是 JSON 对象")
    cfg = deep_merge(DEFAULTS, data)
    if not str(cfg.get("output_dir") or "").strip():
        raise ConfigError("output_dir 不能为空")

    http_cfg = cfg.get("http")
    if not isinstance(http_cfg, dict):
        raise ConfigError("http 必须是对象")
    for key in ("timeout", "retries", "max_bytes", "source_concurrency"):
        try:
            http_cfg[key] = float(http_cfg[key]) if key == "timeout" else int(http_cfg[key])
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"http.{key} 必须是数字") from exc
    if http_cfg["timeout"] <= 0:
        raise ConfigError("http.timeout 必须大于 0")
    mirrors = http_cfg.get("auto_mirrors")
    if not isinstance(mirrors, list) or not all(isinstance(m, str) for m in mirrors):
        raise ConfigError("http.auto_mirrors 必须是字符串数组")

    live_cfg = cfg.get("live")
    if not isinstance(live_cfg, dict):
        raise ConfigError("live 必须是对象")
    _validate_sources(live_cfg, "live", live=True)
    filters = live_cfg.get("filters")
    if not isinstance(filters, dict):
        raise ConfigError("live.filters 必须是对象")
    for key in ("include", "exclude", "group_include", "group_exclude"):
        _compile_patterns(filters.get(key), f"live.filters.{key}")
    probe = live_cfg.get("probe")
    if not isinstance(probe, dict):
        raise ConfigError("live.probe 必须是对象")
    for key in ("timeout", "concurrency", "max_per_channel"):
        try:
            probe[key] = float(probe[key]) if key == "timeout" else int(probe[key])
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"live.probe.{key} 必须是数字") from exc
    if probe["concurrency"] < 1 or probe["max_per_channel"] < 1:
        raise ConfigError("live.probe.concurrency 与 max_per_channel 必须大于 0")
    if probe["timeout"] <= 0:
        raise ConfigError("live.probe.timeout 必须大于 0")
    try:
        live_cfg["max_channels"] = int(live_cfg.get("max_channels", 0))
    except (TypeError, ValueError) as exc:
        raise ConfigError("live.max_channels 必须是整数") from exc
    if live_cfg["max_channels"] < 0:
        raise ConfigError("live.max_channels 不能小于 0")
    if not isinstance(live_cfg.get("aliases"), dict):
        raise ConfigError("live.aliases 必须是对象")
    if not isinstance(live_cfg.get("group_map"), dict):
        raise ConfigError("live.group_map 必须是对象")
    for key in ("group_order", "channel_order"):
        if not isinstance(live_cfg.get(key), list):
            raise ConfigError(f"live.{key} 必须是数组")

    vod_cfg = cfg.get("vod")
    if not isinstance(vod_cfg, dict):
        raise ConfigError("vod 必须是对象")
    _validate_sources(vod_cfg, "vod", live=False)
    vod_filters = vod_cfg.get("filters")
    if not isinstance(vod_filters, dict):
        raise ConfigError("vod.filters 必须是对象")
    _compile_patterns(vod_filters.get("exclude"), "vod.filters.exclude")
    vod_probe = vod_cfg.get("probe")
    if not isinstance(vod_probe, dict):
        raise ConfigError("vod.probe 必须是对象")
    vod_probe["timeout"] = float(vod_probe.get("timeout", 8))
    vod_probe["concurrency"] = max(1, int(vod_probe.get("concurrency", 16)))
    if vod_probe["timeout"] <= 0:
        raise ConfigError("vod.probe.timeout 必须大于 0")
    queries = vod_probe.get("queries")
    if not isinstance(queries, list) or not queries or not all(
        isinstance(q, str) for q in queries
    ):
        raise ConfigError("vod.probe.queries 必须是非空字符串数组")
    for key in (
        "max_sites",
        "max_parses",
        "max_flags",
        "max_lives",
        "max_configs",
        "max_probe_sites",
    ):
        try:
            vod_cfg[key] = int(vod_cfg[key])
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"vod.{key} 必须是整数") from exc
        if vod_cfg[key] < 0:
            raise ConfigError(f"vod.{key} 不能小于 0")
    try:
        vod_cfg["max_sub_depth"] = max(0, int(vod_cfg.get("max_sub_depth", 1)))
        vod_cfg["max_jar_candidates"] = max(
            1, int(vod_cfg.get("max_jar_candidates", 4))
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError("vod.max_sub_depth / max_jar_candidates 必须是整数") from exc
    self_live = vod_cfg.get("self_live")
    if not isinstance(self_live, dict):
        raise ConfigError("vod.self_live 必须是对象")

    if not live_cfg.get("enabled", True) and not vod_cfg.get("enabled", True):
        raise ConfigError("live 与 vod 至少启用一个")
    return cfg


def load_config(path: str | Path) -> dict[str, Any]:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"读取配置文件失败: {exc}") from exc
    try:
        data = tolerant_json_loads(text)
    except ValueError as exc:
        raise ConfigError(f"配置文件不是合法 JSON: {exc}") from exc
    return normalize_config(data)
