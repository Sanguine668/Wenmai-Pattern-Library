"""轻量纹样生成管线。

生成策略参考《Efficient Diffusion Models: A Survey》中的三条工程思路：
1. 潜空间式低分辨率构图 + 逐级细化；
2. ControlNet 式结构条件（中心 / 二方连续 / 四方连续）；
3. 预览少步、成品多步，并在生成后做结构自检与有限重试。

当前实现使用 Pillow 的程序化绘制，不依赖 GPU / 外部模型；接口形态可无缝替换为
Stable Diffusion + ControlNet 服务。
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageStat
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .config import (
    DEMO_USERNAME,
    GENERATION_DIR,
    PATTERN_UPLOAD_DIR,
    PRODUCT_DIR,
    PROJECT_ROOT,
)
from .database import SessionLocal
from .design import create_direction
from .diffusion import (
    active_model,
    build_prompt as build_diffusion_prompt,
    generate_variant,
    model_available,
    release_pipeline,
)
from .kolors import available as kolors_available, generate_kolors
from .qwen_edit import available as qwen_available, edit_product
from .models import GenerationTask, Pattern, PatternTile

CROP_DIR = PROJECT_ROOT / "data" / "pattern_crops"

SIZES = {
    "basic": {"1:1": (1400, 1400), "3:4": (1200, 1600), "9:16": (1080, 1920)},
    "wallpaper": {"9:16": (1080, 1920), "16:9": (1920, 1080), "4:3": (1600, 1200)},
    "product": {"1:1": (1400, 1400), "3:4": (1200, 1600)},
}
MODE_LABELS = {"basic": "基础纹样", "wallpaper": "AI 壁纸", "product": "产品应用"}
MOTIF_KINDS = {
    "龙纹": "dragon",
    "凤纹": "phoenix",
    "花卉纹": "flower",
    "缠枝/卷草纹": "scroll",
    "云纹": "cloud",
    "几何纹": "geometry",
    "文字纹": "inscription",
    "人物纹": "figure",
    "其他": "wave",
}
CARRIER_PRIORITY = {
    "织锦": 0,
    "织绣": 1,
    "壁画": 2,
    "绢本": 3,
    "纸本": 3,
    "漆器": 4,
    "陶瓷": 5,
    "瓷器": 5,
    "其他": 8,
}
COLOR_POOL = ["#9E4B3B", "#C9A85C", "#2E4A4A", "#7E8C6B", "#E8EDEC", "#8C6239"]


def choose_composition(mode: str, motif: str, quality: str) -> str:
    if mode == "product":
        return "grid" if motif in {"几何纹", "文字纹"} else "center"
    if motif in {"几何纹", "文字纹"}:
        return "grid" if mode == "wallpaper" else "stripe"
    if motif in {"缠枝/卷草纹"}:
        return "stripe"
    return "center"


def build_prompt(payload, pattern: Pattern | None) -> tuple[str, dict]:
    composition = choose_composition(payload.mode, payload.motif, payload.quality)
    colors = payload.colors or (pattern.colors_json or [])
    color_text = "、".join(colors[:3]) if colors else "朱砂、浅金"
    composition_text = {"center": "中心对称", "stripe": "二方连续", "grid": "四方连续"}[composition]
    reference = ""
    if pattern is not None:
        reference = f"；参考馆藏《{pattern.name}》的纹样局部（{pattern.dynasty}·{pattern.carrier}）"
    if payload.product_asset:
        reference += "；贴合到用户上传的产品照片"
    if payload.pattern_asset:
        reference += "；参考用户上传并裁切的纹样素材"
    prompt = (
        f"{payload.motif}纹样，{payload.style}风格，{MODE_LABELS[payload.mode]}，"
        f"{composition_text}构图，主色 {color_text}{reference}"
    )
    params = {
        "mode": payload.mode,
        "motif": payload.motif,
        "style": payload.style,
        "size": payload.size,
        "quality": payload.quality,
        "colors": colors,
        "composition": composition,
        "control": f"structure:{composition}",
        "steps": 6 if payload.quality == "preview" else 28,
        "referenceId": pattern.id if pattern else None,
        "referenceName": pattern.name if pattern else None,
        "productAsset": getattr(payload, "product_asset", None),
        "productCorners": getattr(payload, "product_corners", None),
        "patternAsset": getattr(payload, "pattern_asset", None),
    }
    return prompt, params


def _hex(value: str) -> tuple[int, int, int]:
    value = (value or "#9E4B3B").lstrip("#")
    if len(value) != 6:
        value = "9E4B3B"
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def _mix(a, b, t: float):
    return tuple(round(a[i] * (1 - t) + b[i] * t) for i in range(3))


def _shade(color, amount: float):
    if amount >= 0:
        return _mix(color, (255, 255, 255), amount)
    return _mix(color, (0, 0, 0), -amount)


def _luma(color) -> float:
    return 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]


def _palette(payload, pattern: Pattern | None) -> dict:
    values = payload.colors[:]
    if not values and pattern and pattern.colors_json:
        values = [
            item.get("hex")
            for item in pattern.colors_json
            if isinstance(item, dict) and item.get("hex")
        ][:3]
    if len(values) < 2:
        values.extend(COLOR_POOL[: 3 - len(values)])
    colors = [_hex(value) for value in values[:3]]
    colors.sort(key=_luma)
    dark, mid, light = colors[0], colors[1] if len(colors) > 1 else colors[0], colors[-1]
    ink = _shade(dark, -0.36)
    paper = _mix(light, (248, 245, 236), 0.72)
    return {
        "dark": dark,
        "mid": mid,
        "light": light,
        "ink": ink,
        "paper": paper,
        "accent": _mix(mid, (255, 255, 255), 0.18),
        "muted": _mix(paper, dark, 0.38),
    }


def _rng_for(payload, seed: int | None):
    source = f"{payload.mode}|{payload.motif}|{payload.style}|{payload.size}|{seed}"
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    return random.Random(int(digest[:16], 16))


def extract_pattern_crop(path: Path, max_size: int = 1100) -> Image.Image:
    """从馆藏整器照中找出纹理最密、前景最完整的方形区域。

    先用色彩饱和度 / 与背景色的距离排除白底和背景，再在候选窗口里同时
    考虑边缘密度、前景占比和画面中心偏置；比单纯中心裁切更接近真实纹样局部。
    """
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    width, height = image.size
    if width < 64 or height < 64:
        return image.copy()
    small = image.copy()
    small.thumbnail((360, 360), Image.Resampling.LANCZOS)
    sw, sh = small.size
    arr = np.asarray(small, dtype=np.float32)
    edge = np.asarray(small.convert("L").filter(ImageFilter.FIND_EDGES), dtype=np.float32)
    # 以边框像素估计背景色；白底、灰底和展柜背景都会被排除
    border = np.concatenate(
        [arr[:6].reshape(-1, 3), arr[-6:].reshape(-1, 3), arr[:, :6].reshape(-1, 3), arr[:, -6:].reshape(-1, 3)],
        axis=0,
    )
    background = np.median(border, axis=0)
    distance = np.sqrt(((arr - background) ** 2).sum(axis=2))
    saturation = arr.max(axis=2) - arr.min(axis=2)
    brightness = arr.mean(axis=2)
    # 有颜色或明显偏离背景的像素视为前景；接近纯白且低饱和的像素排除
    foreground = ((saturation > 26) | (distance > 42)) & ~((brightness > 238) & (saturation < 14))
    # 对过于细碎的边缘做一点膨胀，保证纹样纤维不会被切断
    mask_img = Image.fromarray((foreground * 255).astype("uint8"), "L").filter(ImageFilter.MaxFilter(3))
    foreground = np.asarray(mask_img, dtype=np.float32) / 255.0
    integral_fg = np.pad(foreground, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    integral_edge = np.pad(edge, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    best_score = -1.0
    best_box = None
    for ratio in (0.44, 0.34, 0.26):
        window = max(28, int(min(sw, sh) * ratio))
        if window >= sw or window >= sh:
            continue
        step = max(6, window // 7)
        for y in range(0, sh - window + 1, step):
            for x in range(0, sw - window + 1, step):
                fg_sum = (
                    integral_fg[y + window, x + window]
                    - integral_fg[y, x + window]
                    - integral_fg[y + window, x]
                    + integral_fg[y, x]
                )
                edge_sum = (
                    integral_edge[y + window, x + window]
                    - integral_edge[y, x + window]
                    - integral_edge[y + window, x]
                    + integral_edge[y, x]
                )
                fg_ratio = fg_sum / (window * window)
                if fg_ratio < 0.62:
                    continue
                edge_mean = edge_sum / (window * window)
                center_bias = 1 - (
                    abs((x + window / 2) / sw - 0.5) + abs((y + window / 2) / sh - 0.5)
                ) * 0.12
                # 前景占比权重更高，避免把白色间隙、展柜背景裁进来
                score = (edge_mean * 1.1 + fg_ratio * 10) * (fg_ratio**2) * center_bias
                if score > best_score:
                    best_score = score
                    best_box = (x, y, x + window, y + window)
    if best_box is None:
        # 极端情况下退回中心裁切
        side = int(min(sw, sh) * 0.52)
        best_box = ((sw - side) // 2, (sh - side) // 2, (sw + side) // 2, (sh + side) // 2)
    scale = min(width / sw, height / sh)
    crop_box = tuple(round(value * scale) for value in best_box)
    crop = image.crop(crop_box)
    side = min(crop.size)
    left = (crop.width - side) // 2
    top = (crop.height - side) // 2
    crop = crop.crop((left, top, left + side, top + side))
    crop.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    return crop


def _stylize_crop(crop: Image.Image, palette, size: int) -> Image.Image:
    gray = ImageOps.autocontrast(ImageOps.grayscale(crop), cutoff=1)
    stylized = ImageOps.colorize(
        gray,
        black=palette["ink"],
        mid=palette["mid"],
        white=palette["paper"],
        midpoint=118,
    ).resize((size, size), Image.Resampling.LANCZOS)
    # 保留一点原图纹理，避免完全变成平涂
    texture = crop.convert("RGB").resize((size, size), Image.Resampling.LANCZOS)
    return Image.blend(stylized, texture, 0.16)


def _crop_tile(
    crop: Image.Image,
    width: int,
    height: int,
    palette,
    quality: str,
    columns: int = 3,
    mirror: bool = True,
) -> Image.Image:
    cell = max(96, int(width / columns))
    tile = _stylize_crop(crop, palette, cell)
    canvas = Image.new("RGB", (width, height), palette["paper"])
    cols = math.ceil(width / cell) + 1
    rows = math.ceil(height / cell) + 1
    for row in range(rows):
        for col in range(cols):
            piece = tile
            if mirror and (row + col) % 2:
                piece = ImageOps.mirror(piece)
            if mirror and (row + col) % 3 == 0:
                piece = ImageOps.flip(piece)
            canvas.paste(piece, (col * cell, row * cell))
    if quality == "fine":
        canvas = canvas.filter(ImageFilter.UnsharpMask(radius=1.2, percent=45, threshold=3))
    return canvas


def _render_reference_basic(
    width: int,
    height: int,
    palette,
    crop: Image.Image,
    quality: str,
):
    scale = 2 if quality == "fine" else 1
    canvas = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0))
    W, H = canvas.size
    card = _stylize_crop(crop, palette, int(min(W, H) * 0.58)).convert("RGBA")
    mask = Image.new("L", card.size, 0)
    ImageDraw.Draw(mask).ellipse([4, 4, card.width - 4, card.height - 4], fill=255)
    card.putalpha(mask)
    center = (W // 2, H // 2)
    canvas.alpha_composite(card, (center[0] - card.width // 2, center[1] - card.height // 2))
    draw = _draw(canvas)
    ring = min(W, H) * 0.34
    draw.ellipse(
        [center[0] - ring, center[1] - ring, center[0] + ring, center[1] + ring],
        outline=palette["ink"] + (220,),
        width=max(2, min(W, H) * 0.006),
    )
    draw.ellipse(
        [center[0] - ring * 1.1, center[1] - ring * 1.1, center[0] + ring * 1.1, center[1] + ring * 1.1],
        outline=palette["accent"] + (180,),
        width=max(1, min(W, H) * 0.003),
    )
    corner = _stylize_crop(crop, palette, int(min(W, H) * 0.16)).convert("RGBA")
    corner_mask = Image.new("L", corner.size, 0)
    ImageDraw.Draw(corner_mask).rounded_rectangle(
        [2, 2, corner.width - 2, corner.height - 2],
        radius=int(corner.width * 0.12),
        fill=255,
    )
    corner.putalpha(corner_mask)
    for x, y in ((W * 0.1, H * 0.1), (W * 0.9, H * 0.1), (W * 0.1, H * 0.9), (W * 0.9, H * 0.9)):
        canvas.alpha_composite(corner, (int(x - corner.width / 2), int(y - corner.height / 2)))
    draw.rectangle(
        [W * 0.045, H * 0.045, W * 0.955, H * 0.955],
        outline=palette["ink"] + (170,),
        width=max(2, min(W, H) * 0.005),
    )
    return canvas.resize((width, height), Image.Resampling.LANCZOS)


def _homography_to_texture(quad, texture_size):
    """求产品画布像素 -> 纹样纹理像素的透视变换系数。"""
    tw, th = texture_size
    target = [(0, 0), (tw, 0), (tw, th), (0, th)]
    matrix = []
    values = []
    for (x, y), (u, v) in zip(quad, target):
        matrix.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        values.append(u)
        matrix.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        values.append(v)
    solved = np.linalg.solve(np.asarray(matrix, dtype=np.float64), np.asarray(values, dtype=np.float64))
    return tuple(float(value) for value in solved)


def _render_product_upload(
    product: Image.Image,
    crop: Image.Image,
    palette,
    corners: list[list[float]],
    quality: str,
) -> Image.Image:
    """把馆藏纹样按用户框出的四角透视贴到上传产品上。

    使用单应性变换把纹样纹理映射到产品平面，再用产品自身的明度做乘法叠色，
    保留布料褶皱、器皿阴影和拍摄光感；不是简单把一张方形图贴在照片上。
    """
    product = product.convert("RGB")
    max_side = 1500
    if max(product.size) > max_side:
        ratio = max_side / max(product.size)
        product = product.resize(
            (max(1, int(product.width * ratio)), max(1, int(product.height * ratio))),
            Image.Resampling.LANCZOS,
        )
    W, H = product.size
    # 角点顺序：左上、右上、右下、左下
    points = [(float(x) * W, float(y) * H) for x, y in corners]
    # 保证四边形有正面积；异常时退回画面内接矩形
    area = 0.0
    for index in range(4):
        x1, y1 = points[index]
        x2, y2 = points[(index + 1) % 4]
        area += x1 * y2 - x2 * y1
    if abs(area) < W * H * 0.01:
        points = [(W * 0.16, H * 0.2), (W * 0.84, H * 0.2), (W * 0.84, H * 0.78), (W * 0.16, H * 0.78)]
    texture_size = (max(640, min(1400, int(max(W, H) * 0.9))),) * 2
    texture = _stylize_crop(crop, palette, texture_size[0])
    try:
        coeffs = _homography_to_texture(points, texture_size)
        warped = texture.transform(
            (W, H),
            Image.Transform.PERSPECTIVE,
            coeffs,
            resample=Image.Resampling.BICUBIC,
        )
    except (np.linalg.LinAlgError, ValueError):
        warped = ImageOps.fit(texture, (W, H), Image.Resampling.LANCZOS)
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).polygon([(round(x), round(y)) for x, y in points], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(max(2, min(W, H) * 0.008)))
    # 用产品自身的明度塑造纹样，但不要把颜色压死；再叠加布料/器物高频细节
    shade = ImageOps.autocontrast(product.convert("L"), cutoff=1)
    shade_rgb = Image.merge("RGB", (shade, shade, shade))
    shaded = ImageChops.multiply(warped, shade_rgb)
    tinted = Image.blend(warped, shaded, 0.42)
    detail = ImageChops.subtract(product, product.filter(ImageFilter.GaussianBlur(3)))
    detail = ImageChops.add(detail, Image.new("RGB", (W, H), (128, 128, 128)))
    tinted = ImageChops.soft_light(tinted, detail)
    tinted = Image.blend(tinted, product, 0.06)
    if quality == "fine":
        tinted = tinted.filter(ImageFilter.UnsharpMask(radius=1, percent=35, threshold=3))
    composite = Image.composite(tinted, product, mask)
    # 非常淡的边缘阴影，让纹样落在产品表面而不是浮在上面
    shadow = mask.filter(ImageFilter.GaussianBlur(max(3, min(W, H) * 0.012)))
    shadow_layer = Image.new("RGBA", (W, H), (30, 28, 24, 0))
    shadow_layer.putalpha(shadow.point(lambda value: int(value * 0.16)))
    composite = Image.alpha_composite(composite.convert("RGBA"), shadow_layer)
    edge = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(edge).polygon(
        [(round(x), round(y)) for x, y in points],
        outline=palette["ink"] + (35,),
        width=max(1, int(min(W, H) * 0.002)),
    )
    return Image.alpha_composite(composite, edge).convert("RGB")


def _render_reference_wallpaper(
    width: int,
    height: int,
    palette,
    crop: Image.Image,
    quality: str,
):
    # 壁纸分辨率高，超采样会把内存峰值翻倍；这里固定 1x，靠原图细节补足
    scale = 1
    base = _background(width * scale, height * scale, palette, "wallpaper", 0)
    texture = _stylize_crop(crop, palette, max(width, height) * scale)
    texture = ImageOps.fit(texture, base.size, Image.Resampling.LANCZOS)
    base = Image.blend(base.convert("RGB"), texture, 0.12).convert("RGBA")
    W, H = base.size
    medallion = _stylize_crop(crop, palette, int(min(W, H) * 0.48)).convert("RGBA")
    mask = Image.new("L", medallion.size, 0)
    ImageDraw.Draw(mask).ellipse([4, 4, medallion.width - 4, medallion.height - 4], fill=255)
    medallion.putalpha(mask)
    base.alpha_composite(medallion, ((W - medallion.width) // 2, int(H * 0.44 - medallion.height / 2)))
    draw = _draw(base)
    cx, cy = W / 2, H * 0.44
    ring = min(W, H) * 0.29
    draw.ellipse([cx - ring, cy - ring, cx + ring, cy + ring], outline=palette["ink"] + (190,), width=max(2, min(W, H) * 0.005))
    # 围绕主纹样布置较小的馆藏局部圆章，避免大面积平铺带来的机械重复
    small = _stylize_crop(crop, palette, int(min(W, H) * 0.13)).convert("RGBA")
    small_mask = Image.new("L", small.size, 0)
    ImageDraw.Draw(small_mask).ellipse([3, 3, small.width - 3, small.height - 3], fill=255)
    small.putalpha(small_mask)
    for index in range(8):
        angle = index * math.pi / 4 + math.pi / 8
        px = cx + math.cos(angle) * min(W, H) * 0.4
        py = cy + math.sin(angle) * min(W, H) * 0.4
        base.alpha_composite(small, (int(px - small.width / 2), int(py - small.height / 2)))
    draw.rectangle([W * 0.035, H * 0.02, W * 0.965, H * 0.98], outline=palette["ink"] + (140,), width=max(2, min(W, H) * 0.004))
    draw.line([(W * 0.07, H * 0.06), (W * 0.93, H * 0.06)], fill=palette["accent"] + (200,), width=max(2, min(W, H) * 0.006))
    draw.line([(W * 0.07, H * 0.94), (W * 0.93, H * 0.94)], fill=palette["accent"] + (200,), width=max(2, min(W, H) * 0.006))
    return base.resize((width, height), Image.Resampling.LANCZOS)


def _render_reference_product(
    width: int,
    height: int,
    palette,
    crop: Image.Image,
    quality: str,
):
    scale = 2 if quality == "fine" else 1
    base = _background(width * scale, height * scale, palette, "product", 0)
    W, H = base.size
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    sd = _draw(shadow)
    sd.ellipse([W * 0.16, H * 0.67, W * 0.84, H * 0.88], fill=(30, 28, 24, 80))
    shadow = shadow.filter(ImageFilter.GaussianBlur(W * 0.025))
    base.alpha_composite(shadow)
    pattern_size = int(min(W, H) * 0.68)
    field = _stylize_crop(crop, palette, pattern_size).convert("RGBA")
    mask = Image.new("L", field.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([8, 8, field.width - 8, field.height - 8], radius=int(pattern_size * 0.025), fill=255)
    field.putalpha(mask)
    field = field.rotate(-7, expand=True, resample=Image.Resampling.BICUBIC)
    x = int((W - field.width) / 2)
    y = int((H - field.height) / 2 - H * 0.035)
    base.alpha_composite(field, (x, y))
    draw = _draw(base)
    for index in range(18):
        tx = x + field.width * (0.08 + index * 0.05)
        draw.line([(tx, y + field.height * 0.97), (tx + W * 0.004, y + field.height * 1.025)], fill=palette["accent"] + (210,), width=max(1, W * 0.003))
    draw.rounded_rectangle(
        [x + 8, y + 8, x + field.width - 8, y + field.height - 8],
        radius=int(pattern_size * 0.025),
        outline=palette["ink"] + (180,),
        width=max(2, W * 0.004),
    )
    return base.resize((width, height), Image.Resampling.LANCZOS)



class _SafeDraw:
    def __init__(self, target):
        self._target = target

    def __getattr__(self, name):
        method = getattr(self._target, name)

        def wrapped(*args, **kwargs):
            if "width" in kwargs:
                kwargs["width"] = max(1, int(round(float(kwargs["width"]))))
            if "radius" in kwargs:
                kwargs["radius"] = max(1, int(round(float(kwargs["radius"]))))
            return method(*args, **kwargs)

        return wrapped


def _draw(image):
    return _SafeDraw(ImageDraw.Draw(image))


def _rotate(x, y, cx, cy, angle):
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    return (cx + (x - cx) * cos_a - (y - cy) * sin_a, cy + (x - cx) * sin_a + (y - cy) * cos_a)


def _bezier(p0, p1, p2, p3, count=14):
    points = []
    for index in range(count + 1):
        t = index / count
        mt = 1 - t
        points.append(
            (
                mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0],
                mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1],
            )
        )
    return points


def _petal(cx, cy, angle, length, width, base=0.12):
    start = (cx + math.cos(angle) * length * base, cy + math.sin(angle) * length * base)
    tip = (cx + math.cos(angle) * length, cy + math.sin(angle) * length)
    left = (
        cx + math.cos(angle - 0.8) * length * width,
        cy + math.sin(angle - 0.8) * length * width,
    )
    right = (
        cx + math.cos(angle + 0.8) * length * width,
        cy + math.sin(angle + 0.8) * length * width,
    )
    return _bezier(start, left, tip, start, 8) + _bezier(start, right, tip, start, 8)[::-1]


def _outline(draw, points, fill, ink, width):
    draw.polygon(points, fill=fill + (255,))
    draw.line(points + [points[0]], fill=ink + (255,), width=max(1, width), joint="curve")


def _draw_flower(draw, cx, cy, radius, palette, angle=0.0, detail=True):
    ink, primary, accent, light = (
        palette["ink"],
        palette["dark"],
        palette["mid"],
        palette["light"],
    )
    outer = 8
    for ring, count, scale, color in (
        (1.0, outer, 0.94, primary),
        (0.66, outer, 0.58, accent),
    ):
        for index in range(count):
            a = angle + index * 2 * math.pi / count
            points = _petal(cx, cy, a, radius * scale, 0.42)
            _outline(draw, points, _mix(color, light, 0.08), ink, max(1, radius * 0.012))
    center = radius * 0.22
    draw.ellipse(
        [cx - center, cy - center, cx + center, cy + center],
        fill=light + (255,),
        outline=ink + (255,),
        width=max(1, radius * 0.02),
    )
    if detail:
        for index in range(10):
            a = index * math.pi / 5
            dot = radius * 0.035
            dx, dy = cx + math.cos(a) * center * 0.5, cy + math.sin(a) * center * 0.5
            draw.ellipse([dx - dot, dy - dot, dx + dot, dy + dot], fill=ink + (255,))


def _draw_cloud(draw, cx, cy, radius, palette, angle=0.0, detail=True):
    ink, primary, accent, light = (
        palette["ink"],
        palette["dark"],
        palette["mid"],
        palette["light"],
    )
    lobes = [(-0.52, 0.02, 0.42), (-0.12, -0.22, 0.5), (0.3, -0.08, 0.44), (0.58, 0.16, 0.3)]
    for dx, dy, size in lobes:
        px, py = _rotate(cx + dx * radius, cy + dy * radius, cx, cy, angle)
        box = [px - radius * size, py - radius * size * 0.72, px + radius * size, py + radius * size * 0.72]
        draw.ellipse(box, fill=primary + (255,), outline=ink + (255,), width=max(1, radius * 0.025))
    draw.arc(
        [cx - radius * 1.1, cy - radius * 0.25, cx + radius * 0.9, cy + radius * 1.0],
        196,
        344,
        fill=accent + (255,),
        width=max(2, radius * 0.08),
    )
    draw.arc(
        [cx - radius * 0.9, cy + radius * 0.05, cx + radius * 1.1, cy + radius * 1.15],
        18,
        160,
        fill=light + (255,),
        width=max(1, radius * 0.035),
    )
    if detail:
        draw.arc(
            [cx - radius * 0.55, cy - radius * 0.5, cx + radius * 0.3, cy + radius * 0.35],
            200,
            340,
            fill=light + (255,),
            width=max(1, radius * 0.03),
        )


def _draw_dragon(draw, cx, cy, radius, palette, angle=0.0, detail=True):
    ink, primary, accent, light = (
        palette["ink"],
        palette["dark"],
        palette["mid"],
        palette["light"],
    )
    points = []
    for index in range(20):
        t = index / 19
        x = cx - radius + 2 * radius * t
        y = cy + math.sin(t * math.pi * 2.1 + 0.3) * radius * 0.22
        points.append(_rotate(x, y, cx, cy, angle))
    draw.line(points, fill=primary + (255,), width=max(2, radius * 0.16), joint="curve")
    if detail:
        for index in range(1, len(points) - 1, 2):
            x, y = points[index]
            draw.arc([x - radius * 0.09, y - radius * 0.07, x + radius * 0.09, y + radius * 0.07], 200, 340, fill=light + (255,), width=max(1, radius * 0.018))
    hx, hy = points[-1]
    head = radius * 0.2
    draw.ellipse([hx - head, hy - head * 0.8, hx + head, hy + head * 0.8], fill=accent + (255,), outline=ink + (255,), width=max(1, radius * 0.02))
    draw.polygon([(hx + head * 0.7, hy - head * 0.2), (hx + head * 1.55, hy), (hx + head * 0.7, hy + head * 0.25)], fill=light + (255,), outline=ink + (255,))
    draw.line([(hx, hy - head), (hx - head * 0.4, hy - head * 1.5)], fill=ink + (255,), width=max(1, radius * 0.025))
    draw.line([(hx + head * 0.2, hy - head * 0.9), (hx + head * 0.45, hy - head * 1.5)], fill=ink + (255,), width=max(1, radius * 0.025))
    draw.ellipse([hx + head * 0.1, hy - head * 0.3, hx + head * 0.25, hy - head * 0.15], fill=ink + (255,))
    draw.arc([cx - radius, cy - radius * 0.9, cx + radius * 0.2, cy + radius * 0.7], 40, 170, fill=accent + (255,), width=max(1, radius * 0.035))


def _draw_phoenix(draw, cx, cy, radius, palette, angle=0.0, detail=True):
    ink, primary, accent, light = (
        palette["ink"],
        palette["dark"],
        palette["mid"],
        palette["light"],
    )
    body = [(-0.2, 0.15), (0.42, 0.06), (0.66, -0.22), (0.55, -0.44), (0.8, -0.6), (0.42, -0.52), (0.12, -0.28), (-0.15, -0.12)]
    body = [_rotate(cx + x * radius, cy + y * radius, cx, cy, angle) for x, y in body]
    _outline(draw, body, primary, ink, max(1, radius * 0.02))
    head = _rotate(cx + 0.85 * radius, cy - 0.55 * radius, cx, cy, angle)
    draw.ellipse([head[0] - radius * 0.11, head[1] - radius * 0.11, head[0] + radius * 0.11, head[1] + radius * 0.11], fill=accent + (255,), outline=ink + (255,), width=max(1, radius * 0.018))
    draw.polygon([(head[0] + radius * 0.08, head[1] - radius * 0.03), (head[0] + radius * 0.3, head[1] + radius * 0.03), (head[0] + radius * 0.08, head[1] + radius * 0.09)], fill=light + (255,), outline=ink + (255,))
    tail_colors = (accent, light, primary, accent, light)
    for index, color in enumerate(tail_colors):
        spread = (index - 2) * 0.16
        points = [
            _rotate(cx - 0.05 * radius, cy + 0.05 * radius, cx, cy, angle),
            _rotate(cx - 0.65 * radius, cy + (0.35 + spread) * radius, cx, cy, angle),
            _rotate(cx - 1.25 * radius, cy + (0.55 + spread * 1.8) * radius, cx, cy, angle),
            _rotate(cx - 0.9 * radius, cy + (0.18 + spread) * radius, cx, cy, angle),
        ]
        draw.line(points, fill=color + (240,), width=max(2, radius * 0.045), joint="curve")
    draw.arc([cx - 0.3 * radius, cy - 0.35 * radius, cx + 0.5 * radius, cy + 0.4 * radius], 210, 330, fill=light + (255,), width=max(1, radius * 0.03))


def _draw_scroll(draw, cx, cy, radius, palette, angle=0.0, detail=True):
    ink, primary, accent, light = (
        palette["ink"],
        palette["dark"],
        palette["mid"],
        palette["light"],
    )
    points = []
    for index in range(40):
        t = index / 39
        r = radius * (0.18 + 0.78 * t)
        a = angle + t * math.pi * 3.6
        points.append((cx + math.cos(a) * r, cy + math.sin(a) * r))
    draw.line(points, fill=primary + (255,), width=max(2, radius * 0.075), joint="curve")
    for index in range(4, 38, 6):
        x, y = points[index]
        size = radius * 0.13
        draw.ellipse([x - size, y - size * 0.55, x + size, y + size * 0.55], fill=accent + (255,), outline=ink + (255,), width=max(1, radius * 0.015))
    draw.ellipse([cx - radius * 0.16, cy - radius * 0.16, cx + radius * 0.16, cy + radius * 0.16], fill=light + (255,), outline=ink + (255,), width=max(1, radius * 0.02))


def _draw_geometry(draw, cx, cy, radius, palette, angle=0.0, detail=True):
    ink, primary, accent, light = (
        palette["ink"],
        palette["dark"],
        palette["mid"],
        palette["light"],
    )
    for index, (scale, color) in enumerate(((1.0, primary), (0.7, accent), (0.4, light))):
        points = [
            _rotate(cx, cy - radius * scale, cx, cy, angle + index * math.pi / 8),
            _rotate(cx + radius * scale, cy, cx, cy, angle + index * math.pi / 8),
            _rotate(cx, cy + radius * scale, cx, cy, angle + index * math.pi / 8),
            _rotate(cx - radius * scale, cy, cx, cy, angle + index * math.pi / 8),
        ]
        _outline(draw, points, color, ink, max(1, radius * 0.02))
    if detail:
        for index in range(8):
            a = angle + index * math.pi / 4
            draw.line(
                [
                    (cx + math.cos(a) * radius * 0.18, cy + math.sin(a) * radius * 0.18),
                    (cx + math.cos(a) * radius * 0.34, cy + math.sin(a) * radius * 0.34),
                ],
                fill=ink + (255,),
                width=max(1, radius * 0.018),
            )


def _draw_inscription(draw, cx, cy, radius, palette, angle=0.0, detail=True):
    ink, primary, accent, light = (
        palette["ink"],
        palette["dark"],
        palette["mid"],
        palette["light"],
    )
    box = [cx - radius * 0.62, cy - radius * 0.62, cx + radius * 0.62, cy + radius * 0.62]
    draw.rounded_rectangle(box, radius=radius * 0.1, fill=primary + (255,), outline=ink + (255,), width=max(2, radius * 0.035))
    inner = [cx - radius * 0.44, cy - radius * 0.44, cx + radius * 0.44, cy + radius * 0.44]
    draw.rectangle(inner, outline=light + (255,), width=max(1, radius * 0.025))
    bars = [
        [(-0.3, -0.24), (0.3, -0.24)],
        [(-0.3, -0.24), (-0.3, 0.05)],
        [(0.02, -0.24), (0.02, 0.18)],
        [(0.2, -0.24), (0.3, -0.05)],
        [(-0.3, 0.18), (0.3, 0.18)],
        [(-0.3, 0.3), (0.12, 0.3)],
    ]
    for (x1, y1), (x2, y2) in bars:
        draw.line(
            [(cx + x1 * radius, cy + y1 * radius), (cx + x2 * radius, cy + y2 * radius)],
            fill=light + (255,),
            width=max(2, radius * 0.06),
        )


def _draw_figure(draw, cx, cy, radius, palette, angle=0.0, detail=True):
    ink, primary, accent, light = (
        palette["ink"],
        palette["dark"],
        palette["mid"],
        palette["light"],
    )
    head = (cx, cy - radius * 0.56)
    draw.ellipse([head[0] - radius * 0.13, head[1] - radius * 0.16, head[0] + radius * 0.13, head[1] + radius * 0.1], fill=light + (255,), outline=ink + (255,), width=max(1, radius * 0.02))
    robe = [
        (cx - radius * 0.14, cy - radius * 0.38),
        (cx + radius * 0.14, cy - radius * 0.38),
        (cx + radius * 0.48, cy + radius * 0.62),
        (cx - radius * 0.48, cy + radius * 0.62),
    ]
    _outline(draw, robe, primary, ink, max(1, radius * 0.02))
    draw.line([(cx - radius * 0.1, cy - radius * 0.28), (cx - radius * 0.52, cy + radius * 0.2)], fill=accent + (255,), width=max(2, radius * 0.08), joint="curve")
    draw.line([(cx + radius * 0.1, cy - radius * 0.28), (cx + radius * 0.52, cy + radius * 0.2)], fill=accent + (255,), width=max(2, radius * 0.08), joint="curve")
    draw.arc([cx - radius * 0.3, cy + radius * 0.05, cx + radius * 0.3, cy + radius * 0.4], 20, 160, fill=light + (255,), width=max(1, radius * 0.03))
    draw.line([(cx, cy - radius * 0.7), (cx, cy - radius * 0.9)], fill=ink + (255,), width=max(1, radius * 0.025))


def _draw_wave(draw, cx, cy, radius, palette, angle=0.0, detail=True):
    ink, primary, accent, light = (
        palette["ink"],
        palette["dark"],
        palette["mid"],
        palette["light"],
    )
    for index in range(4):
        y = cy - radius * 0.4 + index * radius * 0.26
        points = []
        for step in range(25):
            x = cx - radius + 2 * radius * step / 24
            points.append(_rotate(x, y + math.sin(step / 2.4) * radius * 0.08, cx, cy, angle))
        draw.line(points, fill=(primary if index % 2 == 0 else accent) + (255,), width=max(2, radius * 0.06), joint="curve")


DRAWERS = {
    "dragon": _draw_dragon,
    "phoenix": _draw_phoenix,
    "flower": _draw_flower,
    "scroll": _draw_scroll,
    "cloud": _draw_cloud,
    "geometry": _draw_geometry,
    "inscription": _draw_inscription,
    "figure": _draw_figure,
    "wave": _draw_wave,
}


def _render_pattern_field(width, height, palette, payload, kind, draw_hint, seed, quality, transparent=True):
    scale = 2 if quality == "fine" else 1
    canvas = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0) if transparent else palette["paper"] + (255,))
    draw = _draw(canvas)
    W, H = canvas.size
    drawer = DRAWERS[kind]
    composition = draw_hint
    if composition == "center":
        cx, cy = W / 2, H / 2
        drawer(draw, cx, cy, min(W, H) * 0.29, palette, 0, quality == "fine")
        ring = min(W, H) * 0.42
        for index in range(8):
            angle = index * math.pi / 4 + 0.15
            drawer(draw, cx + math.cos(angle) * ring, cy + math.sin(angle) * ring, min(W, H) * 0.082, palette, angle, False)
        draw.ellipse([cx - ring * 1.05, cy - ring * 1.05, cx + ring * 1.05, cy + ring * 1.05], outline=palette["muted"] + (180,), width=max(1, min(W, H) * 0.004))
        # 角花与边框
        for x, y, a in ((W * 0.1, H * 0.1, 0), (W * 0.9, H * 0.1, math.pi / 2), (W * 0.1, H * 0.9, -math.pi / 2), (W * 0.9, H * 0.9, math.pi)):
            drawer(draw, x, y, min(W, H) * 0.07, palette, a, False)
        draw.rectangle([W * 0.045, H * 0.045, W * 0.955, H * 0.955], outline=palette["ink"] + (160,), width=max(2, min(W, H) * 0.006))
    elif composition == "stripe":
        bands = 4
        for band in range(bands):
            y = H * (0.14 + band * 0.24)
            for index in range(4):
                x = W * (0.14 + index * 0.24) + (W * 0.06 if band % 2 else 0)
                drawer(draw, x, y, min(W, H) * 0.075, palette, (index + band) * math.pi / 2, False)
            draw.line([(0, y + H * 0.1), (W, y + H * 0.1)], fill=palette["muted"] + (190,), width=max(1, min(W, H) * 0.004))
        for x in (W * 0.14, W * 0.5, W * 0.86):
            draw.line([(x, H * 0.1), (x, H * 0.9)], fill=palette["accent"] + (120,), width=max(1, min(W, H) * 0.004))
    else:
        columns = 3
        for row in range(3):
            for col in range(columns):
                x = W * (0.2 + col * 0.3) + (W * 0.1 if row % 2 else 0)
                y = H * (0.2 + row * 0.3)
                drawer(draw, x, y, min(W, H) * 0.1, palette, ((row + col) % 4) * math.pi / 2, quality == "fine")
        for index in range(4):
            x = W * (0.08 + index * 0.28)
            draw.line([(x, H * 0.08), (x, H * 0.92)], fill=palette["muted"] + (110,), width=max(1, min(W, H) * 0.003))
            draw.line([(W * 0.08, H * (0.08 + index * 0.28)), (W * 0.92, H * (0.08 + index * 0.28))], fill=palette["muted"] + (110,), width=max(1, min(W, H) * 0.003))
    if quality == "fine":
        # 细节层：细线、点状纹理
        for index in range(90):
            x = (seed * (index + 3) * 37) % W
            y = (seed * (index + 7) * 53) % H
            radius = max(1, min(W, H) * 0.002)
            draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=palette["ink"] + (80,))
    return canvas.resize((width, height), Image.Resampling.LANCZOS)


def _background(width, height, palette, mode, seed):
    canvas = Image.new("RGBA", (width, height), palette["paper"] + (255,))
    draw = _draw(canvas)
    if mode == "wallpaper":
        top = _mix(palette["paper"], (255, 255, 255), 0.25)
        bottom = _mix(palette["light"], palette["dark"], 0.2)
        for y in range(height):
            color = _mix(top, bottom, y / max(1, height - 1))
            draw.line([(0, y), (width, y)], fill=color + (255,))
        noise = Image.effect_noise((width, height), 18).convert("L")
        noise = noise.filter(ImageFilter.GaussianBlur(0.6))
        tint = Image.new("RGBA", (width, height), palette["paper"] + (255,))
        canvas = Image.composite(tint, canvas, noise.point(lambda v: int(v * 0.16)))
    elif mode == "product":
        draw.rectangle([0, 0, width, height], fill=(229, 226, 216, 255))
        draw.ellipse([width * 0.08, height * 0.08, width * 0.92, height * 0.92], fill=(218, 215, 206, 255))
        draw.ellipse([width * 0.18, height * 0.15, width * 0.82, height * 0.9], fill=(237, 234, 225, 255))
    return canvas


def _render_wallpaper(width, height, palette, payload, kind, composition, seed, quality):
    # 壁纸分辨率高，超采样会把内存峰值翻倍；这里固定 1x
    scale = 1
    base = _background(width * scale, height * scale, palette, "wallpaper", seed)
    pattern = _render_pattern_field(width * scale, height * scale, palette, payload, kind, composition, seed, quality, transparent=True)
    base.alpha_composite(pattern)
    draw = _draw(base)
    W, H = base.size
    draw.rectangle([W * 0.035, H * 0.02, W * 0.965, H * 0.98], outline=palette["ink"] + (135,), width=max(2, min(W, H) * 0.004))
    draw.line([(W * 0.07, H * 0.06), (W * 0.93, H * 0.06)], fill=palette["accent"] + (180,), width=max(2, min(W, H) * 0.006))
    draw.line([(W * 0.07, H * 0.94), (W * 0.93, H * 0.94)], fill=palette["accent"] + (180,), width=max(2, min(W, H) * 0.006))
    return base.resize((width, height), Image.Resampling.LANCZOS)


def _render_product(width, height, palette, payload, kind, seed, quality):
    scale = 2 if quality == "fine" else 1
    base = _background(width * scale, height * scale, palette, "product", seed)
    W, H = base.size
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    sd = _draw(shadow)
    sd.ellipse([W * 0.16, H * 0.67, W * 0.84, H * 0.88], fill=(30, 28, 24, 80))
    shadow = shadow.filter(ImageFilter.GaussianBlur(W * 0.025))
    base.alpha_composite(shadow)
    pattern_size = int(min(W, H) * 0.68)
    field = _render_pattern_field(pattern_size, pattern_size, palette, payload, kind, "center", seed, quality, transparent=False)
    field = field.convert("RGBA")
    # 丝巾的圆角裁剪与轻微旋转
    mask = Image.new("L", field.size, 0)
    _draw(mask).rounded_rectangle([8, 8, field.width - 8, field.height - 8], radius=int(pattern_size * 0.025), fill=255)
    field.putalpha(mask)
    field = field.rotate(-7, expand=True, resample=Image.Resampling.BICUBIC)
    x = int((W - field.width) / 2)
    y = int((H - field.height) / 2 - H * 0.035)
    base.alpha_composite(field, (x, y))
    draw = _draw(base)
    # 织线折痕与流苏
    for index in range(1, 5):
        yy = y + field.height * index / 5
        draw.line(
            [(x + field.width * 0.06, yy), (x + field.width * 0.94, yy - H * 0.015)],
            fill=(48, 38, 30, 24),
            width=max(1, W * 0.002),
        )
    for index in range(18):
        tx = x + field.width * (0.08 + index * 0.05)
        draw.line([(tx, y + field.height * 0.97), (tx + W * 0.004, y + field.height * 1.025)], fill=palette["accent"] + (210,), width=max(1, W * 0.003))
    draw.rounded_rectangle([x + 8, y + 8, x + field.width - 8, y + field.height - 8], radius=int(pattern_size * 0.025), outline=palette["ink"] + (180,), width=max(2, W * 0.004))
    return base.resize((width, height), Image.Resampling.LANCZOS)


def _self_check(image: Image.Image, payload, palette) -> dict:
    rgba = image.convert("RGBA")
    gray = rgba.convert("L")
    width, height = gray.size
    if payload.mode == "basic":
        alpha = rgba.getchannel("A")
        bbox = alpha.getbbox()
        coverage = ((bbox[2] - bbox[0]) * (bbox[3] - bbox[1]) / (width * height)) if bbox else 0
    else:
        stat = ImageStat.Stat(gray)
        coverage = min(1.0, (stat.var[0] ** 0.5) / 64)
    # 中心区域左右镜像对称度
    crop = gray.crop((int(width * 0.18), int(height * 0.18), int(width * 0.82), int(height * 0.82)))
    mirror = ImageOps.mirror(crop)
    diff = ImageStat.Stat(ImageChops.difference(crop, mirror)).mean[0]
    symmetry = max(0.0, 1 - diff / 96)
    edges = gray.filter(ImageFilter.FIND_EDGES)
    edge_density = ImageStat.Stat(edges).mean[0] / 255
    edge_score = min(1.0, edge_density * 6.5)
    # 与请求主色的接近程度：取量化后的主要颜色，与目标色板比较
    quant = image.convert("RGB").quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    raw = quant.getpalette() or []
    entries = sorted(quant.getcolors(maxcolors=256 * 256) or [], reverse=True)[:6]
    targets = [palette["dark"], palette["mid"], palette["light"]]
    best_match = 0.0
    for _, index in entries:
        offset = index * 3
        color = tuple(raw[offset : offset + 3])
        if len(color) != 3:
            continue
        distance = min(sum(abs(color[i] - target[i]) for i in range(3)) for target in targets)
        best_match = max(best_match, max(0.0, 1 - distance / 300))
    palette_match = best_match
    score = max(0.0, min(1.0, 0.3 * edge_score + 0.3 * symmetry + 0.2 * palette_match + 0.2 * min(1, coverage * 1.8)))
    if payload.mode == "basic" and coverage < 0.04:
        score *= 0.55
    return {
        "score": round(score, 4),
        "coverage": round(coverage, 4),
        "symmetry": round(symmetry, 4),
        "edgeDensity": round(edge_density, 4),
        "paletteMatch": round(palette_match, 4),
        "passed": score >= 0.5,
    }


def _render_design_direct(width, height, palette, crop, quality):
    """多模态模型给出的矢量设计直接铺进输出格式，不再套程序化圆章模板。"""
    canvas = _background(width, height, palette, "paper", 0)
    pattern = ImageOps.fit(crop.convert("RGBA"), (width, height), Image.Resampling.LANCZOS)
    if pattern.getchannel("A").getextrema()[0] < 255:
        canvas = canvas.convert("RGBA")
        canvas.alpha_composite(pattern)
        canvas = canvas.convert("RGB")
    else:
        clean = ImageOps.autocontrast(pattern.convert("RGB"), cutoff=1)
        clean = ImageEnhance.Brightness(clean).enhance(1.08)
        canvas = Image.blend(canvas.convert("RGB"), clean, 0.94)
    return canvas


def render_generation(
    payload,
    palette,
    seed: int,
    quality: str,
    reference_crop: Image.Image | None = None,
    product_image: Image.Image | None = None,
):
    if payload.mode == "product" and product_image is not None and payload.product_corners:
        if getattr(payload, "product_edited", False) and reference_crop is not None:
            # Qwen 已经直接生成融合后的产品图，不再二次透视贴图
            image = reference_crop.convert("RGB").resize(product_image.size, Image.Resampling.LANCZOS)
            return image, _self_check(image, payload, palette)
        image = _render_product_upload(
            product_image,
            reference_crop if reference_crop is not None else Image.new("RGB", (900, 900), palette["paper"]),
            palette,
            payload.product_corners,
            quality,
        )
        return image, _self_check(image, payload, palette)
    width, height = SIZES[payload.mode].get(payload.size, next(iter(SIZES[payload.mode].values())))
    composition = choose_composition(payload.mode, payload.motif, quality)
    kind = MOTIF_KINDS.get(payload.motif, "wave")
    if getattr(payload, "design_direct", False) and reference_crop is not None:
        image = _render_design_direct(width, height, palette, reference_crop, quality)
        return image, _self_check(image, payload, palette)
    if reference_crop is not None:
        if payload.mode == "basic":
            image = _render_reference_basic(width, height, palette, reference_crop, quality)
        elif payload.mode == "wallpaper":
            image = _render_reference_wallpaper(width, height, palette, reference_crop, quality)
        else:
            image = _render_reference_product(width, height, palette, reference_crop, quality)
    elif payload.mode == "basic":
        image = _render_pattern_field(width, height, palette, payload, kind, composition, seed, quality, transparent=True)
    elif payload.mode == "wallpaper":
        image = _render_wallpaper(width, height, palette, payload, kind, composition, seed, quality)
    else:
        image = _render_product(width, height, palette, payload, kind, seed, quality)
    check = _self_check(image, payload, palette)
    return image, check


def _reference_image_path(pattern: Pattern | None) -> Path | None:
    if pattern is None:
        return None
    for image in pattern.images:
        if image.relative_path:
            path = (PROJECT_ROOT / image.relative_path).resolve()
            if path.is_relative_to(PROJECT_ROOT) and path.is_file():
                return path
    return None


def _load_pattern(db: Session, payload) -> Pattern | None:
    stmt = select(Pattern).options(selectinload(Pattern.images), selectinload(Pattern.tags))
    if payload.reference_id:
        pattern = db.scalar(stmt.where(Pattern.id == payload.reference_id))
        if pattern is not None and _reference_image_path(pattern) is not None:
            return pattern
    # 没有指定参考时，优先选织锦 / 织绣 / 壁画等平面纹样载体，
    # 避免随机抽到立体器物导致裁切区域奇怪。
    candidates = db.scalars(
        stmt.where(Pattern.motif_type == payload.motif, Pattern.has_image.is_(True))
    ).all()
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda item: (CARRIER_PRIORITY.get(item.carrier, 7), item.id),
    )


def run_generation(task_id: int) -> None:
    GENERATION_DIR.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        if task is None:
            return
        if task.status not in {"queued", "failed"}:
            return
        task.status = "running"
        task.updated_at = datetime.now(timezone.utc)
        db.commit()
        try:
            payload = _Payload(task.params_json or {})
            pattern = None
            tile = None
            reference_crop = None
            if payload.tile_id is not None:
                tile = db.get(PatternTile, payload.tile_id)
                if tile is not None and tile.is_active:
                    tile_path = (PROJECT_ROOT / tile.image_path).resolve()
                    if tile_path.is_relative_to(PROJECT_ROOT) and tile_path.is_file():
                        with Image.open(tile_path) as source:
                            reference_crop = ImageOps.exif_transpose(source).convert("RGBA")
                        task.params_json["referenceCrop"] = True
                        task.params_json["tileName"] = tile.name
            if reference_crop is None and payload.pattern_asset and re.fullmatch(r"[A-Za-z0-9_-]+\.png", payload.pattern_asset):
                uploaded_path = PATTERN_UPLOAD_DIR / payload.pattern_asset
                if uploaded_path.is_file():
                    with Image.open(uploaded_path) as source:
                        reference_crop = ImageOps.exif_transpose(source).convert("RGBA")
                    task.params_json["referenceCrop"] = True
            if reference_crop is None and payload.reference_id:
                pattern = _load_pattern(db, payload)
                reference_path = _reference_image_path(pattern)
                if reference_path is not None:
                    reference_crop = extract_pattern_crop(reference_path)
                    task.params_json["referenceCrop"] = True
            prompt, params = build_prompt(payload, pattern)
            if tile is not None:
                prompt += f"；参考预置纹样《{tile.name}》"
                params["referenceName"] = tile.name
                params["tileId"] = tile.id
            task.prompt = prompt
            task.params_json = {**params, **(task.params_json or {})}
            palette = _palette(payload, pattern)
            product_image = None
            product_asset = task.params_json.get("productAsset")
            if product_asset and re.fullmatch(r"[A-Za-z0-9_-]+\.jpg", product_asset):
                product_path = PRODUCT_DIR / product_asset
                if product_path.is_file():
                    with Image.open(product_path) as source:
                        product_image = ImageOps.exif_transpose(source).convert("RGB")
            base_seed = task.params_json.get("seed")
            if base_seed is None:
                base_seed = random.SystemRandom().randint(1, 2**31 - 1)
            design_info = None
            if reference_crop is None and not payload.reference_id and kolors_available():
                names = db.scalars(
                    select(Pattern.name)
                    .where(Pattern.motif_type == payload.motif, Pattern.has_image.is_(True))
                    .limit(5)
                ).all()
                reference_pattern = db.scalar(
                    select(Pattern)
                    .where(Pattern.motif_type == payload.motif, Pattern.has_image.is_(True))
                    .options(selectinload(Pattern.images))
                    .limit(1)
                )
                reference_image = None
                reference_path = _reference_image_path(reference_pattern)
                if reference_path is not None:
                    reference_image = extract_pattern_crop(reference_path, max_size=640).convert("RGB")
                direction = create_direction(
                    payload.motif,
                    payload.style,
                    payload.size,
                    payload.colors,
                    product_image=product_image,
                    reference_image=reference_image,
                    reference_names=list(names),
                )
                fallback_prompt = build_diffusion_prompt(
                    payload, palette, params.get("composition", "center")
                )
                kolors_prompt = (direction or {}).get("prompt") or fallback_prompt
                kolors_prompt += ", seamless flat ornamental textile pattern, no border, no frame, no text, no watermark, high detail"
                kolors_image = generate_kolors(
                    kolors_prompt,
                    image_size=payload.size,
                    seed=base_seed,
                    steps=28 if payload.quality == "fine" else 20,
                )
                if kolors_image is not None:
                    reference_crop = kolors_image
                    design_info = {
                        "concept": (direction or {}).get("concept") or "按纹样类型与格式生成的原创纹样",
                        "prompt": kolors_prompt,
                        "provider": "kolors",
                        "model": "Kwai-Kolors/Kolors",
                    }
                    payload.design_direct = True
                    params["designDirect"] = True
                    params["designConcept"] = design_info["concept"]
                    params["designPrompt"] = kolors_prompt
                    params["designProvider"] = "kolors"
                    task.params_json.update(params)
                    task.prompt = design_info["concept"]
            if (
                design_info is not None
                and payload.mode == "product"
                and product_image is not None
                and reference_crop is not None
                and qwen_available()
            ):
                edited = edit_product(product_image, reference_crop)
                if edited is not None:
                    reference_crop = edited
                    payload.product_edited = True
                    params["productEdited"] = True
                    task.params_json.update(params)
                    task.params_json["generationSource"] = "kolors+qwen-edit"
            diffusion_info = {
                "provider": "procedural",
                "model": None,
                "enabled": False,
                "steps": 0,
                "strength": 0,
            }
            if design_info is not None:
                task.params_json["generationProvider"] = "kolors"
                task.params_json["generationSource"] = (
                    "kolors+qwen-edit" if getattr(payload, "product_edited", False) else "kolors-image"
                )
                diffusion_info = {
                    "provider": "kolors",
                    "model": "Kwai-Kolors/Kolors",
                    "enabled": False,
                    "mode": "kolors-image",
                    "steps": 0,
                    "strength": 0,
                    "concept": design_info["concept"],
                }
            elif reference_crop is None:
                # 不复制任何馆藏：先按“类型 + 格式 + 主色”程序化生成一张纹样底稿，
                # 再交给扩散模型做笔触和材质变化。
                seed_image = _render_pattern_field(
                    900,
                    900,
                    palette,
                    payload,
                    MOTIF_KINDS.get(payload.motif, "wave"),
                    params.get("composition", "center"),
                    base_seed,
                    "preview",
                    transparent=False,
                )
                reference_crop = seed_image.convert("RGB")
                params["generationSource"] = "procedural-seed"
            if design_info is None and reference_crop is not None and model_available():
                diff_steps = 4 if payload.quality == "preview" else 8
                diff_strength = 0.55 if payload.quality == "preview" else 0.68
                english_prompt = build_diffusion_prompt(
                    payload, palette, params.get("composition", "center")
                )
                variant = generate_variant(
                    reference_crop,
                    english_prompt,
                    strength=diff_strength,
                    steps=diff_steps,
                    seed=base_seed,
                )
                if variant is not None:
                    reference_crop = variant
                    active_name, active_path = active_model()
                    provider = "tiny-sd" if "tiny" in active_name.lower() else "sd-turbo"
                    diffusion_info = {
                        "provider": provider,
                        "model": active_name,
                        "enabled": True,
                        "mode": "procedural-seed",
                        "steps": diff_steps,
                        "strength": diff_strength,
                        "promptEn": english_prompt,
                        "size": [512, 512],
                        "path": active_path,
                    }
                else:
                    diffusion_info["error"] = "本地模型推理失败，已保留程序化纹样"
            task.params_json["generationProvider"] = diffusion_info["provider"]
            task.params_json["diffusionSteps"] = diffusion_info["steps"]
            task.params_json["diffusionStrength"] = diffusion_info["strength"]
            attempts = []
            result = None
            for attempt in range(3):
                seed = base_seed + attempt * 977
                image, check = render_generation(
                    payload,
                    palette,
                    seed,
                    payload.quality,
                    reference_crop,
                    product_image,
                )
                attempts.append({"seed": seed, **check})
                result = image
                if check["score"] >= 0.5:
                    break
            filename = f"{task.id}-{uuid4().hex[:10]}.png"
            output = GENERATION_DIR / filename
            result.save(output, "PNG", optimize=True)
            task.status = "done"
            task.result_path = str(output.relative_to(GENERATION_DIR.parent.parent)).replace("\\", "/")
            task.self_check_json = {
                "attempts": attempts,
                "final": attempts[-1],
                "model": diffusion_info["model"] or "procedural-diffusion-inspired",
                "provider": diffusion_info["provider"],
                "diffusion": diffusion_info,
                "control": params["control"],
                "steps": params["steps"],
                "size": [result.width, result.height],
            }
            task.updated_at = datetime.now(timezone.utc)
            db.commit()
        except Exception as error:  # noqa: BLE001
            task.status = "failed"
            task.error = str(error)[:500]
            task.updated_at = datetime.now(timezone.utc)
            db.commit()
        finally:
            # 一轮任务结束后释放 SD-Turbo，给识别和图像渲染留出内存
            release_pipeline()


class _Payload:
    """把数据库中的任务参数还原成生成器需要的只读对象。"""

    def __init__(self, values: dict):
        self.mode = values.get("mode", "basic")
        self.motif = values.get("motif", "花卉纹")
        self.style = values.get("style", "新中式")
        self.size = values.get("size", "1:1")
        self.quality = values.get("quality", "fine")
        self.colors = values.get("colors") or []
        self.reference_id = values.get("referenceId")
        self.seed = values.get("seed")
        self.product_asset = values.get("productAsset")
        self.product_corners = values.get("productCorners")
        self.pattern_asset = values.get("patternAsset")
        self.tile_id = values.get("tileId")
        self.design_direct = bool(values.get("designDirect"))
        self.product_edited = bool(values.get("productEdited"))


def serialize_generation(task: GenerationTask) -> dict:
    filename = Path(task.result_path).name if task.result_path else None
    return {
        "id": task.id,
        "mode": task.mode,
        "motif": task.motif,
        "style": task.style,
        "size": task.size,
        "quality": task.quality,
        "prompt": task.prompt,
        "params": task.params_json,
        "status": task.status,
        "image": f"/api/generation-assets/{filename}" if filename and task.status == "done" else None,
        "selfCheck": task.self_check_json,
        "error": task.error,
        "createdAt": task.created_at.isoformat() if task.created_at else None,
    }
