# -*- coding: utf-8 -*-
"""Формат плана чеков и его валидация.

План — самодостаточный JSON-файл. Он не содержит данных продавца:
продавец определяется авторизованной сессией «Мой налог». В плане
описаны только покупатели и параметры чеков.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .errors import PlanValidationError

SCHEMA_VERSION = 1
SUPPORTED_CURRENCY = "RUB"
INCOME_INDIVIDUAL = "FROM_INDIVIDUAL"
INCOME_LEGAL_ENTITY = "FROM_LEGAL_ENTITY"
SUPPORTED_INCOME_TYPES = (INCOME_INDIVIDUAL, INCOME_LEGAL_ENTITY)
SUPPORTED_PAYMENT_TYPES = ("CASH", "WIRE")
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
MAX_SERVICE_NAME_LENGTH = 255


def _fail(path: str, message: str) -> None:
    raise PlanValidationError(f"{path}: {message}", details={"path": path})


def _as_str(value: Any, path: str, *, required: bool = True) -> str:
    if value is None:
        if required:
            _fail(path, "обязательное поле не заполнено.")
        return ""
    if not isinstance(value, str):
        _fail(path, "должно быть строкой.")
    value = value.strip()
    if not value and required:
        _fail(path, "не может быть пустым.")
    return value


def _as_optional_str(value: Any, path: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        _fail(path, "должно быть строкой или null.")
    return value.strip() or None


def _as_inn(value: Any, path: str, *, required: bool, allow_ten: bool) -> str | None:
    inn = _as_optional_str(value, path)
    if inn is None:
        if required:
            _fail(path, "ИНН обязателен.")
        return None
    if not inn.isdigit():
        _fail(path, "ИНН должен содержать только цифры.")
    lengths = {10, 12} if allow_ten else {12}
    if len(inn) not in lengths:
        expected = "10 или 12" if allow_ten else "12"
        _fail(path, f"ИНН должен содержать {expected} цифр.")
    return inn


def _as_amount(value: Any, path: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        _fail(path, "сумма должна быть числом или строкой.")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        _fail(path, "некорректная сумма.")
    if not amount.is_finite():
        _fail(path, "сумма должна быть конечным числом.")
    if amount <= 0:
        _fail(path, "сумма должна быть больше нуля.")
    if amount.as_tuple().exponent < -2:
        _fail(path, "в сумме допускается не более двух знаков после запятой.")
    return amount.quantize(Decimal("0.01"))


def _as_quantity(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(path, "количество должно быть целым числом.")
    if value < 1:
        _fail(path, "количество должно быть не меньше 1.")
    return value


def _as_datetime(value: Any, path: str, tz, *, now: datetime | None = None) -> datetime:
    if not isinstance(value, str) or not value.strip():
        _fail(path, "дата должна быть строкой ISO 8601 с часовым поясом.")
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        _fail(path, "некорректная дата ISO 8601.")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        _fail(path, "в дате должен быть указан часовой пояс.")
    parsed = parsed.astimezone(tz)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    if parsed > current + timedelta(minutes=5):
        _fail(path, "дата операции не может быть в будущем.")
    return parsed


@dataclass(frozen=True)
class PlanClient:
    income_type: str
    inn: str | None = None
    display_name: str | None = None
    contact_phone: str | None = None

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "incomeType": self.income_type,
            "displayName": self.display_name,
            "contactPhone": self.contact_phone,
            "inn": self.inn,
        }

    def to_canonical_dict(self) -> dict[str, Any]:
        return {
            "income_type": self.income_type,
            "inn": self.inn,
            "display_name": self.display_name,
            "contact_phone": self.contact_phone,
        }

    def to_summary(self) -> dict[str, Any]:
        return {
            "income_type": self.income_type,
            "inn": self.inn,
            "display_name": self.display_name,
        }


@dataclass(frozen=True)
class PlanItem:
    name: str
    amount: Decimal
    quantity: int

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "amount": str(self.amount),
            "quantity": self.quantity,
        }

    def to_canonical_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "amount": str(self.amount),
            "quantity": self.quantity,
        }

    def to_summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "amount": str(self.amount),
            "quantity": self.quantity,
            "total": str((self.amount * self.quantity).quantize(Decimal("0.01"))),
        }


@dataclass(frozen=True)
class PlanReceipt:
    receipt_id: str
    operation_time: datetime
    payment_type: str
    client: PlanClient
    items: tuple[PlanItem, ...]
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def total(self) -> Decimal:
        value = sum((item.amount * item.quantity for item in self.items), Decimal("0.00"))
        return value.quantize(Decimal("0.01"))

    def to_api_payload(self) -> dict[str, Any]:
        return {
            "operationTime": self.operation_time.isoformat(),
            "services": [item.to_api_dict() for item in self.items],
            "totalAmount": str(self.total),
            "client": self.client.to_api_dict(),
            "paymentType": self.payment_type,
            "ignoreMaxTotalIncomeRestriction": False,
        }

    def to_canonical_dict(self) -> dict[str, Any]:
        return {
            "id": self.receipt_id,
            "operation_time": self.operation_time.isoformat(),
            "payment_type": self.payment_type,
            "client": self.client.to_canonical_dict(),
            "items": [item.to_canonical_dict() for item in self.items],
            "meta": self.meta,
        }

    def to_summary(self) -> dict[str, Any]:
        return {
            "id": self.receipt_id,
            "operation_time": self.operation_time.isoformat(),
            "payment_type": self.payment_type,
            "client": self.client.to_summary(),
            "items": [item.to_summary() for item in self.items],
            "total": str(self.total),
            "meta": self.meta,
        }


@dataclass(frozen=True)
class Plan:
    schema_version: int
    plan_id: str
    currency: str
    receipts: tuple[PlanReceipt, ...]
    plan_hash: str
    source_path: Path | None = None
    created_at: datetime | None = None

    def to_summary(self) -> dict[str, Any]:
        individual = sum(1 for r in self.receipts if r.client.income_type == INCOME_INDIVIDUAL)
        legal = sum(1 for r in self.receipts if r.client.income_type == INCOME_LEGAL_ENTITY)
        total = sum((r.total for r in self.receipts), Decimal("0.00"))
        return {
            "schema_version": self.schema_version,
            "plan_id": self.plan_id,
            "currency": self.currency,
            "plan_hash": self.plan_hash,
            "source_path": str(self.source_path) if self.source_path else None,
            "receipts_count": len(self.receipts),
            "individual_count": individual,
            "legal_entity_count": legal,
            "total_amount": str(total.quantize(Decimal("0.01"))),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


def _parse_client(raw: Any, path: str) -> PlanClient:
    if not isinstance(raw, dict):
        _fail(path, "должен быть объектом.")
    income_type = _as_str(raw.get("income_type"), f"{path}.income_type").upper()
    if income_type not in SUPPORTED_INCOME_TYPES:
        _fail(
            f"{path}.income_type",
            f"поддерживаются только {', '.join(SUPPORTED_INCOME_TYPES)}.",
        )
    is_legal = income_type == INCOME_LEGAL_ENTITY
    inn = _as_inn(
        raw.get("inn"),
        f"{path}.inn",
        required=is_legal,
        allow_ten=is_legal,
    )
    display_name = _as_optional_str(raw.get("display_name"), f"{path}.display_name")
    if is_legal and not display_name:
        _fail(f"{path}.display_name", "для юрлица или ИП обязательно наименование.")
    if display_name and len(display_name) > 1000:
        _fail(f"{path}.display_name", "не длиннее 1000 символов.")
    contact_phone = _as_optional_str(raw.get("contact_phone"), f"{path}.contact_phone")
    return PlanClient(
        income_type=income_type,
        inn=inn,
        display_name=display_name,
        contact_phone=contact_phone,
    )


def _parse_item(raw: Any, path: str) -> PlanItem:
    if not isinstance(raw, dict):
        _fail(path, "должен быть объектом.")
    name = _as_str(raw.get("name"), f"{path}.name")
    if len(name) > MAX_SERVICE_NAME_LENGTH:
        _fail(
            f"{path}.name",
            f"не длиннее {MAX_SERVICE_NAME_LENGTH} символов (сейчас {len(name)}).",
        )
    amount = _as_amount(raw.get("amount"), f"{path}.amount")
    quantity = _as_quantity(raw.get("quantity", 1), f"{path}.quantity")
    return PlanItem(name=name, amount=amount, quantity=quantity)


def _parse_receipt(raw: Any, index: int, tz, *, now: datetime | None) -> PlanReceipt:
    path = f"receipts[{index}]"
    if not isinstance(raw, dict):
        _fail(path, "должен быть объектом.")
    receipt_id = _as_str(raw.get("id"), f"{path}.id")
    if not SAFE_ID_RE.fullmatch(receipt_id):
        _fail(f"{path}.id", "допустимы латиница, цифры, точка, дефис и подчёркивание.")
    operation_time = _as_datetime(raw.get("operation_time"), f"{path}.operation_time", tz, now=now)
    payment_type = _as_str(raw.get("payment_type"), f"{path}.payment_type").upper()
    if payment_type not in SUPPORTED_PAYMENT_TYPES:
        _fail(
            f"{path}.payment_type",
            f"поддерживаются только {', '.join(SUPPORTED_PAYMENT_TYPES)}.",
        )
    client = _parse_client(raw.get("client"), f"{path}.client")
    items_raw = raw.get("items")
    if not isinstance(items_raw, list) or not items_raw:
        _fail(f"{path}.items", "нужен непустой список позиций.")
    items = tuple(_parse_item(item, f"{path}.items[{i}]") for i, item in enumerate(items_raw))
    meta = raw.get("meta") or {}
    if not isinstance(meta, dict):
        _fail(f"{path}.meta", "должен быть объектом.")
    return PlanReceipt(
        receipt_id=receipt_id,
        operation_time=operation_time,
        payment_type=payment_type,
        client=client,
        items=items,
        meta=meta,
    )


def _canonical_plan(
    schema_version: int,
    plan_id: str,
    currency: str,
    receipts: tuple[PlanReceipt, ...],
) -> dict[str, Any]:
    return {
        "schema_version": schema_version,
        "plan_id": plan_id,
        "currency": currency,
        "receipts": [receipt.to_canonical_dict() for receipt in receipts],
    }


def parse_plan(
    data: Any,
    tz,
    *,
    source_path: Path | None = None,
    now: datetime | None = None,
) -> Plan:
    if not isinstance(data, dict):
        _fail("plan", "корень должен быть объектом.")
    schema_version = data.get("schema_version")
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        _fail("schema_version", "должен быть целым числом.")
    if schema_version != SCHEMA_VERSION:
        _fail("schema_version", f"поддерживается только версия {SCHEMA_VERSION}.")
    plan_id = _as_str(data.get("plan_id"), "plan_id")
    if not SAFE_ID_RE.fullmatch(plan_id):
        _fail("plan_id", "допустимы латиница, цифры, точка, дефис и подчёркивание.")
    currency = _as_str(data.get("currency"), "currency").upper()
    if currency != SUPPORTED_CURRENCY:
        _fail("currency", f"поддерживается только {SUPPORTED_CURRENCY}.")
    receipts_raw = data.get("receipts")
    if not isinstance(receipts_raw, list) or not receipts_raw:
        _fail("receipts", "нужен непустой список чеков.")
    receipts: list[PlanReceipt] = []
    seen: set[str] = set()
    for index, raw in enumerate(receipts_raw):
        receipt = _parse_receipt(raw, index, tz, now=now)
        if receipt.receipt_id in seen:
            _fail(f"receipts[{index}].id", f"повторяется идентификатор {receipt.receipt_id!r}.")
        seen.add(receipt.receipt_id)
        receipts.append(receipt)
    created_at = None
    if data.get("created_at") is not None:
        created_at = _as_datetime(data.get("created_at"), "created_at", tz, now=now)
    result = tuple(receipts)
    canonical = _canonical_plan(schema_version, plan_id, currency, result)
    digest = hashlib.sha256(
        json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    return Plan(
        schema_version=schema_version,
        plan_id=plan_id,
        currency=currency,
        receipts=result,
        plan_hash=digest,
        source_path=source_path,
        created_at=created_at,
    )


def load_plan(
    path: str | Path,
    tz,
    *,
    now: datetime | None = None,
) -> Plan:
    plan_path = Path(path).expanduser().resolve()
    if not plan_path.exists():
        raise PlanValidationError(f"Не найден файл плана: {plan_path}", details={"path": str(plan_path)})
    try:
        data = json.loads(plan_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PlanValidationError(
            f"Ошибка JSON в плане {plan_path}: {exc}",
            details={"path": str(plan_path)},
        ) from exc
    return parse_plan(data, tz, source_path=plan_path, now=now)
