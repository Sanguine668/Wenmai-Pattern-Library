"""多模态设计层。

把纹样类型、格式、主色，以及用户上传的产品照片一起交给视觉大模型，
让模型直接产出可渲染的原创 SVG 设计稿；随后用 resvg 渲染成位图，
再进入产品透视贴合。这样生成的是新的矢量设计，不是从固定模板里挑一个。
"""
from __future__ import annotations

import base64
import io
import json
import logging
import re

import httpx
from PIL import Image

from .config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, LLM_TIMEOUT

logger = logging.getLogger("wenmai.design")

_SYSTEM = """你是「中华纹脉」的纹样设计总监，擅长把中国传统纹样转译成现代视觉。
你会同时收到用户选择的纹样类型、输出格式、风格、主色，以及可选的产品照片。
请设计一个原创图案，而不是复刻某个馆藏。

输出严格 JSON，不要 markdown：
{"concept":"不超过80字的中文设计说明","svg":"完整的 SVG 字符串"}

SVG 规范：
- 512x512 viewBox，透明背景，只用 path/circle/ellipse/polygon/rect/line/g；
- 不使用 text、image、script、foreignObject、外链、事件属性；
- 不要画外圈、圆章、四角装饰、相框或居中圆盘；
- 做一个可平铺/满铺的纹样面，主题单元大小错落、互相穿插，至少 8 个形态不同；
- 至少有“底层色块 + 上层线描”两层，不能只画单线轮廓；
- 颜色使用用户主色，可加入同色系深浅变化。"""


