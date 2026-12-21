# -*- coding: utf-8 -*-
"""Журнал плана и чеков в SQLite.

Журнал — локальный источник истины о том, что уже отправлено и что
произошло. Он не является заменой личному кабинету «Мой налог»:
окончательную сверку в кабинете делает человек.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from .errors import PlanChangedError, ReceiptNotFoundError, ReceiptStateError
from .plan import Plan
from .utils import utc_now_iso

STATUS_PENDING = "pending"
STATUS_SENDING = "sending"
STATUS_CREATED = "created"
STATUS_CREATED_ARTIFACT_PENDING = "created_artifact_pending"
STATUS_UNRESOLVED = "unresolved"
STATUS_FAILED_VALIDATION = "failed_validation"
STATUS_CANCELLED = "cancelled"

ALL_STATUSES = (
    STATUS_PENDING,
    STATUS_SENDING,
    STATUS_CREATED,
    STATUS_CREATED_ARTIFACT_PENDING,
    STATUS_UNRESOLVED,
    STATUS_FAILED_VALIDATION,
    STATUS_CANCELLED,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
    plan_id TEXT PRIMARY KEY,
    plan_hash TEXT NOT NULL,
    source_file TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS receipts (
    plan_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL,
    payload_json TEXT,
    operation_time TEXT NOT NULL,
    income_type TEXT NOT NULL,
    client_inn TEXT,
    client_display_name TEXT,
    payment_type TEXT NOT NULL,
    total_amount TEXT NOT NULL,
    status TEXT NOT NULL,
    receipt_uuid TEXT,
    print_path TEXT,
    image_path TEXT,
    json_path TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    resolved_at TEXT,
    PRIMARY KEY (plan_id, receipt_id)
);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL,
    result TEXT NOT NULL,
    error_code TEXT,
    error_message TEXT,
    payload_json TEXT,
    response_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS candidates (
    plan_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL,
    uuid TEXT NOT NULL,
    data_json TEXT NOT NULL,
    found_at TEXT NOT NULL,
    PRIMARY KEY (plan_id, receipt_id, uuid)
);

CREATE INDEX IF NOT EXISTS ix_receipts_plan_status
    ON receipts(plan_id, status);

CREATE INDEX IF NOT EXISTS ix_attempts_receipt
    ON attempts(plan_id, receipt_id);
"""


def _json_dumps(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, default=str)


def _json_loads(value: str | None) -> Any:
    if not value:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None


