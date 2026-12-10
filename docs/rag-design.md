# 第三章 · RAG 智能问答模块设计说明

> 对应汇报：`大语言模型检索增强生成优化技术研究综述`
> 分支：`RAG-智能问答`　模块目录：`backend/app/rag/`

## 1. 要解决的问题

传统「关键词 + SQL LIKE」检索在纹样库上有三个硬伤，也是 RAG 论文里反复讨论的三类大模型问题在我们场景下的具体表现：

| 问题 | 在纹样库里的表现 | 本模块的应对 |
|---|---|---|
| 语义漏检 | 用户问「清朝杯子上的龙」，档案写的是「清 · 龙纹 · 瓷器」，词面不重合就查不到 | 稠密向量召回 + 别名归一 |
| 生成幻觉 | 直接让大模型回答，会编造纹样名称、朝代、馆藏号 | 只把检索到的档案作为唯一证据，强制标注引用 |
| 推理不可追溯 | 结论没有出处，无法支撑学术性检索 | 每条答案带 `[n]` 引用，可回链档案详情页 |

## 2. 代码结构

```
backend/app/rag/
├── normalize.py    查询理解：朝代别称/纹样别名/载体俗名归一 + 实体抽取
├── bm25.py         BM25 稀疏检索（jieba 分词，纯 Python 实现）
├── embeddings.py   稠密向量：BGE 为主，TF-IDF 自动降级
├── index.py        档案语料组装与索引构建（常驻内存，自动失效重建）
├── retrieve.py     双路召回 → RRF 融合 → 精排 → 上下文压缩
├── generate.py     OpenAI 兼容大模型生成 + 证据模板兜底
└── service.py      编排入口与 /api/chat 的业务逻辑
```

对应汇报里「索引 — 检索 — 生成」全流程的四个环节：

| 论文环节 | 本模块实现 |
|---|---|
| 预检索增强 | `normalize.py`：别名归一、实体抽取，把口语问题转成规范检索词 |
| 检索器增强 | `bm25.py` + `embeddings.py`：稀疏词面通道与稠密语义通道互补 |
| 检索策略增强 | `retrieve.py`：RRF 互惠等级融合两路排名，实体条件加权 |
| 检索后增强 | `retrieve.py`：Cross-Encoder 精排 + 上下文压缩，只保留要点 |
| LLM 增强 | `generate.py`：证据约束提示词，要求逐条标注引用 |

## 3. 检索链路

```
用户问题
   ↓ normalize.parse_query()      清朝的瓷器上有什么龙纹
   ↓                              → 清 / 瓷器 / 龙纹（实体）
   ├─ BM25 关键词召回（jieba 分词 + 二元字符组）
   ├─ BGE 向量召回（bge-small-zh-v1.5，512 维，L2 归一）
   ↓ RRF 融合，k=60；多条件命中的档案 ×1.25 加权
   ↓ 精排（默认启发式，开启后走 Cross-Encoder）
   ↓ 上下文压缩（每条档案压成 名称/类别/朝代/载体/要点 四行）
   ↓ LLM 依据证据作答，输出 [n] 引用
答案 + citations
```

**为什么两路都要**：`清乾隆青花夔龙纹瓶` 这类专有名词必须靠词面精确命中，BM25 保证「查得到」；而「清朝杯子上的龙」这类换个说法的问法，只能靠向量召回「理解意思」。单路都会有明显漏检。

**为什么用 RRF 而不是加权求和**：BM25 分数是无上界的累加值，余弦相似度固定在 0–1，两者量纲不可比，人为定权重缺乏依据；RRF 只使用名次，融合结果对不同检索器的分数尺度不敏感。

## 4. 接口

### POST /api/chat（需登录）

请求：

```json
{
  "question": "清代的瓷器纹样有哪些？",
  "history": [{ "role": "user", "content": "有哪些云纹？" }],
  "top_k": 6
}
```

响应：

```json
{
  "answer": "清代瓷器纹样以龙纹、花卉纹为主 [1][2]……",
  "citations": [
    {
      "index": 1,
      "pattern_id": "met-123",
      "title": "青花云龙纹瓶",
      "motif_type": "龙纹",
      "dynasty": "清",
      "carrier": "瓷器",
      "source": "大都会艺术博物馆",
      "source_url": "https://www.metmuseum.org/...",
      "image": "/api/images/42",
      "snippet": "名称：青花云龙纹瓶 类别：龙纹｜朝代：清｜载体：瓷器……"
    }
  ],
  "query": {
    "raw": "清代的瓷器纹样有哪些？",
    "normalized": "清的瓷器纹样有哪些？",
    "entities": { "dynasty": ["清"], "carrier": ["瓷器"] }
  },
  "meta": {
    "documents": 55,
    "embedding": "bge:BAAI/bge-small-zh-v1.5",
    "retrieval": { "keywordHits": 9, "denseHits": 14, "rerank": "heuristic-overlap", "topK": 6 },
    "generator": { "provider": "llm", "model": "deepseek-chat" },
    "elapsedMs": 812.4
  }
}
```

