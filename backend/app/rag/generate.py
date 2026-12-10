"""生成层：证据约束下的作答。

优先调用任意 OpenAI 兼容接口（DeepSeek / 通义 / 豆包 / OpenAI）；
未配置 API Key 或调用失败时，退化为「证据模板」作答——
答案仍然只由检索到的档案元数据组成，不会凭空生成内容。
"""

from __future__ import annotations

import logging

import httpx

from ..config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, LLM_TIMEOUT
from .index import RagDocument

logger = logging.getLogger("wenmai.rag.generate")

SYSTEM_PROMPT = """你是「中华纹脉」传统纹样资源库的馆藏问答助手。

作答规则：
1. 馆藏事实只能依据【证据】中的档案信息回答，不得编造馆藏名称、朝代、馆藏机构或编号。
2. 每条馆藏事实性结论后必须标注引用编号，例如「清代花卉纹以织锦和瓷器居多 [1][2]」。
3. 若证据不足以回答具体馆藏事实，先说明「馆藏中未直接记录」；对“某纹样是什么/有什么特点”这类概念问题，可以补充不超过 60 字的一般性背景，并明确标注「（一般知识）」，不得冒充馆藏记录。
4. 不得编造纹样名称、朝代、馆藏机构、馆藏编号或许可信息。
5. 用简体中文作答，先给结论，再列依据，控制在 220 字以内。
6. 用户问题里若含多个条件（朝代 + 载体 + 类别），逐个条件说明命中情况。
7. 【证据】只包含本次检索到的少量示例，不代表全库总数。若问题是“有哪些/列出/推荐”，不要把它说成“馆藏共这么多条”；应明确说“以下是命中的示例”，并优先引用【检索范围】中的全库总数。"""


def build_user_prompt(question: str, context: str, history: list[dict] | None = None) -> str:
    parts: list[str] = []
    if history:
        recent = history[-4:]
        dialog = "\n".join(
            f"{'用户' if item.get('role') == 'user' else '助手'}：{item.get('content', '')}"
            for item in recent
            if item.get("content")
        )
        if dialog:
            parts.append(f"【对话历史】\n{dialog}")
    parts.append(f"【证据】\n{context or '（未检索到可用档案）'}")
    parts.append(f"【问题】\n{question}")
    parts.append("请依据证据作答，并在结论后标注 [编号]。")
    return "\n\n".join(parts)


class LLMClient:
    """OpenAI 兼容的最小客户端，只依赖 httpx。"""

    def __init__(
        self,
        base_url: str = LLM_BASE_URL,
        api_key: str = LLM_API_KEY,
        model: str = LLM_MODEL,
        timeout: float = LLM_TIMEOUT,
    ):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model or "deepseek-chat"
        self.timeout = timeout

    @property
    def available(self) -> bool:
        return bool(self.base_url and self.api_key)

    def complete(self, question: str, context: str, history: list[dict] | None = None) -> tuple[str, dict]:
        if not self.available:
            return template_answer(question, context), {"provider": "template", "model": "rule-based"}

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_user_prompt(question, context, history)},
            ],
            "temperature": 0.2,
            "max_tokens": 600,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(
                    f"{self.base_url}/chat/completions", json=payload, headers=headers
                )
                response.raise_for_status()
                data = response.json()
            text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
            if not text:
                raise ValueError("模型返回空内容")
            usage = data.get("usage") or {}
            return text, {
                "provider": "llm",
                "model": self.model,
                "promptTokens": usage.get("prompt_tokens"),
                "completionTokens": usage.get("completion_tokens"),
            }
        except Exception as error:  # noqa: BLE001 - 任何失败都退回模板，接口不中断
            logger.warning("大模型调用失败（%s），改用证据模板作答。", error)
            return template_answer(question, context), {
                "provider": "template",
                "model": "rule-based",
                "error": str(error)[:200],
            }


def template_answer(question: str, context: str) -> str:
    """无大模型时的兜底：直接复述证据要点，保证「有据可查」。"""
    if not context.strip():
        return "馆藏中暂未收录与该问题相关的档案。可以换一个纹样类别、朝代或载体再问一次。"
    lines = [line for line in context.splitlines() if line.strip()]
    picked = [line for line in lines if line.startswith("[")][:4]
    if not picked:
        return "馆藏中暂未收录与该问题相关的档案。"
    head = "根据馆藏档案，检索到以下相关记录："
    return "\n".join([head, *picked, "以上信息来自档案元数据，点击下方引用可查看完整档案与来源。"])