"""FLUX 图像生成层。

DeepSeek 只负责理解产品照片和写视觉指令，真正生成纹样的是 FLUX。
这样输出不是 DeepSeek 拼出来的 SVG，而是完整的生成式纹样图片。
"""
from __future__ import annotations

import io
import logging
import urllib.parse

import httpx
from PIL import Image, ImageOps

logger = logging.getLogger("wenmai.flux")

ENDPOINT = "https://image.pollinations.ai/prompt"


def _strip_watermark(image: Image.Image) -> Image.Image:
    """FLUX 免费端点会在右下角加小标识，裁掉底部边缘，不保留水印。"""
    width, height = image.size
    if height < 80:
        return image
    crop = image.crop((0, 0, width, height - max(28, int(height * 0.075))))
    return ImageOps.fit(crop, (width, height), Image.Resampling.LANCZOS)


def generate_flux(
    prompt: str,
    width: int,
    height: int,
    seed: int,
    timeout: float = 150,
) -> Image.Image | None:
    query = urllib.parse.urlencode(
        {
            "width": max(256, min(1024, int(width))),
            "height": max(256, min(1024, int(height))),
            "seed": int(seed),
            "model": "flux",
            "nologo": "true",
            "enhance": "true",
        }
    )
    url = f"{ENDPOINT}/{urllib.parse.quote(prompt[:1200], safe='')}?{query}"
    for attempt in range(2):
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                response = client.get(url)
                response.raise_for_status()
                content_type = response.headers.get("content-type", "")
                if "image" not in content_type:
                    logger.warning("FLUX 返回非图片：%s", response.text[:160])
                    return None
                with Image.open(io.BytesIO(response.content)) as image:
                    result = image.convert("RGB")
                return _strip_watermark(result)
        except Exception as error:  # noqa: BLE001
            logger.warning("FLUX 第 %s 次生成失败：%s", attempt + 1, error)
    return None
