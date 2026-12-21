# -*- coding: utf-8 -*-
"""Небольшие общие помощники."""
from __future__ import annotations

from datetime import datetime, timezone


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def mask_inn(value: str | None) -> str | None:
    if not value:
        return None
    value = str(value)
    if len(value) <= 4:
        return "****"
    if len(value) <= 8:
        return value[:2] + "****" + value[-2:]
    return value[:4] + "****" + value[-4:]


def mask_phone(value: str | None) -> str | None:
    if not value:
        return None
    digits = "".join(ch for ch in str(value) if ch.isdigit() or ch == "+")
    if len(digits) <= 4:
        return "****"
    return digits[:2] + "*" * max(4, len(digits) - 4) + digits[-2:]


def json_error_payload(error: Exception) -> dict:
    """Единый формат ошибки для CLI и агента."""
    from .errors import ToolError

    if isinstance(error, ToolError):
        return {"ok": False, "error": error.to_dict()}
    return {
        "ok": False,
        "error": {
            "code": "unexpected_error",
            "message": str(error) or error.__class__.__name__,
        },
    }
