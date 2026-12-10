"""检索层：双路召回 → RRF 融合 → 精排 → 上下文压缩。

设计取舍对应论文里的三处增强：
    检索器增强    BM25 与稠密向量互补，专有名词靠词面、口语表达靠语义
    检索策略增强  RRF 融合两路排名，避免单路分数尺度不可比
    检索后增强    精排筛掉弱相关，只把名称/朝代/载体的要点送进生成模型
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import numpy as np

from ..config import RAG_ENABLE_RERANK, RAG_RERANK_MODEL
from .bm25 import tokenize
from .index import RagDocument, RagIndex
from .normalize import ParsedQuery

logger = logging.getLogger("wenmai.rag.retrieve")

_reranker = None
_reranker_failed = False


def _rank(scores: np.ndarray, limit: int) -> list[tuple[int, float]]:
    if scores.size == 0:
        return []
    order = np.argsort(-scores)[: max(limit * 3, limit)]
    return [(int(index), float(scores[index])) for index in order if float(scores[index]) > 0][:limit]


def entity_filter(documents: list[RagDocument], entities: dict[str, list[str]]) -> list[int]:
    """按抽取到的实体做结构化过滤；过滤后为空则放弃过滤，避免一问就零结果。"""
    if not entities:
        return list(range(len(documents)))
    allowed: list[int] = []
    for index, doc in enumerate(documents):
        hit = False
        for dynasty in entities.get("dynasty", []):
            if doc.dynasty == dynasty:
                hit = True
        for motif in entities.get("motif_type", []):
            if doc.motif_type == motif:
                hit = True
        for carrier in entities.get("carrier", []):
            if doc.carrier == carrier:
                hit = True
        if hit:
            allowed.append(index)
    return allowed or list(range(len(documents)))


_ENTITY_FIELDS = {"dynasty": "dynasty", "motif_type": "motif_type", "carrier": "carrier"}


def entity_match_ratio(doc: RagDocument, entities: dict[str, list[str]]) -> float:
    """命中实体维度占全部条件的比例，用于给「多条件同时满足」的档案加权。"""
    conditions = [(kind, values) for kind, values in entities.items() if kind in _ENTITY_FIELDS]
    if not conditions:
        return 0.0
    hits = sum(1 for kind, values in conditions if getattr(doc, _ENTITY_FIELDS[kind]) in values)
    return hits / len(conditions)


def rrf_fuse(rankings: list[list[tuple[int, float]]], k: int = 60) -> dict[int, float]:
    """Reciprocal Rank Fusion：只用名次，不依赖各路分数量纲。"""
    fused: dict[int, float] = {}
    for ranking in rankings:
        for rank, (index, _score) in enumerate(ranking, start=1):
            fused[index] = fused.get(index, 0.0) + 1.0 / (k + rank)
    return fused


def _load_reranker():
    global _reranker, _reranker_failed
    if _reranker is not None or _reranker_failed:
        return _reranker
    try:
        from sentence_transformers import CrossEncoder

        _reranker = CrossEncoder(RAG_RERANK_MODEL, max_length=512)
    except Exception as error:  # noqa: BLE001
        logger.warning("Cross-Encoder 精排不可用（%s），改用词面重合度精排。", error)
        _reranker_failed = True
        _reranker = None
    return _reranker


def _heuristic_rerank(query: str, documents: list[RagDocument], base: dict[int, float]) -> dict[int, float]:
    """无 Cross-Encoder 时的轻量精排：RRF 名次 + 查询词覆盖率。"""
    query_terms = set(tokenize(query, for_query=True))
    peak = max(base.values(), default=1.0) or 1.0
    scores: dict[int, float] = {}
    for index, value in base.items():
        doc_terms = set(tokenize(documents[index].text))
        overlap = len(query_terms & doc_terms) / (len(query_terms) or 1)
        scores[index] = 0.7 * (value / peak) + 0.3 * overlap
    return scores


@dataclass
class RetrievalResult:
    documents: list[RagDocument]
    scores: list[float]
    citations: list[dict]
    debug: dict

    def __bool__(self) -> bool:
        return bool(self.documents)


class Retriever:
    def __init__(self, index: RagIndex):
        self.index = index

    def retrieve(
        self,
        parsed: ParsedQuery,
        recall_k: int = 20,
        top_k: int = 6,
        rrf_k: int = 60,
    ) -> RetrievalResult:
        documents = self.index.documents
        if not documents:
            return RetrievalResult([], [], [], {"reason": "empty-index"})

        allowed = set(entity_filter(documents, parsed.entities))
        query_text = parsed.normalized or parsed.raw

        keyword_scores = self.index.keyword_scores(query_text)
        dense_scores = self.index.dense_scores(query_text)
        keyword_rank = [(i, s) for i, s in _rank(keyword_scores, recall_k) if i in allowed]
        dense_rank = [(i, s) for i, s in _rank(dense_scores, recall_k) if i in allowed]

        fused = rrf_fuse([keyword_rank, dense_rank], k=rrf_k)
        if not fused:
            # 两路都没召回（例如问句只有虚词），退回过滤后的高热度/最新档案
            fallback = sorted(allowed)[:recall_k]
            fused = {index: 1.0 / (rrf_k + rank) for rank, index in enumerate(fallback, 1)}
        elif parsed.entities:
            # 多条件命中加权：问「清代的瓷器」时，同时是清代且是瓷器的档案优先
            fused = {
                index: score * (1.0 + 0.25 * entity_match_ratio(documents[index], parsed.entities))
                for index, score in fused.items()
            }

        # 概念题优先给出人工整理的基础知识条目，避免只返回器物的名称列表
        definition_words = ("什么是", "是什么", "含义", "寓意", "特点", "介绍", "解释")
        if any(word in query_text for word in definition_words):
            for index, doc in enumerate(documents):
                if doc.pattern_id.startswith("knowledge:") and doc.motif_type in query_text:
                    fused[index] = fused.get(index, 0.0) + 100.0

        candidates = sorted(fused.items(), key=lambda item: item[1], reverse=True)[: max(recall_k, top_k)]
        rerank_mode = "rrf"

        if RAG_ENABLE_RERANK and len(candidates) > 1:
            model = _load_reranker()
            if model is not None:
                pairs = [(query_text, documents[index].text) for index, _ in candidates]
                try:
                    raw_scores = model.predict(pairs)
                    candidates = [
                        (index, float(score))
                        for (index, _), score in zip(candidates, raw_scores)
                    ]
                    candidates.sort(key=lambda item: item[1], reverse=True)
                    rerank_mode = f"cross-encoder:{RAG_RERANK_MODEL}"
                except Exception as error:  # noqa: BLE001
                    logger.warning("精排推理失败（%s），改用启发式排序。", error)

        if rerank_mode == "rrf":
            heuristic = _heuristic_rerank(query_text, documents, dict(candidates))
            candidates = sorted(heuristic.items(), key=lambda item: item[1], reverse=True)
            rerank_mode = "heuristic-overlap"

        # 同名同标签的档案在馆藏里会有多条（不同馆藏号），引用区做一次去重
        picked: list[tuple[int, float]] = []
        seen: set[tuple[str, str, str, str]] = set()
        for index, score in candidates:
            doc = documents[index]
            key = (doc.title, doc.motif_type, doc.dynasty, doc.carrier)
            if key in seen:
                continue
            seen.add(key)
            picked.append((index, score))
            if len(picked) >= top_k:
                break

        docs = [documents[index] for index, _ in picked]
        citations = [doc.to_public(position + 1) for position, doc in enumerate(docs)]
        debug = {
            "query": parsed.as_dict(),
            "keywordHits": len(keyword_rank),
            "denseHits": len(dense_rank),
            "filtered": len(allowed),
            "rerank": rerank_mode,
            "recallK": recall_k,
        }
        return RetrievalResult(docs, [score for _, score in picked], citations, debug)


def compress_context(documents: list[RagDocument], max_chars: int = 2600) -> str:
    """把检索结果压缩成「编号 + 要点」的证据块，控制送入模型的上下文长度。"""
    blocks: list[str] = []
    budget = max_chars
    for position, doc in enumerate(documents, start=1):
        lines = [
            f"[{position}] 名称：{doc.title}",
            f"类别：{doc.motif_type}｜朝代：{doc.dynasty}｜载体：{doc.carrier}",
            f"馆藏：{doc.source}",
        ]
        description = re.sub(r"\s+", " ", doc.text).strip()
        # 名称与标签已在上面给出，正文只截取描述部分，避免重复占预算
        body = description[: max(80, min(240, budget))]
        lines.append(f"要点：{body}")
        block = "\n".join(lines)
        if budget - len(block) < 0 and blocks:
            break
        blocks.append(block)
        budget -= len(block)
    return "\n\n".join(blocks)