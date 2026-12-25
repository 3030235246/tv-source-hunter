from __future__ import annotations


def _clean(value: object) -> str:
    text = str(value or "")
    for bad in ("\r", "\n", "\t"):
        text = text.replace(bad, " ")
    text = text.replace('"', "'")
    return " ".join(text.split())


def _attr(value: object) -> str:
    return _clean(value)


def _url_with_headers(url: str, headers: dict[str, str]) -> str:
    if not headers:
        return url
    params = []
    for key, value in headers.items():
        low = key.lower()
        if low == "user-agent":
            params.append(f"User-Agent={value}")
        elif low == "referer":
            params.append(f"Referer={value}")
        elif low == "origin":
            params.append(f"Origin={value}")
    return url + "|" + "&".join(params) if params else url


def render_m3u(channels: list, x_tvg_url: str = "") -> str:
    lines = []
    header = "#EXTM3U"
    if x_tvg_url:
        header += f' x-tvg-url="{_attr(x_tvg_url)}"'
    lines.append(header)
    for channel in channels:
        name = _clean(channel.name)
        attrs = []
        if channel.tvg_id:
            attrs.append(f'tvg-id="{_attr(channel.tvg_id)}"')
        attrs.append(f'tvg-name="{name}"')
        if channel.logo:
            attrs.append(f'tvg-logo="{_attr(channel.logo)}"')
        if channel.group:
            attrs.append(f'group-title="{_attr(channel.group)}"')
        extinf = "#EXTINF:-1 " + " ".join(attrs) + "," + name
        for stream in channel.streams:
            lines.append(extinf)
            ua = stream.headers.get("User-Agent")
            referer = stream.headers.get("Referer")
            if ua:
                lines.append(f"#EXTVLCOPT:http-user-agent={_clean(ua)}")
            if referer:
                lines.append(f"#EXTVLCOPT:http-referrer={_clean(referer)}")
            lines.append(stream.url)
    return "\n".join(lines) + "\n"


def render_txt(channels: list) -> str:
    lines: list[str] = []
    current_group: str | None = None
    for channel in channels:
        group = _clean(channel.group) or "其他频道"
        if group != current_group:
            lines.append(f"{group},#genre#")
            current_group = group
        urls = []
        for stream in channel.streams:
            urls.append(_url_with_headers(stream.url, stream.headers))
        name = _clean(channel.name).replace(",", " ")
        lines.append(f"{name},{'#'.join(urls)}")
    return "\n".join(lines) + "\n"