class Journal:
    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=10)
        self.conn.row_factory = sqlite3.Row
        with self.conn:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA busy_timeout=5000")
            self.conn.executescript(SCHEMA)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    def __enter__(self) -> "Journal":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ---------- план ----------

    def get_plan(self, plan_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM plans WHERE plan_id = ?", (plan_id,)
        ).fetchone()
        return dict(row) if row else None

    def ensure_plan(self, plan: Plan, source_file: str | None = None) -> None:
        now = utc_now_iso()
        existing = self.get_plan(plan.plan_id)
        if existing is None:
            with self.conn:
                self.conn.execute(
                    "INSERT INTO plans(plan_id, plan_hash, source_file, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (plan.plan_id, plan.plan_hash, source_file, now, now),
                )
        else:
            if existing["plan_hash"] != plan.plan_hash:
                raise PlanChangedError(
                    f"План {plan.plan_id} изменился после начала работы. "
                    "Создайте новый plan_id для изменённого плана.",
                    details={
                        "plan_id": plan.plan_id,
                        "old_hash": existing["plan_hash"],
                        "new_hash": plan.plan_hash,
                    },
                )
            with self.conn:
                self.conn.execute(
                    "UPDATE plans SET source_file = COALESCE(?, source_file), updated_at = ? "
                    "WHERE plan_id = ?",
                    (source_file, now, plan.plan_id),
                )
        self.sync_receipts(plan)

    def sync_receipts(self, plan: Plan) -> None:
        """Добавить отсутствующие позиции плана, не трогая уже начатые."""
        now = utc_now_iso()
        with self.conn:
            for receipt in plan.receipts:
                row = self.conn.execute(
                    "SELECT receipt_id FROM receipts WHERE plan_id = ? AND receipt_id = ?",
                    (plan.plan_id, receipt.receipt_id),
                ).fetchone()
                if row is not None:
                    continue
                self.conn.execute(
                    """
                    INSERT INTO receipts(
                        plan_id, receipt_id, payload_json, operation_time, income_type,
                        client_inn, client_display_name, payment_type, total_amount,
                        status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        plan.plan_id,
                        receipt.receipt_id,
                        _json_dumps(receipt.to_api_payload()),
                        receipt.operation_time.isoformat(),
                        receipt.client.income_type,
                        receipt.client.inn,
                        receipt.client.display_name,
                        receipt.payment_type,
                        str(receipt.total),
                        STATUS_PENDING,
                        now,
                        now,
                    ),
                )

    # ---------- чтение ----------

    def get_receipt(self, plan_id: str, receipt_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM receipts WHERE plan_id = ? AND receipt_id = ?",
            (plan_id, receipt_id),
        ).fetchone()
        return self._receipt_dict(row) if row else None

    def find_receipt(self, plan_id: str, receipt_id: str) -> dict[str, Any]:
        row = self.get_receipt(plan_id, receipt_id)
        if row is None:
            raise ReceiptNotFoundError(
                f"Позиция {receipt_id} не найдена в журнале плана {plan_id}.",
                details={"plan_id": plan_id, "receipt_id": receipt_id},
            )
        return row

    def list_receipts(self, plan_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM receipts WHERE plan_id = ? ORDER BY rowid", (plan_id,)
        ).fetchall()
        return [self._receipt_dict(row) for row in rows]

    def list_blocking(self, plan_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM receipts WHERE plan_id = ? AND status IN (?, ?) ORDER BY rowid",
            (plan_id, STATUS_SENDING, STATUS_UNRESOLVED),
        ).fetchall()
        return [self._receipt_dict(row) for row in rows]

    def counts(self, plan_id: str) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT status, COUNT(*) AS n FROM receipts WHERE plan_id = ? GROUP BY status",
            (plan_id,),
        ).fetchall()
        result = {status: 0 for status in ALL_STATUSES}
        for row in rows:
            result[row["status"]] = int(row["n"])
        return result

    @staticmethod
    def _receipt_dict(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["payload"] = _json_loads(data.get("payload_json"))
        return data

    # ---------- запись ----------

    def _require_receipt(self, plan_id: str, receipt_id: str) -> None:
        row = self.conn.execute(
            "SELECT 1 FROM receipts WHERE plan_id = ? AND receipt_id = ?",
            (plan_id, receipt_id),
        ).fetchone()
        if row is None:
            raise ReceiptNotFoundError(
                f"Позиция {receipt_id} не найдена в журнале плана {plan_id}.",
                details={"plan_id": plan_id, "receipt_id": receipt_id},
            )

    def _add_attempt(
        self,
        plan_id: str,
        receipt_id: str,
        result: str,
        *,
        error_code: str | None = None,
        error_message: str | None = None,
        payload: Any = None,
        response: Any = None,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO attempts(
                plan_id, receipt_id, result, error_code, error_message,
                payload_json, response_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                plan_id,
                receipt_id,
                result,
                error_code,
                error_message,
                _json_dumps(payload),
                _json_dumps(response),
                utc_now_iso(),
            ),
        )

    def mark_sending(
        self,
        plan_id: str,
        receipt_id: str,
        payload: dict[str, Any],
    ) -> None:
        self._require_receipt(plan_id, receipt_id)
        now = utc_now_iso()
        with self.conn:
            self.conn.execute(
                "UPDATE receipts SET status = ?, payload_json = ?, error_code = NULL, "
                "error_message = NULL, updated_at = ? WHERE plan_id = ? AND receipt_id = ?",
                (STATUS_SENDING, _json_dumps(payload), now, plan_id, receipt_id),
            )
            self._add_attempt(plan_id, receipt_id, STATUS_SENDING, payload=payload)

    def mark_created(
        self,
        plan_id: str,
        receipt_id: str,
        receipt_uuid: str,
        *,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self._require_receipt(plan_id, receipt_id)
        now = utc_now_iso()
        with self.conn:
            self.conn.execute(
                "UPDATE receipts SET status = ?, receipt_uuid = ?, payload_json = COALESCE(?, payload_json), "
                "error_code = NULL, error_message = NULL, updated_at = ?, resolved_at = ? "
                "WHERE plan_id = ? AND receipt_id = ?",
                (
                    STATUS_CREATED,
                    receipt_uuid,
                    _json_dumps(payload),
                    now,
                    now,
                    plan_id,
                    receipt_id,
                ),
            )
            self._add_attempt(plan_id, receipt_id, STATUS_CREATED, payload=payload)

    def mark_artifact_pending(
        self,
        plan_id: str,
        receipt_id: str,
        *,
        error_code: str,
        error_message: str,
        print_path: str | None = None,
        image_path: str | None = None,
        json_path: str | None = None,
    ) -> None:
        self._require_receipt(plan_id, receipt_id)
        now = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                UPDATE receipts SET
                    status = ?,
                    print_path = COALESCE(?, print_path),
                    image_path = COALESCE(?, image_path),
                    json_path = COALESCE(?, json_path),
                    error_code = ?,
                    error_message = ?,
                    updated_at = ?
                WHERE plan_id = ? AND receipt_id = ?
                """,
                (
                    STATUS_CREATED_ARTIFACT_PENDING,
                    print_path,
                    image_path,
                    json_path,
                    error_code,
                    error_message,
                    now,
                    plan_id,
                    receipt_id,
                ),
            )
            self._add_attempt(
                plan_id,
                receipt_id,
                STATUS_CREATED_ARTIFACT_PENDING,
                error_code=error_code,
                error_message=error_message,
            )

    def mark_artifacts(
        self,
        plan_id: str,
        receipt_id: str,
        *,
        print_path: str,
        image_path: str | None,
        json_path: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        self._require_receipt(plan_id, receipt_id)
        now = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                UPDATE receipts SET
                    status = ?,
                    print_path = ?,
                    image_path = ?,
                    json_path = COALESCE(?, json_path),
                    error_code = ?,
                    error_message = ?,
                    updated_at = ?
                WHERE plan_id = ? AND receipt_id = ?
                """,
                (
                    STATUS_CREATED,
                    print_path,
                    image_path,
                    json_path,
                    error_code,
                    error_message,
                    now,
                    plan_id,
                    receipt_id,
                ),
            )
            self._add_attempt(
                plan_id,
                receipt_id,
                STATUS_CREATED,
                error_code=error_code,
                error_message=error_message,
            )

    def mark_unresolved(
        self,
        plan_id: str,
        receipt_id: str,
        *,
        error_code: str,
        error_message: str,
        payload: dict[str, Any] | None = None,
        response: Any = None,
    ) -> None:
        self._require_receipt(plan_id, receipt_id)
        now = utc_now_iso()
        with self.conn:
            self.conn.execute(
                "UPDATE receipts SET status = ?, payload_json = COALESCE(?, payload_json), "
                "error_code = ?, error_message = ?, updated_at = ? "
                "WHERE plan_id = ? AND receipt_id = ?",
                (
                    STATUS_UNRESOLVED,
                    _json_dumps(payload),
                    error_code,
                    error_message,
                    now,
                    plan_id,
                    receipt_id,
                ),
            )
            self._add_attempt(
                plan_id,
                receipt_id,
                STATUS_UNRESOLVED,
                error_code=error_code,
                error_message=error_message,
                payload=payload,
                response=response,
            )

    def mark_failed(
        self,
        plan_id: str,
        receipt_id: str,
        *,
        error_code: str,
        error_message: str,
    ) -> None:
        self._require_receipt(plan_id, receipt_id)
        now = utc_now_iso()
        with self.conn:
            self.conn.execute(
                "UPDATE receipts SET status = ?, error_code = ?, error_message = ?, updated_at = ? "
                "WHERE plan_id = ? AND receipt_id = ?",
                (
                    STATUS_FAILED_VALIDATION,
                    error_code,
                    error_message,
                    now,
                    plan_id,
                    receipt_id,
                ),
            )
            self._add_attempt(
                plan_id,
                receipt_id,
                STATUS_FAILED_VALIDATION,
                error_code=error_code,
                error_message=error_message,
            )

    def reset_receipt(
        self,
        plan_id: str,
        receipt_id: str,
        *,
        reason: str,
        force: bool = False,
    ) -> None:
        """Ручной возврат позиции в pending.

        Без force разрешён только для failed_validation. Для unresolved/sending
        требуется force, потому что чек мог быть создан.
        """
        row = self.find_receipt(plan_id, receipt_id)
        if row["status"] in (STATUS_CREATED, STATUS_CANCELLED):
            raise ReceiptStateError("Созданный или отменённый чек нельзя сбросить в pending.")
        if row["status"] != STATUS_FAILED_VALIDATION and not force:
            raise ReceiptStateError(
                "Для сброса неразрешённой позиции нужен --force и причина.",
                details={"status": row["status"]},
            )
        now = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                UPDATE receipts SET
                    status = ?, receipt_uuid = NULL, print_path = NULL, image_path = NULL,
                    json_path = NULL, error_code = NULL, error_message = NULL, updated_at = ?
                WHERE plan_id = ? AND receipt_id = ?
                """,
                (STATUS_PENDING, now, plan_id, receipt_id),
            )
            self.conn.execute(
                "DELETE FROM candidates WHERE plan_id = ? AND receipt_id = ?",
                (plan_id, receipt_id),
            )
            self._add_attempt(
                plan_id,
                receipt_id,
                "reset",
                error_message=reason,
            )

    # ---------- кандидаты ----------

    def save_candidates(
        self,
        plan_id: str,
        receipt_id: str,
        candidates: list[dict[str, Any]],
    ) -> None:
        self._require_receipt(plan_id, receipt_id)
        now = utc_now_iso()
        with self.conn:
            self.conn.execute(
                "DELETE FROM candidates WHERE plan_id = ? AND receipt_id = ?",
                (plan_id, receipt_id),
            )
            for candidate in candidates:
                uuid = str(candidate.get("uuid") or "")
                if not uuid:
                    continue
                self.conn.execute(
                    "INSERT OR REPLACE INTO candidates(plan_id, receipt_id, uuid, data_json, found_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        plan_id,
                        receipt_id,
                        uuid,
                        _json_dumps(candidate),
                        now,
                    ),
                )
            self._add_attempt(
                plan_id,
                receipt_id,
                "candidates_found",
                payload={"count": len(candidates), "uuids": [c.get("uuid") for c in candidates]},
            )

    def list_candidates(self, plan_id: str, receipt_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM candidates WHERE plan_id = ? AND receipt_id = ? ORDER BY found_at, uuid",
            (plan_id, receipt_id),
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            data = _json_loads(row["data_json"]) or {}
            if isinstance(data, dict):
                data.setdefault("uuid", row["uuid"])
                data["found_at"] = row["found_at"]
                result.append(data)
        return result
