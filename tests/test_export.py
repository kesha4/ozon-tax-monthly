# -*- coding: utf-8 -*-
from __future__ import annotations

import csv
import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.helpers import FakeGateway, write_config

from moy_nalog_receipts.errors import AuthRequiredError, PlanValidationError
from moy_nalog_receipts.export import ReceiptExporter


def income(
    receipt_uuid: str,
    operation_time: str,
    amount: str,
    *,
    income_type: str = "FROM_LEGAL_ENTITY",
    payment_type: str = "WIRE",
    cancelled: bool = False,
) -> dict:
    return {
        "uuid": receipt_uuid,
        "total_amount": amount,
        "operation_time": operation_time,
        "payment_type": payment_type,
        "income_type": income_type,
        "services": [
            {"name": f"Услуга {receipt_uuid}", "amount": amount, "quantity": 1}
        ],
        "cancellation_info": {"comment": "Возврат"} if cancelled else None,
    }


def receipt_data(
    receipt_uuid: str,
    operation_time: str,
    amount: str,
    *,
    payer: str = "ООО «Ромашка»",
    inn: str = "7700000000",
    cancelled: bool = False,
) -> dict:
    return {
        "receiptId": receipt_uuid,
        "totalAmount": amount,
        "operationTime": operation_time,
        "paymentType": "WIRE",
        "incomeType": "FROM_LEGAL_ENTITY",
        "clientInn": inn,
        "clientDisplayName": payer,
        "services": [
            {
                "name": f"Услуга {receipt_uuid}",
                "amount": amount,
                "quantity": 1,
            }
        ],
        "cancellationInfo": {"comment": "Возврат"} if cancelled else None,
    }


class ExportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = write_config(Path(self.tmp.name))
        self.gateway = FakeGateway()
        self.gateway.print_bytes = b"\x89PNG\r\n\x1a\nfake"
        self.output = Path(self.tmp.name) / "export"

    def exporter(self, *, force: bool = False) -> ReceiptExporter:
        return ReceiptExporter(self.config, self.gateway, delay=0, force=force)

    def test_saves_png_json_and_reports(self) -> None:
        self.gateway.incomes = [
            income("u-1", "2026-01-31T12:00:00+03:00", "100.00"),
            income(
                "u-2",
                "2026-02-28T15:00:00+03:00",
                "50.50",
                income_type="FROM_INDIVIDUAL",
                payment_type="CASH",
            ),
        ]
        self.gateway.receipt_data = {
            "u-1": receipt_data("u-1", "2026-01-31T12:00:00+03:00", "100.00"),
            "u-2": {
                **receipt_data("u-2", "2026-02-28T15:00:00+03:00", "50.50", payer=""),
                "incomeType": "FROM_INDIVIDUAL",
                "paymentType": "CASH",
            },
        }

        result = self.exporter().export(
            date_from=date(2026, 1, 1),
            date_to=date(2026, 12, 31),
            output=self.output,
        )

        self.assertEqual(result["exit_code"], 0, result["warnings"])
        self.assertEqual(result["receipts"], 2)
        self.assertEqual(result["total_amount"], "150.50")
        self.assertEqual(result["png_saved"], 2)
        self.assertEqual(result["json_saved"], 2)
        self.assertTrue((self.output / "2026-01-31__u-1.png").exists())
        self.assertTrue((self.output / "2026-01-31__u-1.json").exists())
        self.assertTrue((self.output / "2026-02-28__u-2.png").exists())
        self.assertTrue((self.output / "2026-02-28__u-2.json").exists())
        self.assertTrue((self.output / "README.md").exists())
        self.assertTrue((self.output / "receipts.csv").exists())

        report = (self.output / "README.md").read_text(encoding="utf-8")
        self.assertIn("2 чеков", report)
        self.assertIn("150.50", report)
        self.assertIn("u-1", report)

        with (self.output / "receipts.csv").open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle, delimiter=";"))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][2], "u-1")
        self.assertEqual(rows[1][3], "100.00")

        self.assertTrue(self.gateway.list_incomes_calls)
        first_call = self.gateway.list_incomes_calls[0]
        self.assertEqual(first_call["from_date"].date(), date(2025, 12, 31))
        self.assertEqual(first_call["to_date"].date(), date(2026, 12, 31))
        self.assertEqual(len(self.gateway.download_calls), 4)

    def test_filters_by_local_date_and_paginates(self) -> None:
        self.gateway.income_page_size = 2
        self.gateway.incomes = [
            income("u-0", "2025-12-31T23:30:00+03:00", "1.00"),
            income("u-1", "2026-01-01T00:30:00+03:00", "2.00"),
            income("u-2", "2026-06-15T12:00:00+03:00", "3.00"),
            income("u-3", "2026-12-31T23:30:00+03:00", "4.00"),
            income("u-4", "2027-01-01T00:30:00+03:00", "5.00"),
        ]
        for item in self.gateway.incomes:
            self.gateway.receipt_data[item["uuid"]] = receipt_data(
                item["uuid"], item["operation_time"], item["total_amount"]
            )

        result = self.exporter().export(
            date_from=date(2026, 1, 1),
            date_to=date(2026, 12, 31),
            output=self.output,
        )

        self.assertEqual(result["exit_code"], 0, result["warnings"])
        self.assertEqual(result["receipts"], 3)
        self.assertEqual(len(self.gateway.list_incomes_calls), 3)
        self.assertTrue((self.output / "2026-01-01__u-1.png").exists())
        self.assertTrue((self.output / "2026-12-31__u-3.png").exists())
        self.assertFalse((self.output / "2025-12-31__u-0.png").exists())
        self.assertFalse((self.output / "2027-01-01__u-4.png").exists())

    def test_repeat_skips_downloads_and_force_redownloads(self) -> None:
        self.gateway.incomes = [
            income("u-1", "2026-01-31T12:00:00+03:00", "100.00")
        ]
        self.gateway.receipt_data = {
            "u-1": receipt_data("u-1", "2026-01-31T12:00:00+03:00", "100.00")
        }

        first = self.exporter().export(
            date_from=date(2026, 1, 1),
            date_to=date(2026, 12, 31),
            output=self.output,
        )
        self.assertEqual(first["exit_code"], 0)
        self.assertEqual(len(self.gateway.download_calls), 2)

        second = self.exporter().export(
            date_from=date(2026, 1, 1),
            date_to=date(2026, 12, 31),
            output=self.output,
        )
        self.assertEqual(second["exit_code"], 0)
        self.assertEqual(len(self.gateway.download_calls), 2)

        forced = self.exporter(force=True).export(
            date_from=date(2026, 1, 1),
            date_to=date(2026, 12, 31),
            output=self.output,
        )
        self.assertEqual(forced["exit_code"], 0)
        self.assertEqual(len(self.gateway.download_calls), 4)

    def test_cancelled_receipt_is_reported(self) -> None:
        self.gateway.incomes = [
            income("u-active", "2026-01-31T12:00:00+03:00", "100.00"),
            income("u-cancel", "2026-02-28T12:00:00+03:00", "50.00", cancelled=True),
        ]
        self.gateway.receipt_data = {
            "u-active": receipt_data("u-active", "2026-01-31T12:00:00+03:00", "100.00"),
            "u-cancel": receipt_data(
                "u-cancel", "2026-02-28T12:00:00+03:00", "50.00", cancelled=True
            ),
        }

        result = self.exporter().export(
            date_from=date(2026, 1, 1),
            date_to=date(2026, 12, 31),
            output=self.output,
        )

        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["receipts"], 2)
        self.assertEqual(result["active"], 1)
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(result["total_amount"], "150.00")
        self.assertEqual(result["active_amount"], "100.00")
        report = (self.output / "README.md").read_text(encoding="utf-8")
        self.assertIn("аннулирован", report)

    def test_missing_artifacts_returns_6(self) -> None:
        self.gateway.incomes = [
            income("u-1", "2026-01-31T12:00:00+03:00", "100.00")
        ]
        self.gateway.fail_print = True
        self.gateway.fail_json = True

        result = self.exporter().export(
            date_from=date(2026, 1, 1),
            date_to=date(2026, 12, 31),
            output=self.output,
        )

        self.assertEqual(result["exit_code"], 6)
        self.assertFalse(result["ok"])
        self.assertEqual(result["missing_png"], ["u-1"])
        self.assertEqual(result["missing_json"], ["u-1"])
        self.assertTrue((self.output / "README.md").exists())

    def test_requires_auth(self) -> None:
        self.gateway.is_authenticated = False
        with self.assertRaises(AuthRequiredError):
            self.exporter().export(
                date_from=date(2026, 1, 1),
                date_to=date(2026, 12, 31),
                output=self.output,
            )
        self.assertEqual(self.gateway.list_incomes_calls, [])
        self.assertFalse(self.output.exists())

    def test_rejects_reversed_period(self) -> None:
        with self.assertRaises(PlanValidationError):
            self.exporter().export(
                date_from=date(2026, 12, 31),
                date_to=date(2026, 1, 1),
                output=self.output,
            )


if __name__ == "__main__":
    unittest.main()