### 其他接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/chat/status` | 返回索引档案数、向量后端、生成模型配置，用于排查与答辩演示 |
| POST | `/api/chat/reindex` | 管理员手动重建索引（批量导入档案后使用） |

## 5. 配置项

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `WENMAI_RAG_EMBED_BACKEND` | `auto` | `auto` / `bge` / `tfidf`，`auto` 优先 BGE，失败自动降级 |
| `WENMAI_RAG_EMBED_MODEL` | `BAAI/bge-small-zh-v1.5` | 向量模型 |
| `WENMAI_RAG_ENABLE_RERANK` | `0` | 设为 `1` 启用 Cross-Encoder 精排（需另下模型） |
| `WENMAI_RAG_RERANK_MODEL` | `BAAI/bge-reranker-base` | 精排模型 |
| `WENMAI_RAG_TOP_K` | `6` | 返回的引用条数 |
| `WENMAI_RAG_RECALL_K` | `20` | 单路召回候选数 |
| `WENMAI_RAG_RRF_K` | `60` | RRF 平滑常数 |
| `WENMAI_LLM_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容接口地址 |
| `WENMAI_LLM_API_KEY` | 空 | 未配置时走证据模板作答 |
| `WENMAI_LLM_MODEL` | `deepseek-chat` | 生成模型名 |
| `WENMAI_LLM_TIMEOUT` | `30` | 生成超时（秒） |

## 6. 降级与容错

课程演示环境网络与算力都不稳定，所以每个环节都设计了一条退路，任何单点失败都不会让接口 500：

| 环节 | 正常路径 | 降级路径 |
|---|---|---|
| 向量检索 | BGE 语义向量 | `sentence-transformers` 不可用 → TF-IDF 向量（效果弱，能跑通） |
| 精排 | Cross-Encoder | 未开启或加载失败 → 启发式精排（RRF 名次 + 查询词覆盖率） |
| 生成 | 大模型 API | 无 Key / 超时 / 报错 → 证据模板作答，仍只复述档案元数据 |
| 结构化过滤 | 按实体过滤 | 过滤后为空 → 自动放开过滤，退回全库召回 |

## 7. 与汇报内容的对应关系

- **论文背景三类问题** → 见第 1 节表格，每个问题都能在代码里找到对应实现
- **传统方法（BM25 / RRF）** → `bm25.py`、`retrieve.rrf_fuse()`
- **深度神经网络方法（BGE / Cross-Encoder）** → `embeddings.py`、`retrieve._load_reranker()`
- **大模型方法（查询改写 / 生成增强）** → `normalize.parse_query()`、`generate.SYSTEM_PROMPT`
- **系统接入（`/api/chat` + citations）** → `main.py` 三个路由 + `frontend/src/components/DigitalHuman.vue`

## 8. 后续演进

| 阶段 | 内容 | 现状 |
|---|---|---|
| 近期 | 别名归一、实体归一、结果过滤、引用回链 | 已完成 |
| 中期 | BGE 语义召回 + RRF 融合 + 精排 | 已完成（精排需开环境变量） |
| 远期 | 纹样关系图谱、自适应多轮检索、Agentic RAG | 未实现，论文综述已覆盖 |

数据量到万级以后，`index.py` 里的内存矩阵应换成本地向量库（FAISS / Chroma）或 MySQL 8 的向量检索能力，当前 55~1300 条的规模用内存矩阵足够。

## 9. 本地验证

```powershell
cd backend
.venv\Scripts\activate
pip install -r requirements.txt
# 可选：启用 BGE 语义向量（约 2GB 依赖 + 100MB 模型）
pip install -r requirements-rag.txt
uvicorn app.main:app --reload --port 8000
```

打开 `http://127.0.0.1:8000/docs`，登录后在 `POST /api/chat` 里试：

```json
{ "question": "有哪些清代的云纹？" }
```

本次开发已通过的用例见 `backend/tests/test_chat.py`，覆盖：未登录拦截、引用字段完整性、别名归一、失效档案过滤、管理员重建索引。