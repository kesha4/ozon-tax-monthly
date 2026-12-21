# -*- coding: utf-8 -*-
"""Ошибки и коды возврата инструмента."""
from __future__ import annotations

from typing import Any


class ToolError(Exception):
    """Базовая ошибка с машинно-читаемым кодом и кодом возврата CLI."""

    default_code = "tool_error"
    default_exit_code = 1

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        exit_code: int | None = None,
    ) -> None:
        self.message = message
        self.code = code or self.default_code
        self.details = details
        self.exit_code = exit_code if exit_code is not None else self.default_exit_code
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            result["details"] = self.details
        return result


class ConfigError(ToolError):
    default_code = "config_error"
    default_exit_code = 2


class PlanValidationError(ToolError):
    default_code = "plan_validation_error"
    default_exit_code = 2


class PlanChangedError(PlanValidationError):
    """Файл плана изменился после начала работы с ним."""

    default_code = "plan_changed"


class ReceiptNotFoundError(ToolError):
    default_code = "receipt_not_found"
    default_exit_code = 2


class ConfirmationRequiredError(ToolError):
    default_code = "confirmation_required"
    default_exit_code = 10


class AuthRequiredError(ToolError):
    default_code = "auth_required"
    default_exit_code = 3


class UnresolvedReceiptError(ToolError):
    default_code = "receipt_unresolved"
    default_exit_code = 4


class ReceiptStateError(ToolError):
    default_code = "receipt_state_error"
    default_exit_code = 4


class ApiError(ToolError):
    default_code = "api_error"
    default_exit_code = 5


class ArtifactError(ToolError):
    default_code = "artifact_error"
    default_exit_code = 6


class LockError(ToolError):
    default_code = "lock_busy"
    default_exit_code = 5


class GatewayReceiptUnknown(ToolError):
    """Создание чека начато, но результат не подтверждён."""

    default_code = "receipt_creation_unknown"
    default_exit_code = 4

    def __init__(
        self,
        message: str,
        *,
        payload: dict[str, Any] | None = None,
        api_code: str | None = None,
        response: Any = None,
        code: str | None = None,
    ) -> None:
        self.payload = payload
        self.api_code = api_code
        self.response = response
        super().__init__(message, code=code or self.default_code)


class DuplicateReceipt(GatewayReceiptUnknown):
    """ФНС вернула receipt.duplication; результат попытки не подтверждён."""

    default_code = "receipt_duplicate"

    def __init__(
        self,
        message: str,
        *,
        payload: dict[str, Any] | None = None,
        api_code: str | None = None,
        response: Any = None,
    ) -> None:
        super().__init__(
            message,
            payload=payload,
            api_code=api_code,
            response=response,
            code=self.default_code,
        )
