#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Собрать план чеков «Мой налог» за один месяц по ozon_analysis.json.

Вход — результат месячного разбора Ozon:
    Документы Ozon\\YYYY-MM\\ozon_analysis.json
и папка этого месяца с отчётами о компенсациях/декомпенсациях.

План содержит:
  * реализацию физлицам (4%) — одним чеком;
  * выкупы маркетплейсом (6%) — одним чеком;
  * УПД-2, оплаченный в этом месяце (6%), — одним чеком;
  * выплаты партнёрам (6%) — отдельным чеком на каждого банка;
  * компенсации нетто (6%) — одним чеком, если отчёты есть.

Скрипт не обращается к API и не создаёт чеки. Он только формирует план.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import os
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

import openpyxl

from moy_nalog_receipts.errors import PlanValidationError
from moy_nalog_receipts.plan import (
    MAX_SERVICE_NAME_LENGTH,
    SUPPORTED_PAYMENT_TYPES,
    parse_plan,
)
from ozon_analyze_year import MONTHS_RU, parse_compensation, parse_ddmmyyyy
from ozon_config import contract_text, load_config

MONTH_FOLDER_RE = re.compile(r"(\d{4})-(\d{2})")


def _amount(value) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0.00")
    if not result.is_finite():
        return Decimal("0.00")
    return result.quantize(Decimal("0.01"))


def _date_from_ddmmyyyy(value, tz: ZoneInfo) -> datetime | None:
    parts = parse_ddmmyyyy(str(value or ""))
    if not parts:
        return None
    year, month, day = parts
    try:
        return datetime(year, month, day, 12, tzinfo=tz)
    except ValueError:
        return None


def _month_end(year: int, month: int, tz: ZoneInfo) -> datetime:
    return datetime(year, month, calendar.monthrange(year, month)[1], 12, tzinfo=tz)


def _first_report_year_month(analysis: dict) -> tuple[int, int] | None:
    for key in ("realization", "loyalty", "mutual"):
        section = analysis.get(key) or {}
        candidates = []
        if isinstance(section.get("meta"), dict):
            candidates.append(section["meta"])
        for file_info in section.get("files") or []:
            if isinstance(file_info, dict) and isinstance(file_info.get("meta"), dict):
                candidates.append(file_info["meta"])
        for meta in candidates:
            for field in ("report_date",):
                parts = parse_ddmmyyyy(str(meta.get(field) or ""))
                if parts:
                    return parts[0], parts[1]
    return None


def _infer_year_month(analysis: dict, month_dir: Path, args) -> tuple[int, int]:
    if args.year is not None or args.month is not None:
        if args.year is None or args.month is None:
            raise PlanValidationError("Укажите и --year, и --month одновременно.")
        if not (1 <= args.month <= 12):
            raise PlanValidationError("--month должен быть от 1 до 12.")
        return int(args.year), int(args.month)
    inferred = _first_report_year_month(analysis)
    if inferred:
        return inferred
    match = MONTH_FOLDER_RE.search(month_dir.name)
    if match:
        return int(match.group(1)), int(match.group(2))
    raise PlanValidationError(
        "Не удалось определить год и месяц. Укажите --year и --month."
    )


def _receipt_id(
    year: int,
    month: int,
    kind: str,
    *parts: object,
    seen: dict[str, int],
) -> str:
    fingerprint = "|".join(str(part) for part in parts)
    digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:10]
    base = f"{year}-{month:02d}-{kind}-{digest}"
    count = seen.get(base, 0) + 1
    seen[base] = count
    return base if count == 1 else f"{base}-{count}"


