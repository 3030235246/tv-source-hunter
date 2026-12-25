from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
import time
from typing import Sequence

from . import __version__
from .config import ConfigError, load_config
from .http import HttpClient
from .live import run_live
from .probe import probe_cms, probe_stream
from .util import short
from .vod import run_vod


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tvsrc",
        description="自动抓取、校验并聚合公开 IPTV 直播源与 TVBox 点播接口",
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="抓取并生成输出")
    run_parser.add_argument(
        "target",
        nargs="?",
        default="all",
        choices=["all", "live", "vod"],
        help="运行 live / vod / all（默认 all）",
    )
    run_parser.add_argument(
        "-c",
        "--config",
        default="config/sources.json",
        help="配置文件路径（默认 config/sources.json）",
    )
    run_parser.add_argument(
        "--strict",
        action="store_true",
        help="任一流水线降级时返回非零退出码",
    )

    probe = sub.add_parser("probe", help="单独探测一条流或一个点播接口")
    probe.add_argument("kind", choices=["stream", "site"])
    probe.add_argument("url")
    probe.add_argument("-t", "--timeout", type=float, default=8.0)
    probe.add_argument("--ua", default="Mozilla/5.0", help="探测使用的 User-Agent")
    return parser


def _setup_logging(verbose: bool) -> logging.Logger:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    return logging.getLogger("tvsrc")


def _run(args: argparse.Namespace, logger: logging.Logger) -> int:
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2

    http = HttpClient.from_settings(config["http"])
    targets = ["live", "vod"] if args.target == "all" else [args.target]
    results: dict[str, dict] = {}
    start = time.perf_counter()
    for name in targets:
        if not config[name].get("enabled", True):
            logger.warning("%s 流水线已在配置中禁用，跳过", name)
            continue
        if name == "live":
            results[name] = run_live(config, logger, http)
        else:
            results[name] = run_vod(config, logger, http)

    if not results:
        print("没有可运行的流水线", file=sys.stderr)
        return 1

    print("")
    for name, result in results.items():
        summary = result.get("summary") or {}
        if name == "live" and summary:
            status = "完成" if result.get("ok") else "降级"
            print(
                f"直播 [{status}] 源 {summary.get('sources_ok', 0)}/{summary.get('sources_total', 0)} · "
                f"可用流 {summary.get('reachable_streams', 0)}/{summary.get('unique_streams', 0)} · "
                f"输出 {summary.get('channels', 0)} 频道 / {summary.get('streams_written', 0)} 流"
            )
        elif name == "vod" and summary:
            status = "完成" if result.get("ok") else "降级"
            print(
                f"点播 [{status}] 配置 {summary.get('configs', 0)} 份 · "
                f"CMS {summary.get('cms_valid', 0)}/{summary.get('cms_candidates', 0)} · "
                f"输出 {summary.get('sites_written', 0)} 站点"
                f"（CMS {summary.get('cms_sites', 0)} + 爬虫 {summary.get('spider_sites', 0)}）"
            )
        elif summary:
            print(f"{name} [{('完成' if result.get('ok') else '降级')}] {summary}")
    print(f"耗时 {time.perf_counter() - start:.1f}s")

    failed = [name for name, result in results.items() if not result.get("ok")]
    if args.strict and failed:
        logger.error("以下流水线降级: %s", ", ".join(failed))
        return 1
    return 0


def _probe(args: argparse.Namespace) -> int:
    if args.kind == "stream":
        result = probe_stream(args.url, timeout=args.timeout, user_agent=args.ua)
    else:
        result = probe_cms(args.url, timeout=args.timeout, user_agent=args.ua)
    print(json.dumps(dataclasses.asdict(result), ensure_ascii=False, indent=2))
    if not result.ok:
        print(f"不可用: {short(result.error)}", file=sys.stderr)
    return 0 if result.ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logger = _setup_logging(bool(getattr(args, "verbose", False)))
    if args.command == "run":
        return _run(args, logger)
    if args.command == "probe":
        return _probe(args)
    parser.print_help()
    return 1

