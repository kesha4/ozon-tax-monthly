# -*- coding: utf-8 -*-
"""Тестовые фикстуры и заглушки шлюза/артефактов."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from moy_nalog_receipts.artifacts import ArtifactResult
from moy_nalog_receipts.config import AppConfig, load_config
from moy_nalog_receipts.plan import Plan, PlanReceipt, parse_plan

SELLER_INN = "123456789012"
LEGAL_INN = "7700000000"
LEGAL_NAME = "ООО «Ромашка»"


def write_config(
    tmp: Path,
    *,
    seller_inn: str = SELLER_INN,
    expected_inn: str = SELLER_INN,
    image_format: str = "png",
    save_raw: bool = True,
) -> AppConfig:
    data = {
        "seller": {"name": "Иван Иванов", "inn": seller_inn},
        "moy_nalog": {
            "phone": "+79000000000",
            "expected_inn": expected_inn,
            "timezone": "Europe/Moscow",
            "session_file": ".secrets/session.json",
            "journal_db": ".secrets/journal.sqlite3",
            "receipts_dir": "receipts",
            "plans_dir": "plans",
            "lock_file": ".secrets/moy-nalog.lock",
            "timeout": 30,
            "max_retries": 2,
            "strict_api_errors": True,
            "print": {
                "save_raw": save_raw,
                "image_format": image_format,
                "pdf_renderer": "pymupdf",
                "html_renderer": "playwright",
                "dpi": 150,
            },
        },
    }
    tmp.mkdir(parents=True, exist_ok=True)
    path = tmp / "config.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return load_config(path)


def plan_data(*, individual: bool = True, legal: bool = True) -> dict[str, Any]:
    receipts: list[dict[str, Any]] = []
    if legal:
        receipts.append(
            {
                "id": "ul-1",
                "operation_time": "2025-10-31T12:00:00+03:00",
                "payment_type": "WIRE",
                "client": {
                    "income_type": "FROM_LEGAL_ENTITY",
                    "inn": LEGAL_INN,
                    "display_name": LEGAL_NAME,
                },
                "items": [
                    {"name": "Реализация товаров по договору", "amount": "1000.00", "quantity": 1}
                ],
                "meta": {"source": "test", "period": "2025-10"},
            }
        )
    if individual:
        receipts.append(
            {
                "id": "fl-1",
                "operation_time": "2025-10-31T13:00:00+03:00",
                "payment_type": "CASH",
                "client": {"income_type": "FROM_INDIVIDUAL"},
                "items": [
                    {"name": "Реализация товаров физическому лицу", "amount": "500.50", "quantity": 2}
                ],
            }
        )
    return {
        "schema_version": 1,
        "plan_id": "test-plan-2025",
        "currency": "RUB",
        "receipts": receipts,
    }


def test_plan(config: AppConfig, data: dict[str, Any] | None = None) -> Plan:
    return parse_plan(data or plan_data(), config.tz)


def receipt_data_for(receipt: PlanReceipt, uuid: str) -> dict[str, Any]:
    return {
        "receiptId": uuid,
        "totalAmount": str(receipt.total),
        "operationTime": receipt.operation_time.isoformat(),
        "paymentType": receipt.payment_type,
        "incomeType": receipt.client.income_type,
        "services": [
            {"name": item.name, "amount": str(item.amount), "quantity": item.quantity}
            for item in receipt.items
        ],
        "clientInn": receipt.client.inn,
        "clientDisplayName": receipt.client.display_name,
    }


@dataclass
class FakeCreated:
    uuid: str
    request_time: datetime | None = None


class FakeGateway:
    def __init__(self, *, authenticated: bool = True, inn: str = SELLER_INN) -> None:
        self.is_authenticated = authenticated
        self.inn = inn
        self.create_calls: list[str] = []
        self.find_calls: list[dict[str, Any]] = []
        self.receipt_data: dict[str, dict[str, Any]] = {}
        self.raise_on_create: Exception | None = None
        self.candidates: list[dict[str, Any]] = []
        self.fail_downloads = False
        self.fail_print = False
        self.fail_json = False
        self.print_bytes = b"%PDF-1.4 fake"
        self.profile_phone = "+79000000000"
        self.incomes: list[dict[str, Any]] = []
        self.income_page_size: int | None = None
        self.list_incomes_calls: list[dict[str, Any]] = []
        self.download_calls: list[tuple[str, str]] = []

    def get_user_profile(self) -> Any:
        return SimpleNamespace(inn=self.inn, phone=self.profile_phone)

    def request_sms_code(self, phone: str) -> Any:
        return SimpleNamespace(challenge_token="challenge-token", expire_in=120)

    def auth_by_sms(self, phone: str, challenge_token: str, code: str) -> Any:
        self.is_authenticated = True
        return SimpleNamespace(inn=self.inn, phone=self.profile_phone)

    def create_receipt(self, receipt: PlanReceipt) -> FakeCreated:
        self.create_calls.append(receipt.receipt_id)
        if self.raise_on_create is not None:
            raise self.raise_on_create
        uuid = f"uuid-{receipt.receipt_id}"
        self.receipt_data[uuid] = receipt_data_for(receipt, uuid)
        return FakeCreated(uuid=uuid, request_time=datetime.now(timezone.utc))

    def find_candidates(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        self.find_calls.append(payload)
        return list(self.candidates)

    def get_receipt(self, receipt_uuid: str) -> dict[str, Any] | None:
        return self.receipt_data.get(receipt_uuid)

    def list_incomes(
        self,
        *,
        from_date: Any,
        to_date: Any,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        self.list_incomes_calls.append(
            {
                "from_date": from_date,
                "to_date": to_date,
                "offset": offset,
                "limit": limit,
            }
        )
        page_size = self.income_page_size or limit
        page = self.incomes[offset : offset + page_size]
        next_offset = offset + len(page)
        return {
            "items": page,
            "has_more": next_offset < len(self.incomes),
            "offset": offset,
            "limit": limit,
            "total": len(self.incomes),
        }

    def download_receipt_raw(self, receipt_uuid: str, format: str = "json") -> bytes | None:
        self.download_calls.append((receipt_uuid, format))
        if self.fail_downloads:
            return None
        if format == "print" and self.fail_print:
            return None
        if format == "json" and self.fail_json:
            return None
        if format == "json":
            data = self.receipt_data.get(receipt_uuid, {})
            return json.dumps(data, ensure_ascii=False).encode("utf-8")
        return self.print_bytes

    def clear_session(self) -> None:
        self.is_authenticated = False
        self.inn = None

    def close(self) -> None:
        pass


class FakeArtifacts:
    def __init__(self, tmp: Path, *, complete: bool = True) -> None:
        self.tmp = tmp
        self.complete = complete
        self.calls: list[dict[str, Any]] = []

    def save(
        self,
        plan_id: str,
        receipt_id: str,
        receipt_uuid: str,
        *,
        json_bytes: bytes | None,
        print_bytes: bytes | None,
    ) -> ArtifactResult:
        self.calls.append(
            {
                "plan_id": plan_id,
                "receipt_id": receipt_id,
                "uuid": receipt_uuid,
                "has_json": bool(json_bytes),
                "has_print": bool(print_bytes),
            }
        )
        target = self.tmp / "receipts" / plan_id
        target.mkdir(parents=True, exist_ok=True)
        base = f"{receipt_id}__{receipt_uuid}"
        raw = target / f"{base}.pdf"
        image = target / f"{base}.png"
        json_path = target / f"{base}.json"
        raw.write_bytes(print_bytes or b"%PDF-1.4 fake")
        image.write_bytes(b"\x89PNG fake")
        if json_bytes:
            json_path.write_bytes(json_bytes)
        if self.complete:
            return ArtifactResult(
                raw_path=raw,
                image_path=image,
                json_path=json_path if json_bytes else None,
                raw_format="pdf",
                image_status="saved",
            )
        return ArtifactResult(
            raw_path=None,
            image_path=None,
            json_path=None,
            raw_format=None,
            image_status="pending",
            error_message="fake pending",
        )
