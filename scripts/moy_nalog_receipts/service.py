# -*- coding: utf-8 -*-
"""Сервис выдачи чеков: план, журнал, шлюз и артефакты.

Здесь сосредоточена защита от повторной выдачи. Создание чека считается
разрешённым только для статуса pending (и failed_validation после
исправления причины). Любой неопределённый ответ переводит позицию в
unresolved и останавливает пакет.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from .artifacts import ArtifactManager, ArtifactResult
from .config import AppConfig
from .errors import (
    AuthRequiredError,
    ConfirmationRequiredError,
    GatewayReceiptUnknown,
    PlanValidationError,
    ReceiptNotFoundError,
    ReceiptStateError,
    ToolError,
    UnresolvedReceiptError,
)
from .journal import (
    STATUS_CREATED,
    STATUS_CREATED_ARTIFACT_PENDING,
    STATUS_FAILED_VALIDATION,
    STATUS_PENDING,
    STATUS_SENDING,
    STATUS_UNRESOLVED,
    Journal,
)
from .lock import LockFile
from .plan import INCOME_LEGAL_ENTITY, Plan, PlanReceipt
from .utils import mask_inn


# Обязательная пауза между запросами на создание чеков, секунд.
ISSUE_REQUEST_DELAY_SECONDS = 3.0


@dataclass
class ReceiptOutcome:
    receipt_id: str
    status: str
    receipt_uuid: str | None = None
    total: str | None = None
    print_path: str | None = None
    image_path: str | None = None
    error_code: str | None = None
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "status": self.status,
            "receipt_uuid": self.receipt_uuid,
            "total": self.total,
            "print_path": self.print_path,
            "image_path": self.image_path,
            "error_code": self.error_code,
            "error_message": self.error_message,
        }


@dataclass
class IssueResult:
    plan_id: str
    plan_hash: str
    created: list[ReceiptOutcome] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    unresolved: list[ReceiptOutcome] = field(default_factory=list)
    artifacts_pending: list[str] = field(default_factory=list)
    total_planned: int = 0

    @property
    def exit_code(self) -> int:
        if self.unresolved:
            return 4
        if self.artifacts_pending:
            return 6
        return 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.exit_code == 0,
            "plan_id": self.plan_id,
            "plan_hash": self.plan_hash,
            "total_planned": self.total_planned,
            "created": [item.to_dict() for item in self.created],
            "skipped": self.skipped,
            "unresolved": [item.to_dict() for item in self.unresolved],
            "artifacts_pending": self.artifacts_pending,
            "exit_code": self.exit_code,
        }


def _outcome_from_row(row: dict[str, Any]) -> ReceiptOutcome:
    return ReceiptOutcome(
        receipt_id=row["receipt_id"],
        status=row["status"],
        receipt_uuid=row.get("receipt_uuid"),
        total=row.get("total_amount"),
        print_path=row.get("print_path"),
        image_path=row.get("image_path"),
        error_code=row.get("error_code"),
        error_message=row.get("error_message"),
    )


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def verify_receipt_data(data: dict[str, Any], receipt: PlanReceipt) -> list[str]:
    """Сверить основные поля чека с планом. Возвращает предупреждения."""
    warnings: list[str] = []

    total_raw = data.get("totalAmount", data.get("total_amount"))
    if total_raw is None:
        warnings.append("в данных чека отсутствует totalAmount.")
    else:
        try:
            total = Decimal(str(total_raw)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            warnings.append("в данных чека некорректный totalAmount.")
        else:
            if total != receipt.total:
                warnings.append(f"сумма чека {total} не совпадает с планом {receipt.total}.")

    operation_raw = data.get("operationTime", data.get("operation_time"))
    operation = _parse_datetime(operation_raw)
    if operation is None:
        warnings.append("в данных чека отсутствует корректный operationTime.")
    elif operation.astimezone(timezone.utc) != receipt.operation_time.astimezone(timezone.utc):
        warnings.append("время операции чека не совпадает с планом.")

    payment = data.get("paymentType", data.get("payment_type"))
    if payment is None:
        warnings.append("в данных чека отсутствует paymentType.")
    else:
        actual_payment = str(payment).upper()
        expected_payment = receipt.payment_type.upper()
        # В разных клиентах «безналичный» может называться WIRE или ACCOUNT.
        if expected_payment == "WIRE":
            payment_matches = actual_payment in ("WIRE", "ACCOUNT")
        else:
            payment_matches = actual_payment == expected_payment
        if not payment_matches:
            warnings.append(
                f"тип оплаты {payment!r} не совпадает с планом {receipt.payment_type!r}."
            )

    income_type = data.get("incomeType", data.get("income_type"))
    if income_type is not None and str(income_type) != receipt.client.income_type:
        warnings.append(
            f"тип дохода {income_type!r} не совпадает с планом {receipt.client.income_type!r}."
        )

    services_raw = data.get("services")
    if not isinstance(services_raw, list):
        warnings.append("в данных чека отсутствует список services.")
    else:
        if len(services_raw) != len(receipt.items):
            warnings.append("количество позиций чека не совпадает с планом.")
        for index, (actual, expected) in enumerate(zip(services_raw, receipt.items)):
            if not isinstance(actual, dict):
                warnings.append(f"позиция services[{index}] имеет неожиданный формат.")
                continue
            if str(actual.get("name", "")).strip() != expected.name:
                warnings.append(f"название позиции {index} не совпадает с планом.")
            try:
                actual_amount = Decimal(str(actual.get("amount"))).quantize(Decimal("0.01"))
            except (InvalidOperation, ValueError):
                warnings.append(f"сумма позиции {index} некорректна.")
            else:
                if actual_amount != expected.amount:
                    warnings.append(f"сумма позиции {index} не совпадает с планом.")
            try:
                actual_quantity = int(actual.get("quantity"))
            except (TypeError, ValueError):
                warnings.append(f"количество позиции {index} некорректно.")
            else:
                if actual_quantity != expected.quantity:
                    warnings.append(f"количество позиции {index} не совпадает с планом.")

    if receipt.client.income_type == INCOME_LEGAL_ENTITY and receipt.client.inn:
        client_inn = data.get("clientInn", data.get("client_inn"))
        if client_inn is not None and str(client_inn) != receipt.client.inn:
            warnings.append("ИНН покупателя в чеке не совпадает с планом.")
    if receipt.client.income_type == INCOME_LEGAL_ENTITY and receipt.client.display_name:
        client_name = data.get("clientDisplayName", data.get("client_display_name"))
        if client_name is not None and str(client_name).strip() != receipt.client.display_name:
            warnings.append("наименование покупателя в чеке не совпадает с планом.")

    if data.get("cancellationInfo") or data.get("cancellation_info"):
        warnings.append("чек аннулирован.")
    return warnings


def ensure_expected_inn(gateway: Any, config: AppConfig) -> str:
    """Проверить, что сессия принадлежит ожидаемому продавцу."""
    if not getattr(gateway, "is_authenticated", False):
        raise AuthRequiredError(
            "Нет активной сессии. Выполните auth login.",
            code="not_authenticated",
        )
    actual = getattr(gateway, "inn", None)
    if not actual:
        profile = gateway.get_user_profile()
        actual = getattr(profile, "inn", None)
    if not actual:
        raise AuthRequiredError("Не удалось определить ИНН авторизованного пользователя.")
    expected = config.expected_inn
    if not expected:
        raise AuthRequiredError(
            "В конфиге не задан expected_inn (или seller.inn).",
            code="expected_inn_missing",
        )
    if str(actual) != str(expected):
        raise AuthRequiredError(
            "Сессия «Мой налог» принадлежит другому пользователю.",
            code="inn_mismatch",
            details={"expected_inn": mask_inn(expected), "actual_inn": mask_inn(actual)},
        )
    return str(actual)


class ReceiptService:
    def __init__(
        self,
        config: AppConfig,
        plan: Plan,
        journal: Journal,
        gateway: Any,
        artifacts: ArtifactManager | None = None,
    ) -> None:
        self.config = config
        self.plan = plan
        self.journal = journal
        self.gateway = gateway
        self.artifacts = artifacts or ArtifactManager(config)
        self._by_id = {receipt.receipt_id: receipt for receipt in plan.receipts}

    # ---------- общие проверки ----------

    def _ensure_plan(self) -> None:
        source = str(self.plan.source_path) if self.plan.source_path else None
        self.journal.ensure_plan(self.plan, source_file=source)

    def _check_auth(self) -> None:
        ensure_expected_inn(self.gateway, self.config)

    def _receipt(self, receipt_id: str) -> PlanReceipt:
        try:
            return self._by_id[receipt_id]
        except KeyError as exc:
            raise ReceiptNotFoundError(
                f"Позиция {receipt_id} отсутствует в плане.",
                details={"receipt_id": receipt_id},
            ) from exc

    # ---------- выдача ----------

    def issue(
        self,
        *,
        only: str | None = None,
        limit: int | None = None,
        confirm: bool = False,
    ) -> IssueResult:
        if not confirm:
            raise ConfirmationRequiredError(
                "Для выдачи чеков нужен --confirm. Сначала проверьте план."
            )
        if limit is not None and limit < 1:
            raise PlanValidationError("--limit должен быть положительным числом.")
        with LockFile(self.config.lock_file):
            self._ensure_plan()
            self._check_auth()
            blocking = self.journal.list_blocking(self.plan.plan_id)
            if blocking:
                raise UnresolvedReceiptError(
                    "В плане есть неразрешённые или отправленные позиции. "
                    "Сначала выполните reconcile и resolve.",
                    details={
                        "receipts": [
                            {"receipt_id": row["receipt_id"], "status": row["status"]}
                            for row in blocking
                        ]
                    },
                )

            rows = self.journal.list_receipts(self.plan.plan_id)
            if only is not None:
                if only not in self._by_id:
                    raise ReceiptNotFoundError(
                        f"Позиция {only} отсутствует в плане.",
                        details={"receipt_id": only},
                    )
                rows = [row for row in rows if row["receipt_id"] == only]
            pending = [row for row in rows if row["status"] in (STATUS_PENDING, STATUS_FAILED_VALIDATION)]
            if limit is not None:
                pending = pending[:limit]
            target_ids = {row["receipt_id"] for row in pending}
            skipped = [row["receipt_id"] for row in rows if row["receipt_id"] not in target_ids]

            result = IssueResult(
                plan_id=self.plan.plan_id,
                plan_hash=self.plan.plan_hash,
                skipped=skipped,
                total_planned=len(self.plan.receipts),
            )
            if not pending:
                return result

            for index, row in enumerate(pending):
                if index:
                    # Не даём ФНС частые запросы на создание чеков: пауза обязательна.
                    time.sleep(ISSUE_REQUEST_DELAY_SECONDS)
                receipt_id = row["receipt_id"]
                receipt = self._receipt(receipt_id)
                payload = receipt.to_api_payload()
                self.journal.mark_sending(self.plan.plan_id, receipt_id, payload)
                try:
                    created = self.gateway.create_receipt(receipt)
                except GatewayReceiptUnknown as exc:
                    self.journal.mark_unresolved(
                        self.plan.plan_id,
                        receipt_id,
                        error_code=exc.api_code or exc.code,
                        error_message=str(exc),
                        payload=exc.payload or payload,
                        response=exc.response,
                    )
                    result.unresolved.append(
                        _outcome_from_row(self.journal.find_receipt(self.plan.plan_id, receipt_id))
                    )
                    break
                except (AuthRequiredError, PlanValidationError) as exc:
                    self.journal.mark_failed(
                        self.plan.plan_id,
                        receipt_id,
                        error_code=exc.code,
                        error_message=str(exc),
                    )
                    raise
                except Exception as exc:
                    self.journal.mark_unresolved(
                        self.plan.plan_id,
                        receipt_id,
                        error_code="unexpected_creation_error",
                        error_message=str(exc) or exc.__class__.__name__,
                        payload=payload,
                    )
                    result.unresolved.append(
                        _outcome_from_row(self.journal.find_receipt(self.plan.plan_id, receipt_id))
                    )
                    break

                receipt_uuid = getattr(created, "uuid", None) or getattr(
                    created, "approved_receipt_uuid", None
                )
                if not receipt_uuid:
                    self.journal.mark_unresolved(
                        self.plan.plan_id,
                        receipt_id,
                        error_code="missing_receipt_uuid",
                        error_message="API не вернул UUID созданного чека.",
                        payload=payload,
                    )
                    result.unresolved.append(
                        _outcome_from_row(self.journal.find_receipt(self.plan.plan_id, receipt_id))
                    )
                    break

                request_time = getattr(created, "request_time", None)
                if request_time is not None:
                    payload = dict(payload)
                    try:
                        payload["requestTime"] = request_time.isoformat()
                    except AttributeError:
                        payload["requestTime"] = _parse_datetime(request_time).isoformat() if _parse_datetime(request_time) else str(request_time)

                self.journal.mark_created(
                    self.plan.plan_id,
                    receipt_id,
                    str(receipt_uuid),
                    payload=payload,
                )
                outcome = self._save_artifacts_and_update(receipt, str(receipt_uuid))
                result.created.append(outcome)
                if outcome.status == STATUS_CREATED_ARTIFACT_PENDING:
                    result.artifacts_pending.append(receipt_id)
            return result

    # ---------- артефакты ----------

    def _download_artifacts(
        self, receipt_uuid: str
    ) -> tuple[bytes | None, bytes | None, dict[str, Any] | None, list[str]]:
        errors: list[str] = []
        json_bytes: bytes | None = None
        print_bytes: bytes | None = None
        data: dict[str, Any] | None = None

        try:
            json_bytes = self.gateway.download_receipt_raw(receipt_uuid, "json")
        except ToolError as exc:
            errors.append(f"JSON чека: {exc}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"JSON чека: {exc}")

        if json_bytes:
            try:
                parsed = json.loads(json_bytes.decode("utf-8"))
                if isinstance(parsed, dict):
                    data = parsed
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                errors.append(f"JSON чека не разобран: {exc}")

        if data is None:
            try:
                received = self.gateway.get_receipt(receipt_uuid)
                if isinstance(received, dict):
                    data = received
                    json_bytes = json.dumps(received, ensure_ascii=False).encode("utf-8")
            except ToolError as exc:
                errors.append(f"JSON чека: {exc}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"JSON чека: {exc}")

        try:
            print_bytes = self.gateway.download_receipt_raw(receipt_uuid, "print")
        except ToolError as exc:
            errors.append(f"Печатная форма: {exc}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Печатная форма: {exc}")
        return json_bytes, print_bytes, data, errors

    def _save_artifacts_and_update(
        self, receipt: PlanReceipt, receipt_uuid: str
    ) -> ReceiptOutcome:
        json_bytes, print_bytes, data, download_errors = self._download_artifacts(receipt_uuid)
        warnings: list[str] = []
        if data is not None:
            warnings = verify_receipt_data(data, receipt)
        else:
            warnings = ["JSON чека не получен; автоматическая сверка не выполнена."]

        artifact_result: ArtifactResult
        try:
            artifact_result = self.artifacts.save(
                self.plan.plan_id,
                receipt.receipt_id,
                receipt_uuid,
                json_bytes=json_bytes,
                print_bytes=print_bytes,
            )
        except Exception as exc:  # noqa: BLE001
            artifact_result = ArtifactResult(
                image_status="pending",
                error_message=str(exc) or exc.__class__.__name__,
            )

        messages = list(download_errors)
        if artifact_result.error_message:
            messages.append(artifact_result.error_message)
        messages.extend(warnings)
        error_message = "; ".join(message for message in messages if message) or None

        print_path = str(artifact_result.raw_path) if artifact_result.raw_path else None
        image_path = str(artifact_result.image_path) if artifact_result.image_path else None
        json_path = str(artifact_result.json_path) if artifact_result.json_path else None

        if artifact_result.is_complete:
            if warnings or artifact_result.error_message:
                journal_error_code = "verification_warning" if warnings else "artifact_warning"
                journal_error_message = error_message
            else:
                journal_error_code = None
                journal_error_message = None
            self.journal.mark_artifacts(
                self.plan.plan_id,
                receipt.receipt_id,
                print_path=print_path or "",
                image_path=image_path,
                json_path=json_path,
                error_code=journal_error_code,
                error_message=journal_error_message,
            )
        else:
            code = "image_failed" if artifact_result.raw_path else "artifact_pending"
            self.journal.mark_artifact_pending(
                self.plan.plan_id,
                receipt.receipt_id,
                error_code=code,
                error_message=error_message or "Файлы чека не сохранены.",
                print_path=print_path,
                image_path=image_path,
                json_path=json_path,
            )
        return _outcome_from_row(self.journal.find_receipt(self.plan.plan_id, receipt.receipt_id))

    # ---------- сверка ----------

    def reconcile(self, *, only: str | None = None) -> dict[str, Any]:
        with LockFile(self.config.lock_file):
            self._ensure_plan()
            self._check_auth()
            rows = [
                row
                for row in self.journal.list_receipts(self.plan.plan_id)
                if row["status"] in (STATUS_SENDING, STATUS_UNRESOLVED)
            ]
            if only is not None:
                if only not in self._by_id:
                    raise ReceiptNotFoundError(
                        f"Позиция {only} отсутствует в плане.",
                        details={"receipt_id": only},
                    )
                rows = [row for row in rows if row["receipt_id"] == only]

            unresolved_items: list[dict[str, Any]] = []
            for row in rows:
                receipt = self._receipt(row["receipt_id"])
                payload = row.get("payload") if isinstance(row.get("payload"), dict) else None
                if not payload:
                    payload = receipt.to_api_payload()
                try:
                    candidates = self.gateway.find_candidates(payload)
                except ToolError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    raise ToolError(f"Не удалось найти кандидатов: {exc}") from exc
                candidate_dicts = [self._candidate_to_dict(item) for item in candidates]
                self.journal.save_candidates(self.plan.plan_id, row["receipt_id"], candidate_dicts)
                unresolved_items.append(
                    {
                        "receipt_id": row["receipt_id"],
                        "status": row["status"],
                        "error_code": row.get("error_code"),
                        "error_message": row.get("error_message"),
                        "candidates": candidate_dicts,
                    }
                )
            return {
                "ok": not unresolved_items,
                "plan_id": self.plan.plan_id,
                "unresolved": unresolved_items,
                "exit_code": 4 if unresolved_items else 0,
            }

    @staticmethod
    def _candidate_to_dict(candidate: Any) -> dict[str, Any]:
        if isinstance(candidate, dict):
            data = dict(candidate)
        elif hasattr(candidate, "model_dump"):
            data = candidate.model_dump(by_alias=True, mode="json")
        else:
            data = {
                key: getattr(candidate, key, None)
                for key in (
                    "uuid",
                    "receipt_id",
                    "total_amount",
                    "operation_time",
                    "payment_type",
                    "income_type",
                    "services",
                )
            }
        uuid = data.get("uuid") or data.get("approvedReceiptUuid") or data.get("receiptId")
        if uuid:
            data["uuid"] = str(uuid)
        return data

    # ---------- ручное подтверждение кандидата ----------

    def resolve(self, *, receipt_id: str, receipt_uuid: str, confirm: bool = False) -> ReceiptOutcome:
        if not confirm:
            raise ConfirmationRequiredError(
                "Для подтверждения кандидата нужен --confirm."
            )
        with LockFile(self.config.lock_file):
            self._ensure_plan()
            self._check_auth()
            row = self.journal.find_receipt(self.plan.plan_id, receipt_id)
            if row["status"] not in (STATUS_SENDING, STATUS_UNRESOLVED):
                raise ReceiptStateError(
                    "Подтвердить можно только позицию в статусе unresolved или sending.",
                    details={"status": row["status"]},
                )
            receipt = self._receipt(receipt_id)
            data = self.gateway.get_receipt(receipt_uuid)
            if not isinstance(data, dict):
                raise UnresolvedReceiptError(
                    "Чек с указанным UUID не найден в «Моём налоге».",
                    details={"receipt_uuid": receipt_uuid},
                )
            warnings = verify_receipt_data(data, receipt)
            if warnings:
                raise UnresolvedReceiptError(
                    "Кандидат не совпадает с планом; позиция не подтверждена.",
                    details={"receipt_uuid": receipt_uuid, "warnings": warnings},
                )
            self.journal.mark_created(
                self.plan.plan_id,
                receipt_id,
                receipt_uuid,
                payload=row.get("payload") if isinstance(row.get("payload"), dict) else None,
            )
            return self._save_artifacts_and_update(receipt, receipt_uuid)

    # ---------- докачка файлов ----------

    def fetch(self, *, receipt_id: str) -> ReceiptOutcome:
        with LockFile(self.config.lock_file):
            self._ensure_plan()
            self._check_auth()
            row = self.journal.find_receipt(self.plan.plan_id, receipt_id)
            if not row.get("receipt_uuid"):
                raise ReceiptStateError(
                    "У позиции нет UUID созданного чека. Сначала выполните reconcile и resolve.",
                    details={"status": row["status"]},
                )
            if row["status"] not in (STATUS_CREATED, STATUS_CREATED_ARTIFACT_PENDING):
                raise ReceiptStateError(
                    "Файлы можно докачать только для созданного чека.",
                    details={"status": row["status"]},
                )
            receipt = self._receipt(receipt_id)
            return self._save_artifacts_and_update(receipt, row["receipt_uuid"])

    # ---------- ручной сброс ----------

    def reset(
        self,
        *,
        receipt_id: str,
        reason: str,
        force: bool = False,
        confirm: bool = False,
    ) -> dict[str, Any]:
        if not confirm:
            raise ConfirmationRequiredError("Для сброса позиции нужен --confirm.")
        if not reason.strip():
            raise PlanValidationError("Для сброса нужна непустая причина.")
        with LockFile(self.config.lock_file):
            self._ensure_plan()
            self.journal.find_receipt(self.plan.plan_id, receipt_id)
            self.journal.reset_receipt(
                self.plan.plan_id,
                receipt_id,
                reason=reason.strip(),
                force=force,
            )
            return {
                "ok": True,
                "plan_id": self.plan.plan_id,
                "receipt_id": receipt_id,
                "status": STATUS_PENDING,
                "reason": reason.strip(),
            }

    # ---------- статус ----------

    def status(self) -> dict[str, Any]:
        self._ensure_plan()
        rows = self.journal.list_receipts(self.plan.plan_id)
        blocking = [
            {
                "receipt_id": row["receipt_id"],
                "status": row["status"],
                "error_code": row.get("error_code"),
                "error_message": row.get("error_message"),
                "receipt_uuid": row.get("receipt_uuid"),
            }
            for row in rows
            if row["status"] in (STATUS_SENDING, STATUS_UNRESOLVED)
        ]
        return {
            "ok": not blocking,
            "plan_id": self.plan.plan_id,
            "plan_hash": self.plan.plan_hash,
            "total_planned": len(self.plan.receipts),
            "counts": self.journal.counts(self.plan.plan_id),
            "blocking": blocking,
            "exit_code": 4 if blocking else 0,
        }
