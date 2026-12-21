# -*- coding: utf-8 -*-
"""Выгрузка всех чеков «Моего налога» за период.

Команда не зависит от плана и журнала: она читает список доходов через
``GET /incomes``, фильтрует его по локальной дате, скачивает печатные формы
(готовый PNG или PDF/HTML с рендером) и JSON каждого чека, а затем пишет
сводный отчёт и CSV. Повторный запуск не перекачивает уже сохранённые файлы.
"""
from __future__ import annotations

import csv
import json
import time
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from .artifacts import ArtifactManager
from .config import AppConfig
from .errors import ApiError, ArtifactError, AuthRequiredError, PlanValidationError, ToolError
from .service import ensure_expected_inn

EXPORT_REQUEST_DELAY_SECONDS = 1.0
INCOME_PAGE_LIMIT = 50


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _as_amount(value: Any) -> Decimal:
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _markdown_cell(value: Any) -> str:
    return str(value or "").replace("\n", " ").replace("|", "\\|")


def _income_type_label(value: Any) -> str:
    raw = str(value or "").strip().upper()
    if raw == "FROM_LEGAL_ENTITY":
        return "ЮЛ"
    if raw == "FROM_INDIVIDUAL":
        return "ФЛ"
    return raw


def _service_summary(services: Any) -> str:
    if not isinstance(services, list):
        return ""
    names: list[str] = []
    for service in services:
        if isinstance(service, dict):
            name = service.get("name") or service.get("serviceName")
            if name:
                names.append(str(name))
    return " | ".join(names)


def _is_cancelled(data: dict[str, Any]) -> bool:
    return bool(data.get("cancellation_info") or data.get("cancellationInfo"))