def _receipt(
    *,
    year: int,
    month: int,
    kind: str,
    amount: Decimal,
    operation: datetime,
    payment_type: str,
    client: dict,
    description: str,
    meta: dict,
    seen: dict[str, int],
) -> dict:
    return {
        "id": _receipt_id(
            year,
            month,
            kind,
            amount,
            client.get("inn"),
            client.get("display_name"),
            description,
            seen=seen,
        ),
        "operation_time": operation.isoformat(),
        "payment_type": payment_type,
        "client": client,
        "items": [
            {
                "name": description[:MAX_SERVICE_NAME_LENGTH],
                "amount": f"{amount:.2f}",
                "quantity": 1,
            }
        ],
        "meta": meta,
    }


def _legal_client(cfg: dict) -> dict:
    ozon = cfg.get("ozon") or {}
    name = str(ozon.get("legal_entity") or "").strip()
    inn = str(ozon.get("legal_entity_inn") or "").strip()
    if not name or not inn:
        raise PlanValidationError(
            "В config.json не заполнены ozon.legal_entity и ozon.legal_entity_inn."
        )
    return {
        "income_type": "FROM_LEGAL_ENTITY",
        "inn": inn,
        "display_name": name,
    }


def _buyout_description(analysis: dict, contract: str, month_name: str, year: int) -> str:
    buyouts = analysis.get("buyouts") or {}
    files = buyouts.get("files") or []
    periods: list[tuple[str, str]] = []
    numbers: list[tuple[str, str]] = []
    for file_info in files:
        if not isinstance(file_info, dict):
            continue
        meta = file_info.get("meta") or {}
        frm = str(meta.get("period_from") or "").strip()
        to = str(meta.get("period_to") or "").strip()
        if frm and to and (frm, to) not in periods:
            periods.append((frm, to))
        for number in file_info.get("report_numbers") or []:
            if not isinstance(number, dict):
                continue
            num = str(number.get("number") or "").strip()
            dt = str(number.get("date") or "").strip()
            if num and (num, dt) not in numbers:
                numbers.append((num, dt))

    if periods:
        first, last = periods[0][0], periods[-1][1]
        text = (
            f"Реализация товаров (выкуп маркетплейсом) за период с {first} по {last} "
            f"{contract} согласно Отчёту о выкупленных товарах за "
            + " и ".join(f"{frm}–{to}" for frm, to in periods)
        )
    else:
        text = (
            f"Реализация товаров (выкуп маркетплейсом) за {month_name} {year} "
            f"{contract} согласно Отчёту о выкупленных товарах"
        )
    if numbers:
        shown = ", ".join(
            f"№ {num}" + (f" от {dt}" if dt else "") for num, dt in numbers[:4]
        )
        if len(numbers) > 4:
            shown += " и др."
        text += f" ({shown})"
    return text


def _upd_items(analysis: dict) -> list[dict]:
    mutual = analysis.get("mutual") or {}
    items: list[dict] = []
    for file_info in mutual.get("files") or []:
        if not isinstance(file_info, dict):
            continue
        for item in file_info.get("items") or []:
            if isinstance(item, dict):
                items.append(item)
    return items


def _find_upd_payment(
    month_dir: Path,
    mutual_files: list[dict],
    target_amount: Decimal,
) -> tuple[datetime | None, str | None]:
    """Найти платёжное поручение с той же суммой, что и УПД."""
    for file_info in mutual_files:
        if not isinstance(file_info, dict):
            continue
        filename = str(file_info.get("file") or "")
        if not filename:
            continue
        path = month_dir / filename
        if not path.exists():
            continue
        try:
            workbook = openpyxl.load_workbook(path, data_only=True)
        except Exception:
            continue
        try:
            for sheet in workbook.worksheets:
                upd_row = None
                for row in range(1, sheet.max_row + 1):
                    values = [sheet.cell(row, col).value for col in range(1, sheet.max_column + 1)]
                    name = next(
                        (
                            str(value).strip()
                            for value in values
                            if isinstance(value, str) and value.strip().startswith("Выкуп товара у селлера")
                        ),
                        "",
                    )
                    if not name:
                        continue
                    if any(
                        isinstance(value, (int, float))
                        and abs(Decimal(str(value)) - target_amount) <= Decimal("0.01")
                        for value in values
                    ):
                        upd_row = row
                        break
                if upd_row is None:
                    continue
                for row in range(upd_row + 1, sheet.max_row + 1):
                    values = [sheet.cell(row, col).value for col in range(1, sheet.max_column + 1)]
                    if not any(
                        isinstance(value, str) and value.strip().startswith("Платежное поручение")
                        for value in values
                    ):
                        continue
                    if not any(
                        isinstance(value, (int, float))
                        and abs(Decimal(str(value)) - target_amount) <= Decimal("0.01")
                        for value in values
                    ):
                        continue
                    payment_date = None
                    for value in values:
                        if isinstance(value, datetime):
                            payment_date = value.replace(tzinfo=None)
                            break
                        if isinstance(value, date):
                            payment_date = datetime(value.year, value.month, value.day)
                            break
                    if payment_date is None:
                        continue
                    document = next(
                        (
                            str(value).strip()
                            for value in values
                            if isinstance(value, str) and value.strip().startswith("№")
                        ),
                        None,
                    )
                    return payment_date, document
        finally:
            workbook.close()
    return None, None


