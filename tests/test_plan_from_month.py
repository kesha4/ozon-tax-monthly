# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import openpyxl

import moy_nalog_plan_from_month as adapter
from moy_nalog_receipts.plan import parse_plan
from ozon_config import load_config

CONTRACT = "по Договору оферты для Продавцов на Платформе OZON № TEST/25 от 01.01.2025"


def write_ozon_config(tmp: Path) -> dict:
    data = {
        "seller": {"name": "Иван Иванов", "inn": "123456789012"},
        "contract": {
            "title": "Договору оферты для Продавцов на Платформе OZON",
            "number": "TEST/25",
            "date": "01.01.2025",
        },
        "ozon": {
            "legal_entity": "ООО «Ромашка»",
            "legal_entity_inn": "7700000000",
            "company_id": "0000000",
        },
        "moy_nalog": {"timezone": "Europe/Moscow"},
    }
    path = tmp / "config.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return load_config(path)


def make_analysis() -> dict:
    return {
        "realization": {
            "file": "realization.xlsx",
            "meta": {
                "report_number": "111",
                "report_date": "31.01.2025",
                "period_from": "01.01.2025",
                "period_to": "31.01.2025",
                "contract": CONTRACT,
            },
            "warnings": [],
        },
        "buyouts": {
            "files": [
                {
                    "file": "buyout.xlsx",
                    "meta": {"period_from": "01.01.2025", "period_to": "31.01.2025"},
                    "report_numbers": [{"number": "B1", "date": "02.01.2025"}],
                }
            ]
        },
        "mutual": {
            "files": [
                {
                    "file": "mutual.xlsx",
                    "items": [
                        {
                            "name": "Выкуп товара у селлера",
                            "document": "№UPD1 от 01.01.2025",
                            "document_date": "2025-01-15",
                            "debit": 300,
                            "credit": 300,
                        }
                    ],
                }
            ]
        },
        "loyalty": {
            "files": [
                {
                    "file": "loyalty.xlsx",
                    "meta": {"report_number": "111", "report_date": "31.01.2025"},
                }
            ],
            "by_partner": [
                {
                    "partner": "ООО «Ромашка»",
                    "inn": "7700000000",
                    "total": 120.0,
                    "programs": ["Звёздные товары", "Зелёная цена"],
                },
                {
                    "partner": "ПАО «Банк»",
                    "inn": "4400000000",
                    "total": 30.0,
                    "programs": ["Зелёная цена"],
                },
            ],
        },
        "income_summary": {
            "realization_4pct_base": 1000.0,
            "buyout_net_6pct": 200.0,
            "additional_buyout_upd_6pct": 300.0,
            "loyalty_partners_6pct": 150.0,
        },
        "warnings": [],
    }


def make_mutual_xlsx(path: Path, *, with_payment: bool = True) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["Наименование", "Документ", "Дата", "Сумма"])
    sheet.append(
        [
            "Выкуп товара у селлера",
            "№UPD1 от 01.01.2025",
            datetime(2025, 1, 15),
            300,
        ]
    )
    if with_payment:
        sheet.append(
            [
                "Платежное поручение",
                "№PAY1 от 20.01.2025",
                datetime(2025, 1, 20),
                300,
            ]
        )
    workbook.save(path)


def make_compensation_xlsx(path: Path) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.cell(2, 2, "Отчёт о компенсациях № 777 от 31.01.2025 за январь 2025")
    sheet.cell(5, 1, "Всего к начислению:")
    sheet.cell(5, 2, 50.0)
    workbook.save(path)


class PlanFromMonthTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.month_dir = self.root / "2025-01"
        self.month_dir.mkdir()
        self.cfg = write_ozon_config(self.root)
        make_mutual_xlsx(self.month_dir / "mutual.xlsx")
        make_compensation_xlsx(self.month_dir / "CompensationReport_777_20250203.xlsx")
        self.tz = ZoneInfo("Europe/Moscow")

    def test_builds_individual_legal_and_compensation_receipts(self) -> None:
        data, warnings = adapter.build_plan(
            make_analysis(),
            self.month_dir,
            self.cfg,
            self.tz,
            year=2025,
            month=1,
            plan_id="test-month",
        )
        plan = parse_plan(data, self.tz)
        self.assertEqual(warnings, [])
        self.assertEqual(len(plan.receipts), 6)
        self.assertEqual(plan.to_summary()["individual_count"], 1)
        self.assertEqual(plan.to_summary()["legal_entity_count"], 5)
        self.assertEqual(plan.to_summary()["total_amount"], "1700.00")
        by_kind = {r.meta["kind"]: r for r in plan.receipts if r.meta["kind"] != "partners"}
        self.assertEqual(by_kind["realization"].operation_time, datetime(2025, 1, 31, 12, tzinfo=self.tz))
        self.assertEqual(by_kind["buyout"].operation_time, datetime(2025, 1, 31, 12, tzinfo=self.tz))
        self.assertEqual(by_kind["upd"].operation_time, datetime(2025, 1, 20, 12, tzinfo=self.tz))
        self.assertEqual(by_kind["compensation"].operation_time, datetime(2025, 1, 31, 12, tzinfo=self.tz))
        self.assertIn("платёжному поручению №PAY1", by_kind["upd"].items[0].name)
        partners = [r for r in plan.receipts if r.meta["kind"] == "partners"]
        self.assertEqual(len(partners), 2)
        self.assertEqual({r.client.inn for r in partners}, {"7700000000", "4400000000"})
        self.assertEqual(by_kind["realization"].client.income_type, "FROM_INDIVIDUAL")
        self.assertEqual(by_kind["buyout"].client.income_type, "FROM_LEGAL_ENTITY")

    def test_missing_upd_payment_adds_warning_and_uses_fallback_date(self) -> None:
        make_mutual_xlsx(self.month_dir / "mutual.xlsx", with_payment=False)
        data, warnings = adapter.build_plan(
            make_analysis(),
            self.month_dir,
            self.cfg,
            self.tz,
            year=2025,
            month=1,
            plan_id="test-month-no-payment",
        )
        plan = parse_plan(data, self.tz)
        upd = next(r for r in plan.receipts if r.meta["kind"] == "upd")
        self.assertEqual(upd.operation_time, datetime(2025, 1, 31, 12, tzinfo=self.tz))
        self.assertTrue(any("платёжное поручение" in w for w in warnings))

    def test_premium_act_is_reported_as_warning(self) -> None:
        (self.month_dir / "Акт о премии за расчёты баллами.xlsx").write_bytes(b"")
        data, warnings = adapter.build_plan(
            make_analysis(),
            self.month_dir,
            self.cfg,
            self.tz,
            year=2025,
            month=1,
            plan_id="test-month-premium",
        )
        parse_plan(data, self.tz)
        self.assertTrue(any("премии" in w for w in warnings))

    def test_receipt_name_is_capped_at_255_chars(self) -> None:
        receipt = adapter._receipt(
            year=2026,
            month=8,
            kind="buyout",
            amount=Decimal("100.00"),
            operation=datetime(2026, 8, 15, 12, tzinfo=self.tz),
            payment_type="WIRE",
            client={
                "income_type": "FROM_LEGAL_ENTITY",
                "inn": "7700000000",
                "display_name": "ООО «Ромашка»",
            },
            description="я" * 300,
            meta={},
            seen={},
        )
        self.assertEqual(len(receipt["items"][0]["name"]), 255)
        self.assertEqual(receipt["items"][0]["name"], "я" * 255)

    def test_receipt_ids_do_not_include_inn_or_amount(self) -> None:
        data, _ = adapter.build_plan(
            make_analysis(),
            self.month_dir,
            self.cfg,
            self.tz,
            year=2025,
            month=1,
            plan_id="test-month-ids",
        )
        for receipt in data["receipts"]:
            self.assertNotIn("7700000000", receipt["id"])
            self.assertNotIn("4400000000", receipt["id"])
            self.assertNotIn("1000.00", receipt["id"])


if __name__ == "__main__":
    unittest.main()
