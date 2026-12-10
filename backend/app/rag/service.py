"""RAG 问答编排：查询理解 → 混合召回 → 精排 → 压缩 → 生成。

索引常驻内存并按「档案数量 + 最后更新时间」自动失效重建，
管理员在后台增删改档案后，下一次提问即可检索到新数据，无需重启服务。
"""

from __future__ import annotations

import logging
import re
import threading
import time

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import RAG_MAX_CONTEXT_CHARS, RAG_RECALL_K, RAG_RRF_K, RAG_TOP_K
from ..models import Pattern
from .bm25 import tokenize
from .generate import LLMClient
from .index import RagIndex
from .normalize import parse_query
from .retrieve import Retriever, compress_context

logger = logging.getLogger("wenmai.rag.service")

_COUNT_PATTERN = re.compile(r"(多少|几[条个件张]?|数量|统计|共有|总共|总数|几条|多少个)")
_LIST_PATTERN = re.compile(r"(有哪些|列出|哪些|举例|列一下|看看|推荐|列示例|示例)")


def _scope_line(db: Session, parsed) -> str | None:
    """给列举类问题注入全库范围，避免把 Top-K 的 6 条说成馆藏总数。"""
    if not parsed.entities:
        return None
    conditions = []
    motif_terms = parsed.entities.get("motif_type", [])
    for motif in motif_terms:
        conditions.append(
            or_(
                Pattern.motif_type == motif,
                Pattern.name.contains(motif),
                Pattern.original_title.contains(motif),
                Pattern.description.contains(motif),
                Pattern.secondary.contains(motif),
                Pattern.notes.contains(motif),
            )
        )
    for dynasty in parsed.entities.get("dynasty", []):
        conditions.append(Pattern.dynasty == dynasty)
    for carrier in parsed.entities.get("carrier", []):
        conditions.append(Pattern.carrier == carrier)
    total = int(db.scalar(select(func.count()).select_from(Pattern).where(*conditions)) or 0)
    tagged = None
    if motif_terms:
        tagged_conditions = [Pattern.motif_type.in_(motif_terms)]
        for dynasty in parsed.entities.get("dynasty", []):
            tagged_conditions.append(Pattern.dynasty == dynasty)
        for carrier in parsed.entities.get("carrier", []):
            tagged_conditions.append(Pattern.carrier == carrier)
        tagged = int(db.scalar(select(func.count()).select_from(Pattern).where(*tagged_conditions)) or 0)
    label = "、".join(
        value for values in parsed.entities.values() for value in values
    )
    if tagged is not None and tagged != total:
        return (
            f"全库与「{label}」相关的记录共 {total} 条，其中类别标签直接命中 {tagged} 条；"
            f"本次只检索部分条目作为示例，引用编号不代表总数。"
        )
    return f"全库与「{label}」相关的记录共 {total} 条；本次只检索部分条目作为示例，引用编号不代表总数。"



def _filter_citations(answer: str, citations: list[dict], limit: int = 4) -> list[dict]:
    """只返回答案正文真正引用到的档案，避免每次机械展示 6 条。"""
    refs: set[int] = set()
    for start, end in re.findall(r"\[(\d+)\](?:\s*[-–—]\s*\[?(\d+)\]?)?", answer or ""):
        first = int(start)
        last = int(end) if end else first
        for number in range(min(first, last), max(first, last) + 1):
            refs.add(number)
    picked = [item for item in citations if int(item.get("index", 0)) in refs]
    return picked[:limit]


def _is_grounded(question: str, retrieval) -> bool:
    """问题与检索文档没有词面交集时，判为资源库外问题，不返回引用。"""
    query_terms = set(tokenize(question, for_query=True))
    if not query_terms:
        return True
    for document in retrieval.documents[:3]:
        doc_terms = set(tokenize(document.text))
        overlap = len(query_terms & doc_terms) / max(1, len(query_terms))
        if overlap >= 0.15:
            return True
    return False