class ReceiptExporter:
    def __init__(
        self,
        config: AppConfig,
        gateway: Any,
        *,
        delay: float = EXPORT_REQUEST_DELAY_SECONDS,
        force: bool = False,
    ) -> None:
        if delay < 0:
            raise PlanValidationError("Пауза между запросами не может быть отрицательной.")
        self.config = config
        self.gateway = gateway
        self.delay = float(delay)
        self.force = force
        self.artifacts = ArtifactManager(config)
        self._last_request: float | None = None

    def _request(self, func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        if self.delay > 0 and self._last_request is not None:
            remaining = self.delay - (time.monotonic() - self._last_request)
            if remaining > 0:
                time.sleep(remaining)
        try:
            return func(*args, **kwargs)
        finally:
            self._last_request = time.monotonic()

    def _list_all(
        self,
        api_from: datetime,
        api_to: datetime,
    ) -> tuple[list[dict[str, Any]], int, list[str]]:
        warnings: list[str] = []
        found: dict[str, dict[str, Any]] = {}
        offset = 0
        pages = 0
        while True:
            page = self._request(
                self.gateway.list_incomes,
                from_date=api_from,
                to_date=api_to,
                offset=offset,
                limit=INCOME_PAGE_LIMIT,
            )
            pages += 1
            items = page.get("items") if isinstance(page, dict) else None
            if not isinstance(items, list):
                raise ApiError(
                    "API вернул список доходов в неожиданном формате.",
                    code="income_list_invalid",
                )
            for item in items:
                if not isinstance(item, dict):
                    continue
                receipt_uuid = str(
                    item.get("uuid") or item.get("approvedReceiptUuid") or ""
                ).strip()
                if not receipt_uuid:
                    warnings.append("Пропущен доход без UUID.")
                    continue
                found[receipt_uuid] = item
            if not bool(page.get("has_more")):
                break
            next_offset = int(page.get("offset") or 0) + len(items)
            if next_offset <= offset or not items:
                raise ApiError(
                    "Пагинация списка доходов не продвигается: hasMore=true, но offset не растёт.",
                    code="income_pagination_stalled",
                )
            offset = next_offset
            if pages > 10000:
                raise ApiError(
                    "Слишком много страниц списка доходов.",
                    code="income_pagination_limit",
                )
        return list(found.values()), pages, warnings

    def _download_json(self, receipt_uuid: str) -> tuple[bytes | None, dict[str, Any] | None, list[str]]:
        warnings: list[str] = []
        raw: bytes | None = None
        data: dict[str, Any] | None = None
        try:
            raw = self._request(self.gateway.download_receipt_raw, receipt_uuid, "json")
        except AuthRequiredError:
            raise
        except ToolError as exc:
            warnings.append(f"{receipt_uuid}: JSON чека: {exc}")
        if raw:
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                warnings.append(f"{receipt_uuid}: JSON чека не разобран: {exc}")
            else:
                if isinstance(parsed, dict):
                    data = parsed
                else:
                    warnings.append(f"{receipt_uuid}: JSON чека не является объектом.")
        if data is None:
            try:
                fetched = self._request(self.gateway.get_receipt, receipt_uuid)
            except AuthRequiredError:
                raise
            except ToolError as exc:
                fetched = None
                warnings.append(f"{receipt_uuid}: получение JSON чека: {exc}")
            if isinstance(fetched, dict):
                data = fetched
                raw = json.dumps(fetched, ensure_ascii=False).encode("utf-8")
        if data is None:
            warnings.append(f"{receipt_uuid}: JSON чека не получен.")
        return raw, data, warnings

    def _download_print(self, receipt_uuid: str) -> tuple[bytes | None, list[str]]:
        warnings: list[str] = []
        try:
            print_bytes = self._request(self.gateway.download_receipt_raw, receipt_uuid, "print")
        except AuthRequiredError:
            raise
        except ToolError as exc:
            print_bytes = None
            warnings.append(f"{receipt_uuid}: печатная форма: {exc}")
        if not print_bytes:
            warnings.append(f"{receipt_uuid}: печатная форма не получена.")
        return print_bytes, warnings

    def export(self, *, date_from: date, date_to: date, output: Path) -> dict[str, Any]:
        if date_from > date_to:
            raise PlanValidationError("Начало периода не может быть позже конца.")
        ensure_expected_inn(self.gateway, self.config)

        output = Path(output)
        if not output.is_absolute():
            output = self.config.project_root / output
        output = output.resolve()
        try:
            output.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ArtifactError(f"Не удалось создать каталог экспорта {output}: {exc}") from exc

        local_start = datetime.combine(date_from, datetime_time.min, tzinfo=self.config.tz)
        local_end = datetime.combine(
            date_to + timedelta(days=1),
            datetime_time.min,
            tzinfo=self.config.tz,
        )
        # Библиотека /incomes передаёт границы как UTC-даты. Берём UTC-дни с
        # запасом, а точную границу периода проверяем уже по локальной дате.
        api_from = datetime.combine(
            local_start.astimezone(timezone.utc).date(),
            datetime_time.min,
            tzinfo=timezone.utc,
        )
        api_to = datetime.combine(
            (local_end - timedelta(microseconds=1)).astimezone(timezone.utc).date(),
            datetime_time.max,
            tzinfo=timezone.utc,
        )

        items, pages, warnings = self._list_all(api_from, api_to)
        selected: list[tuple[str, dict[str, Any], datetime | None]] = []
        for item in items:
            receipt_uuid = str(item.get("uuid") or "").strip()
            local_dt = _parse_datetime(
                item.get("operation_time", item.get("operationTime"))
            )
            local_dt = local_dt.astimezone(self.config.tz) if local_dt else None
            if local_dt is None:
                warnings.append(
                    f"{receipt_uuid}: нет корректного operationTime; включён без фильтра по дате."
                )
                selected.append((receipt_uuid, item, None))
                continue
            if local_start <= local_dt < local_end:
                selected.append((receipt_uuid, item, local_dt))

        selected.sort(key=lambda value: (value[2] is None, value[2] or local_start, value[0]))
        entries: list[dict[str, Any]] = []
        for receipt_uuid, item, local_dt in selected:
            date_str = local_dt.strftime("%Y-%m-%d") if local_dt else "unknown-date"
            base = f"{date_str}__{receipt_uuid}"
            png_path = output / f"{base}.png"
            json_path = output / f"{base}.json"

            json_data: dict[str, Any] | None = None
            if (
                not self.force
                and json_path.exists()
                and json_path.is_file()
                and json_path.stat().st_size > 0
            ):
                try:
                    existing = json_path.read_bytes()
                    parsed = json.loads(existing.decode("utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                    warnings.append(
                        f"{receipt_uuid}: существующий JSON не читается ({exc}); файл будет скачан заново."
                    )
                else:
                    if isinstance(parsed, dict):
                        json_data = parsed
                    else:
                        warnings.append(
                            f"{receipt_uuid}: существующий JSON не является объектом; файл будет скачан заново."
                        )

            png_exists = (
                png_path.exists() and png_path.is_file() and png_path.stat().st_size > 0
            )
            need_png = self.force or not png_exists
            need_json = self.force or json_data is None

            new_json_bytes: bytes | None = None
            if need_json:
                new_json_bytes, new_json_data, json_warnings = self._download_json(receipt_uuid)
                warnings.extend(json_warnings)
                if new_json_data is not None:
                    json_data = new_json_data
            new_print_bytes: bytes | None = None
            if need_png:
                new_print_bytes, print_warnings = self._download_print(receipt_uuid)
                warnings.extend(print_warnings)

            if new_json_bytes is not None or new_print_bytes is not None:
                artifact_result = self.artifacts.save(
                    "export",
                    date_str,
                    receipt_uuid,
                    json_bytes=new_json_bytes,
                    print_bytes=new_print_bytes,
                    target_dir=output,
                )
                if new_json_bytes is not None and not artifact_result.json_path:
                    warnings.append(
                        f"{receipt_uuid}: не удалось сохранить JSON: "
                        f"{artifact_result.error_message or 'неизвестная ошибка'}"
                    )
                if new_print_bytes is not None and not artifact_result.image_path:
                    warnings.append(
                        f"{receipt_uuid}: не удалось сформировать PNG: "
                        f"{artifact_result.error_message or 'неизвестная ошибка'}"
                    )
            png_ok = png_path.exists() and png_path.is_file() and png_path.stat().st_size > 0
            json_ok = (
                json_path.exists() and json_path.is_file() and json_path.stat().st_size > 0
            )

            data = json_data or {}
            amount = _as_amount(
                data.get(
                    "totalAmount",
                    data.get("total_amount", item.get("total_amount")),
                )
            )
            payment_type = str(
                data.get("paymentType")
                or data.get("payment_type")
                or item.get("payment_type")
                or ""
            )
            income_type = str(
                data.get("incomeType")
                or data.get("income_type")
                or item.get("income_type")
                or ""
            )
            cancelled = _is_cancelled(data) or _is_cancelled(item)
            payer = str(
                data.get("clientDisplayName")
                or data.get("client_display_name")
                or ""
            )
            payer_inn = str(data.get("clientInn") or data.get("client_inn") or "")
            services = data.get("services") or item.get("services") or []
            entries.append(
                {
                    "uuid": receipt_uuid,
                    "local_dt": local_dt,
                    "date": date_str if local_dt else "",
                    "amount": amount,
                    "payment_type": payment_type,
                    "income_type": income_type,
                    "cancelled": cancelled,
                    "payer": payer,
                    "payer_inn": payer_inn,
                    "services": services,
                    "png": f"{base}.png",
                    "json": f"{base}.json",
                    "png_ok": png_ok,
                    "json_ok": json_ok,
                }
            )

        entries.sort(key=lambda entry: (entry["local_dt"] is None, entry["local_dt"] or local_start, entry["uuid"]))
        total_all = sum((entry["amount"] for entry in entries), Decimal("0.00"))
        active_entries = [entry for entry in entries if not entry["cancelled"]]
        total_active = sum((entry["amount"] for entry in active_entries), Decimal("0.00"))
        missing_png = [entry["uuid"] for entry in entries if not entry["png_ok"]]
        missing_json = [entry["uuid"] for entry in entries if not entry["json_ok"]]
        exit_code = 6 if (missing_png or missing_json) else 0

        csv_path = output / "receipts.csv"
        report_path = output / "README.md"
        try:
            with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow(
                    [
                        "Номер",
                        "Дата операции",
                        "UUID",
                        "Сумма",
                        "Тип дохода",
                        "Тип оплаты",
                        "Статус",
                        "Плательщик",
                        "ИНН покупателя",
                        "PNG",
                        "JSON",
                        "Наименование",
                    ]
                )
                for number, entry in enumerate(entries, 1):
                    writer.writerow(
                        [
                            number,
                            entry["local_dt"].strftime("%d.%m.%Y %H:%M")
                            if entry["local_dt"]
                            else "",
                            entry["uuid"],
                            f"{entry['amount']:.2f}",
                            _income_type_label(entry["income_type"]),
                            entry["payment_type"],
                            "аннулирован" if entry["cancelled"] else "действует",
                            entry["payer"],
                            entry["payer_inn"],
                            entry["png"] if entry["png_ok"] else "",
                            entry["json"] if entry["json_ok"] else "",
                            _service_summary(entry["services"]),
                        ]
                    )

            lines = [
                "# Выгрузка чеков «Мой налог»",
                "",
                f"**Период:** {date_from.strftime('%d.%m.%Y')}–{date_to.strftime('%d.%m.%Y')} "
                f"({self.config.timezone}).",
                f"**Получено:** {len(entries)} чеков на {total_all:.2f} ₽.",
                "",
                f"- действующих: {len(active_entries)} на {total_active:.2f} ₽;",
                f"- аннулированных: {len(entries) - len(active_entries)};",
                f"- PNG сохранено: {sum(1 for entry in entries if entry['png_ok'])};",
                f"- JSON сохранено: {sum(1 for entry in entries if entry['json_ok'])};",
                "- источник: список доходов `/incomes`, постранично по 50; "
                "фильтр по локальной дате.",
                "",
                "## Чеки",
                "",
            ]
            if entries:
                lines.append(
                    "| № | Дата | Сумма, ₽ | UUID | Статус | Плательщик | PNG | JSON |"
                )
                lines.append("|---:|---|---:|---|---|---|---|---|")
                for number, entry in enumerate(entries, 1):
                    png_link = (
                        f"[PNG]({entry['png']})" if entry["png_ok"] else "—"
                    )
                    json_link = (
                        f"[JSON]({entry['json']})" if entry["json_ok"] else "—"
                    )
                    lines.append(
                        f"| {number} | "
                        f"{entry['local_dt'].strftime('%d.%m.%Y') if entry['local_dt'] else '—'} | "
                        f"{entry['amount']:.2f} | {entry['uuid']} | "
                        f"{'аннулирован' if entry['cancelled'] else 'действует'} | "
                        f"{_markdown_cell(entry['payer'])} | {png_link} | {json_link} |"
                    )
            else:
                lines.append("За период чеков не найдено.")
            if warnings:
                lines.extend(["", "## Предупреждения", ""])
                lines.extend(f"- {warning}" for warning in warnings)
            report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as exc:
            raise ArtifactError(f"Не удалось записать отчёт экспорта: {exc}") from exc

        return {
            "ok": exit_code == 0,
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "timezone": self.config.timezone,
            "output": str(output),
            "pages": pages,
            "receipts": len(entries),
            "active": len(active_entries),
            "cancelled": len(entries) - len(active_entries),
            "total_amount": f"{total_all:.2f}",
            "active_amount": f"{total_active:.2f}",
            "png_saved": sum(1 for entry in entries if entry["png_ok"]),
            "json_saved": sum(1 for entry in entries if entry["json_ok"]),
            "missing_png": missing_png,
            "missing_json": missing_json,
            "warnings": warnings,
            "report": str(report_path),
            "csv": str(csv_path),
            "exit_code": exit_code,
        }
