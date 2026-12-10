"""本地少步扩散模型封装（SD-Turbo / img2img）。

模型只负责“以选定纹样切片为起点，生成同风格变体”；
构图、产品透视贴合、结构自检仍由 generation.py 完成。
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

from PIL import Image, ImageFilter

MODEL_DIR = Path(os.getenv("WENMAI_SD_MODEL_DIR", r"D:\models\sd-turbo"))
TINY_MODEL_DIR = Path(r"D:\models\tiny-sd")
MODEL_NAME = "stabilityai/sd-turbo"
_ACTIVE_DIR: Path | None = None
_ACTIVE_NAME = MODEL_NAME
_LOCK = threading.Lock()
_PIPE = None
_TEXT_PIPE = None
_LOAD_ERROR: str | None = None

MOTIF_EN = {
    "龙纹": "Chinese dragon",
    "凤纹": "Chinese phoenix",
    "花卉纹": "peony and floral",
    "缠枝/卷草纹": "interlocking scroll and vine",
    "云纹": "ruyi cloud",
    "几何纹": "geometric lattice",
    "文字纹": "Chinese calligraphy seal",
    "人物纹": "Chinese figure",
    "其他": "traditional Chinese",
}
STYLE_EN = {
    "新中式": "modern Chinese",
    "水墨": "ink wash",
    "青花": "blue and white porcelain",
    "鎏金": "gilt gold",
    "剪纸": "paper-cut",
    "现代几何": "modern geometric",
}
COLOR_EN = {
    "#9E4B3B": "terracotta red",
    "#C9A85C": "antique gold",
    "#2E4A4A": "deep teal",
    "#E8EDEC": "moon white",
    "#7E8C6B": "celadon green",
    "#8C6239": "ochre brown",
}


def build_prompt(payload, palette, composition: str) -> str:
    motif = MOTIF_EN.get(payload.motif, "traditional Chinese")
    style = STYLE_EN.get(payload.style, "modern Chinese")
    colors = payload.colors or []
    color_text = ", ".join(COLOR_EN.get(value.upper(), value) for value in colors[:3])
    if not color_text:
        color_text = "terracotta red, antique gold, deep teal"
    composition_text = {
        "center": "symmetrical central medallion",
        "stripe": "horizontal repeating border",
        "grid": "seamless repeating grid",
    }.get(composition, "symmetrical repeating")
    return (
        f"seamless traditional Chinese {motif} textile pattern, {style} style, "
        f"{composition_text}, {color_text} palette, flat ornamental design, "
        "clean edges, woven silk texture, high detail, no text, no people, no frame"
    )



def model_available() -> bool:
    return (MODEL_DIR / "model_index.json").is_file() or (TINY_MODEL_DIR / "model_index.json").is_file()


def model_path() -> str:
    return str(_ACTIVE_DIR or MODEL_DIR)


def active_model() -> tuple[str, str]:
    return _ACTIVE_NAME, str(_ACTIVE_DIR or MODEL_DIR)


def _free_bytes() -> int:
    try:
        import psutil

        return psutil.virtual_memory().available
    except Exception:
        return 0


def _select_model_dir() -> tuple[Path | None, str]:
    explicit = os.getenv("WENMAI_GENERATION_MODEL", "auto").strip().lower()
    if explicit in {"tiny", "tiny-sd"} and (TINY_MODEL_DIR / "model_index.json").is_file():
        return TINY_MODEL_DIR, "segmind/tiny-sd"
    if explicit in {"sd", "sd-turbo"} and (MODEL_DIR / "model_index.json").is_file():
        return MODEL_DIR, MODEL_NAME
    # SD-Turbo 全量 fp32 约 4.8GB；内存不足时优先用 1GB 级 Tiny-SD
    if (MODEL_DIR / "model_index.json").is_file() and _free_bytes() > 8_000_000_000:
        return MODEL_DIR, MODEL_NAME
    if (TINY_MODEL_DIR / "model_index.json").is_file():
        return TINY_MODEL_DIR, "segmind/tiny-sd"
    if (MODEL_DIR / "model_index.json").is_file():
        return MODEL_DIR, MODEL_NAME
    return None, MODEL_NAME


def _load_pipeline():
    global _PIPE, _LOAD_ERROR, _ACTIVE_DIR, _ACTIVE_NAME
    if _PIPE is not None:
        return _PIPE
    if _LOAD_ERROR is not None:
        return None
    selected, selected_name = _select_model_dir()
    if selected is None:
        _LOAD_ERROR = f"模型目录不存在：{MODEL_DIR}"
        return None
    try:
        import torch
        from diffusers import AutoPipelineForImage2Image

        torch.set_num_threads(max(1, min(8, os.cpu_count() or 4)))
        _PIPE = AutoPipelineForImage2Image.from_pretrained(
            str(selected),
            torch_dtype=torch.float32,
            safety_checker=None,
            requires_safety_checker=False,
            low_cpu_mem_usage=True,
        )
        _PIPE.set_progress_bar_config(disable=True)
        _PIPE.enable_attention_slicing()
        _ACTIVE_DIR = selected
        _ACTIVE_NAME = selected_name
        return _PIPE
    except Exception as error:  # noqa: BLE001
        _LOAD_ERROR = str(error)[:500]
        return None


def generate_variant(
    tile: Image.Image,
    prompt: str,
    strength: float,
    steps: int,
    seed: int,
) -> Image.Image | None:
    """用 SD-Turbo 对纹样切片做 img2img，返回 512×512 变体。"""
    with _LOCK:
        pipe = _load_pipeline()
        if pipe is None:
            return None
        try:
            import torch

            source = tile.convert("RGB").resize((512, 512), Image.Resampling.LANCZOS)
            generator = torch.Generator(device="cpu").manual_seed(int(seed))
            is_tiny = "tiny" in (_ACTIVE_NAME or "").lower()
            result = pipe(
                prompt=prompt,
                image=source,
                strength=float(strength),
                num_inference_steps=max(2, int(steps)),
                guidance_scale=1.0 if is_tiny else 0.0,
                width=512,
                height=512,
                generator=generator,
            ).images[0].convert("RGB")
            if is_tiny:
                # Tiny-SD 细节偏软，锐化并混入原切片纹理，保持纹样可读性
                sharp = result.filter(ImageFilter.UnsharpMask(radius=1.2, percent=90, threshold=2))
                result = Image.blend(sharp, source, 0.22)
            return result
        except Exception:  # noqa: BLE001
            return None


def _load_text_pipeline():
    global _TEXT_PIPE, _LOAD_ERROR, _ACTIVE_DIR, _ACTIVE_NAME
    if _TEXT_PIPE is not None:
        return _TEXT_PIPE
    if _LOAD_ERROR is not None:
        return None
    selected, selected_name = _select_model_dir()
    if selected is None:
        _LOAD_ERROR = f"模型目录不存在：{MODEL_DIR}"
        return None
    try:
        import torch
        from diffusers import AutoPipelineForText2Image

        torch.set_num_threads(max(1, min(8, os.cpu_count() or 4)))
        _TEXT_PIPE = AutoPipelineForText2Image.from_pretrained(
            str(selected),
            torch_dtype=torch.float32,
            safety_checker=None,
            requires_safety_checker=False,
            low_cpu_mem_usage=True,
        )
        _TEXT_PIPE.set_progress_bar_config(disable=True)
        _TEXT_PIPE.enable_attention_slicing()
        _ACTIVE_DIR = selected
        _ACTIVE_NAME = selected_name
        return _TEXT_PIPE
    except Exception as error:  # noqa: BLE001
        _LOAD_ERROR = str(error)[:500]
        return None


def generate_from_prompt(prompt: str, steps: int, seed: int) -> Image.Image | None:
    """不依赖馆藏切片，按纹样类型/风格直接 text2img。"""
    with _LOCK:
        pipe = _load_text_pipeline()
        if pipe is None:
            return None
        try:
            import torch

            is_tiny = "tiny" in (_ACTIVE_NAME or "").lower()
            generator = torch.Generator(device="cpu").manual_seed(int(seed))
            result = pipe(
                prompt=prompt,
                num_inference_steps=max(4, int(steps)),
                guidance_scale=1.0 if is_tiny else 0.0,
                width=512,
                height=512,
                generator=generator,
            ).images[0].convert("RGB")
            if is_tiny:
                sharp = result.filter(ImageFilter.UnsharpMask(radius=1.1, percent=80, threshold=3))
                result = Image.blend(sharp, result, 0.55)
            return result
        except Exception:  # noqa: BLE001
            return None


def release_pipeline() -> None:
    """释放扩散模型，避免和识别/高分辨率渲染同时占用内存。"""
    global _PIPE, _TEXT_PIPE
    _PIPE = None
    _TEXT_PIPE = None
    try:
        import gc

        gc.collect()
    except Exception:
        pass


def status() -> dict:
    return {
        "available": model_available(),
        "model": _ACTIVE_NAME if _ACTIVE_DIR is not None else MODEL_NAME,
        "path": str(_ACTIVE_DIR or MODEL_DIR),
        "loaded": _PIPE is not None,
        "error": _LOAD_ERROR,
    }
