from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from . import __version__
from .http import HttpClient
from .models import Channel, Stream
from .normalize import (
    canonical_name,
    channel_order_key,
    group_order_key,
    infer_group,
    quality_score,
)
from .output import render_m3u, render_txt
from .parsers import parse_live_text
from .probe import probe_streams
from .util import atomic_write, atomic_write_json, run_parallel, short, utc_now


def _compile_all(patterns: Any) -> list[re.Pattern[str]]:
    if not isinstance(patterns, list):
        return []
    return [re.compile(p, re.I) for p in patterns if isinstance(p, str)]


def run_live(config: dict[str, Any], logger: Any, http_client: HttpClient | None = None) -> dict[str, Any]:
    live_cfg = config["live"]
    http = http_client or HttpClient.from_settings(config["http"])
    out_root = Path(config["output_dir"])
    out_cfg = live_cfg.get("output") or {}
    m3u_path = out_root / str(out_cfg.get("m3u", "live/iptv.m3u"))
    txt_path = out_root / str(out_cfg.get("txt", "live/iptv.txt"))
    json_path = out_root / str(out_cfg.get("channels_json", "live/channels.json"))
    report_path = out_root / str(out_cfg.get("report", "live/report.json"))

    sources = [s for s in live_cfg.get("sources", []) if s.get("enabled", True)]
    report: dict[str, Any] = {
        "generated_at": utc_now(),
        "version": __version__,
        "kind": "live",
        "sources": [],
        "summary": {},
        "channels": [],
        "failed_samples": [],
    }
    if not sources:
        logger.warning("没有启用的直播源")
        report["summary"] = {"degraded": True, "error": "no_sources"}
        atomic_write_json(report_path, report)
        return {"ok": False, "written": False, "summary": report["summary"], "paths": {}}

    logger.info("抓取 %d 个直播源（并发 %d）", len(sources), http.source_concurrency)

    def fetch_one(item: tuple[int, dict[str, Any]]):
        idx, source = item
        headers = source.get("headers") if isinstance(source.get("headers"), dict) else None
        return idx, http.fetch(
            str(source["url"]),
            headers=headers,
            mirrors=source.get("mirrors") or (),
        )

    fetched = run_parallel(
        fetch_one,
        list(enumerate(sources)),
        workers=http.source_concurrency,
        logger=logger,
        description="抓取直播源",
    )

    filters = live_cfg.get("filters") or {}
    include = _compile_all(filters.get("include"))
    exclude = _compile_all(filters.get("exclude"))
    group_include = _compile_all(filters.get("group_include"))
    group_exclude = _compile_all(filters.get("group_exclude"))
    aliases = live_cfg.get("aliases") or {}
    group_map = live_cfg.get("group_map") or {}

    stats: list[dict[str, Any]] = []
    seen: dict[tuple[Any, ...], Stream] = {}
    total_entries = 0
    for idx, result in fetched:
        source = sources[idx]
        stat = {
            "name": source.get("name") or source["url"],
            "url": source["url"],
            "ok": result.ok,
            "error": result.error,
            "elapsed_ms": result.elapsed_ms,
            "used_mirror": result.used_mirror,
            "entries": 0,
            "duplicates": 0,
            "filtered": 0,
            "reachable": 0,
        }
        stats.append(stat)
        if not result.ok:
            logger.warning("直播源失败 %s: %s", stat["name"], short(result.error))
            continue
        try:
            parsed = parse_live_text(result.text, str(source.get("format", "auto")))
        except Exception as exc:  # noqa: BLE001
            stat["error"] = f"解析失败: {exc}"
            logger.warning("直播源解析失败 %s: %s", stat["name"], short(exc))
            continue

        for raw in parsed:
            stat["entries"] += 1
            total_entries += 1
            name = canonical_name(raw.name, aliases)
            if not name:
                stat["filtered"] += 1
                continue
            raw.canonical = name
            raw.group = infer_group(name, raw.group, group_map, aliases)
            raw.quality = quality_score(raw.name, raw.url)
            if include and not any(p.search(name) or p.search(raw.name) for p in include):
                stat["filtered"] += 1
                continue
            if exclude and any(p.search(name) or p.search(raw.name) for p in exclude):
                stat["filtered"] += 1
                continue
            if group_include and not any(p.search(raw.group) for p in group_include):
                stat["filtered"] += 1
                continue
            if group_exclude and any(p.search(raw.group) for p in group_exclude):
                stat["filtered"] += 1
                continue
            key = (raw.url, tuple(sorted((k.lower(), v) for k, v in raw.headers.items())))
            if key in seen:
                stat["duplicates"] += 1
                continue
            raw.source = stat["name"]
            raw.source_index = idx
            seen[key] = raw
        if not stat["entries"]:
            stat["error"] = stat["error"] or "没有解析到条目"
        logger.info("直播源 %s: %d 条", stat["name"], stat["entries"])

    unique = list(seen.values())
    probe_cfg = live_cfg.get("probe") or {}
    probe_timeout = float(probe_cfg.get("timeout", 8))
    probe_concurrency = int(probe_cfg.get("concurrency", 64))
    max_per_channel = int(probe_cfg.get("max_per_channel", 6))
    logger.info(
        "去重后 %d 条流，开始探测（并发 %d，超时 %ss）",
        len(unique),
        probe_concurrency,
        probe_timeout,
    )
    probe_results = probe_streams(
        unique,
        timeout=probe_timeout,
        concurrency=probe_concurrency,
        user_agent=http.user_agent,
        logger=logger,
    )
    reachable_by_source: Counter[int] = Counter()
    failed = []
    for stream, result in zip(unique, probe_results):
        stream.ok = result.ok
        stream.latency_ms = result.latency_ms
        stream.status = result.status
        stream.content_type = result.content_type
        stream.error = result.error
        stream.note = result.note
        if result.ok:
            reachable_by_source[stream.source_index] += 1
        else:
            failed.append(stream)
    for idx, stat in enumerate(stats):
        stat["reachable"] = reachable_by_source.get(idx, 0)
    reachable = sum(reachable_by_source.values())
    logger.info("探测完成：可用 %d / %d", reachable, len(unique))

    by_channel: dict[str, list[Stream]] = defaultdict(list)
    for stream in unique:
        if stream.ok:
            by_channel[stream.canonical].append(stream)

    logo_template = str(live_cfg.get("logo_template") or "")
    channels: list[Channel] = []
    for name, items in by_channel.items():
        items.sort(
            key=lambda s: (
                -s.quality,
                s.latency_ms if s.latency_ms is not None else 10**9,
                s.source_index,
                s.url,
            )
        )
        chosen = items[:max_per_channel]
        tvg_id = next((s.tvg_id for s in chosen if s.tvg_id), "")
        logo = next((s.logo for s in chosen if s.logo), "")
        group = chosen[0].group
        if not logo and logo_template:
            try:
                logo = logo_template.format(name=name, id=tvg_id, group=group)
            except (KeyError, ValueError):
                logger.warning("live.logo_template 含有未知占位符: %s", logo_template)
                logo_template = ""
        channels.append(Channel(name=name, group=group, tvg_id=tvg_id, logo=logo, streams=chosen))

    group_order = live_cfg.get("group_order") or []
    channel_order = live_cfg.get("channel_order") or []
    channels.sort(
        key=lambda ch: (
            group_order_key(ch.group, group_order),
            channel_order_key(ch.name, channel_order),
        )
    )
    max_channels = int(live_cfg.get("max_channels") or 0)
    if max_channels > 0:
        channels = channels[:max_channels]

    summary = {
        "sources_total": len(sources),
        "sources_ok": sum(1 for s in stats if s["ok"]),
        "sources_failed": sum(1 for s in stats if not s["ok"]),
        "entries": total_entries,
        "unique_streams": len(unique),
        "reachable_streams": reachable,
        "channels": len(channels),
        "streams_written": sum(len(ch.streams) for ch in channels),
        "degraded": not channels,
        "outputs_kept": False,
    }
    report["sources"] = stats
    report["summary"] = summary
    report["channels"] = [
        {
            "name": ch.name,
            "group": ch.group,
            "streams": len(ch.streams),
            "best_latency_ms": ch.streams[0].latency_ms,
            "sources": sorted({s.source for s in ch.streams}),
        }
        for ch in channels
    ]
    report["failed_samples"] = [
        {
            "url": s.url,
            "name": s.canonical or s.name,
            "source": s.source,
            "error": s.error,
        }
        for s in failed[:40]
    ]

    if not channels:
        kept = any(p.exists() for p in (m3u_path, txt_path, json_path))
        summary["outputs_kept"] = kept
        logger.warning(
            "没有任何可用直播流，%s",
            "保留上次输出" if kept else "没有历史输出可保留",
        )
        atomic_write_json(report_path, report)
        return {"ok": False, "written": False, "summary": summary, "paths": {}}

    payload = {
        "generated_at": report["generated_at"],
        "channels": [ch.public() for ch in channels],
    }
    atomic_write(m3u_path, render_m3u(channels, str(live_cfg.get("x_tvg_url") or "")))
    atomic_write(txt_path, render_txt(channels))
    atomic_write_json(json_path, payload)
    atomic_write_json(report_path, report)
    summary["outputs_kept"] = False
    logger.info(
        "直播输出完成：%d 个频道 / %d 条流 → %s",
        len(channels),
        summary["streams_written"],
        m3u_path,
    )
    return {
        "ok": True,
        "written": True,
        "summary": summary,
        "paths": {
            "m3u": str(m3u_path),
            "txt": str(txt_path),
            "channels_json": str(json_path),
            "report": str(report_path),
        },
    }

