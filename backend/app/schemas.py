from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator


class RegisterRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    email: str | None = None
    password: str = Field(min_length=6, max_length=128)

    @field_validator("username")
    @classmethod
    def strip_username(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("用户名不能为空")
        return cleaned

    @field_validator("display_name")
    @classmethod
    def strip_display_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("显示名称不能为空")
        return cleaned


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class ChatTurn(BaseModel):
    role: str = Field(default="user", max_length=16)
    content: str = Field(default="", max_length=2000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    history: list[ChatTurn] | None = None
    top_k: int | None = Field(default=None, ge=1, le=10)


class PatternWrite(BaseModel):
    name: str = Field(min_length=1, max_length=512)
    original_title: str | None = None
    motif_type: str = Field(default="其他", max_length=64)
    secondary: str | None = None
    dynasty: str = Field(default="年代未定", max_length=64)
    date_text: str | None = None
    century: str | None = None
    carrier: str = Field(default="其他", max_length=64)
    description: str | None = None
    source: str = Field(default="手工录入", max_length=64)
    source_id: str | None = None
    source_url: str | None = None
    license: str | None = None
    status: str = Field(default="confirmed", max_length=32)
    annotator: str | None = None
    notes: str | None = None
    dataset_origin: str | None = "后台编目"
    has_image: bool = False
    label_valid: bool = True
    image_url: str | None = None


class PatternPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=512)
    original_title: str | None = None
    motif_type: str | None = Field(default=None, max_length=64)
    secondary: str | None = None
    dynasty: str | None = Field(default=None, max_length=64)
    date_text: str | None = None
    century: str | None = None
    carrier: str | None = Field(default=None, max_length=64)
    description: str | None = None
    source: str | None = Field(default=None, max_length=64)
    source_url: str | None = None
    license: str | None = None
    status: str | None = Field(default=None, max_length=32)
    annotator: str | None = None
    notes: str | None = None
    dataset_origin: str | None = None
    has_image: bool | None = None
    label_valid: bool | None = None
    image_url: str | None = None


class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    email: str | None = None
    password: str = Field(min_length=6, max_length=128)
    is_admin: bool = False
    is_active: bool = True


class UserPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    email: str | None = None
    password: str | None = Field(default=None, min_length=6, max_length=128)
    is_admin: bool | None = None
    is_active: bool | None = None


class RecognitionConfirm(BaseModel):
    """确认识别结果时可以顺手改一个标签，留空则表示采纳 Top1。"""

    label: str | None = Field(default=None, max_length=64)


class GenerationCreate(BaseModel):
    mode: Literal["basic", "wallpaper", "product"] = "basic"
    motif: str = Field(default="花卉纹", min_length=1, max_length=64)
    style: str = Field(default="新中式", min_length=1, max_length=64)
    size: str = Field(default="1:1", max_length=16)
    quality: Literal["preview", "fine"] = "fine"
    colors: list[str] = Field(default_factory=list, max_length=3)
    reference_id: str | None = Field(default=None, max_length=128)
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    product_asset: str | None = Field(default=None, max_length=128)
    product_corners: list[list[float]] | None = None
    pattern_asset: str | None = Field(default=None, max_length=128)
    tile_id: int | None = Field(default=None, ge=1)

    @field_validator("colors")
    @classmethod
    def validate_colors(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for value in values:
            color = value.strip().upper()
            if not re.fullmatch(r"#[0-9A-F]{6}", color):
                raise ValueError("颜色必须是 #RRGGBB 格式")
            if color not in cleaned:
                cleaned.append(color)
        return cleaned

    @field_validator("product_corners")
    @classmethod
    def validate_product_corners(cls, values):
        if values is None:
            return values
        if len(values) != 4:
            raise ValueError("产品范围需要四个角点")
        for point in values:
            if len(point) != 2 or any(value < 0 or value > 1 for value in point):
                raise ValueError("产品角点必须是 0 到 1 的归一化坐标")
        return values

