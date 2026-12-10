"""Kwai-Kolors 图像生成。

真正负责出图的是 SiliconFlow 上的 Kwai-Kolors/Kolors；
DeepSeek 只负责看图、写视觉指令，本地模型只作为接口不可用时的回退。
"""
from __future__ import annotations

import io
import logging

import httpx
from PIL import Image

from .config import (
    KOLORS_MODEL,
    KOLORS_TIMEOUT,
    SILICONFLOW_API_KEY,
    SILICONFLOW_BASE_URL,
)

logger = logging.getLogger("wenmai.kolors")

_SIZE_MAP = {
    "1:1": "1024x1024",
    "3:4": "960x1280",
    "9:16": "720x1280",
    "16:9": "1280x720",
    "4:3": "1280x960",
}


def available() -> bool:
    return bool(SILICONFLOW_API_KEY)


def generate_kolors(
    prompt: str,
    image_size: str = "1:1",
    seed: int = 0,
    steps: int | None = None,
) -> Image.Image | None:
    if not available():
        return None
    size = _SIZE_MAP.get(image_size, "1024x1024")
    payload = {
        "model": KOLORS_MODEL,
        "prompt": prompt[:2000],
        "negative_prompt": (
            "frame, border, circular seal, text, letters, watermark, logo, "
            "blurry, low quality, distorted, people, product, 3d render"
        ),
        "image_size": size,
        "num_inference_steps": int(steps or 28),
        "guidance_scale": 7.5,
        "seed": int(seed) % 9_999_999_999,
    }
    try:
        with httpx.Client(timeout=KOLORS_TIMEOUT) as client:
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
            logger.warning("Kolors 没有返回图片 URL：%s", str(data)[:300])
            return None
        with httpx.Client(timeout=KOLORS_TIMEOUT, follow_redirects=True) as client:
            image_response = client.get(images[0]["url"])
            image_response.raise_for_status()
        with Image.open(io.BytesIO(image_response.content)) as image:
            return image.convert("RGB").copy()
    except Exception as error:  # noqa: BLE001
        logger.warning("Kolors 生成失败：%s", error)
        return None