def _compensation_receipts(
    month_dir: Path,
    year: int,
    month: int,
    month_name: str,
    tz: ZoneInfo,
) -> tuple[Decimal, datetime | None, str, list[str], list[str]]:
    warnings: list[str] = []
    comps: list[dict] = []
    decomps: list[dict] = []
    used_files: list[str] = []
    for path in sorted(month_dir.glob("*.xlsx")):
        lowered = path.name.lower()
        if not (
            lowered.startswith("compensationreport")
            or lowered.startswith("decompensationreport")
            or "компенсац" in lowered
        ):
            continue
        try:
            data = parse_compensation(path)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"{path.name}: не удалось разобрать отчёт о компенсациях: {exc}")
            continue
        report_parts = parse_ddmmyyyy(str(data.get("date") or ""))
        if report_parts:
            if (report_parts[0], report_parts[1]) != (year, month):
                continue
        elif str(year) not in path.name and str(month).zfill(2) not in path.name:
            warnings.append(f"{path.name}: не удалось определить месяц отчёта; файл пропущен.")
            continue
        data["file"] = path.name
        if data.get("kind") == "decompensation":
            decomps.append(data)
        else:
            comps.append(data)
        used_files.append(path.name)

    if not comps and not decomps:
        return Decimal("0.00"), None, "", used_files, warnings
    total = sum((_amount(item.get("total")) for item in comps), Decimal("0.00"))
    total -= sum((_amount(item.get("total")) for item in decomps), Decimal("0.00"))
    if total <= 0:
        if decomps:
            warnings.append("Компенсации нетто не превышают удержания; чек не нужен.")
        return total, None, "", used_files, warnings

    if comps:
        if len(comps) == 1:
            description = (
                f"Компенсация по Отчёту о компенсациях № {comps[0].get('number')} "
                f"от {comps[0].get('date')} за {month_name} {year}"
            )
        else:
            details = "; ".join(
                f"№ {item.get('number')} от {item.get('date')}" for item in comps
            )
            description = (
                f"Компенсация по Отчётам о компенсациях: {details} за {month_name} {year}"
            )
        if decomps:
            if len(decomps) == 1:
                description += (
                    " с учётом Отчёта об удержании излишне выплаченных компенсаций "
                    f"№ {decomps[0].get('number')} от {decomps[0].get('date')}"
                )
            else:
                details = "; ".join(
                    f"№ {item.get('number')} от {item.get('date')}" for item in decomps
                )
                description += (
                    " с учётом Отчётов об удержании излишне выплаченных компенсаций: "
                    + details
                )
    else:
        return total, None, "", used_files, warnings

    dates = [
        parsed
        for item in [*comps, *decomps]
        for parsed in [parse_ddmmyyyy(str(item.get("date") or ""))]
        if parsed
    ]
    operation = None
    if dates:
        last = max(dates)
        operation = datetime(last[0], last[1], last[2], 12, tzinfo=tz)
    return total, operation, description, used_files, warnings


