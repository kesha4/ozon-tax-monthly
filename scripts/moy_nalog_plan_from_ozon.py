#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Собрать план чеков «Мой налог» из годового разбора Ozon.

На вход подаётся JSON, который формирует ozon_analyze_year.py:
    {
      "year": 2026,
      "rows": [
        {"month": 1, "kind": "Партнёры", "payer": "...", "inn": "...",
         "amount": 123.45, "rate": 6, "description": "...", "source": "..."}
      ]
    }

Скрипт не обращается к API и не создаёт чеки. Он только формирует
JSON-план для moy_nalog_tool.py. В плане поддерживаются и ФЛ (rate=4),
и ЮЛ (rate=6).
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import os
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from moy_nalog_receipts.errors import PlanValidationError
from moy_nalog_receipts.plan import (
    INCOME_INDIVIDUAL,
    INCOME_LEGAL_ENTITY,
    SUPPORTED_PAYMENT_TYPES,
    parse_plan,
)

DATE_RE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")
PERIOD_RE = re.compile(r"с\s+(\d{2}\.\d{2}\.\d{4})\s+по\s+(\d{2}\.\d{2}\.\d{4})")


def _parse_date(value: str) -> datetime | None:
    match = DATE_RE.search(value or "")
    if not match:
        return None
    day, month, year = (int(part) for part in match.groups())
    try:
        return datetime(year, month, day)
    except ValueError:
        return None


def _operation_date(description: str, year: int, month: int, tz: ZoneInfo) -> datetime:
    """Дата операции: конец периода выкупа либо дата отчёта/компенсации."""
    if "выкуп" in description.lower():
        period = PERIOD_RE.search(description)
        if period:
            parsed = _parse_date(period.group(2))
            if parsed:
                return parsed.replace(hour=12, tzinfo=tz)
    # Для партнёрских выплат и компенсаций обычно есть «№ ... от DD.MM.YYYY».
    for match in DATE_RE.finditer(description or ""):
        day, mon, yr = (int(part) for part in match.groups())
        try:
            return datetime(yr, mon, day, 12, tzinfo=tz)
        except ValueError:
            continue
    last_day = calendar.monthrange(year, month)[1]
    return datetime(year, month, last_day, 12, tzinfo=tz)


def _kind_slug(kind: str) -> str:
    normalized = (kind or "").strip().lower()
    if "партн" in normalized:
        return "partners"
    if "выкуп" in normalized:
        return "buyout"
    if "компенсац" in normalized or "декомпенсац" in normalized:
        return "compensation"
    slug = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")
    return slug or "income"


def _plan(data: dict, *, timezone_name: str, plan_id: str, legal_payment: str, individual_payment: str) -> dict:
    tz = ZoneInfo(timezone_name)
    year = int(data.get("year") or 0)
    rows = data.get("rows")
    if not year or not isinstance(rows, list) or not rows:
        raise PlanValidationError("Во входном файле нет year/rows с чеками.")

    receipts: list[dict] = []
    seen_ids: dict[str, int] = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise PlanValidationError(f"rows[{index}] должен быть объектом.")
        rate = row.get("rate")
        inn = str(row.get("inn") or "").strip()
        payer = str(row.get("payer") or "").strip()
        income_type = (
            INCOME_INDIVIDUAL
            if rate in (4, 4.0) or (not inn and rate not in (6, 6.0))
            else INCOME_LEGAL_ENTITY
        )
        amount_raw = row.get("amount")
        try:
            amount = Decimal(str(amount_raw)).quantize(Decimal("0.01"))
        except Exception as exc:  # noqa: BLE001
            raise PlanValidationError(f"rows[{index}].amount: некорректная сумма.") from exc
        if amount <= 0:
            raise PlanValidationError(f"rows[{index}].amount: сумма должна быть больше нуля.")
        month = int(row.get("month") or 0)
        if month < 1 or month > 12:
            raise PlanValidationError(f"rows[{index}].month: должен быть от 1 до 12.")
        description = str(row.get("description") or "").strip()
        if not description:
            description = f"Доход по отчёту Ozon за {month:02d}.{year}"
        operation = _operation_date(description, year, month, tz)
        payment_type = legal_payment if income_type == INCOME_LEGAL_ENTITY else individual_payment
        kind = str(row.get("kind") or "").strip()
        client: dict = {"income_type": income_type}
        if inn:
            client["inn"] = inn
        if payer:
            client["display_name"] = payer
        if income_type == INCOME_LEGAL_ENTITY:
            if not inn or not payer:
                raise PlanValidationError(
                    f"rows[{index}]: для ЮЛ нужны ИНН и наименование плательщика."
                )
        # Идентификатор не должен содержать ФИО, ИНН или сумму: он попадает
        # в имена файлов чеков. Для стабильности используем хеш строки.
        fingerprint = "|".join(
            [
                str(year),
                str(month),
                kind,
                inn,
                payer,
                f"{amount:.2f}",
                description,
            ]
        )
        digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:10]
        base_id = f"{year}-{month:02d}-{_kind_slug(kind)}-{digest}"
        count = seen_ids.get(base_id, 0) + 1
        seen_ids[base_id] = count
        receipt_id = base_id if count == 1 else f"{base_id}-{count}"
        receipts.append(
            {
                "id": receipt_id,
                "operation_time": operation.isoformat(),
                "payment_type": payment_type,
                "client": client,
                "items": [
                    {
                        "name": description,
                        "amount": f"{amount:.2f}",
                        "quantity": 1,
                    }
                ],
                "meta": {
                    "year": year,
                    "month": month,
                    "month_name": row.get("month_name"),
                    "kind": kind,
                    "payer": payer,
                    "source": row.get("source"),
                    "rate": rate,
                    "row_index": index,
                },
            }
        )

    return {
        "schema_version": 1,
        "plan_id": plan_id,
        "currency": "RUB",
        "created_at": datetime.now(tz).isoformat(),
        "receipts": receipts,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Собрать план чеков «Мой налог» из разбора Ozon.")
    ap.add_argument("--input", type=Path, required=True, help="JSON годового разбора Ozon.")
    ap.add_argument("--output", type=Path, required=True, help="Куда записать план.")
    ap.add_argument("--plan-id", default=None, help="Идентификатор плана.")
    ap.add_argument("--timezone", default="Europe/Moscow")
    ap.add_argument("--legal-payment-type", default="WIRE", choices=SUPPORTED_PAYMENT_TYPES)
    ap.add_argument("--individual-payment-type", default="CASH", choices=SUPPORTED_PAYMENT_TYPES)
    args = ap.parse_args()

    try:
        data = json.loads(args.input.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Не удалось прочитать {args.input}: {exc}") from exc
    if not isinstance(data, dict):
        raise SystemExit("Корень входного JSON должен быть объектом.")
    year = int(data.get("year") or 0)
    plan_id = args.plan_id or f"ozon-{year}-missing"
    plan_data = _plan(
        data,
        timezone_name=args.timezone,
        plan_id=plan_id,
        legal_payment=args.legal_payment_type,
        individual_payment=args.individual_payment_type,
    )
    # Проверяем тем же валидатором, который использует инструмент.
    plan = parse_plan(plan_data, ZoneInfo(args.timezone))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(plan_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    try:
        os.chmod(args.output, 0o600)
    except OSError:
        pass
    print(
        json.dumps(
            {
                "ok": True,
                "plan_id": plan.plan_id,
                "plan_hash": plan.plan_hash,
                "output": str(args.output),
                "summary": plan.to_summary(),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
