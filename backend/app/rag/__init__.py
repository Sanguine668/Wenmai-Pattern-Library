"""中华纹脉 · RAG 智能问答模块。

分层结构：
    normalize  查询理解（别名归一 + 实体抽取）
    bm25       稀疏关键词召回
    embeddings 稠密语义向量（BGE，可降级 TF-IDF）
    index      档案语料与索引构建
    retrieve   双路召回 + RRF 融合 + 精排 + 上下文压缩
    generate   OpenAI 兼容大模型生成（含无 Key 时的证据模板兜底）
    service    对外编排入口
"""

from .service import RagService, get_rag_service

__all__ = ["RagService", "get_rag_service"]