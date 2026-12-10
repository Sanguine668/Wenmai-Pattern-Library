"""档案语料与索引构建。

把关系库里的纹样档案拼成可检索文档，同时建立：
    - BM25 关键词索引
    - 稠密向量矩阵（BGE / TF-IDF）
索引常驻内存，进程内单例复用；档案增删改后调用 invalidate() 重建。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import Pattern
from ..serializers import SOURCE_MAP
from .bm25 import BM25, register_words, tokenize
from .embeddings import BaseEmbedder, build_embedder
from .knowledge import MOTIF_KNOWLEDGE

logger = logging.getLogger("wenmai.rag.index")

_BATCH = 64


@dataclass
class RagDocument:
    pattern_id: str
    title: str
    text: str
    motif_type: str
    dynasty: str
    carrier: str
    source: str
    source_url: str
    image: str | None
    updated_at: str
    search_text: str = ""

    def snippet(self, max_chars: int = 160) -> str:
        body = (self.text or "").strip()
        if len(body) <= max_chars:
            return body
        return body[:max_chars].rstrip() + "…"

    def to_public(self, index: int) -> dict:
        return {
            "index": index,
            "pattern_id": self.pattern_id,
            "title": self.title,
            "motif_type": self.motif_type,
            "dynasty": self.dynasty,
            "carrier": self.carrier,
            "source": self.source,
            "source_url": self.source_url,
            "image": self.image,
            "snippet": self.snippet(),
        }


def _primary_image(pattern: Pattern) -> str | None:
    images = list(pattern.images or [])
    if not images:
        return None
    primary = next((item for item in images if item.is_primary), None) or images[0]
    if primary.external_url:
        return primary.external_url
    return f"/api/images/{primary.id}"


def _document_text(pattern: Pattern, tag_names: list[str]) -> str:
    parts = [
        pattern.name or "",
        pattern.original_title or "",
        pattern.motif_type or "",
        pattern.secondary or "",
        pattern.dynasty or "",
        pattern.carrier or "",
        SOURCE_MAP.get(pattern.source, pattern.source) or "",
        pattern.description or "",
        pattern.notes or "",
        " ".join(tag_names),
    ]
    return " ".join(part for part in parts if part).strip()


def load_documents(db: Session) -> list[RagDocument]:
    """读取全部馆藏档案，让 RAG 能引用整个资源库而不仅是 confirmed 子集。"""
    rows = db.scalars(
        select(Pattern)
        .options(selectinload(Pattern.images), selectinload(Pattern.tags))
        .order_by(Pattern.updated_at.desc())
    ).all()

    documents: list[RagDocument] = []
    for pattern in rows:
        tag_names = [tag.name for tag in pattern.tags]
        documents.append(
            RagDocument(
                pattern_id=pattern.id,
                title=pattern.name,
                text=_document_text(pattern, tag_names),
                motif_type=pattern.motif_type or "",
                dynasty=pattern.dynasty or "",
                carrier=pattern.carrier or "",
                source=SOURCE_MAP.get(pattern.source, pattern.source),
                source_url=pattern.source_url or "",
                image=_primary_image(pattern),
                updated_at=pattern.updated_at.isoformat() if pattern.updated_at else "",
            )
        )
    for motif, text in MOTIF_KNOWLEDGE:
        documents.append(
            RagDocument(
                pattern_id=f"knowledge:{motif}",
                title=f"纹样知识 · {motif}",
                text=text,
                motif_type=motif,
                dynasty="",
                carrier="",
                source="基础知识条目",
                source_url="",
                image=None,
                updated_at="",
            )
        )
    return documents


class RagIndex:
    """内存索引：BM25 + 向量矩阵。"""

    def __init__(
        self,
        documents: list[RagDocument],
        bm25: BM25 | None,
        embedder: BaseEmbedder | None,
        matrix: np.ndarray | None,
    ):
        self.documents = documents
        self.bm25 = bm25
        self.embedder = embedder
        self.matrix = matrix

    @classmethod
    def build(cls, db: Session) -> "RagIndex":
        documents = load_documents(db)
        if not documents:
            return cls([], None, None, None)

        register_words(
            {doc.motif_type for doc in documents}
            | {doc.dynasty for doc in documents}
            | {doc.carrier for doc in documents}
            | {doc.title for doc in documents}
        )

        corpus_tokens = [tokenize(doc.text) for doc in documents]
        bm25 = BM25(corpus_tokens)

        embedder = build_embedder([doc.text for doc in documents])
        vectors: list[np.ndarray] = []
        for start in range(0, len(documents), _BATCH):
            chunk = [doc.text for doc in documents[start : start + _BATCH]]
            vectors.append(embedder.encode(chunk))
        matrix = np.vstack(vectors) if vectors else None

        logger.info(
            "RAG 索引构建完成：%s 条档案，向量后端 %s",
            len(documents),
            getattr(embedder, "name", "unknown"),
        )
        return cls(documents, bm25, embedder, matrix)

    # ---------- 召回 ----------

    def keyword_scores(self, query: str) -> np.ndarray:
        if self.bm25 is None:
            return np.zeros(0, dtype="float32")
        tokens = tokenize(query, for_query=True)
        return np.asarray(self.bm25.scores(tokens), dtype="float32")

    def dense_scores(self, query: str) -> np.ndarray:
        if self.embedder is None or self.matrix is None or not len(self.documents):
            return np.zeros(0, dtype="float32")
        vector = self.embedder.encode([query])
        if vector.size == 0 or vector.shape[1] != self.matrix.shape[1]:
            return np.zeros(len(self.documents), dtype="float32")
        return np.asarray(self.matrix @ vector[0], dtype="float32")

    def info(self) -> dict:
        return {
            "documents": len(self.documents),
            "embedding": getattr(self.embedder, "name", "none"),
            "embeddingDim": int(self.matrix.shape[1]) if self.matrix is not None else 0,
        }