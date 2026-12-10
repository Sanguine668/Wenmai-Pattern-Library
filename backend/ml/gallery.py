"""璧勬簮搴撳浘鍍忕敾寤婅瘑鍒€?
鐢ㄦ埛涓婁紶鐨勫浘濡傛灉鏈潵灏辨潵鑷祫婧愬簱锛屾渶鍙潬鐨勬柟寮忎笉鏄鍒嗙被澶寸寽锛?鑰屾槸鎶婁笂浼犲浘涓庡簱鍐呭叏閮ㄦ湁鍥炬。妗堝仛鐗瑰緛鏈€杩戦偦锛氬悓涓€寮犲浘鐨勭壒寰佽窛绂绘帴杩?1锛?鏍囩鐩存帴鏉ヨ嚜鏈€鐩歌繎鐨勬。妗堛€傚搴撳鍥剧墖锛屽啀鐢卞垎绫绘ā鍨嬪厹搴曘€?"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import numpy as np
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
CACHE_PATH = Path(__file__).resolve().parent / "checkpoints" / "resnet18_gallery.npz"
META_PATH = Path(__file__).resolve().parent / "checkpoints" / "resnet18_gallery.json"
_LOCK = threading.RLock()
_MODEL = None
_TRANSFORM = None
_CACHE: dict | None = None


def _load_model():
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
        _TRANSFORM = transforms.Compose([
            transforms.Resize(256),
            transforms.CenterCrop(224),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
        ])
    return _MODEL, _TRANSFORM


def _embed(image: Image.Image) -> np.ndarray:
    import torch

    model, transform = _load_model()
    with torch.no_grad():
        vector = model(transform(image.convert("RGB")).unsqueeze(0)).squeeze(0).numpy()
    norm = np.linalg.norm(vector)
    return vector / max(norm, 1e-8)


def _reference_rows(db: Session):
    from app.models import Pattern, PatternImage

    rows = db.execute(
        select(Pattern.id, Pattern.motif_type, PatternImage.relative_path)
        .join(PatternImage, PatternImage.pattern_id == Pattern.id)
        .where(Pattern.has_image.is_(True))
        .order_by(Pattern.id, PatternImage.is_primary.desc(), PatternImage.id)
    ).all()
    result = []
    seen_paths = set()
    web_dir = ROOT / "frontend" / "public" / "patterns"
    for pattern_id, motif, relative in rows:
        path = (ROOT / relative).resolve() if relative else None
        if path and path.is_file() and path not in seen_paths:
            seen_paths.add(path)
            result.append((pattern_id, motif, path))
        # 网页纹样库里的 JPG/PNG 也要成为参考图，确保用户下载后再上传能精确命中
        for suffix in (".jpg", ".jpeg", ".png", ".webp"):
            web_path = web_dir / f"{pattern_id}{suffix}"
            if web_path.is_file() and web_path.resolve() not in seen_paths:
                seen_paths.add(web_path.resolve())
                result.append((pattern_id, motif, web_path.resolve()))
    return result


def _embed_batch(images: list[Image.Image]) -> np.ndarray:
    import torch

    model, transform = _load_model()
    prepared = []
    for image in images:
        # JPEG 鐢?draft 鍦ㄨВ鐮侀樁娈甸檷閲囨牱锛岄伩鍏嶅ぇ鍥捐В鐮佸崰婊″唴瀛?鏃堕棿
        try:
            image.draft("RGB", (320, 320))
        except Exception:
            pass
        prepared.append(transform(image.convert("RGB")))
    tensors = torch.stack(prepared)
    with torch.no_grad():
        vectors = model(tensors).numpy()
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.maximum(norms, 1e-8)


def build_cache(db: Session, force: bool = False) -> int:
    global _CACHE
    with _LOCK:
        rows = _reference_rows(db)
        if not force and CACHE_PATH.is_file() and META_PATH.is_file():
            try:
                meta = json.loads(META_PATH.read_text(encoding="utf-8"))
                if meta.get("count") == len(rows):
                    data = np.load(CACHE_PATH)
                    _CACHE = {
                        "vectors": data["vectors"],
                        "labels": data["labels"].astype(str),
                        "ids": data["ids"].astype(str),
                    }
                    return len(rows)
            except Exception:
                pass
        vectors, labels, ids = [], [], []
        batch_images, batch_rows = [], []
        for pattern_id, motif, path in rows:
            try:
                batch_images.append(Image.open(path))
                batch_rows.append((pattern_id, motif))
            except Exception:
                continue
            if len(batch_images) >= 24:
                vectors.extend(_embed_batch(batch_images))
                labels.extend(row[1] for row in batch_rows)
                ids.extend(row[0] for row in batch_rows)
                print(f"gallery {len(vectors)}/{len(rows)}", flush=True)
                batch_images, batch_rows = [], []
        if batch_images:
            vectors.extend(_embed_batch(batch_images))
            labels.extend(row[1] for row in batch_rows)
            ids.extend(row[0] for row in batch_rows)
        if not vectors:
            _CACHE = None
            return 0
        matrix = np.stack(vectors).astype(np.float32)
        np.savez_compressed(CACHE_PATH, vectors=matrix, labels=np.array(labels), ids=np.array(ids))
        META_PATH.write_text(
            json.dumps({"count": len(vectors), "dim": int(matrix.shape[1])}, ensure_ascii=False),
            encoding="utf-8",
        )
        _CACHE = {"vectors": matrix, "labels": np.array(labels), "ids": np.array(ids)}
        return len(vectors)


def _cache(db: Session) -> dict | None:
    if _CACHE is not None:
        return _CACHE
    build_cache(db)
    return _CACHE


def predict_gallery(db: Session, image: Image.Image, top_k: int = 10) -> list[dict]:
    cache = _cache(db)
    if not cache:
        return []
    query = _embed(image)
    similarities = cache["vectors"] @ query
    order = np.argsort(-similarities)[: max(top_k, 1)]
    # 杩戦偦鎸夌浉浼煎害鎶曠エ锛涘悓涓€寮犲浘鐨勭浉浼煎害閫氬父鎺ヨ繎 1
    weights: dict[str, float] = {}
    for index in order:
        label = str(cache["labels"][index])
        weight = float(max(0.0, similarities[index])) ** 4
        if index == order[0]:
            weight += 10.0  # 库内同图/近似图的最近邻标签优先，避免同类多图摊薄
        weights[label] = weights.get(label, 0.0) + weight
    total = sum(weights.values()) or 1.0
    return [
        {"label": label, "confidence": round(weight / total, 4)}
        for label, weight in sorted(weights.items(), key=lambda item: item[1], reverse=True)[:3]
    ]


def available() -> bool:
    return CACHE_PATH.is_file()