def _statistics_answer(db: Session, question: str, parsed) -> dict | None:
    """数量/统计类问题直接查库回答，不能靠 top-k 文档猜总数。"""
    if not _COUNT_PATTERN.search(question):
        return None
    conditions = []
    motif_terms = parsed.entities.get("motif_type", [])
    for motif in motif_terms:
        conditions.append(
            or_(
                Pattern.motif_type == motif,
                Pattern.name.contains(motif),
                Pattern.original_title.contains(motif),
                Pattern.description.contains(motif),
                Pattern.secondary.contains(motif),
                Pattern.notes.contains(motif),
            )
        )
    for dynasty in parsed.entities.get("dynasty", []):
        conditions.append(Pattern.dynasty == dynasty)
    for carrier in parsed.entities.get("carrier", []):
        conditions.append(Pattern.carrier == carrier)
    total = int(db.scalar(select(func.count()).select_from(Pattern).where(*conditions)) or 0)
    with_image = int(
        db.scalar(
            select(func.count()).select_from(Pattern).where(*conditions, Pattern.has_image.is_(True))
        )
        or 0
    )
    motif_rows = db.execute(
        select(Pattern.motif_type, func.count())
        .where(*conditions)
        .group_by(Pattern.motif_type)
        .order_by(func.count().desc())
        .limit(5)
    ).all()
    tagged_total = None
    if motif_terms:
        tagged_conditions = [Pattern.motif_type.in_(motif_terms)]
        for dynasty in parsed.entities.get("dynasty", []):
            tagged_conditions.append(Pattern.dynasty == dynasty)
        for carrier in parsed.entities.get("carrier", []):
            tagged_conditions.append(Pattern.carrier == carrier)
        tagged_total = int(
            db.scalar(select(func.count()).select_from(Pattern).where(*tagged_conditions)) or 0
        )
    condition_text = ""
    if parsed.entities:
        labels = []
        for key, values in parsed.entities.items():
            name = {"motif_type": "纹样类别", "dynasty": "朝代", "carrier": "载体"}.get(key, key)
            labels.append(f"{name}={'/'.join(values)}")
        condition_text = "（" + "，".join(labels) + "）"
    motif_text = "；".join(f"{motif} {count} 条" for motif, count in motif_rows if motif)
    if motif_terms:
        answer = (
            f"资源库中与「{'/'.join(motif_terms)}」相关的记录共 {total} 条{condition_text}，"
            f"其中有图 {with_image} 条。"
        )
        if tagged_total is not None and tagged_total != total:
            answer += f"按类别标签直接命中 {tagged_total} 条，其余是名称/描述中提及。"
    else:
        answer = f"资源库当前共有 {total} 条馆藏记录{condition_text}，其中有图 {with_image} 条。"
    if motif_text:
        answer += f"主要类别：{motif_text}。"
    return {
        "answer": answer,
        "citations": [],
        "statistics": {
            "total": total,
            "withImage": with_image,
            "taggedTotal": tagged_total,
            "byMotif": [{"label": motif, "count": count} for motif, count in motif_rows],
        },
    }


