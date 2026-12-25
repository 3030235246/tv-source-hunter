from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Stream:
    name: str
    url: str
    group: str = ""
    tvg_id: str = ""
    tvg_name: str = ""
    logo: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    source: str = ""
    source_index: int = 0
    canonical: str = ""
    quality: int = 0
    ok: bool = False
    latency_ms: int | None = None
    status: int = 0
    content_type: str = ""
    error: str = ""
    note: str = ""

    def public(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "source": self.source,
            "quality": self.quality,
            "latency_ms": self.latency_ms,
            "status": self.status,
            "content_type": self.content_type,
            "error": self.error,
        }


@dataclass
class ProbeResult:
    ok: bool = False
    latency_ms: int | None = None
    status: int = 0
    content_type: str = ""
    error: str = ""
    note: str = ""
    bytes_read: int = 0


@dataclass
class Channel:
    name: str
    group: str
    tvg_id: str = ""
    logo: str = ""
    streams: list[Stream] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "group": self.group,
            "tvg_id": self.tvg_id,
            "logo": self.logo,
            "streams": [
                {
                    "url": s.url,
                    "source": s.source,
                    "quality": s.quality,
                    "latency_ms": s.latency_ms,
                }
                for s in self.streams
            ],
        }