def _premium_warnings(month_dir: Path) -> list[str]:
    warnings: list[str] = []
    for path in sorted(month_dir.iterdir()):
        if not path.is_file():
            continue
        name = path.name.lower()
        if "преми" in name and "балл" in name:
            warnings.append(
                f"{path.name}: акт о премии за расчёты баллами не разбирается автоматически; "
                "проверьте необходимость отдельного чека вручную."
            )
    return warnings


def build_plan(
    analysis: dict,
    month_dir: Path,
    cfg: dict,
    tz: ZoneInfo,
    *,
    year: int,
    month: int,
    plan_id: str,
    legal_payment: str = "WIRE",
    individual_payment: str = "CASH",
) -> tuple[dict, list[str]]:
    if not isinstance(analysis, dict):
        raise PlanValidationError("Корень ozon_analysis.json должен быть объектом.")
    if not (1 <= month <= 12):
        raise PlanValidationError("Месяц должен быть от 1 до 12.")
    income = analysis.get("income_summary") or {}
    if not isinstance(income, dict):
        raise PlanValidationError("В ozon_analysis.json нет income_summary.")
    realization = analysis.get("realization") or {}
    realization_meta = realization.get("meta") or {}
    contract = str(realization_meta.get("contract") or "").strip() or contract_text(cfg)
    month_name = MONTHS_RU[month]
    warnings: list[str] = [str(w) for w in (analysis.get("warnings") or [])]

    seen: dict[str, int] = {}
    receipts: list[dict] = []
    legal = _legal_client(cfg)

    def add_legal(
        kind: str,
        amount: Decimal,
        operation: datetime,
        description: str,
        meta: dict,
        *,
        client: dict | None = None,
    ) -> None:
        nonlocal receipts
        receipts.append(
            _receipt(
                year=year,
                month=month,
                kind=kind,
                amount=amount,
                operation=operation,
                payment_type=legal_payment,
                client=client or legal,
                description=description,
                meta=meta,
                seen=seen,
            )
        )

    # 1. Реализация физлицам, 4%.
    realization_amount = _amount(income.get("realization_4pct_base"))
    if realization_amount > 0:
        report_date = _date_from_ddmmyyyy(realization_meta.get("report_date"), tz)
        operation = report_date or _month_end(year, month, tz)
        period_from = str(realization_meta.get("period_from") or "").strip()
        period_to = str(realization_meta.get("period_to") or "").strip()
        report_number = str(realization_meta.get("report_number") or "").strip()
        report_date_text = str(realization_meta.get("report_date") or "").strip()
        if period_from and period_to:
            description = (
                f"Реализация товаров за период с {period_from} по {period_to} {contract} "
                f"согласно Отчёту о реализации"
            )
        else:
            description = f"Реализация товаров за {month_name} {year} {contract}"
        if report_number:
            description += f" № {report_number}"
            if report_date_text:
                description += f" от {report_date_text}"
        receipts.append(
            _receipt(
                year=year,
                month=month,
                kind="realization",
                amount=realization_amount,
                operation=operation,
                payment_type=individual_payment,
                client={"income_type": "FROM_INDIVIDUAL"},
                description=description,
                meta={
                    "year": year,
                    "month": month,
                    "month_name": month_name,
                    "kind": "realization",
                    "source": realization.get("file"),
                },
                seen=seen,
            )
        )

    # 2. Выкупы маркетплейсом, 6%.
    buyout_amount = _amount(income.get("buyout_net_6pct"))
    if buyout_amount > 0:
        buyout_files = (analysis.get("buyouts") or {}).get("files") or []
        periods = []
        for file_info in buyout_files:
            if not isinstance(file_info, dict):
                continue
            meta = file_info.get("meta") or {}
            frm = str(meta.get("period_from") or "").strip()
            to = str(meta.get("period_to") or "").strip()
            if frm and to:
                parts = parse_ddmmyyyy(to)
                if parts:
                    periods.append((parts[0], parts[1], parts[2]))
        if periods:
            last = max(periods)
            operation = datetime(last[0], last[1], last[2], 12, tzinfo=tz)
        else:
            operation = _date_from_ddmmyyyy(realization_meta.get("report_date"), tz) or _month_end(
                year, month, tz
            )
        add_legal(
            "buyout",
            buyout_amount,
            operation,
            _buyout_description(analysis, contract, month_name, year),
            {
                "year": year,
                "month": month,
                "month_name": month_name,
                "kind": "buyout",
                "source": [f.get("file") for f in buyout_files if isinstance(f, dict)],
            },
        )

    # 3. УПД-2, оплаченный в этом месяце, 6%.
    upd_amount = _amount(income.get("additional_buyout_upd_6pct"))
    if upd_amount > 0:
        mutual = analysis.get("mutual") or {}
        items = _upd_items(analysis)
        documents: list[str] = []
        for item in items:
            document = str(item.get("document") or "").strip()
            if document and document not in documents:
                documents.append(document)
        payment_date, payment_document = _find_upd_payment(
            month_dir,
            mutual.get("files") or [],
            upd_amount,
        )
        operation = _date_from_ddmmyyyy(
            (payment_date.strftime("%d.%m.%Y") if payment_date else ""),
            tz,
        ) or _date_from_ddmmyyyy(realization_meta.get("report_date"), tz) or _month_end(
            year, month, tz
        )
        if payment_date is None:
            warnings.append(
                "Для УПД-2 не найдено платёжное поручение с той же суммой; "
                "проверьте дату оплаты по кассовому методу."
            )
        description = f"Реализация товаров (выкуп маркетплейсом) {contract}"
        if documents:
            description += " согласно УПД-2 " + "; ".join(documents)
        else:
            description += " согласно УПД-2"
            warnings.append("В данных о взаиморасчётах не найден номер УПД-2.")
        if payment_document:
            description += f", оплата по платёжному поручению {payment_document}"
        add_legal(
            "upd",
            upd_amount,
            operation,
            description,
            {
                "year": year,
                "month": month,
                "month_name": month_name,
                "kind": "upd",
                "source": [f.get("file") for f in mutual.get("files") or [] if isinstance(f, dict)],
            },
        )

    # 4. Выплаты партнёрам, 6%, отдельный чек на каждого плательщика.
    loyalty = analysis.get("loyalty") or {}
    loyalty_files = loyalty.get("files") or []
    report_date_text = ""
    report_number = ""
    for file_info in loyalty_files:
        if not isinstance(file_info, dict):
            continue
        meta = file_info.get("meta") or {}
        if not report_date_text:
            report_date_text = str(meta.get("report_date") or "").strip()
        if not report_number:
            report_number = str(meta.get("report_number") or "").strip()
    report_date = _date_from_ddmmyyyy(report_date_text, tz)
    if report_date is None:
        report_date = _date_from_ddmmyyyy(realization_meta.get("report_date"), tz) or _month_end(
            year, month, tz
        )
    for partner in loyalty.get("by_partner") or []:
        if not isinstance(partner, dict):
            continue
        partner_amount = _amount(partner.get("total"))
        if partner_amount <= 0:
            continue
        partner_name = str(partner.get("partner") or "").strip()
        partner_inn = str(partner.get("inn") or "").strip()
        if not partner_name or not partner_inn:
            warnings.append(
                f"Партнёрская выплата без названия/ИНН ({partner_amount}) пропущена."
            )
            continue
        programs = [str(p) for p in (partner.get("programs") or []) if str(p).strip()]
        if len(programs) == 1:
            program_text = f"по механике лояльности партнёров «{programs[0]}»"
        elif programs:
            program_text = (
                "по механикам лояльности партнёров (программы: "
                + ", ".join(f"«{p}»" for p in programs)
                + ")"
            )
        else:
            program_text = "по механикам лояльности партнёров"
        description = f"Выплата {program_text}"
        if report_number:
            description += f" по отчёту о реализации № {report_number}"
            if report_date_text:
                description += f" от {report_date_text}"
        description += f" за {month_name} {year}"
        add_legal(
            "partners",
            partner_amount,
            report_date,
            description,
            {
                "year": year,
                "month": month,
                "month_name": month_name,
                "kind": "partners",
                "partner": partner_name,
                "source": [
                    f.get("file") for f in loyalty_files if isinstance(f, dict)
                ],
            },
            client={
                "income_type": "FROM_LEGAL_ENTITY",
                "inn": partner_inn,
                "display_name": partner_name,
            },
        )

    # 5. Компенсации/декомпенсации, 6%.
    comp_amount, comp_operation, comp_description, comp_files, comp_warnings = (
        _compensation_receipts(month_dir, year, month, month_name, tz)
    )
    warnings.extend(comp_warnings)
    if comp_amount > 0 and comp_description:
        add_legal(
            "compensation",
            comp_amount,
            comp_operation or _month_end(year, month, tz),
            comp_description,
            {
                "year": year,
                "month": month,
                "month_name": month_name,
                "kind": "compensation",
                "source": comp_files,
            },
        )

    warnings.extend(_premium_warnings(month_dir))

    if not receipts:
        raise PlanValidationError(
            f"За {month_name} {year} не найдено ни одного дохода для чека."
        )

    plan_data = {
        "schema_version": 1,
        "plan_id": plan_id,
        "currency": "RUB",
        "created_at": datetime.now(tz).isoformat(),
        "receipts": receipts,
    }
    # Проверяем план тем же валидатором, что и инструмент выдачи.
    parse_plan(plan_data, tz)
    return plan_data, warnings


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Собрать план чеков «Мой налог» за один месяц из ozon_analysis.json."
    )
    ap.add_argument("--analysis", type=Path, required=True, help="Путь к ozon_analysis.json.")
    ap.add_argument(
        "--month-dir",
        type=Path,
        default=None,
        help="Папка месяца с компенсационными отчётами и взаиморасчётами (по умолчанию рядом с analysis).",
    )
    ap.add_argument("--config", type=Path, default=None, help="Путь к config.json.")
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--plan-id", default=None)
    ap.add_argument("--year", type=int, default=None)
    ap.add_argument("--month", type=int, default=None)
    ap.add_argument("--timezone", default=None)
    ap.add_argument("--legal-payment-type", default="WIRE", choices=SUPPORTED_PAYMENT_TYPES)
    ap.add_argument("--individual-payment-type", default="CASH", choices=SUPPORTED_PAYMENT_TYPES)
    args = ap.parse_args()

    try:
        analysis = json.loads(args.analysis.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Не удалось прочитать {args.analysis}: {exc}") from exc
    month_dir = args.month_dir or args.analysis.parent

    try:
        cfg = load_config(args.config)
    except SystemExit as exc:
        raise SystemExit(str(exc)) from exc
    timezone_name = (
        args.timezone
        or str((cfg.get("moy_nalog") or {}).get("timezone") or "Europe/Moscow")
    )
    try:
        tz = ZoneInfo(timezone_name)
    except Exception as exc:
        raise SystemExit(f"Неизвестный часовой пояс: {timezone_name}") from exc

    year, month = _infer_year_month(analysis, month_dir, args)
    plan_id = args.plan_id or f"ozon-{year}-{month:02d}"
    plan_data, warnings = build_plan(
        analysis,
        month_dir,
        cfg,
        tz,
        year=year,
        month=month,
        plan_id=plan_id,
        legal_payment=args.legal_payment_type,
        individual_payment=args.individual_payment_type,
    )
    plan = parse_plan(plan_data, tz)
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
                "warnings": warnings,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
