"""Pydantic-схемы in-app уведомлений."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    type: str
    title: str
    body: str = ""
    data: dict[str, Any] | None = None
    created_at: datetime
    read_at: datetime | None = None


class NotificationListOut(BaseModel):
    items: list[NotificationOut] = Field(default_factory=list)
    unread_count: int = 0


class NotificationReadAllOut(BaseModel):
    updated: int = 0
    unread_count: int = 0


__all__ = ["NotificationListOut", "NotificationOut", "NotificationReadAllOut"]
