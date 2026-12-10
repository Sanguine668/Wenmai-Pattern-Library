from __future__ import annotations

import io
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from PIL import Image, ImageOps
from sqlalchemy import case, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .config import (
    API_TITLE,
    API_VERSION,
    DEMO_USERNAME,
    GENERATION_DIR,
    PATTERN_UPLOAD_DIR,
    PRODUCT_DIR,
    PROJECT_ROOT,
    RECOGNITION_DIR,
    TILE_DIR,
)
from .database import Base, SessionLocal, engine, get_db
from .deps import get_current_user, get_optional_user, require_admin
from .diffusion import status as diffusion_status
from .generation import (
    CROP_DIR,
    SIZES,
    extract_pattern_crop,
    run_generation,
    serialize_generation,
    _reference_image_path,
)
from .importer import ensure_admin_user, ensure_demo_user, import_master_data
from .models import (
    BrowseLog,
    Favorite,
    GenerationTask,
    Pattern,
    PatternImage,
    PatternTile,
    RecognitionRecord,
    Tag,
    User,
)
from .ratelimit import (
    clear_failures,
    login_key,
    record_failure,
    remaining_lock_seconds,
)
from .schemas import (
    ChatRequest,
    GenerationCreate,
    LoginRequest,
    PatternPatch,
    PatternWrite,
    RecognitionConfirm,
    RegisterRequest,
    UserCreate,
    UserPatch,
)
from .security import (
    BEARER_CHALLENGE,
    create_access_token,
    hash_password,
    password_needs_rehash,
    verify_password,
)
from .serializers import serialize_pattern, serialize_user
from .recommendations import recommend
from .rag.service import get_rag_service


def ensure_browse_log_unique_index() -> None:
    """SQLite 下为浏览记录补 (user_id, pattern_id) 唯一索引，顺带清理历史重复。"""
    if engine.url.get_backend_name() != "sqlite":
        return
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM browse_logs WHERE id NOT IN "
                "(SELECT MAX(id) FROM browse_logs GROUP BY user_id, pattern_id)"
            )
        )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_browse_logs_user_pattern "
                "ON browse_logs (user_id, pattern_id)"
            )
        )


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    ensure_browse_log_unique_index()
    with SessionLocal() as db:
        ensure_demo_user(db)
        ensure_admin_user(db)
        # 上次进程被 OOM/重启打断时，running/queued 任务会永远卡住，启动时标为失败
        db.execute(
            update(GenerationTask)
            .where(GenerationTask.status.in_(("queued", "running")))
            .values(status="failed", error="后端重启，任务中断")
        )
        db.commit()
        count = db.scalar(select(func.count()).select_from(Pattern)) or 0
        if count == 0:
            import_master_data(db, reset=False, extract_colors=True)
    yield


