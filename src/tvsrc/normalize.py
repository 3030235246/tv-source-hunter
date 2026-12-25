from __future__ import annotations

import html
import re
import unicodedata
from typing import Iterable, Mapping


_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_BRACKET = re.compile(r"[\[(（【]([^\[\]()（）【】]*)[\])）】]")
_TAG_WORDS = (
    "高清|超清|标清|蓝光|原画|臻彩|杜比|hdr|4k|8k|2160p?|1080[pi]?|720p?|540p?|"
    "hd|fhd|uhd|sd|h265|h\\.265|hevc|avc|50fps|60fps|25fps|30fps|"
    "移动|联通|电信|广电|咪咕|ipv4|ipv6|线路\\d*|直播|源\\d*"
)
_TAG_WORD_RE = re.compile(_TAG_WORDS, re.I)
_SUFFIX_TAG_RE = re.compile(
    r"(?:\s*[-_·|]\s*)?(?:"
    + _TAG_WORDS
    + r")\s*$",
    re.I,
)
_PREFIX_TAG_RE = re.compile(r"^\s*(?:" + _TAG_WORDS + r")\s*[|·_-]\s*", re.I)
_SPECIAL_PROTECT = (
    ("CCTV-4K", "CCTV@@4K@@"),
    ("CCTV-8K", "CCTV@@8K@@"),
    ("CCTV4K", "CCTV@@4K@@"),
    ("CCTV8K", "CCTV@@8K@@"),
)

_CN_NUM = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

_CCTV_KEYWORD_ALIASES = {
    "CCTV新闻": "CCTV-13",
    "CCTV新闻频道": "CCTV-13",
    "CCTV财经": "CCTV-2",
    "CCTV财经频道": "CCTV-2",
    "CCTV综艺": "CCTV-3",
    "CCTV综艺频道": "CCTV-3",
    "CCTV中文国际": "CCTV-4",
    "CCTV体育": "CCTV-5",
    "CCTV体育频道": "CCTV-5",
    "CCTV体育赛事": "CCTV-5+",
    "CCTV电影": "CCTV-6",
    "CCTV电影频道": "CCTV-6",
    "CCTV军事农业": "CCTV-7",
    "CCTV国防军事": "CCTV-7",
    "CCTV电视剧": "CCTV-8",
    "CCTV纪录": "CCTV-9",
    "CCTV科教": "CCTV-10",
    "CCTV戏曲": "CCTV-11",
    "CCTV社会与法": "CCTV-12",
    "CCTV少儿": "CCTV-14",
    "CCTV音乐": "CCTV-15",
    "CCTV奥林匹克": "CCTV-16",
    "CCTV农业农村": "CCTV-17",
    "CCTV发现之旅": "CCTV-发现之旅",
    "CCTV老故事": "CCTV-老故事",
    "CCTV中学生": "CCTV-中学生",
    "CCTV证券资讯": "CCTV-证券资讯",
    "CCTV怀旧剧场": "CCTV-怀旧剧场",
    "CCTV第一剧场": "CCTV-第一剧场",
    "CCTV风云剧场": "CCTV-风云剧场",
    "CCTV世界地理": "CCTV-世界地理",
    "CCTV风云音乐": "CCTV-风云音乐",
    "CCTV女性时尚": "CCTV-女性时尚",
    "CCTV快乐现场": "CCTV-快乐现场",
    "CCTV中视购物": "CCTV-中视购物",
}