class RagService:
    def __init__(self) -> None:
        self._index: RagIndex | None = None
        self._signature: tuple | None = None
        self._lock = threading.Lock()
        self.llm = LLMClient()

    # ---------- 索引管理 ----------

    @staticmethod
    def _db_signature(db: Session) -> tuple:
        total, latest = db.execute(
            select(func.count(Pattern.id), func.max(Pattern.updated_at))
        ).one()
        return (int(total or 0), latest.isoformat() if latest else "")

    def index(self, db: Session) -> RagIndex:
        signature = self._db_signature(db)
        if self._index is not None and self._signature == signature:
            return self._index
        with self._lock:
            if self._index is not None and self._signature == signature:
                return self._index
            started = time.perf_counter()
            self._index = RagIndex.build(db)
            self._signature = signature
            logger.info(
                "RAG 索引重建：%s 条档案，用时 %.2fs",
                len(self._index.documents),
                time.perf_counter() - started,
            )
            return self._index

    def invalidate(self) -> None:
        with self._lock:
            self._index = None
            self._signature = None

    # ---------- 问答 ----------

    def answer(
        self,
        db: Session,
        question: str,
        history: list[dict] | None = None,
        top_k: int | None = None,
    ) -> dict:
        started = time.perf_counter()
        question = (question or "").strip()
        limit = max(1, min(int(top_k or RAG_TOP_K), 10))

        parsed = parse_query(question)
        index = self.index(db)

        stats = _statistics_answer(db, question, parsed)
        if stats is not None:
            return {
                **stats,
                "query": parsed.as_dict(),
                "meta": {
                    "documents": len(index.documents),
                    "embedding": index.info().get("embedding"),
                    "retrieval": {"mode": "statistics", "topK": 0},
                    "generator": {"provider": "statistics", "model": "database"},
                    "statistics": stats["statistics"],
                    "elapsedMs": round((time.perf_counter() - started) * 1000, 1),
                },
            }

        empty_payload = {
            "answer": "馆藏中暂未收录相关档案。可以先在纹样库上传或录入档案，再向我提问。",
            "citations": [],
            "query": parsed.as_dict(),
            "meta": {
                "documents": len(index.documents),
                "retrieval": {"recallK": RAG_RECALL_K, "rerank": "none"},
                "generator": {"provider": "none", "model": "none"},
                "elapsedMs": round((time.perf_counter() - started) * 1000, 1),
            },
        }
        if not index.documents or not question:
            return empty_payload

        retrieval = Retriever(index).retrieve(
            parsed,
            recall_k=RAG_RECALL_K,
            top_k=limit,
            rrf_k=RAG_RRF_K,
        )
        if not retrieval:
            return {**empty_payload, "query": parsed.as_dict()}

        context = compress_context(retrieval.documents, max_chars=RAG_MAX_CONTEXT_CHARS)
        scope = _scope_line(db, parsed) if _LIST_PATTERN.search(question) else None
        if scope:
            context = f"【检索范围】{scope}\n\n{context}"
        if not _is_grounded(question, retrieval):
            return {
                "answer": "这个问题不在当前资源库的检索范围内。你可以问纹样类别、朝代、载体、馆藏数量或具体器物。",
                "citations": [],
                "query": parsed.as_dict(),
                "meta": {
                    "documents": len(index.documents),
                    "embedding": index.info().get("embedding"),
                    "retrieval": {**retrieval.debug, "mode": "out-of-domain"},
                    "generator": {"provider": "out-of-domain", "model": "gate"},
                    "generatorFallback": False,
                    "elapsedMs": round((time.perf_counter() - started) * 1000, 1),
                },
            }
        text, generator = self.llm.complete(question, context, history)
        fallback = False
        if generator.get("provider") == "template" and self.llm.available:
            fallback = True
        citations = _filter_citations(text, retrieval.citations)

        return {
            "answer": text,
            "citations": citations,
            "query": parsed.as_dict(),
            "meta": {
                "documents": len(index.documents),
                "embedding": index.info().get("embedding"),
                "retrieval": {**retrieval.debug, "recallK": RAG_RECALL_K, "topK": limit},
                "generator": generator,
                "generatorFallback": fallback,
                "scope": scope,
                "elapsedMs": round((time.perf_counter() - started) * 1000, 1),
            },
        }

    def status(self, db: Session) -> dict:
        index = self.index(db)
        return {
            "documents": len(index.documents),
            **index.info(),
            "topK": RAG_TOP_K,
            "recallK": RAG_RECALL_K,
            "llm": {
                "configured": self.llm.available,
                "model": self.llm.model if self.llm.available else "template",
            },
        }


_service: RagService | None = None


def get_rag_service() -> RagService:
    global _service
    if _service is None:
        _service = RagService()
    return _service