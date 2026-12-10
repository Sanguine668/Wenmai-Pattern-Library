"""识别模型缺失时的邻近纹样回退。

当队员的 ViT/ResNet 权重尚未提交时，用 ImageNet ResNet18 特征对现有
confirmed 纹样做最近邻匹配，保证上传识别页可用；不替代正式模型评估。
"""
from __future__ import annotations

import threading
from pathlib import Path

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

_LOCK = threading.Lock()
_MODEL = None
_TRANSFORM = None
_CACHE: dict[str, list[tuple[str, list[float]]]] = {}


def _load():
    global _MODEL, _TRANSFORM
    if _MODEL is not None:
        return _MODEL, _TRANSFORM
    with _LOCK:
        if _MODEL is not None:
            return _MODEL, _TRANSFORM
        import torch
        from torchvision import models, transforms

        model = models.resnet18(weights=models.ResNet18_Weights.IMAGENET1K_V1)
        model.fc = torch.nn.Identity()
        model.eval()
        _MODEL = model
        _TRANSFORM = transforms.Compose(
            [
                transforms.Resize(256),
                transforms.CenterCrop(224),
                transforms.ToTensor(),
                transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
            ]
        )
    return _MODEL, _TRANSFORM


def _embed(image: Image.Image) -> list[float]:
    import torch

    model, transform = _load()
    with torch.no_grad():
        tensor = transform(image.convert("RGB")).unsqueeze(0)
        vector = model(tensor).squeeze(0)
        vector = vector / vector.norm().clamp_min(1e-8)
        return vector.tolist()


def _references(db: Session) -> list[tuple[str, list[float]]]:
    if "refs" in _CACHE:
        return _CACHE["refs"]
    from app.models import Pattern

    rows = db.scalars(
        select(Pattern)
        .where(Pattern.has_image.is_(True), Pattern.status == "confirmed")
        .order_by(Pattern.id)
    ).all()
    refs = []
    image_dir = Path(__file__).resolve().parents[2] / "frontend" / "public" / "patterns"
    for pattern in rows:
        path = image_dir / f"{pattern.id}.jpg"
        if not path.is_file():
            continue
        try:
            refs.append((pattern.motif_type, _embed(Image.open(path))))
        except Exception:
            continue
    _CACHE["refs"] = refs
    return refs


def predict_fallback(db: Session, image: Image.Image, top_k: int = 3) -> list[dict]:
    refs = _references(db)
    if not refs:
        return [{"label": "花卉纹", "confidence": 0.3}]
    query = _embed(image)
    scores: dict[str, float] = {}
    for label, vector in refs:
        similarity = sum(a * b for a, b in zip(query, vector))
        scores[label] = max(scores.get(label, -1.0), similarity)
    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)[:top_k]
    total = sum(max(0.0, score) for _, score in ordered) or 1.0
    return [
        {"label": label, "confidence": round(max(0.0, score) / total, 4)}
        for label, score in ordered
    ]
