"""用 Qwen 图像编辑模型把纹样真正印到产品上。

本地透视贴合只能做几何变形，无法生成褶皱、材质和光影；
产品模式改走 Qwen-Image-Edit，让模型直接输出融合后的产品效果图。
"""
from __future__ import annotations

import base64
import io
import logging

import httpx
from PIL import Image

from .config import SILICONFLOW_API_KEY, SILICONFLOW_BASE_URL

logger = logging.getLogger("wenmai.qwen_edit")
QWEN_EDIT_MODEL = "Qwen/Qwen-Image-Edit-2509"


def available() -> bool:
    return bool(SILICONFLOW_API_KEY)


def _data_url(image: Image.Image, max_side: int = 768) -> str:
    copy = image.convert("RGB")
    copy.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    copy.save(buffer, "JPEG", quality=86, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def edit_product(
    product: Image.Image,
    pattern: Image.Image,
    timeout: float = 240,
) -> Image.Image | None:
    if not available():
        return None
    prompt = (
        "保持第一张产品照片中的产品外形、背景、把手、轮廓和光影完全不变；"
        "把第二张花卉纹样自然印到产品正面的可印区域。纹样必须跟随产品表面的透视、"
        "弯曲和材质，保留布料/器物的明暗、褶皱和细颗粒；不要出现矩形贴图边界，"
        "不要改变产品形状，不要添加文字、边框或人物。输出一张真实的产品效果图。"
    )
    payload = {
        "model": QWEN_EDIT_MODEL,
        "prompt": prompt,
        "image": _data_url(product, 900),
        "image2": _data_url(pattern, 640),
        "num_inference_steps": 30,
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(
                f"{SILICONFLOW_BASE_URL}/images/generations",
                headers={
                    "Authorization": f"Bearer {SILICONFLOW_API_KEY}",
                    "Content-Type": "application/json",
                    "X-Enable-Watermark": "0",
                },
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        images = data.get("images") or []
        if not images or not images[0].get("url"):
            return None
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            image_response = client.get(images[0]["url"])
            image_response.raise_for_status()
        with Image.open(io.BytesIO(image_response.content)) as image:
            return image.convert("RGB").copy()
    except Exception as error:  # noqa: BLE001
        logger.warning("Qwen 产品编辑失败：%s", error)
        return None