BUILTIN_ALIASES: dict[str, str] = {
    **{k.upper(): v for k, v in _CCTV_KEYWORD_ALIASES.items()},
    "CCTV1综合": "CCTV-1",
    "CCTV2财经": "CCTV-2",
    "CCTV3综艺": "CCTV-3",
    "CCTV4中文国际": "CCTV-4",
    "CCTV5体育": "CCTV-5",
    "CCTV6电影": "CCTV-6",
    "CCTV7国防军事": "CCTV-7",
    "CCTV8电视剧": "CCTV-8",
    "CCTV9纪录": "CCTV-9",
    "CCTV10科教": "CCTV-10",
    "CCTV11戏曲": "CCTV-11",
    "CCTV12社会与法": "CCTV-12",
    "CCTV13新闻": "CCTV-13",
    "CCTV14少儿": "CCTV-14",
    "CCTV15音乐": "CCTV-15",
    "CCTV16奥林匹克": "CCTV-16",
    "CCTV17农业农村": "CCTV-17",
    "中央一套": "CCTV-1",
    "中央一台": "CCTV-1",
    "央视一套": "CCTV-1",
    "央视一台": "CCTV-1",
    "中央电视台综合频道": "CCTV-1",
    "中央二套": "CCTV-2",
    "中央三套": "CCTV-3",
    "中央四套": "CCTV-4",
    "中央五套": "CCTV-5",
    "中央六套": "CCTV-6",
    "中央七套": "CCTV-7",
    "中央八套": "CCTV-8",
    "中央九套": "CCTV-9",
    "中央十套": "CCTV-10",
    "中央十一套": "CCTV-11",
    "中央十二套": "CCTV-12",
    "中央十三套": "CCTV-13",
    "中央十四套": "CCTV-14",
    "中央十五套": "CCTV-15",
    "中央十六套": "CCTV-16",
    "中央十七套": "CCTV-17",
    "中国国际电视台": "CGTN",
    "中国环球电视网": "CGTN",
}

EN_GROUP_MAP = {
    "news": "新闻",
    "sports": "体育",
    "movies": "影视",
    "movie": "影视",
    "music": "音乐",
    "kids": "少儿",
    "children": "少儿",
    "entertainment": "娱乐",
    "science": "科技",
    "documentary": "纪录",
    "lifestyle": "生活",
    "religious": "宗教",
    "shop": "购物",
    "shopping": "购物",
    "legislative": "政府",
    "general": "综合",
    "comedy": "娱乐",
    "animation": "少儿",
    "series": "影视",
    "classic": "影视",
    "outdoor": "生活",
    "travel": "生活",
    "weather": "生活",
    "business": "财经",
    "culture": "文化",
}

_GENERIC_GROUPS = {
    "其他",
    "其它",
    "未分类",
    "undefined",
    "unknown",
    "other",
    "default",
    "none",
    "all",
    "全部",
}

DEFAULT_GROUP_ORDER = [
    "央视频道",
    "卫视频道",
    "地方频道",
    "港澳台",
    "体育",
    "影视",
    "新闻",
    "少儿",
    "音乐",
    "纪录",
    "文化",
    "教育",
    "购物",
    "其他频道",
]

# 常见频道排序；不在列表里的 CCTV/卫视 会接在后面。
DEFAULT_CHANNEL_ORDER = [
    "CCTV-1",
    "CCTV-2",
    "CCTV-3",
    "CCTV-4",
    "CCTV-5",
    "CCTV-5+",
    "CCTV-6",
    "CCTV-7",
    "CCTV-8",
    "CCTV-9",
    "CCTV-10",
    "CCTV-11",
    "CCTV-12",
    "CCTV-13",
    "CCTV-14",
    "CCTV-15",
    "CCTV-16",
    "CCTV-17",
    "CCTV-4K",
    "CCTV-8K",
    "CGTN",
    "CGTN纪录",
    "CGTN西班牙语",
    "CGTN法语",
    "CGTN阿拉伯语",
    "CGTN俄语",
    "中国教育电视台",
    "CETV-1",
    "CETV-2",
    "CETV-3",
    "CETV-4",
    "北京卫视",
    "东方卫视",
    "天津卫视",
    "重庆卫视",
    "河北卫视",
    "山西卫视",
    "内蒙古卫视",
    "辽宁卫视",
    "吉林卫视",
    "黑龙江卫视",
    "江苏卫视",
    "浙江卫视",
    "安徽卫视",
    "东南卫视",
    "江西卫视",
    "山东卫视",
    "河南卫视",
    "湖北卫视",
    "湖南卫视",
    "广东卫视",
    "广西卫视",
    "海南卫视",
    "四川卫视",
    "贵州卫视",
    "云南卫视",
    "西藏卫视",
    "陕西卫视",
    "甘肃卫视",
    "青海卫视",
    "宁夏卫视",
    "新疆卫视",
    "深圳卫视",
    "厦门卫视",
    "延边卫视",
    "兵团卫视",
    "农林卫视",
    "山东教育卫视",
    "凤凰卫视",
    "凤凰卫视中文台",
    "凤凰卫视资讯台",
    "凤凰卫视香港台",
    "翡翠台",
    "明珠台",
    "无线新闻台",
    "无线财经资讯台",
    "ViuTV",
    "ViuTVsix",
    "亚洲电视",
    "澳视澳门",
    "澳门莲花卫视",
]