app = FastAPI(
    title=API_TITLE,
    version=API_VERSION,
    description="中华传统纹样资源、图片、标签、用户与浏览收藏记录的增删改查接口。",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:4173",
        "http://localhost:4173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_pattern_or_404(db: Session, pattern_id: str) -> Pattern:
    pattern = db.scalar(
        select(Pattern)
        .where(Pattern.id == pattern_id)
        .options(
            selectinload(Pattern.images),
            selectinload(Pattern.tags),
        )
    )
    if pattern is None:
        raise HTTPException(status_code=404, detail="纹样记录不存在")
    return pattern


def get_user_or_404(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


def sync_pattern_tags(db: Session, pattern: Pattern) -> None:
    names = [
        ("motif", pattern.motif_type),
        ("secondary", pattern.secondary),
        ("dynasty", pattern.dynasty),
        ("carrier", pattern.carrier),
        ("status", pattern.status),
    ]
    tags = []
    for dimension, name in names:
        name = (name or "").strip()
        if not name:
            continue
        tag = db.scalar(select(Tag).where(Tag.dimension == dimension, Tag.name == name))
        if tag is None:
            tag = Tag(dimension=dimension, name=name)
            db.add(tag)
            db.flush()
        tags.append(tag)
    pattern.tags = tags


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    total = db.scalar(select(func.count()).select_from(Pattern)) or 0
    return {
        "status": "ok",
        "database": engine.url.get_backend_name(),
        "patterns": total,
    }


@app.post("/api/chat")
def chat(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    history = [turn.model_dump() for turn in (payload.history or [])]
    return get_rag_service().answer(
        db,
        payload.question,
        history=history,
        top_k=payload.top_k,
    )


@app.get("/api/chat/status")
def chat_status(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return get_rag_service().status(db)


@app.post("/api/chat/reindex")
def chat_reindex(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    service = get_rag_service()
    service.invalidate()
    return {"status": "ok", **service.status(db)}


@app.post("/api/auth/register", status_code=201)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    if db.scalar(select(User).where(User.username == payload.username)):
        raise HTTPException(status_code=409, detail="用户名已存在")
    if payload.email and db.scalar(select(User).where(User.email == payload.email)):
        raise HTTPException(status_code=409, detail="邮箱已被使用")
    user = User(
        username=payload.username,
        display_name=payload.display_name,
        email=payload.email or None,
        password_hash=hash_password(payload.password),
        is_admin=False,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"token": create_access_token(user), "user": serialize_user(user)}


@app.post("/api/auth/login")
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    limiter_key = login_key(
        payload.username, request.client.host if request.client else None
    )
    retry_after = remaining_lock_seconds(limiter_key)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="登录尝试过于频繁，请稍后再试",
            headers={"Retry-After": str(retry_after)},
        )
    user = db.scalar(select(User).where(User.username == payload.username))
    if user is None or not verify_password(payload.password, user.password_hash):
        record_failure(limiter_key)
        raise HTTPException(
            status_code=401,
            detail="用户名或密码不正确",
            headers=BEARER_CHALLENGE,
        )
    if not user.is_active:
        raise HTTPException(status_code=403, detail="账号已停用，请联系管理员")
    clear_failures(limiter_key)
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
        db.commit()
    return {"token": create_access_token(user), "user": serialize_user(user)}


@app.get("/api/auth/me")
def current_profile(user: User = Depends(get_current_user)):
    return serialize_user(user)


@app.get("/api/stats")
def stats(db: Session = Depends(get_db)):
    total = db.scalar(select(func.count()).select_from(Pattern)) or 0
    with_images = (
        db.scalar(select(func.count()).where(Pattern.has_image.is_(True))) or 0
    )
    trainable = (
        db.scalar(
            select(func.count()).where(
                Pattern.has_image.is_(True),
                Pattern.status == "confirmed",
                Pattern.label_valid.is_(True),
            )
        )
        or 0
    )
    discarded = (
        db.scalar(select(func.count()).where(Pattern.status == "discarded")) or 0
    )
    no_image = db.scalar(select(func.count()).where(Pattern.has_image.is_(False))) or 0
    return {
        "total": total,
        "withImages": with_images,
        "trainable": trainable,
        "discarded": discarded,
        "noImage": no_image,
    }


def pattern_conditions(
    *,
    keyword: str = "",
    motif: str = "",
    dynasty: str = "",
    carrier: str = "",
    source: str = "",
    status: str = "",
    has_image: bool | None = None,
    exclude: set[str] | None = None,
):
    skip = exclude or set()
    conditions = []
    if keyword.strip() and "keyword" not in skip:
        like = f"%{keyword.strip()}%"
        conditions.append(
            or_(
                Pattern.name.like(like),
                Pattern.original_title.like(like),
                Pattern.description.like(like),
                Pattern.source_id.like(like),
                Pattern.motif_type.like(like),
                Pattern.carrier.like(like),
                Pattern.secondary.like(like),
            )
        )
    if motif and "motif" not in skip:
        conditions.append(Pattern.motif_type == motif)
    if dynasty and "dynasty" not in skip:
        conditions.append(Pattern.dynasty == dynasty)
    if carrier and "carrier" not in skip:
        conditions.append(Pattern.carrier == carrier)
    if source and "source" not in skip:
        conditions.append(Pattern.source == source)
    if status and "status" not in skip:
        conditions.append(Pattern.status == status)
    if has_image is not None and "has_image" not in skip:
        conditions.append(Pattern.has_image.is_(has_image))
    return conditions


@app.get("/api/meta")
def meta(db: Session = Depends(get_db)):
    def grouped(column):
        rows = db.execute(
            select(column, func.count())
            .group_by(column)
            .order_by(func.count().desc(), column)
        ).all()
        return [
            {"label": value or "其他", "count": count}
            for value, count in rows
            if value
        ]

    def source_grouped():
        rows = db.execute(
            select(Pattern.source, func.count())
            .group_by(Pattern.source)
            .order_by(func.count().desc())
        ).all()
        labels = {
            "met": "大都会艺术博物馆",
            "cleveland": "克利夫兰艺术博物馆",
            "commons": "Wikimedia Commons",
            "artic": "芝加哥艺术博物馆",
            "dunhuang": "数字敦煌",
        }
        return [
            {"value": value, "label": labels.get(value, value), "count": count}
            for value, count in rows
        ]

    return {
        "motifs": grouped(Pattern.motif_type),
        "dynasties": grouped(Pattern.dynasty),
        "carriers": grouped(Pattern.carrier),
        "statuses": grouped(Pattern.status),
        "sources": source_grouped(),
    }


def facet_counts(db: Session, column, key: str, **filters) -> list[dict]:
    """某个维度的计数：应用除该维度外的所有筛选条件。"""
    conditions = pattern_conditions(exclude={key}, **filters)
    rows = db.execute(
        select(column, func.count()).where(*conditions).group_by(column)
    ).all()
    counts = {value: count for value, count in rows if value}
    global_rows = db.execute(
        select(column, func.count())
        .group_by(column)
        .order_by(func.count().desc(), column)
    ).all()
    return [
        {"label": value, "count": counts.get(value, 0)}
        for value, _ in global_rows
        if value
    ]


@app.get("/api/facets")
def facets(
    keyword: str = "",
    motif: str = "",
    dynasty: str = "",
    carrier: str = "",
    source: str = "",
    status: str = "",
    has_image: bool | None = None,
    db: Session = Depends(get_db),
):
    filters = {
        "keyword": keyword,
        "motif": motif,
        "dynasty": dynasty,
        "carrier": carrier,
        "source": source,
        "status": status,
        "has_image": has_image,
    }
    total = (
        db.scalar(
            select(func.count())
            .select_from(Pattern)
            .where(*pattern_conditions(**filters))
        )
        or 0
    )
    return {
        "motifs": facet_counts(db, Pattern.motif_type, "motif", **filters),
        "dynasties": facet_counts(db, Pattern.dynasty, "dynasty", **filters),
        "carriers": facet_counts(db, Pattern.carrier, "carrier", **filters),
        "total": total,
    }


@app.get("/api/patterns")
def list_patterns(
    keyword: str = "",
    motif: str = "",
    dynasty: str = "",
    carrier: str = "",
    source: str = "",
    status: str = "",
    has_image: bool | None = None,
    sort: str = "curated",
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    conditions = pattern_conditions(
        keyword=keyword,
        motif=motif,
        dynasty=dynasty,
        carrier=carrier,
        source=source,
        status=status,
        has_image=has_image,
    )

    total = db.scalar(select(func.count()).select_from(Pattern).where(*conditions)) or 0
    order = []
    if sort == "title":
        order.append(Pattern.name.asc())
    elif sort == "dynasty":
        order.extend([Pattern.dynasty.asc(), Pattern.name.asc()])
    elif sort == "latest":
        order.append(Pattern.updated_at.desc())
    else:
        order.extend(
            [
                case((Pattern.has_image.is_(True), 0), else_=1),
                Pattern.source.asc(),
                Pattern.source_id.asc(),
            ]
        )
    rows = db.scalars(
        select(Pattern)
        .where(*conditions)
        .options(selectinload(Pattern.images), selectinload(Pattern.tags))
        .order_by(*order)
        .offset(offset)
        .limit(limit)
    ).all()
    return {
        "items": [serialize_pattern(item) for item in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@app.get("/api/patterns/{pattern_id}/pattern-crop")
def pattern_crop(pattern_id: str, db: Session = Depends(get_db)):
    pattern = get_pattern_or_404(db, pattern_id)
    path = _reference_image_path(pattern)
    if path is None:
        raise HTTPException(status_code=404, detail="该档案暂无可用图片")
    CROP_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CROP_DIR / f"{pattern.id}.jpg"
    if not cache_path.is_file():
        crop = extract_pattern_crop(path).convert("RGB")
        crop.save(cache_path, "JPEG", quality=88, optimize=True)
    return FileResponse(
        cache_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/api/patterns/{pattern_id}")
def get_pattern(pattern_id: str, db: Session = Depends(get_db)):
    pattern = get_pattern_or_404(db, pattern_id)
    related_rows = db.scalars(
        select(Pattern)
        .where(
            Pattern.id != pattern.id,
            Pattern.has_image.is_(True),
            or_(
                Pattern.motif_type == pattern.motif_type,
                Pattern.dynasty == pattern.dynasty,
                Pattern.carrier == pattern.carrier,
            ),
        )
        .options(selectinload(Pattern.images), selectinload(Pattern.tags))
        .limit(4)
    ).all()
    return serialize_pattern(
        pattern,
        related=[serialize_pattern(item) for item in related_rows],
    )


@app.post("/api/patterns", status_code=201)
def create_pattern(
    payload: PatternWrite,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    source = payload.source or "manual"
    source_id = payload.source_id or uuid4().hex
    pattern_id = f"{source}-{source_id}"
    if db.get(Pattern, pattern_id) is not None:
        raise HTTPException(status_code=409, detail="该来源编号已存在")
    values = payload.model_dump(exclude={"image_url"})
    values["source_id"] = source_id
    pattern = Pattern(
        id=pattern_id,
        catalog=f"{source.upper()}-{source_id}",
        **values,
    )
    db.add(pattern)
    db.flush()
    if payload.image_url:
        db.add(
            PatternImage(
                pattern_id=pattern.id,
                external_url=payload.image_url,
                alt_text=pattern.name,
                is_primary=True,
                sort_order=0,
            )
        )
        pattern.has_image = True
    sync_pattern_tags(db, pattern)
    db.commit()
    return serialize_pattern(get_pattern_or_404(db, pattern.id))


@app.patch("/api/patterns/{pattern_id}")
def update_pattern(
    pattern_id: str,
    payload: PatternPatch,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    pattern = get_pattern_or_404(db, pattern_id)
    values = payload.model_dump(exclude_unset=True, exclude={"image_url"})
    for key, value in values.items():
        setattr(pattern, key, value)
    if payload.image_url is not None:
        primary = next((item for item in pattern.images if item.is_primary), None)
        if primary is None:
            primary = PatternImage(
                pattern_id=pattern.id,
                alt_text=pattern.name,
                is_primary=True,
                sort_order=0,
            )
            db.add(primary)
        primary.external_url = payload.image_url or None
        pattern.has_image = bool(payload.image_url) or any(
            item.relative_path for item in pattern.images
        )
    sync_pattern_tags(db, pattern)
    db.commit()
    return serialize_pattern(get_pattern_or_404(db, pattern.id))


@app.delete("/api/patterns/{pattern_id}", status_code=204)
def delete_pattern(
    pattern_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    pattern = get_pattern_or_404(db, pattern_id)
    db.delete(pattern)
    db.commit()


@app.get("/api/tiles")
def list_pattern_tiles(
    motif: str | None = None,
    limit: int = Query(default=24, ge=1, le=100),
    db: Session = Depends(get_db),
):
    stmt = select(PatternTile).where(PatternTile.is_active.is_(True))
    if motif:
        stmt = stmt.where(PatternTile.motif_type == motif)
    rows = db.scalars(stmt.order_by(PatternTile.id).limit(limit)).all()
    return {
        "items": [
            {
                "id": item.id,
                "name": item.name,
                "motif": item.motif_type,
                "dynasty": item.dynasty,
                "carrier": item.carrier,
                "image": f"/api/tile-assets/{item.id}",
                "sourcePatternId": item.source_pattern_id,
            }
            for item in rows
        ]
    }


@app.get("/api/tile-assets/{tile_id}")
def pattern_tile_asset(tile_id: int, db: Session = Depends(get_db)):
    tile = db.get(PatternTile, tile_id)
    if tile is None or not tile.is_active:
        raise HTTPException(status_code=404, detail="纹样切片不存在")
    path = (PROJECT_ROOT / tile.image_path).resolve()
    if not path.is_relative_to(PROJECT_ROOT) or not path.is_file():
        raise HTTPException(status_code=404, detail="纹样切片文件不存在")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.post("/api/tiles", status_code=201)
async def create_pattern_tile(
    file: UploadFile = File(...),
    name: str = Form(...),
    motif_type: str = Form("花卉纹"),
    dynasty: str = Form("年代未定"),
    carrier: str = Form("织锦"),
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="请上传图片文件")
    raw = await file.read(12 * 1024 * 1024 + 1)
    if len(raw) > 12 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="纹样切片不能超过 12MB")
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source).convert("RGBA")
    except Exception as error:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="图片无法解析") from error
    image.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
    TILE_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}.png"
    image.save(TILE_DIR / filename, "PNG", optimize=True)
    tile = PatternTile(
        name=name.strip()[:256] or "未命名纹样切片",
        motif_type=motif_type.strip()[:64] or "其他",
        dynasty=dynasty.strip()[:64] or "年代未定",
        carrier=carrier.strip()[:64] or "织锦",
        image_path=f"data/pattern_tiles/{filename}",
        created_by=user.id,
        is_active=True,
    )
    db.add(tile)
    db.commit()
    db.refresh(tile)
    return {"id": tile.id, "name": tile.name, "image": f"/api/tile-assets/{tile.id}"}


@app.post("/api/generations/pattern-upload", status_code=201)
async def upload_pattern_image(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="请上传图片文件")
    raw = await file.read(12 * 1024 * 1024 + 1)
    if len(raw) > 12 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="纹样图片不能超过 12MB")
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source).convert("RGBA")
    except Exception as error:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="图片无法解析") from error
    image.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
    PATTERN_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}.png"
    image.save(PATTERN_UPLOAD_DIR / filename, "PNG", optimize=True)
    return {"filename": filename, "width": image.width, "height": image.height}


@app.post("/api/generations/product-upload", status_code=201)
async def upload_product_image(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="请上传图片文件")
    raw = await file.read(12 * 1024 * 1024 + 1)
    if len(raw) > 12 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="产品图片不能超过 12MB")
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
    except Exception as error:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="图片无法解析") from error
    image.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
    PRODUCT_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}.jpg"
    image.save(PRODUCT_DIR / filename, "JPEG", quality=92, optimize=True)
    return {"filename": filename, "width": image.width, "height": image.height}


