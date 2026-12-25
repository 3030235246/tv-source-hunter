from __future__ import annotations

import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .util import decode_bytes, encode_url, maybe_gunzip, mirror_candidates


@dataclass
class FetchResult:
    ok: bool = False
    text: str = ""
    data: bytes = b""
    error: str = ""
    url: str = ""
    source_url: str = ""
    status: int = 0
    elapsed_ms: int = 0
    used_mirror: bool = False
    content_type: str = ""
    final_url: str = ""


@dataclass
class HttpClient:
    timeout: float = 15.0
    retries: int = 1
    user_agent: str = "Mozilla/5.0 (Linux; Android 12) tvsrc/1.0"
    max_bytes: int = 30 * 1024 * 1024
    source_concurrency: int = 8
    auto_mirrors: list[str] = field(default_factory=list)
    mirrors_first: bool = True

    @classmethod
    def from_settings(cls, settings: Mapping[str, Any]) -> "HttpClient":
        return cls(
            timeout=float(settings.get("timeout", 15)),
            retries=max(0, int(settings.get("retries", 1))),
            user_agent=str(settings.get("user_agent") or cls.user_agent),
            max_bytes=int(settings.get("max_bytes", 30 * 1024 * 1024)),
            source_concurrency=max(1, int(settings.get("source_concurrency", 8))),
            auto_mirrors=[str(x) for x in (settings.get("auto_mirrors") or [])],
            mirrors_first=bool(settings.get("mirrors_first", True)),
        )

    def candidates(
        self,
        url: str,
        extra_mirrors: Sequence[str] | None = None,
    ) -> list[str]:
        return mirror_candidates(
            url,
            templates=self.auto_mirrors,
            extra=extra_mirrors or (),
            mirrors_first=self.mirrors_first,
        )

    def _get(
        self,
        url: str,
        headers: Mapping[str, str] | None,
        timeout: float,
        limit: int,
        binary: bool,
    ) -> FetchResult:
        hdrs = {
            "User-Agent": self.user_agent,
            "Accept": "*/*",
            "Accept-Encoding": "identity",
            "Connection": "close",
        }
        if headers:
            hdrs.update({str(k): str(v) for k, v in headers.items()})
        start = time.perf_counter()
        req = urllib.request.Request(encode_url(url), headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = int(getattr(resp, "status", 0) or resp.getcode() or 0)
                content_type = resp.headers.get("Content-Type", "")
                encoding = resp.headers.get("Content-Encoding", "")
                final_url = resp.geturl() if hasattr(resp, "geturl") else url
                raw = resp.read(limit + 1)
                data = maybe_gunzip(raw, encoding)
                res = FetchResult(
                    ok=True,
                    data=data,
                    url=url,
                    final_url=final_url or url,
                    status=status,
                    content_type=content_type,
                    elapsed_ms=int(round((time.perf_counter() - start) * 1000)),
                )
                if len(data) > limit:
                    return FetchResult(
                        ok=False,
                        url=url,
                        status=status,
                        error=f"响应超过 {limit} 字节上限",
                        elapsed_ms=res.elapsed_ms,
                    )
                if not binary:
                    res.text = decode_bytes(data, content_type)
                return res
        except urllib.error.HTTPError as exc:
            status = int(exc.code or 0)
            try:
                exc.close()
            except Exception:
                pass
            return FetchResult(
                ok=False,
                url=url,
                status=status,
                error=f"HTTP {status}",
                elapsed_ms=int(round((time.perf_counter() - start) * 1000)),
            )
        except Exception as exc:  # noqa: BLE001 - 网络错误类型很多
            return FetchResult(
                ok=False,
                url=url,
                error=f"{type(exc).__name__}: {exc}",
                elapsed_ms=int(round((time.perf_counter() - start) * 1000)),
            )

    def fetch(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        mirrors: Sequence[str] | None = None,
        timeout: float | None = None,
        retries: int | None = None,
        max_bytes: int | None = None,
        binary: bool = False,
    ) -> FetchResult:
        timeout = self.timeout if timeout is None else timeout
        retries = self.retries if retries is None else max(0, retries)
        limit = self.max_bytes if max_bytes is None else max_bytes
        last = FetchResult(ok=False, source_url=url, error="未知错误")
        for candidate in self.candidates(url, mirrors):
            for attempt in range(retries + 1):
                res = self._get(candidate, headers, timeout, limit, binary)
                res.source_url = url
                res.used_mirror = candidate != url
                if res.ok:
                    return res
                last = res
                if 400 <= res.status < 500:
                    break
                if attempt < retries:
                    time.sleep(0.3 * (attempt + 1))
        return last
