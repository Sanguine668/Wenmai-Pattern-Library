"""BM25 稀疏检索：纹样档案的关键词召回通道。

不引入 rank_bm25 之类的额外依赖，实现标准 BM25（k1=1.5, b=0.75）即可，
55~1300 条档案的规模下单次打分在毫秒级。
"""

from __future__ import annotations

import math
import re
from collections import Counter

import jieba

from .normalize import QUESTION_STOPWORDS

jieba.setLogLevel(60)

_ASCII_WORD = re.compile(r"[A-Za-z][A-Za-z\-']*")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_PUNCT = re.compile(r"[\s，。、；：？！,.;:?!\"'“”‘’（）()\[\]【】<>《》—\-_/\\|]+")

_EXTRA_WORDS: set[str] = set()


def register_words(words) -> None:
    """把档案里的类别、朝代、载体登记进 jieba 词典，避免被切碎。"""
    for word in words:
        if word and word not in _EXTRA_WORDS:
            jieba.add_word(word)
            _EXTRA_WORDS.add(word)


def tokenize(text: str, for_query: bool = False) -> list[str]:
    """中文按 jieba 切词并补二元字符组，英文按单词小写。"""
    if not text:
        return []
    text = text.lower()
    tokens: list[str] = []
    for raw in jieba.lcut(text):
        piece = _PUNCT.sub("", raw.strip())
        if not piece:
            continue
        if _ASCII_WORD.fullmatch(piece):
            tokens.append(piece)
            continue
        if not _CJK.search(piece):
            if piece.isdigit():
                tokens.append(piece)
            continue
        tokens.append(piece)
        # 二元字符组补足「纹样类型」被切错时的召回
        if len(piece) > 2:
            tokens.extend(piece[i : i + 2] for i in range(len(piece) - 1))
        elif len(piece) == 2:
            tokens.append(piece)

    if for_query:
        tokens = [token for token in tokens if token not in QUESTION_STOPWORDS and len(token) > 1]
    return tokens


class BM25:
    """倒排统计 + BM25 打分。"""

    def __init__(self, corpus_tokens: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.doc_count = len(corpus_tokens)
        self._term_freq = [Counter(tokens) for tokens in corpus_tokens]
        lengths = [len(tokens) for tokens in corpus_tokens]
        self._doc_len = lengths
        self._avg_len = (sum(lengths) / lengths.__len__()) if lengths else 0.0

        doc_freq: Counter[str] = Counter()
        for counter in self._term_freq:
            for term in counter:
                doc_freq[term] += 1
        self._idf = {
            term: math.log(1 + (self.doc_count - freq + 0.5) / (freq + 0.5))
            for term, freq in doc_freq.items()
        }

    def scores(self, query_tokens: list[str]) -> list[float]:
        result = [0.0] * self.doc_count
        if not query_tokens or not self.doc_count:
            return result
        avg = self._avg_len or 1.0
        for term in set(query_tokens):
            idf = self._idf.get(term)
            if idf is None:
                continue
            for index, counter in enumerate(self._term_freq):
                freq = counter.get(term, 0)
                if not freq:
                    continue
                denom = freq + self.k1 * (1 - self.b + self.b * self._doc_len[index] / avg)
                result[index] += idf * freq * (self.k1 + 1) / denom
        return result