def _data_url(image: Image.Image | None) -> str | None:
    if image is None:
        return None
    copy = image.convert("RGB")
    copy.thumbnail((720, 720), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    copy.save(buffer, "JPEG", quality=82, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _extract_json(text: str) -> dict | None:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return None


def _safe_svg(svg: str) -> str | None:
    if not svg or "<svg" not in svg.lower() or len(svg) > 120_000:
        return None
    lower = svg.lower()
    if any(token in lower for token in ("<script", "<foreignobject", "javascript:", " onload=", " onclick=")):
        return None
    if "href=\"http" in lower or "href='http" in lower:
        return None
    return svg


_DIRECTION_SYSTEM = """你是「中华纹脉」的视觉总监，服务对象是图像生成模型 FLUX。
你只输出严格 JSON，不要 markdown：
{"concept":"不超过80字的中文设计说明","prompt":"英文图像生成提示词"}

要求：
- prompt 描述一张原创、可平铺的中国传统纹样图，不是器物照片；
- 必须包含纹样类型、风格、主色、构图节奏、材质细节；
- 禁止出现边框、圆章、相框、文字、水印、人物；
- 如果提供了产品照片，prompt 要匹配产品材质和色彩，但图案仍是一张平面纹样；
- 如果提供了同类馆藏参考图，只学习线条节奏，不复制具体器物。"""


def create_direction(
    motif: str,
    style: str,
    size: str,
    colors: list[str],
    product_image: Image.Image | None = None,
    reference_image: Image.Image | None = None,
    reference_names: list[str] | None = None,
) -> dict | None:
    """让视觉大模型理解图/产品，并写出给 FLUX 的英文图像指令。"""
    if not LLM_API_KEY:
        return None
    color_text = "、".join(colors[:3]) or "朱砂红、浅金"
    reference_text = ""
    if reference_names:
        reference_text = "；同类馆藏参考（只参考气质）：" + "、".join(reference_names[:5])
    instruction = (
        f"纹样类型：{motif}\n输出格式：{size}\n风格：{style}\n主色：{color_text}"
        f"{reference_text}\n请写一段适合 FLUX 的英文提示词，并给出中文设计说明。"
    )
    content: list[dict] = [{"type": "text", "text": instruction}]
    reference_url = _data_url(reference_image)
    if reference_url:
        content.append({"type": "text", "text": "这是同类馆藏参考图，只参考线条节奏，不要复制。"})
        content.append({"type": "image_url", "image_url": {"url": reference_url}})
    product_url = _data_url(product_image)
    if product_url:
        content.append({"type": "text", "text": "这是用户的产品照片，请分析材质、色彩和表面，让纹样适合它。"})
        content.append({"type": "image_url", "image_url": {"url": product_url}})
    payload = {
        "model": LLM_MODEL,
        "messages": [
            {"role": "system", "content": _DIRECTION_SYSTEM},
            {"role": "user", "content": content},
        ],
        "temperature": 0.8,
        "max_tokens": 900,
    }
    try:
        with httpx.Client(timeout=max(45, LLM_TIMEOUT)) as client:
            response = client.post(
                f"{LLM_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {LLM_API_KEY}", "Content-Type": "application/json"},
                json=payload,
            )
            response.raise_for_status()
            text = response.json()["choices"][0]["message"]["content"]
        data = _extract_json(text)
        if not data or not data.get("prompt"):
            return None
        return {
            "concept": str(data.get("concept", ""))[:160],
            "prompt": str(data["prompt"])[:1800],
            "provider": "deepseek-vision-director",
            "model": LLM_MODEL,
        }
    except Exception as error:  # noqa: BLE001
        logger.warning("视觉指令生成失败：%s", error)
        return None


def create_design(
    motif: str,
    style: str,
    size: str,
    colors: list[str],
    product_image: Image.Image | None = None,
    reference_image: Image.Image | None = None,
    reference_names: list[str] | None = None,
) -> dict | None:
    if not LLM_API_KEY:
        return None
    color_text = "、".join(colors[:3]) or "朱砂红、浅金"
    reference_text = ""
    if reference_names:
        reference_text = "；可参考的同类馆藏名称（只参考气质，不复制）：" + "、".join(reference_names[:5])
    instruction = (
        f"纹样类型：{motif}\n输出格式：{size}\n风格：{style}\n主色：{color_text}"
        f"{reference_text}\n请设计一张适合该格式的原创纹样。"
    )
    content: list[dict] = [{"type": "text", "text": instruction}]
    reference_url = _data_url(reference_image)
    if reference_url:
        content.append({"type": "text", "text": "这是一张同类馆藏参考图，只参考其线条节奏和纹样组织，不要复制具体器物或构图。"})
        content.append({"type": "image_url", "image_url": {"url": reference_url}})
    image_url = _data_url(product_image)
    if image_url:
        content.append({"type": "text", "text": "这是用户的产品照片，请分析其表面、材质和可印区域，让图案适合贴合。"})
        content.append({"type": "image_url", "image_url": {"url": image_url}})
    payload = {
        "model": LLM_MODEL,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": content},
        ],
        "temperature": 0.9,
        "max_tokens": 3200,
    }
    try:
        with httpx.Client(timeout=max(45, LLM_TIMEOUT)) as client:
            response = client.post(
                f"{LLM_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {LLM_API_KEY}", "Content-Type": "application/json"},
                json=payload,
            )
            response.raise_for_status()
            text = response.json()["choices"][0]["message"]["content"]
        data = _extract_json(text)
        if not data:
            logger.warning("设计模型没有返回合法 JSON：%s", text[:200])
            return None
        svg = _safe_svg(str(data.get("svg", "")))
        if not svg:
            logger.warning("设计模型返回的 SVG 未通过安全校验")
            return None
        return {
            "concept": str(data.get("concept", ""))[:160],
            "svg": svg,
            "provider": "deepseek-multimodal",
            "model": LLM_MODEL,
            "prompt": instruction,
        }
    except Exception as error:  # noqa: BLE001
        logger.warning("多模态设计调用失败：%s", error)
        return None


def render_svg(svg: str, width: int, height: int) -> Image.Image | None:
    try:
        import resvg_py

        raw = resvg_py.svg_to_bytes(svg_string=svg, width=int(width), height=int(height))
        with Image.open(io.BytesIO(bytes(raw))) as image:
            return image.convert("RGBA").copy()
    except Exception as error:  # noqa: BLE001
        logger.warning("SVG 渲染失败：%s", error)
        return None
