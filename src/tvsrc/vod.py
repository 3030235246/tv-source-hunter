from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from . import __version__
from .http import HttpClient
from .parsers import detect_live_format, parse_tvbox_config
from .probe import probe_cms
from .util import atomic_write_json, run_parallel, short, utc_now


@dataclass
class Job:
    root_index: int
    source_name: str
    url: str
    depth: int
    is_root: bool
    headers: dict[str, str] | None = None
    mirrors: list[str] | None = None


@dataclass
class Doc:
    root_index: int
    source_name: str
    url: str
    depth: int
    config: dict[str, Any]
    fetch_url: str = ""


def _is_excluded(site: dict[str, Any], patterns: list[re.Pattern[str]]) -> bool:
    if not patterns:
        return False
    ext = site.get("ext")
    if isinstance(ext, str):
        ext_text = ext
    else:
        try:
            ext_text = json.dumps(ext, ensure_ascii=False)
        except (TypeError, ValueError):
            ext_text = str(ext)
    text = " ".join(
        [str(site.get("name", "")), str(site.get("api", "")), str(site.get("key", "")), ext_text]
    )
    return any(p.search(text) for p in patterns)


_PLAIN_FILE_SUFFIXES = (".json", ".txt", ".js", ".jar", ".xml", ".m3u", ".m3u8")
_ABSOLUTE_PREFIXES = (
    "http://",
    "https://",
    "clan://",
    "file://",
    "assets://",
    "proxy://",
    "csp_",
    "$",
)


def _resolve_ref(value: Any, base: str, resolve_plain_file: bool = False) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return value
    low = text.lower()
    if low.startswith(_ABSOLUTE_PREFIXES):
        return value
    if text.startswith(("./", "../", "/")):
        return urljoin(base, text)
    if resolve_plain_file and low.endswith(_PLAIN_FILE_SUFFIXES):
        return urljoin(base, text)
    return value


def _resolve_nested(value: Any, base: str) -> Any:
    if isinstance(value, str):
        return _resolve_ref(value, base, resolve_plain_file=True)
    if isinstance(value, list):
        return [_resolve_nested(v, base) for v in value]
    if isinstance(value, dict):
        return {k: _resolve_nested(v, base) for k, v in value.items()}
    return value


def _resolve_site(site: dict[str, Any], base: str) -> dict[str, Any]:
    result = dict(site)
    result["api"] = _resolve_ref(site.get("api"), base, resolve_plain_file=True)
    if "ext" in result:
        result["ext"] = _resolve_nested(result["ext"], base)
    if "jar" in result:
        result["jar"] = _resolve_ref(result["jar"], base, resolve_plain_file=True)
    return result


def _jar_valid(data: bytes) -> tuple[bool, str]:
    if not data:
        return False, "空文件"

    def zip_ok(blob: bytes) -> bool:
        if blob[:2] != b"PK":
            return False
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                names = zf.namelist()
                return bool(names)
        except Exception:  # noqa: BLE001
            return False

    if zip_ok(data):
        return True, "jar"
    stripped = data.lstrip()
    if stripped[:5].lower() == b"uesdb":
        try:
            decoded = base64.b64decode(stripped, validate=False)
        except Exception:  # noqa: BLE001
            decoded = b""
        if zip_ok(decoded):
            return True, "base64 jar"
    marker = data.find(b"UEsDB")
    if marker > 0:
        try:
            decoded = base64.b64decode(data[marker:], validate=False)
        except Exception:  # noqa: BLE001
            decoded = b""
        if zip_ok(decoded):
            return True, "image/base64 jar"
    return False, "不是合法的 jar/zip"


def _parse_spider(raw: str) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    if not text:
        return None
    img = False
    if text.startswith("img+"):
        img = True
        text = text[4:]
    md5 = ""
    body = text
    if ";md5;" in text:
        body, _, rest = text.partition(";md5;")
        md5 = rest.strip().split(";", 1)[0].lower()
    body = body.strip()
    if not body or body.lower().startswith(("clan://", "file://", "assets://")):
        return None
    return {"img": img, "md5": md5, "url": body}


