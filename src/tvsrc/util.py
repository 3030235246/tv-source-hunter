from __future__ import annotations

import gzip
import html
import json
import os
import tempfile
import time
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence
from urllib.parse import quote, urlsplit, urlunsplit


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write(path: str | os.PathLike[str], text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=p.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: str | os.PathLike[str], obj: Any) -> None:
    atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def _strip_json_noise(text: str) -> str:
    """去掉 JSON 里的 // 与 /* */ 注释，并容忍尾逗号；字符串内部不动。"""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    esc = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in "\r\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(c)
        i += 1

    s = "".join(out)
    out = []
    i = 0
    n = len(s)
    in_str = False
    esc = False
    while i < n:
        c = s[i]
        if in_str:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == ",":
            j = i + 1
            while j < n and s[j] in " \t\r\n":
                j += 1
            if j < n and s[j] in "}]":
                i += 1
                continue
        out.append(c)
        i += 1
    return "".join(out)


def tolerant_json_loads(text: str) -> Any:
    """解析 Gson 风格的宽松 JSON：允许注释、尾逗号、字符串内未转义控制字符。"""
    if not text:
        raise ValueError("empty JSON")
    t = text.lstrip("\ufeff").lstrip()
    while True:
        t = t.lstrip()
        if t.startswith("//"):
            newline = t.find("\n")
            t = "" if newline < 0 else t[newline + 1 :]
        elif t.startswith("/*"):
            end = t.find("*/", 2)
            if end < 0:
                break
            t = t[end + 2 :]
        else:
            break
    start = None
    for i, ch in enumerate(t):
        if ch in "{[":
            start = i
            break
    if start is None:
        raise ValueError("no JSON object found")
    t = _strip_json_noise(t[start:])
    try:
        return json.loads(t, strict=False)
    except json.JSONDecodeError as exc:
        try:
            obj, _ = json.JSONDecoder(strict=False).raw_decode(t)
            return obj
        except Exception:
            raise ValueError(f"invalid JSON: {exc}") from exc


def encode_url(url: str) -> str:
    """把包含中文域名/路径/空格的 URL 转成 urllib 可请求的形式。"""
    url = html.unescape(url.strip())
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if not parts.scheme or not parts.netloc:
        return url
    host = parts.hostname or ""
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        pass
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = host
    try:
        port = parts.port
    except ValueError:
        port = None
    if port:
        netloc += f":{port}"
    if parts.username:
        userinfo = quote(parts.username, safe="")
        if parts.password:
            userinfo += ":" + quote(parts.password, safe="")
        netloc = userinfo + "@" + netloc
    path = quote(parts.path, safe="/%:@!$&'()*+,;=-._~")
    query = quote(parts.query, safe="=&%/:?@!$'()*+,;[]-._~")
    fragment = quote(parts.fragment, safe="%/:?@!$&'()*+,;=-._~")
    return urlunsplit((parts.scheme, netloc, path, query, fragment))


def mirror_candidates(
    url: str,
    templates: Sequence[str] = (),
    extra: Sequence[str] = (),
    mirrors_first: bool = True,
) -> list[str]:
    """为 GitHub raw 地址生成镜像候选；其它地址只附加显式 mirrors。"""
    url = url.strip()
    generated: list[str] = []
    try:
        parts = urlsplit(url)
    except ValueError:
        parts = None
    if parts is not None and parts.hostname == "raw.githubusercontent.com":
        segs = [s for s in parts.path.split("/") if s]
        if len(segs) >= 4:
            owner, repo = segs[0], segs[1]
            if len(segs) >= 5 and segs[2] == "refs" and segs[3] in ("heads", "tags"):
                ref = segs[4]
                path = "/".join(segs[5:])
            else:
                ref = segs[2]
                path = "/".join(segs[3:])
            if not path:
                return [url]
            if parts.query:
                path += "?" + parts.query
            for tpl in templates:
                try:
                    generated.append(
                        tpl.format(
                            owner=owner,
                            repo=repo,
                            ref=ref,
                            path=path,
                            url=url,
                            original=url,
                        )
                    )
                except (KeyError, IndexError, ValueError):
                    continue
    mirrors = [c for c in [*generated, *extra] if c and c != url]
    ordered = [url, *mirrors] if not mirrors_first else [*mirrors, url]
    result: list[str] = []
    seen: set[str] = set()
    for item in ordered:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def run_parallel(
    fn: Callable[[Any], Any],
    items: Iterable[Any],
    workers: int = 8,
    logger: Any = None,
    description: str | None = None,
) -> list[Any]:
    """保持输入顺序的并发 map。fn 自己负责捕获异常。"""
    values = list(items)
    if not values:
        return []
    if workers <= 1 or len(values) == 1:
        return [fn(v) for v in values]
    results: list[Any] = [None] * len(values)
    done = 0
    every = max(1, len(values) // 10)
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(fn, value): idx for idx, value in enumerate(values)}
        for fut in as_completed(futures):
            idx = futures[fut]
            results[idx] = fut.result()
            done += 1
            if logger and description and (done % every == 0 or done == len(values)):
                logger.info("%s: %d/%d", description, done, len(values))
    return results


def short(text: Any, limit: int = 180) -> str:
    value = str(text).replace("\r", " ").replace("\n", " ")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def decode_bytes(data: bytes, content_type: str = "") -> str:
    encodings: list[str] = []
    for part in (content_type or "").split(";"):
        part = part.strip()
        if part.lower().startswith("charset="):
            encodings.append(part.split("=", 1)[1].strip().strip('"').strip("'"))
    encodings.extend(["utf-8-sig", "utf-8", "gb18030"])
    for enc in encodings:
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def maybe_gunzip(data: bytes, encoding: str = "") -> bytes:
    encoding = (encoding or "").lower()
    if "gzip" in encoding or data[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(data)
        except OSError:
            return data
    if "deflate" in encoding:
        try:
            return zlib.decompress(data)
        except zlib.error:
            return data
    return data


def elapsed_ms(start: float) -> int:
    return int(round((time.perf_counter() - start) * 1000))
