"""查询理解层：别名归一与实体抽取。

纹样档案里的标签是规范词（朝代「清」、类别「花卉纹」、载体「瓷器」），
但用户会写成「清朝」「牡丹」「瓷碗」。这里把口语别名映射回规范词，
既让 BM25 能精确命中，也把实体作为结构化过滤条件往下传。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 朝代别称 -> 档案中的规范写法
DYNASTY_ALIASES: dict[str, list[str]] = {
    "商": ["商代", "商朝", "殷商", "商"],
    "周": ["周代", "周朝", "西周", "东周", "周"],
    "汉": ["汉代", "汉朝", "西汉", "东汉", "汉"],
    "魏晋": ["魏晋", "南北朝", "三国", "晋代"],
    "唐": ["唐代", "唐朝", "盛唐", "唐"],
    "宋": ["宋代", "宋朝", "北宋", "南宋", "宋"],
    "元": ["元代", "元朝", "元"],
    "明": ["明代", "明朝", "明"],
    "清": ["清代", "清朝", "清乾隆", "清康熙", "清雍正", "清", "乾隆", "康熙", "雍正"],
    "民国": ["民国", "近代", "清末民初"],
}

# 纹样类别别称 -> 档案中的规范写法
MOTIF_ALIASES: dict[str, list[str]] = {
    "龙纹": ["龙纹", "云龙纹", "蟠龙", "夔龙", "龙"],
    "凤纹": ["凤纹", "凤凰", "鸾凤", "鸾鸟", "凤"],
    "花卉纹": ["花卉纹", "花卉", "花纹", "牡丹", "莲花", "莲纹", "菊花", "梅花", "宝相花", "花"],
    "缠枝/卷草纹": ["缠枝/卷草纹", "缠枝纹", "卷草纹", "缠枝", "卷草", "忍冬", "蔓草", "唐草"],
    "云纹": ["云纹", "祥云", "云气", "如意云", "云"],
    "几何纹": ["几何纹", "几何", "回纹", "万字纹", "龟背纹", "八达晕", "菱格", "方格", "几何图形"],
    "文字纹": ["文字纹", "文字", "寿字纹", "福字", "吉语", "铭文", "款识"],
    "人物纹": ["人物纹", "人物", "仕女", "童子", "婴戏", "人物故事"],
}

# 载体别称 -> 档案中的规范写法
CARRIER_ALIASES: dict[str, list[str]] = {
    "瓷器": ["瓷器", "瓷碗", "瓷盘", "瓷瓶", "青花瓷", "粉彩", "瓷", "陶器", "陶"],
    "织锦": ["织锦", "丝绸", "丝织", "绸缎", "刺绣", "锦缎", "织物", "锦", "绣"],
    "金属器": ["金属器", "铜镜", "青铜器", "青铜", "金银器", "铜", "铁器"],
    "漆器": ["漆器", "雕漆", "漆", "剔红"],
    "玉器": ["玉器", "玉佩", "玉雕", "玉石", "玉"],
    "壁画": ["壁画", "石窟", "敦煌", "藻井", "彩塑"],
}

# 统一成 (别名, 规范词, 维度)，长别名优先匹配，避免「瓷器」被「瓷」抢先替换
_ALIAS_TABLE: list[tuple[str, str, str]] = []
for _canonical, _aliases in DYNASTY_ALIASES.items():
    for _alias in _aliases:
        _ALIAS_TABLE.append((_alias, _canonical, "dynasty"))
for _canonical, _aliases in MOTIF_ALIASES.items():
    for _alias in _aliases:
        _ALIAS_TABLE.append((_alias, _canonical, "motif_type"))
for _canonical, _aliases in CARRIER_ALIASES.items():
    for _alias in _aliases:
        _ALIAS_TABLE.append((_alias, _canonical, "carrier"))
_ALIAS_TABLE.sort(key=lambda item: len(item[0]), reverse=True)

# 最长匹配用的映射表；同名别名保留最长维度定义，避免「花卉纹」被「花」覆盖
_ALIAS_MAP: dict[str, tuple[str, str]] = {}
for _alias, _canonical, _kind in _ALIAS_TABLE:
    _ALIAS_MAP.setdefault(_alias, (_canonical, _kind))
_MAX_ALIAS_LEN = max(len(alias) for alias in _ALIAS_MAP)

# 停用词只用于查询侧，避免「有哪些」「的」这类词干扰 BM25
QUESTION_STOPWORDS = {
    "有哪些", "有什么", "哪些", "什么", "怎么", "如何", "是否", "可以", "帮我",
    "我想", "我想看", "请", "介绍", "一下", "相关", "关于", "的", "了", "吗", "呢",
    "和", "与", "及", "在", "是", "有", "纹样", "档案", "记录",
}

KNOWN_MOTIFS = tuple(MOTIF_ALIASES.keys())
KNOWN_CARRIERS = tuple(CARRIER_ALIASES.keys())
KNOWN_DYNASTIES = tuple(DYNASTY_ALIASES.keys())


@dataclass
class ParsedQuery:
    """查询理解结果。"""

    raw: str
    normalized: str
    entities: dict[str, list[str]] = field(default_factory=dict)

    @property
    def entity_count(self) -> int:
        return sum(len(values) for values in self.entities.values())

    def as_dict(self) -> dict:
        return {
            "raw": self.raw,
            "normalized": self.normalized,
            "entities": {key: list(value) for key, value in self.entities.items()},
        }


def parse_query(question: str) -> ParsedQuery:
    """归一别名并抽取朝代 / 类别 / 载体实体。

    采用「最长匹配」的单次扫描，而不是逐个别名做字符串替换：
    后者会把「花卉纹」里的「花」再次替换，叠成「花卉纹卉纹」这样的脏词。
    """
    raw = (question or "").strip()
    pieces: list[str] = []
    entities: dict[str, list[str]] = {}

    index = 0
    length = len(raw)
    while index < length:
        matched = False
        window = min(_MAX_ALIAS_LEN, length - index)
        for size in range(window, 0, -1):
            chunk = raw[index : index + size]
            hit = _ALIAS_MAP.get(chunk)
            if hit is None:
                continue
            canonical, kind = hit
            pieces.append(canonical)
            bucket = entities.setdefault(kind, [])
            if canonical not in bucket:
                bucket.append(canonical)
            index += size
            matched = True
            break
        if not matched:
            pieces.append(raw[index])
            index += 1

    normalized = "".join(pieces).strip()
    return ParsedQuery(raw=raw, normalized=normalized, entities=entities)


def expand_query_terms(parsed: ParsedQuery) -> list[str]:
    """把实体规范词追加到查询串，提升关键词通道的命中率。"""
    extras = [value for values in parsed.entities.values() for value in values]
    if not extras:
        return [parsed.normalized]
    return [parsed.normalized, " ".join(extras)]