def _coerce_number(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def run_vod(config: dict[str, Any], logger: Any, http_client: HttpClient | None = None) -> dict[str, Any]:
    vod_cfg = config["vod"]
    http = http_client or HttpClient.from_settings(config["http"])
    out_root = Path(config["output_dir"])
    out_cfg = vod_cfg.get("output") or {}
    config_path = out_root / str(out_cfg.get("config", "vod/tvbox.json"))
    report_path = out_root / str(out_cfg.get("report", "vod/report.json"))

    sources = [s for s in vod_cfg.get("sources", []) if s.get("enabled", True)]
    report: dict[str, Any] = {
        "generated_at": utc_now(),
        "version": __version__,
        "kind": "vod",
        "sources": [],
        "summary": {},
        "spider": {},
        "failed_samples": [],
    }
    if not sources:
        logger.warning("没有启用的点播源")
        report["summary"] = {"degraded": True, "error": "no_sources"}
        atomic_write_json(report_path, report)
        return {"ok": False, "written": False, "summary": report["summary"], "paths": {}}

    stats: list[dict[str, Any]] = []
    for source in sources:
        stats.append(
            {
                "name": source.get("name") or source["url"],
                "url": source["url"],
                "ok": False,
                "error": "",
                "configs": 0,
                "sites": 0,
                "cms_candidates": 0,
                "cms_valid": 0,
                "errors": [],
            }
        )

    max_configs = int(vod_cfg.get("max_configs", 30))
    max_sub_depth = int(vod_cfg.get("max_sub_depth", 1))
    visited: set[str] = set()
    pending: list[Job] = []
    for idx, source in enumerate(sources):
        url = str(source["url"]).strip()
        if url in visited:
            stats[idx]["error"] = "重复的源 URL，已跳过"
            continue
        visited.add(url)
        headers = source.get("headers") if isinstance(source.get("headers"), dict) else None
        mirrors = source.get("mirrors") if isinstance(source.get("mirrors"), list) else None
        pending.append(Job(idx, stats[idx]["name"], url, 0, True, headers, mirrors))

    docs: list[Doc] = []
    logger.info("抓取 %d 个点播配置源（最多 %d 份配置）", len(sources), max_configs)

    def fetch_job(job: Job):
        return http.fetch(
            job.url,
            headers=job.headers,
            mirrors=job.mirrors or (),
        )

    while pending and len(docs) < max_configs:
        capacity = max_configs - len(docs)
        batch = pending[:capacity]
        pending = pending[capacity:]
        results = run_parallel(
            fetch_job,
            batch,
            workers=http.source_concurrency,
            logger=logger,
            description="抓取点播源",
        )
        for job, result in zip(batch, results):
            stat = stats[job.root_index]
            if not result.ok:
                message = f"{short(job.url)}: {result.error}"
                stat["errors"].append(message)
                if job.is_root:
                    stat["error"] = result.error
                logger.warning("点播源抓取失败 %s", message)
                continue
            try:
                cfg = parse_tvbox_config(result.text)
            except Exception as exc:  # noqa: BLE001
                message = f"{short(job.url)}: 解析失败: {exc}"
                stat["errors"].append(message)
                if job.is_root:
                    stat["error"] = f"解析失败: {exc}"
                logger.warning("点播配置解析失败 %s: %s", short(job.url), short(exc))
                continue
            docs.append(
                Doc(
                    job.root_index,
                    job.source_name,
                    job.url,
                    job.depth,
                    cfg,
                    result.final_url or result.url,
                )
            )
            stat["configs"] += 1
            if job.is_root:
                stat["ok"] = True
                stat["error"] = ""
            if job.depth < max_sub_depth:
                for sub_url in cfg.get("urls", []):
                    full = urljoin(job.url, str(sub_url)).strip()
                    if not full or full in visited:
                        continue
                    if len(docs) + len(pending) >= max_configs:
                        break
                    visited.add(full)
                    pending.append(Job(job.root_index, job.source_name, full, job.depth + 1, False))

    if not docs:
        report["sources"] = stats
        report["summary"] = {
            "degraded": True,
            "error": "没有解析到任何 TVBox 配置",
            "sources_enabled": len(sources),
            "configs": 0,
        }
        logger.warning("没有解析到任何 TVBox 配置")
        atomic_write_json(report_path, report)
        return {"ok": False, "written": False, "summary": report["summary"], "paths": {}}

    for stat in stats:
        if not stat["ok"] and not stat["error"] and stat["configs"] == 0:
            stat["error"] = "未处理（可能达到 max_configs 上限）"

    for idx, stat in enumerate(stats):
        stat["sites"] = sum(
            len(doc.config.get("sites", [])) for doc in docs if doc.root_index == idx
        )
    logger.info("共解析 %d 份配置，得到 %d 个站点定义", len(docs), sum(s["sites"] for s in stats))

    exclude_patterns = [
        re.compile(str(p), re.I)
        for p in ((vod_cfg.get("filters") or {}).get("exclude") or [])
    ]
    patterns: list[re.Pattern[str]] = exclude_patterns
    max_probe_sites = int(vod_cfg.get("max_probe_sites", 400))
    max_sites = int(vod_cfg.get("max_sites", 200))

    cms_candidates: list[tuple[Doc, dict[str, Any]]] = []
    seen_api: set[str] = set()
    filtered_sites = 0
    skipped_types = Counter()
    for doc in docs:
        for site in doc.config.get("sites", []):
            if _is_excluded(site, patterns):
                filtered_sites += 1
                continue
            site_type = site.get("type")
            if site_type in (0, 1, 4):
                api = str(site.get("api") or "").strip()
                if not api.lower().startswith(("http://", "https://")):
                    skipped_types["non_http"] += 1
                    continue
                if api in seen_api:
                    skipped_types["duplicate"] += 1
                    continue
                if len(cms_candidates) >= max_probe_sites:
                    skipped_types["over_limit"] += 1
                    continue
                seen_api.add(api)
                cms_candidates.append((doc, site))
            elif site_type == 3:
                pass
            else:
                skipped_types[f"type_{site_type}"] += 1

    for doc, _site in cms_candidates:
        stats[doc.root_index]["cms_candidates"] += 1

    probe_cfg = vod_cfg.get("probe") or {}
    probe_timeout = float(probe_cfg.get("timeout", 8))
    probe_concurrency = int(probe_cfg.get("concurrency", 16))
    queries = probe_cfg.get("queries") or ["ac=videolist&pg=1"]
    logger.info(
        "唯一 CMS 站点 %d 个，开始探测（并发 %d，超时 %ss）",
        len(cms_candidates),
        probe_concurrency,
        probe_timeout,
    )

    def probe_one(item: tuple[Doc, dict[str, Any]]):
        _doc, site = item
        return probe_cms(
            str(site["api"]),
            timeout=probe_timeout,
            queries=queries,
            user_agent=http.user_agent,
        )

    if cms_candidates:
        probe_results = run_parallel(
            probe_one,
            cms_candidates,
            workers=probe_concurrency,
            logger=logger,
            description="探测点播站点",
        )
    else:
        probe_results = []

    valid_cms: list[tuple[Doc, dict[str, Any]]] = []
    valid_by_doc: Counter[int] = Counter()
    failed_cms: list[dict[str, Any]] = []
    for (doc, site), result in zip(cms_candidates, probe_results):
        if result.ok:
            valid_cms.append((doc, site))
            valid_by_doc[id(doc)] += 1
            stats[doc.root_index]["cms_valid"] += 1
        else:
            failed_cms.append(
                {
                    "name": site.get("name"),
                    "api": site.get("api"),
                    "source": doc.source_name,
                    "error": result.error,
                }
            )
    logger.info("CMS 站点可用 %d / %d", len(valid_cms), len(cms_candidates))

    include_spider = bool(vod_cfg.get("include_spider_sites", True))
    spider_source = str(vod_cfg.get("spider_source") or "").strip()
    spider_out = ""
    primary_doc: Doc | None = None
    primary_type3: list[dict[str, Any]] = []
    spider_meta: dict[str, Any] = {}
    if include_spider:
        candidates: list[tuple[int, Doc, str, list[dict[str, Any]]]] = []
        for doc in docs:
            raw_spider = str(doc.config.get("spider") or "").strip()
            if not raw_spider:
                continue
            if spider_source and spider_source not in (doc.source_name, doc.url):
                continue
            type3 = [
                site
                for site in doc.config.get("sites", [])
                if site.get("type") == 3 and not _is_excluded(site, patterns)
            ]
            if not type3:
                continue
            score = valid_by_doc.get(id(doc), 0) * 10 + len(type3)
            candidates.append((score, doc, raw_spider, type3))
        candidates.sort(key=lambda item: (-item[0], item[1].root_index))
        limit = max(1, int(vod_cfg.get("max_jar_candidates", 4)))
        candidates = candidates[:limit]

        def check_spider(item):
            _score, doc, raw_spider, _type3 = item
            info = _parse_spider(raw_spider)
            if info is None:
                return item, None, "spider 地址不受支持"
            full_url = info["url"]
            if not full_url.lower().startswith(("http://", "https://")):
                full_url = urljoin(doc.url, full_url)
            result = http.fetch(full_url, binary=True)
            if not result.ok:
                return item, None, f"spider jar 下载失败: {result.error}"
            if info["md5"]:
                actual = hashlib.md5(result.data).hexdigest()
                if actual != info["md5"]:
                    return item, None, f"spider jar md5 不匹配（{actual}）"
            ok, kind = _jar_valid(result.data)
            if not ok:
                return item, None, kind
            return (
                item,
                {"url": result.final_url or result.url, "info": info, "kind": kind},
                "",
            )

        if candidates:
            logger.info("校验 %d 个 spider jar 候选", len(candidates))
            chosen = None
            errors = []
            for item in candidates:
                _item, info_res, error = check_spider(item)
                if info_res is not None:
                    chosen = (item, info_res)
                    break
                errors.append(f"{item[1].source_name}: {error}")
            if chosen:
                item, info_res = chosen
                _score, primary_doc, _raw_spider, primary_type3 = item
                info = info_res["info"]
                spider_out = (("img+" if info["img"] else "") + info_res["url"])
                if info["md5"]:
                    spider_out += f";md5;{info['md5']}"
                spider_meta = {
                    "source": primary_doc.source_name,
                    "url": spider_out,
                    "format": info_res["kind"],
                    "candidates": len(candidates),
                }
                logger.info(
                    "使用 spider 源 %s，%d 个爬虫站点",
                    primary_doc.source_name,
                    len(primary_type3),
                )
            else:
                logger.warning(
                    "没有可用的 spider jar，将只保留 CMS 站点：%s",
                    short("; ".join(errors[:3])),
                )

    cms_keep = valid_cms[:max_sites]
    remaining = max(0, max_sites - len(cms_keep))
    type3_keep = primary_type3[:remaining] if primary_doc is not None else []

    reserved_keys: set[str] = set()
    type3_final: list[dict[str, Any]] = []
    for site in type3_keep:
        key = str(site["key"])
        if key in reserved_keys:
            continue
        reserved_keys.add(key)
        type3_final.append(site)

    used_keys = set(reserved_keys)
    seen_out_api: set[str] = set()
    cms_final: list[dict[str, Any]] = []
    for doc, site in cms_keep:
        api = str(site["api"]).strip()
        if api in seen_out_api:
            continue
        resolved = _resolve_site(site, doc.fetch_url or doc.url)
        key = str(resolved["key"])
        if key in used_keys:
            base_key = key
            suffix = 2
            while key in used_keys:
                key = f"{base_key}__tvsrc{suffix}"
                suffix += 1
            resolved["key"] = key
        used_keys.add(key)
        seen_out_api.add(api)
        cms_final.append(resolved)

    type3_out: list[dict[str, Any]] = []
    for site in type3_final:
        resolved = _resolve_site(site, primary_doc.fetch_url or primary_doc.url)
        type3_out.append(resolved)

    out_sites = cms_final + type3_out
    if not type3_out:
        spider_out = ""
        spider_meta = {}

    parses: list[Any] = []
    seen_parse: set[str] = set()
    max_parses = int(vod_cfg.get("max_parses", 60))
    if max_parses > 0:
        for doc in docs:
            for item in doc.config.get("parses", []):
                if not isinstance(item, dict):
                    continue
                resolved = dict(item)
                for key in ("url", "api", "jar"):
                    if key in resolved:
                        resolved[key] = _resolve_ref(
                            resolved[key], doc.fetch_url or doc.url, resolve_plain_file=True
                        )
                if "ext" in resolved:
                    resolved["ext"] = _resolve_nested(
                        resolved["ext"], doc.fetch_url or doc.url
                    )
                marker = json.dumps(resolved, ensure_ascii=False, sort_keys=True)
                if marker in seen_parse:
                    continue
                seen_parse.add(marker)
                parses.append(resolved)
                if len(parses) >= max_parses:
                    break
            if len(parses) >= max_parses:
                break

    flag_doc = primary_doc or docs[0]
    flags: list[Any] = []
    seen_flags: set[str] = set()
    max_flags = int(vod_cfg.get("max_flags", 60))
    if max_flags > 0:
        for item in flag_doc.config.get("flags", []):
            resolved = _resolve_nested(item, flag_doc.fetch_url or flag_doc.url)
            marker = json.dumps(resolved, ensure_ascii=False, sort_keys=True)
            if marker in seen_flags:
                continue
            seen_flags.add(marker)
            flags.append(resolved)
            if len(flags) >= max_flags:
                break

    logo = ""
    wallpaper = ""
    search_docs = ([primary_doc] if primary_doc is not None else []) + docs
    for doc in search_docs:
        if not logo:
            logo = str(
                _resolve_ref(
                    doc.config.get("logo") or "", doc.fetch_url or doc.url, True
                )
                or ""
            )
        if not wallpaper:
            wallpaper = str(
                _resolve_ref(
                    doc.config.get("wallpaper") or "", doc.fetch_url or doc.url, True
                )
                or ""
            )
        if logo and wallpaper:
            break

    max_lives = int(vod_cfg.get("max_lives", 12))
    self_live = vod_cfg.get("self_live") or {}
    self_live_url = os.environ.get("LIVE_M3U_URL") or str(self_live.get("url") or "")
    lives: list[dict[str, Any]] = []
    if max_lives > 0 and self_live.get("enabled", True) and self_live_url.strip():
        entry: dict[str, Any] = {
            "name": str(self_live.get("name") or "tvsrc 直播聚合"),
            "type": _coerce_number(self_live.get("type"), 0),
            "url": self_live_url.strip(),
            "playerType": _coerce_number(self_live.get("playerType"), 2),
        }
        for key in ("epg", "logo", "ua"):
            if self_live.get(key):
                entry[key] = str(self_live[key])
        lives.append(entry)

    live_candidates: list[dict[str, Any]] = []
    seen_live_urls = {entry["url"] for entry in lives}
    for doc in docs:
        for item in doc.config.get("lives", []):
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            resolved_url = _resolve_ref(url, doc.fetch_url or doc.url, True)
            if not str(resolved_url).lower().startswith(("http://", "https://")):
                continue
            if resolved_url in seen_live_urls:
                continue
            seen_live_urls.add(resolved_url)
            entry = dict(item)
            entry["url"] = resolved_url
            for key in ("epg", "logo"):
                if entry.get(key):
                    entry[key] = _resolve_ref(
                        entry[key], doc.fetch_url or doc.url, True
                    )
            if not entry.get("name"):
                entry["name"] = resolved_url
            live_candidates.append(entry)
            if len(live_candidates) >= max_lives * 3:
                break
        if len(live_candidates) >= max_lives * 3:
            break

    if live_candidates and len(lives) < max_lives:
        live_candidates = live_candidates[: max_lives * 2]

        def check_live(entry: dict[str, Any]):
            headers = {"User-Agent": str(entry["ua"])} if entry.get("ua") else None
            result = http.fetch(
                str(entry["url"]),
                headers=headers,
                timeout=min(http.timeout, 8),
                retries=0,
                max_bytes=4 * 1024 * 1024,
            )
            if not result.ok:
                return entry, None, result.error
            fmt = detect_live_format(result.text)
            if fmt == "unknown":
                return entry, None, "不是 m3u/txt 直播列表"
            entry = dict(entry)
            entry["url"] = result.final_url or result.url
            return entry, entry, ""

        live_results = run_parallel(
            check_live,
            live_candidates,
            workers=min(8, http.source_concurrency),
            logger=logger,
            description="校验直播列表",
        )
        for entry, ok_entry, _error in live_results:
            if ok_entry is not None and len(lives) < max_lives:
                lives.append(ok_entry)

    summary = {
        "sources_enabled": len(sources),
        "sources_ok": sum(1 for s in stats if s["ok"]),
        "sources_failed": sum(1 for s in stats if not s["ok"]),
        "configs": len(docs),
        "site_definitions": sum(s["sites"] for s in stats),
        "filtered_sites": filtered_sites,
        "cms_candidates": len(cms_candidates),
        "cms_valid": len(valid_cms),
        "sites_written": len(out_sites),
        "cms_sites": len(cms_final),
        "spider_sites": len(type3_out),
        "parses": len(parses),
        "lives": len(lives),
        "flags": len(flags),
        "degraded": not out_sites,
        "outputs_kept": False,
    }
    report["sources"] = stats
    report["summary"] = summary
    report["spider"] = spider_meta
    report["failed_samples"] = failed_cms[:30]
    report["skipped_types"] = dict(skipped_types)

    if not out_sites:
        kept = config_path.exists()
        summary["outputs_kept"] = kept
        logger.warning("没有可用点播站点，%s", "保留上次输出" if kept else "没有历史输出可保留")
        atomic_write_json(report_path, report)
        return {"ok": False, "written": False, "summary": summary, "paths": {}}

    output: dict[str, Any] = {}
    if spider_out:
        output["spider"] = spider_out
    if logo:
        output["logo"] = logo
    if wallpaper:
        output["wallpaper"] = wallpaper
    output["sites"] = out_sites
    output["lives"] = lives
    output["parses"] = parses
    output["flags"] = flags

    atomic_write_json(config_path, output)
    atomic_write_json(report_path, report)
    logger.info(
        "点播输出完成：%d 个站点（CMS %d + 爬虫 %d），%d 个直播入口 → %s",
        len(out_sites),
        len(cms_final),
        len(type3_out),
        len(lives),
        config_path,
    )
    return {
        "ok": True,
        "written": True,
        "summary": summary,
        "paths": {"config": str(config_path), "report": str(report_path)},
    }
