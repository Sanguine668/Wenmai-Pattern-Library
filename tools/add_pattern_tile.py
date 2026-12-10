"""把手工裁好的纹样切片加入预置库。

用法：
  python tools/add_pattern_tile.py "D:\tiles\牡丹.png" --name "牡丹纹切片" --motif "花卉纹" --dynasty "清" --carrier "织锦"
"""
from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from PIL import Image, ImageOps  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.config import TILE_DIR  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.models import PatternTile, User  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("image")
    parser.add_argument("--name", required=True)
    parser.add_argument("--motif", default="花卉纹")
    parser.add_argument("--dynasty", default="年代未定")
    parser.add_argument("--carrier", default="织锦")
    args = parser.parse_args()

    source = Path(args.image)
    if not source.is_file():
        raise SystemExit(f"找不到文件：{source}")
    Base.metadata.create_all(engine)
    TILE_DIR.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as probe:
        image = ImageOps.exif_transpose(probe).convert("RGBA")
    image.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
    filename = f"{uuid.uuid4().hex}.png"
    image.save(TILE_DIR / filename, "PNG", optimize=True)
    with SessionLocal() as db:
        admin = db.scalar(select(User).where(User.username == "admin"))
        tile = PatternTile(
            name=args.name,
            motif_type=args.motif,
            dynasty=args.dynasty,
            carrier=args.carrier,
            image_path=f"data/pattern_tiles/{filename}",
            created_by=admin.id if admin else None,
            is_active=True,
        )
        db.add(tile)
        db.commit()
        print(f"tile_id={tile.id} {tile.name}")


if __name__ == "__main__":
    main()