@app.post("/api/generations", status_code=202)
def create_generation(
    payload: GenerationCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    sizes = SIZES.get(payload.mode, {})
    if payload.size not in sizes:
        payload.size = next(iter(sizes))
    if payload.product_asset and not re.fullmatch(r"[A-Za-z0-9_-]+\.jpg", payload.product_asset):
        raise HTTPException(status_code=400, detail="产品图片标识无效")
    if payload.product_asset and not (PRODUCT_DIR / payload.product_asset).is_file():
        raise HTTPException(status_code=400, detail="产品图片不存在，请重新上传")
    if payload.pattern_asset and not re.fullmatch(r"[A-Za-z0-9_-]+\.png", payload.pattern_asset):
        raise HTTPException(status_code=400, detail="纹样图片标识无效")
    if payload.pattern_asset and not (PATTERN_UPLOAD_DIR / payload.pattern_asset).is_file():
        raise HTTPException(status_code=400, detail="纹样图片不存在，请重新裁切")
    tile = None
    if payload.tile_id is not None:
        tile = db.get(PatternTile, payload.tile_id)
        if tile is None or not tile.is_active:
            raise HTTPException(status_code=400, detail="预置纹样切片不存在")
    task = GenerationTask(
        user_id=user.id,
        mode=payload.mode,
        motif=payload.motif,
        style=payload.style,
        size=payload.size,
        quality=payload.quality,
        params_json={
            "mode": payload.mode,
            "motif": payload.motif,
            "style": payload.style,
            "size": payload.size,
            "quality": payload.quality,
            "colors": payload.colors,
            "referenceId": payload.reference_id,
            "seed": payload.seed,
            "productAsset": payload.product_asset,
            "productCorners": payload.product_corners,
            "patternAsset": payload.pattern_asset,
            "tileId": payload.tile_id,
        },
        status="queued",
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    background_tasks.add_task(run_generation, task.id)
    return serialize_generation(task)


@app.get("/api/generations")
def list_generations(
    limit: int = Query(default=8, ge=1, le=30),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    rows = db.scalars(
        select(GenerationTask)
        .where(GenerationTask.user_id == user.id)
        .order_by(GenerationTask.created_at.desc(), GenerationTask.id.desc())
        .limit(limit)
    ).all()
    return {"items": [serialize_generation(item) for item in rows]}


@app.get("/api/generations/model-status")
def generation_model_status():
    return diffusion_status()


@app.get("/api/generations/{task_id}")
def get_generation(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    task = db.get(GenerationTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="生成任务不存在")
    if task.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="无权查看该生成任务")
    return serialize_generation(task)


@app.get("/api/generation-assets/{filename}")
def generation_asset(filename: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]+\.png", filename):
        raise HTTPException(status_code=404, detail="生成图片不存在")
    path = GENERATION_DIR / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="生成图片不存在")
    return FileResponse(path, media_type="image/png")


@app.get("/api/images/{image_id}")
def serve_image(image_id: int, db: Session = Depends(get_db)):
    image = db.get(PatternImage, image_id)
    if image is None or not image.relative_path:
        raise HTTPException(status_code=404, detail="图片不存在")
    path = (PROJECT_ROOT / image.relative_path).resolve()
    if not path.is_relative_to(PROJECT_ROOT) or not path.is_file():
        raise HTTPException(status_code=404, detail="图片文件不存在")
    if path.suffix.lower() in {".tif", ".tiff"}:
        cache_dir = PROJECT_ROOT / "data" / "image_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path = cache_dir / f"{image.id}-{path.stat().st_mtime_ns}.jpg"
        if not cache_path.is_file():
            try:
                with Image.open(path) as source:
                    frame = ImageOps.exif_transpose(source)
                    frame.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
                    if frame.mode in ("RGBA", "LA") or (
                        frame.mode == "P" and "transparency" in frame.info
                    ):
                        rgba = frame.convert("RGBA")
                        background = Image.new("RGB", rgba.size, (245, 244, 239))
                        background.paste(rgba, mask=rgba.getchannel("A"))
                        frame = background
                    else:
                        frame = frame.convert("RGB")
                    temp_path = cache_dir / f".{uuid4().hex}.tmp"
                    frame.save(temp_path, "JPEG", quality=88, optimize=True)
                    temp_path.replace(cache_path)
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(status_code=500, detail="图片转换失败") from exc
        return FileResponse(
            cache_path,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400"},
            filename=cache_path.name,
        )
    return FileResponse(
        path,
        headers={"Cache-Control": "public, max-age=86400"},
        filename=path.name,
    )


def serialize_recognition(record: RecognitionRecord) -> dict:
    return {
        "id": record.id,
        "filename": record.filename,
        "image": f"/api/recognition-assets/{Path(record.image_path).name}",
        "topLabel": record.top_label,
        "provider": record.provider,
        "predictions": record.predictions_json or [],
        "matches": record.matches_json or [],
        "confirmedLabel": record.confirmed_label,
        "createdAt": record.created_at.isoformat() if record.created_at else None,
    }


def store_recognition_image(file_bytes: bytes) -> str:
    """把上传原图压到 900px 内的 JPEG 留档，返回相对项目根目录的路径。"""
    RECOGNITION_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}.jpg"
    with Image.open(io.BytesIO(file_bytes)) as source:
        frame = ImageOps.exif_transpose(source).convert("RGB")
        frame.thumbnail((900, 900), Image.Resampling.LANCZOS)
        frame.save(RECOGNITION_DIR / filename, "JPEG", quality=86, optimize=True)
    return f"data/recognition_uploads/{filename}"


@app.post("/api/recognize")
async def recognize_pattern(
    file: UploadFile = File(..., description="待识别的纹样图片"),
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    """上传纹样图片，自动识别分类并返回同类型匹配纹样；登录用户会留档到个人中心。"""
    allowed_types = {"image/jpeg", "image/jpg", "image/png", "image/webp", "image/bmp"}
    if file.content_type not in allowed_types:
        raise HTTPException(status_code=400, detail="仅支持 JPG/PNG/WebP/BMP 格式的图片文件")
    file_bytes = await file.read(10 * 1024 * 1024 + 1)
    if len(file_bytes) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="图片大小不能超过10MB")
    try:
        with Image.open(io.BytesIO(file_bytes)) as img:
            try:
                from ml import model_available, predict as pattern_predict
                from ml.fallback import predict_fallback
                from ml.gallery import available as gallery_available, predict_gallery
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(
                    status_code=503,
                    detail="识别模块未安装，请安装 torch、torchvision 后重启后端",
                ) from exc
            predictions = []
            if gallery_available():
                try:
                    predictions = predict_gallery(db, img)
                    provider = "resnet18-gallery"
                except Exception:
                    predictions = []
            if not predictions and model_available():
                predictions = pattern_predict(img, top_k=3)
                try:
                    from ml.inference import current_model_name

                    provider = current_model_name()
                except Exception:
                    provider = "resnet18-all"
            elif not predictions:
                predictions = predict_fallback(db, img, top_k=3)
                provider = "resnet18-fallback"
            # 识别完成后立即释放模型，避免和生成模型同时占用内存
            try:
                from ml.inference import release_models

                release_models()
            except Exception:
                pass
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="图片文件损坏或无法正常解析") from exc

    top_label = predictions[0]["label"]
    match_rows = db.scalars(
        select(Pattern)
        .where(
            Pattern.motif_type == top_label,
            Pattern.has_image.is_(True),
            Pattern.status == "confirmed",
        )
        .options(selectinload(Pattern.images), selectinload(Pattern.tags))
        .limit(8)
    ).all()
    matches = [serialize_pattern(item) for item in match_rows]

    record_id = None
    if user is not None:
        try:
            image_path = store_recognition_image(file_bytes)
        except Exception:  # noqa: BLE001
            image_path = None
        if image_path:
            record = RecognitionRecord(
                user_id=user.id,
                filename=(file.filename or "未命名图片")[:256],
                image_path=image_path,
                top_label=top_label,
                provider=provider,
                predictions_json=[
                    {"label": item["label"], "confidence": item["confidence"]}
                    for item in predictions
                ],
                matches_json=[
                    {
                        "id": item["id"],
                        "name": item["name"],
                        "image": item["image"],
                        "motifType": item["motifType"],
                        "dynasty": item["dynasty"],
                        "carrier": item["carrier"],
                    }
                    for item in matches[:4]
                ],
            )
            db.add(record)
            db.commit()
            db.refresh(record)
            record_id = record.id

    return {
        "predictions": predictions,
        "topLabel": top_label,
        "provider": provider,
        "matches": matches,
        "recordId": record_id,
    }