def _cn_to_int(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    if not text:
        return None
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CN_NUM.get(left, 1) if left else 1
        ones = _CN_NUM.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(text) == 1:
        return _CN_NUM.get(text)
    return None


def _strip_quality_tags(name: str) -> str:
    name = re.sub(r"CCTV[\s\-_]?4K", "CCTV@@4K@@", name, flags=re.I)
    name = re.sub(r"CCTV[\s\-_]?8K", "CCTV@@8K@@", name, flags=re.I)
    for old, new in _SPECIAL_PROTECT:
        name = re.sub(re.escape(old), new, name, flags=re.I)

    def bracket_repl(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if not inner:
            return ""
        if _TAG_WORD_RE.search(inner):
            return ""
        return inner

    name = _BRACKET.sub(bracket_repl, name)
    name = _ZERO_WIDTH.sub("", name)
    name = re.sub(r"[\s\u3000]+", " ", name).strip()
    for _ in range(6):
        new = _SUFFIX_TAG_RE.sub("", name).strip()
        new = re.sub(r"^[\s|·_\-–—]+|[\s|·_\-–—]+$", "", new)
        if new == name:
            break
        name = new
    for _ in range(3):
        new = _PREFIX_TAG_RE.sub("", name).strip()
        if new == name:
            break
        name = new
    for old, new in _SPECIAL_PROTECT:
        name = name.replace(new, old)
    return name.strip()


def _canonical_cctv(name: str) -> str:
    upper = name.upper().strip()
    if re.match(r"^CCTV[\s\-_]*4K", upper):
        return "CCTV-4K"
    if re.match(r"^CCTV[\s\-_]*8K", upper):
        return "CCTV-8K"
    match = re.match(r"^CCTV[\s\-_]*(\d{1,2})\s*(\+|PLUS)?", upper)
    if match:
        num = int(match.group(1))
        plus = "+" if match.group(2) else ""
        return f"CCTV-{num}{plus}"
    match = re.match(
        r"^(?:中央|央视)(?:电视台|台)?\s*([0-9一二三四五六七八九十零〇两]+)\s*(?:套|台|频道)?",
        name,
    )
    if match:
        num = _cn_to_int(match.group(1))
        if num is not None:
            return f"CCTV-{num}"
    if upper.startswith("CCTV") or upper.startswith("CGTN"):
        return name
    return ""


def canonical_name(raw_name: str, aliases: Mapping[str, str] | None = None) -> str:
    name = html.unescape(str(raw_name or ""))
    name = unicodedata.normalize("NFKC", name)
    name = name.replace("\u3000", " ")
    alias_map = dict(BUILTIN_ALIASES)
    if aliases:
        alias_map.update({str(k).upper(): str(v) for k, v in aliases.items()})
    early = alias_map.get(name.strip().upper())
    if early:
        return early
    name = _strip_quality_tags(name)
    if not name:
        return ""
    upper = name.upper()
    if upper in alias_map:
        return alias_map[upper]
    cctv = _canonical_cctv(name)
    if cctv:
        name = cctv
    if name.upper() in alias_map:
        return alias_map[name.upper()]
    name = re.sub(r"卫视频道$", "卫视", name)
    name = re.sub(r"\s+", " ", name).strip(" ,，;；|·_-")
    if not name:
        return ""
    return alias_map.get(name.upper(), name)


def quality_score(*texts: Iterable[str]) -> int:
    text = " ".join(str(t or "") for t in texts).lower()
    if "8k" in text or "4320" in text:
        return 5
    if "4k" in text or "2160" in text:
        return 4
    if any(k in text for k in ("1080", "蓝光", "原画", "fhd", "臻彩")):
        return 3
    if (
        any(k in text for k in ("720", "超清", "高清"))
        or re.search(r"(?<![a-z])hd(?![a-z])", text)
    ):
        return 2
    if "标清" in text or re.search(r"(?<![a-z])sd(?![a-z])", text):
        return 0
    return 1


def infer_group(
    canonical: str,
    raw_group: str = "",
    group_map: Mapping[str, str] | None = None,
    aliases: Mapping[str, str] | None = None,
) -> str:
    name = canonical.upper()
    gmap = {str(k).lower(): str(v) for k, v in (group_map or {}).items()}
    if name.startswith("CCTV") or name.startswith("CGTN") or name.startswith("CETV"):
        return "央视频道" if not name.startswith("CETV") else "教育"
    if any(
        k in canonical
        for k in (
            "凤凰",
            "翡翠",
            "明珠",
            "TVB",
            "无线",
            "亚洲电视",
            "澳视",
            "澳门莲花",
            "莲花卫视",
            "东森",
            "中天",
            "三立",
            "民视",
            "台视",
            "华视",
            "中视",
            "公视",
            "八大",
            "纬来",
            "龙华",
            "Now",
            "HBO",
            "国家地理",
            "Discovery",
        )
    ):
        return "港澳台"
    if "卫视" in canonical:
        return "卫视频道"

    raw = str(raw_group or "").strip()
    if raw:
        cleaned = re.sub(r"^[•·\s]+", "", raw)
        cleaned = re.sub(r"[「」【】\[\]()（）]", " ", cleaned).strip()
        if cleaned and not re.search(r"(咪咕|移动|联通|电信|ipv[46])", cleaned, re.I):
            mapped: list[str] = []
            for part in re.split(r"[;/,|]+", cleaned):
                part = part.strip()
                if not part:
                    continue
                lower = part.lower()
                if lower in _GENERIC_GROUPS:
                    continue
                if lower in gmap:
                    mapped.append(gmap[lower])
                elif lower in EN_GROUP_MAP:
                    mapped.append(EN_GROUP_MAP[lower])
                else:
                    mapped.append(part)
            if mapped:
                return mapped[0]

    if "体育" in canonical:
        return "体育"
    if any(k in canonical for k in ("电影", "影视", "剧场", "影院")):
        return "影视"
    if any(k in canonical for k in ("少儿", "卡通", "动画", "动漫")):
        return "少儿"
    if "新闻" in canonical or "资讯" in canonical:
        return "新闻"
    if "音乐" in canonical:
        return "音乐"
    if any(k in canonical for k in ("纪录", "纪实", "地理")):
        return "纪录"
    if "购物" in canonical:
        return "购物"
    if any(k in canonical for k in ("教育", "CETV")):
        return "教育"
    return "其他频道"


def channel_order_key(
    name: str,
    channel_order: Iterable[str] = (),
) -> tuple[int, int, str]:
    order = list(channel_order) or DEFAULT_CHANNEL_ORDER
    index = {n: i for i, n in enumerate(order)}
    if name in index:
        return (0, index[name], name)
    match = re.match(r"^CCTV-(\d+)(\+)?$", name)
    if match:
        return (0, 100 + int(match.group(1)) * 2 + (1 if match.group(2) else 0), name)
    if name.startswith("CCTV"):
        return (0, 900, name)
    if name.endswith("卫视"):
        return (0, 2000, name)
    return (1, 0, name)


def group_order_key(group: str, group_order: Iterable[str] = ()) -> tuple[int, str]:
    order = list(group_order) or DEFAULT_GROUP_ORDER
    index = {g: i for i, g in enumerate(order)}
    return (index.get(group, len(order)), group)
