"""稠密语义向量：BGE 为主，sklearn TF-IDF 为降级方案。

BGE（BAAI/bge-small-zh-v1.5）需要 sentence-transformers + torch，
首次使用会下载约 100MB 模型。若环境里装不上或下载失败，自动退回
TF-IDF 向量，保证接口始终可用——检索质量下降，但不会 500。
"""

from __future__ import annotations

import logging

import numpy as np

from ..config import RAG_EMBED_BACKEND, RAG_EMBED_MODEL
from .bm25 import tokenize

logger = logging.getLogger("wenmai.rag.embeddings")
_logged_fallback = False


class BaseEmbedder:
    name = "base"

    def fit(self, corpus: list[str]) -> None:  # noqa: D401 - 语义化空实现
        return None

    def encode(self, texts: list[str]) -> np.ndarray:
        raise NotImplementedError


class BgeEmbedder(BaseEmbedder):
    """BAAI BGE 中文向量模型，输出已 L2 归一化，点积即余弦相似度。"""

    def __init__(self, model_name: str = RAG_EMBED_MODEL):
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(model_name)
        self.name = f"bge:{model_name}"
        # sentence-transformers 6.x 改了方法名，这里兼容新旧两版
        dimension = getattr(self._model, "get_embedding_dimension", None) or getattr(
            self._model, "get_sentence_embedding_dimension", None
        )
        self.dim = (dimension() if dimension else 0) or 0

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, max(self.dim, 1)), dtype="float32")
        vectors = self._model.encode(
            list(texts),
            batch_size=32,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype="float32")


class TfidfEmbedder(BaseEmbedder):
    """TF-IDF 向量，无需下载模型，作为 BGE 不可用时的兜底。"""

    name = "tfidf"

    def __init__(self):
        from sklearn.feature_extraction.text import TfidfVectorizer

        self._vectorizer = TfidfVectorizer(
            analyzer=lambda text: tokenize(text) or [""],
            sublinear_tf=True,
            min_df=1,
            norm="l2",
        )
        self.dim = 0
        self._fitted = False

    def fit(self, corpus: list[str]) -> None:
        self._vectorizer.fit(corpus or [""])
        self.dim = len(self._vectorizer.get_feature_names_out())
        self._fitted = True

    def encode(self, texts: list[str]) -> np.ndarray:
        if not self._fitted:
            self.fit(texts)
        if not texts:
            return np.zeros((0, max(self.dim, 1)), dtype="float32")
        matrix = self._vectorizer.transform(texts)
        return np.asarray(matrix.toarray(), dtype="float32")


def build_embedder(corpus: list[str]) -> BaseEmbedder:
    """按配置选择向量后端，失败时降级并只提示一次。"""
    global _logged_fallback
    backend = (RAG_EMBED_BACKEND or "auto").lower()

    if backend in {"auto", "bge"}:
        try:
            embedder = BgeEmbedder()
            embedder.encode(corpus[:1])  # 预热，尽早暴露下载或显存问题
            return embedder
        except Exception as error:  # noqa: BLE001 - 任何加载失败都退回 TF-IDF
            if not _logged_fallback:
                logger.warning(
                    "BGE 向量后端不可用（%s），已降级为 TF-IDF。"
                    "安装 sentence-transformers 后可恢复语义检索。",
                    error,
                )
                _logged_fallback = True

    embedder = TfidfEmbedder()
    embedder.fit(corpus)
    return embedder