@app.get("/api/me/recognitions")
def list_my_recognitions(
    limit: int = Query(default=24, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    rows = db.scalars(
        select(RecognitionRecord)
        .where(RecognitionRecord.user_id == user.id)
        .order_by(RecognitionRecord.created_at.desc(), RecognitionRecord.id.desc())
        .limit(limit)
    ).all()
    total = db.scalar(
        select(func.count()).select_from(RecognitionRecord).where(
            RecognitionRecord.user_id == user.id
        )
    )
    return {"items": [serialize_recognition(item) for item in rows], "total": total or 0}


@app.post("/api/me/recognitions/{record_id}/confirm")
def confirm_my_recognition(
    record_id: int,
    payload: RecognitionConfirm | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    record = db.get(RecognitionRecord, record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="识别记录不存在")
    if record.user_id != user.id:
        raise HTTPException(status_code=403, detail="无权操作该识别记录")
    label = ((payload.label if payload else None) or record.top_label).strip()
    if not label:
        raise HTTPException(status_code=400, detail="标签不能为空")
    record.confirmed_label = label[:64]
    db.commit()
    db.refresh(record)
    return serialize_recognition(record)


@app.delete("/api/me/recognitions/{record_id}", status_code=204)
def delete_my_recognition(
    record_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    record = db.get(RecognitionRecord, record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="识别记录不存在")
    if record.user_id != user.id:
        raise HTTPException(status_code=403, detail="无权操作该识别记录")
    path = (PROJECT_ROOT / record.image_path).resolve()
    db.delete(record)
    db.commit()
    if path.is_relative_to(RECOGNITION_DIR) and path.is_file():
        path.unlink(missing_ok=True)


@app.get("/api/recognition-assets/{filename}")
def recognition_asset(filename: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]+\.jpg", filename):
        raise HTTPException(status_code=404, detail="识别图片不存在")
    path = RECOGNITION_DIR / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="识别图片不存在")
    return FileResponse(
        path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"}
    )


@app.get("/api/me/recommendations")
def my_recommendations(
    limit: int = Query(6, ge=1, le=20),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return recommend(db, user, limit)


@app.get("/api/tags")
def list_tags(db: Session = Depends(get_db)):
    rows = db.execute(
        select(Tag.dimension, Tag.name, func.count())
        .join(Tag.patterns)
        .group_by(Tag.id, Tag.dimension, Tag.name)
        .order_by(Tag.dimension, func.count().desc())
    ).all()
    return [
        {"dimension": dimension, "name": name, "count": count}
        for dimension, name, count in rows
    ]


@app.get("/api/users")
def list_users(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    return [serialize_user(item) for item in db.scalars(select(User).order_by(User.id)).all()]


@app.post("/api/users", status_code=201)
def create_user(
    payload: UserCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    if db.scalar(select(User).where(User.username == payload.username)):
        raise HTTPException(status_code=409, detail="用户名已存在")
    if payload.email and db.scalar(select(User).where(User.email == payload.email)):
        raise HTTPException(status_code=409, detail="邮箱已被使用")
    user = User(
        username=payload.username,
        display_name=payload.display_name,
        email=payload.email or None,
        password_hash=hash_password(payload.password),
        is_admin=payload.is_admin,
        is_active=payload.is_active,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return serialize_user(user)


@app.get("/api/users/{user_id}")
def get_user(
    user_id: int,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    user = get_user_or_404(db, user_id)
    if current.id != user.id and not current.is_admin:
        raise HTTPException(status_code=403, detail="无权查看其他用户")
    return serialize_user(user)


def assert_self_or_admin(current: User, user: User) -> None:
    if current.id != user.id and not current.is_admin:
        raise HTTPException(status_code=403, detail="无权操作其他用户")


@app.patch("/api/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserPatch,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    user = get_user_or_404(db, user_id)
    assert_self_or_admin(current, user)
    values = payload.model_dump(exclude_unset=True, exclude={"password"})
    if "email" in values:
        values["email"] = values["email"] or None
        if values["email"] and db.scalar(
            select(User).where(
                User.email == values["email"], User.id != user.id
            )
        ):
            raise HTTPException(status_code=409, detail="邮箱已被使用")
    privileged = {"is_admin", "is_active"} & set(values)
    if user.username == DEMO_USERNAME and (privileged or payload.password is not None):
        raise HTTPException(
            status_code=400, detail="游客兜底账号的权限与密码不能修改"
        )
    if privileged:
        if not current.is_admin:
            raise HTTPException(status_code=403, detail="只有管理员可以修改账号权限")
        if user.id == current.id:
            if values.get("is_admin") is False:
                raise HTTPException(status_code=400, detail="不能取消自己的管理员身份")
            if values.get("is_active") is False:
                raise HTTPException(status_code=400, detail="不能停用当前登录账号")
    for key, value in values.items():
        setattr(user, key, value)
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
    db.commit()
    db.refresh(user)
    return serialize_user(user)


@app.delete("/api/users/{user_id}", status_code=204)
def delete_user(
    user_id: int,
    db: Session = Depends(get_db),
    current: User = Depends(require_admin),
):
    user = get_user_or_404(db, user_id)
    if user.id == current.id:
        raise HTTPException(status_code=400, detail="不能删除当前登录账号")
    if user.username == DEMO_USERNAME:
        raise HTTPException(status_code=400, detail="演示用户不能删除")
    db.delete(user)
    db.commit()


def get_demo_user(db: Session) -> User:
    user = db.scalar(select(User).where(User.username == DEMO_USERNAME))
    if user is None or not user.is_active:
        raise HTTPException(status_code=503, detail="游客账号尚未就绪")
    return user


def resolve_actor(db: Session, user: User | None) -> User:
    """登录用户操作自己的数据；未登录时回落到 demo 游客账号。"""
    return user if user is not None else get_demo_user(db)


def favorites_payload(db: Session, user_id: int) -> dict:
    rows = db.scalars(
        select(Pattern)
        .join(Favorite, Favorite.pattern_id == Pattern.id)
        .where(Favorite.user_id == user_id)
        .options(selectinload(Pattern.images), selectinload(Pattern.tags))
        .order_by(Favorite.created_at.desc())
    ).all()
    return {"items": [serialize_pattern(item) for item in rows]}


def add_favorite_row(db: Session, user_id: int, pattern_id: str) -> dict:
    get_pattern_or_404(db, pattern_id)
    favorite = db.get(Favorite, (user_id, pattern_id))
    if favorite is None:
        db.add(Favorite(user_id=user_id, pattern_id=pattern_id))
        try:
            db.commit()
        except IntegrityError:
            # 并发重复收藏时主键冲突，回滚即视为已收藏。
            db.rollback()
    return {"favorited": True}


def remove_favorite_row(db: Session, user_id: int, pattern_id: str) -> None:
    favorite = db.get(Favorite, (user_id, pattern_id))
    if favorite is not None:
        db.delete(favorite)
        db.commit()


def record_view_row(db: Session, user_id: int, pattern_id: str, referer: str | None) -> dict:
    get_pattern_or_404(db, pattern_id)
    recent = db.scalar(
        select(BrowseLog).where(
            BrowseLog.user_id == user_id,
            BrowseLog.pattern_id == pattern_id,
        )
    )
    viewed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    if recent is None:
        db.add(
            BrowseLog(
                user_id=user_id,
                pattern_id=pattern_id,
                referer=referer,
                viewed_at=viewed_at,
            )
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            recent = db.scalar(
                select(BrowseLog).where(
                    BrowseLog.user_id == user_id,
                    BrowseLog.pattern_id == pattern_id,
                )
            )
            if recent is not None:
                recent.viewed_at = viewed_at
                recent.referer = referer
                db.commit()
    else:
        recent.viewed_at = viewed_at
        recent.referer = referer
        db.commit()
    return {"recorded": True}


def history_payload(db: Session, user_id: int, limit: int) -> dict:
    rows = db.execute(
        select(Pattern, BrowseLog.viewed_at)
        .join(BrowseLog, BrowseLog.pattern_id == Pattern.id)
        .where(BrowseLog.user_id == user_id)
        .options(selectinload(Pattern.images), selectinload(Pattern.tags))
        .order_by(BrowseLog.viewed_at.desc(), BrowseLog.id.desc())
        .limit(limit)
    ).all()
    return {
        "items": [
            {**serialize_pattern(pattern), "viewedAt": viewed_at.isoformat()}
            for pattern, viewed_at in rows
        ]
    }


@app.get("/api/me/favorites")
def list_my_favorites(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return favorites_payload(db, user.id)


@app.post("/api/me/favorites/{pattern_id}", status_code=201)
def add_my_favorite(
    pattern_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return add_favorite_row(db, user.id, pattern_id)


@app.delete("/api/me/favorites/{pattern_id}", status_code=204)
def remove_my_favorite(
    pattern_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    remove_favorite_row(db, user.id, pattern_id)


@app.get("/api/me/history")
def my_history(
    limit: int = Query(default=30, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    actor = resolve_actor(db, user)
    return history_payload(db, actor.id, limit)


@app.post("/api/me/views/{pattern_id}", status_code=201)
def record_my_view(
    pattern_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    actor = resolve_actor(db, user)
    return record_view_row(db, actor.id, pattern_id, request.headers.get("referer"))


@app.get("/api/users/{user_id}/favorites")
def list_favorites(
    user_id: int,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    user = get_user_or_404(db, user_id)
    assert_self_or_admin(current, user)
    return favorites_payload(db, user_id)


@app.post("/api/users/{user_id}/favorites/{pattern_id}", status_code=201)
def add_favorite(
    user_id: int,
    pattern_id: str,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    user = get_user_or_404(db, user_id)
    assert_self_or_admin(current, user)
    return add_favorite_row(db, user_id, pattern_id)


@app.delete("/api/users/{user_id}/favorites/{pattern_id}", status_code=204)
def remove_favorite(
    user_id: int,
    pattern_id: str,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    user = get_user_or_404(db, user_id)
    assert_self_or_admin(current, user)
    remove_favorite_row(db, user_id, pattern_id)


@app.post("/api/users/{user_id}/views/{pattern_id}", status_code=201)
def record_view(
    user_id: int,
    pattern_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    user = get_user_or_404(db, user_id)
    assert_self_or_admin(current, user)
    return record_view_row(db, user_id, pattern_id, request.headers.get("referer"))


@app.get("/api/users/{user_id}/history")
def browse_history(
    user_id: int,
    limit: int = Query(default=30, ge=1, le=100),
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    user = get_user_or_404(db, user_id)
    assert_self_or_admin(current, user)
    return history_payload(db, user_id, limit)

