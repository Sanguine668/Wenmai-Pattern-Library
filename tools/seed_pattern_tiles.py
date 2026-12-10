"""创建初始预置纹样切片库。

这些切片是自动裁出的初始样本；管理员可以通过 POST /api/tiles 继续上传
手工裁切、校对过的切片，创作端只从 pattern_tiles 中选取。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select  # noqa: E402

from app.config import PROJECT_ROOT, TILE_DIR  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.generation import CARRIER_PRIORITY, _reference_image_path, extract_pattern_crop  # noqa: E402
from app.models import Pattern, PatternTile, User  # noqa: E402


def main() -> None:
    Base.metadata.create_all(engine)
    TILE_DIR.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as db:
        admin = db.scalar(select(User).where(User.username == "admin"))
        existing = db.scalar(select(PatternTile.id).limit(1))
        if existing:
            print("pattern_tiles 已有数据，跳过")
            return
        patterns = db.scalars(
            select(Pattern).where(Pattern.has_image.is_(True)).order_by(Pattern.motif_type, Pattern.id)
        ).all()
        grouped: dict[str, list[Pattern]] = {}
        for pattern in patterns:
            grouped.setdefault(pattern.motif_type, []).append(pattern)
        count = 0
        for motif, items in grouped.items():
            items.sort(key=lambda item: (CARRIER_PRIORITY.get(item.carrier, 7), item.id))
            for pattern in items[:2]:
                path = _reference_image_path(pattern)
                if path is None:
                    continue
                try:
                    crop = extract_pattern_crop(path).convert("RGBA")
                except Exception:
                    continue
                filename = f"{pattern.id.replace('/', '-')}-{count}.png"
                crop.save(TILE_DIR / filename, "PNG", optimize=True)
                db.add(
                    PatternTile(
                        name=f"{pattern.name} · 纹样切片",
                        motif_type=pattern.motif_type,
                        dynasty=pattern.dynasty,
                        carrier=pattern.carrier,
                        image_path=f"data/pattern_tiles/{filename}",
                        source_pattern_id=pattern.id,
                        created_by=admin.id if admin else None,
                        is_active=True,
                    )
                )
                count += 1
        db.commit()
        print(f"created {count} tiles")


if __name__ == "__main__":
    main()
