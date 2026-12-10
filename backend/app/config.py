from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_local_env() -> None:
    """读取 backend/.env 与 backend/.env.local，不覆盖已有环境变量。"""
    for name in (".env", ".env.local"):
        path = PROJECT_ROOT / "backend" / name
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            entry = line.strip()
            if not entry or entry.startswith("#") or "=" not in entry:
                continue
            key, _, value = entry.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


_load_local_env()

DATA_FILE = PROJECT_ROOT / "data_master" / "all_records_final_annotated.csv"
DATABASE_DIR = PROJECT_ROOT / "data"
DATABASE_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_DATABASE_URL = f"sqlite:///{(DATABASE_DIR / 'wenmai.db').as_posix()}"
DATABASE_URL = os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
DEMO_USERNAME = os.getenv("DEMO_USERNAME", "demo")
GENERATION_DIR = PROJECT_ROOT / "data" / "generations"
PRODUCT_DIR = PROJECT_ROOT / "data" / "product_uploads"
PATTERN_UPLOAD_DIR = PROJECT_ROOT / "data" / "pattern_uploads"
RECOGNITION_DIR = PROJECT_ROOT / "data" / "recognition_uploads"
TILE_DIR = PROJECT_ROOT / "data" / "pattern_tiles"
GENERATION_PROVIDER = os.getenv("WENMAI_GENERATION_PROVIDER", "procedural")
API_TITLE = "中华纹脉资源库 API"
API_VERSION = "1.0.0"

# 认证配置：密钥优先取环境变量，否则生成一次并落盘到 data/.jwt_secret。
JWT_ALGORITHM = "HS256"
JWT_SECRET_FILE = DATABASE_DIR / ".jwt_secret"


def _resolve_jwt_secret() -> str:
    configured = os.getenv("WENMAI_JWT_SECRET", "").strip()
    if configured:
        if len(configured) < 32:
            print(
                "[auth] WENMAI_JWT_SECRET 长度不足 32，建议更换为更长的随机密钥。",
                file=sys.stderr,
                flush=True,
            )
        return configured

    try:
        existing = JWT_SECRET_FILE.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    except FileNotFoundError:
        pass

    generated = secrets.token_urlsafe(48)
    try:
        fd = os.open(JWT_SECRET_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(generated)
        return generated
    except FileExistsError:
        existing = JWT_SECRET_FILE.read_text(encoding="utf-8").strip()
        if existing:
            return existing
        return generated
    except OSError as error:
        print(
            f"[auth] 无法写入 {JWT_SECRET_FILE}（{error}），本次使用临时密钥；"
            "重启后已签发令牌会失效，请配置 WENMAI_JWT_SECRET。",
            file=sys.stderr,
            flush=True,
        )
        return generated


JWT_SECRET = _resolve_jwt_secret()
TOKEN_MINUTES = int(os.getenv("WENMAI_TOKEN_MINUTES", "720"))

# 管理员账号：密码只从环境变量或初始化文件读取，代码中不再内置默认口令。
ADMIN_USERNAME = os.getenv("WENMAI_ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("WENMAI_ADMIN_PASSWORD", "").strip()
ADMIN_PASSWORD_FILE = DATABASE_DIR / "admin-initial-password.txt"
ADMIN_DISPLAY_NAME = os.getenv("WENMAI_ADMIN_DISPLAY_NAME", "系统管理员")
ADMIN_EMAIL = os.getenv("WENMAI_ADMIN_EMAIL", "admin@wenmai.local")

# RAG 智能问答
RAG_EMBED_BACKEND = os.getenv("WENMAI_RAG_EMBED_BACKEND", "auto").strip().lower()
RAG_EMBED_MODEL = os.getenv("WENMAI_RAG_EMBED_MODEL", "BAAI/bge-small-zh-v1.5")
RAG_ENABLE_RERANK = os.getenv("WENMAI_RAG_ENABLE_RERANK", "0").strip() in {"1", "true", "True"}
RAG_RERANK_MODEL = os.getenv("WENMAI_RAG_RERANK_MODEL", "BAAI/bge-reranker-base")
RAG_RECALL_K = int(os.getenv("WENMAI_RAG_RECALL_K", "20"))
RAG_TOP_K = int(os.getenv("WENMAI_RAG_TOP_K", "6"))
RAG_RRF_K = int(os.getenv("WENMAI_RAG_RRF_K", "60"))
RAG_MAX_CONTEXT_CHARS = int(os.getenv("WENMAI_RAG_MAX_CONTEXT_CHARS", "2600"))

LLM_BASE_URL = os.getenv("WENMAI_LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
LLM_API_KEY = os.getenv("WENMAI_LLM_API_KEY", "").strip()
LLM_MODEL = os.getenv("WENMAI_LLM_MODEL", "deepseek-chat")
LLM_TIMEOUT = float(os.getenv("WENMAI_LLM_TIMEOUT", "30"))

# SiliconFlow / Kwai-Kolors 图像生成
SILICONFLOW_BASE_URL = os.getenv("WENMAI_SILICONFLOW_BASE_URL", "https://api.siliconflow.cn/v1").rstrip("/")
SILICONFLOW_API_KEY = os.getenv("WENMAI_SILICONFLOW_API_KEY", "").strip()
KOLORS_MODEL = os.getenv("WENMAI_KOLORS_MODEL", "Kwai-Kolors/Kolors")
KOLORS_TIMEOUT = float(os.getenv("WENMAI_KOLORS_TIMEOUT", "180"))
