# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import moy_nalog_plan_from_ozon as adapter
from moy_nalog_receipts.errors import PlanValidationError
from moy_nalog_receipts.plan import parse_plan


class PlanFromOzonTest(unittest.TestCase):
    def setUp(self) -> None:
        self.data = {
            "year": 2025,
            "rows": [
                {
                    "month": 1,
                    "kind": "Партнёры",
                    "payer": "ООО «Ромашка»",
                    "inn": "7700000000",
                    "amount": 123.45,
                    "rate": 6,
                    "description": "Выплата по отчёту № 1 от 31.01.2025 за январь 2025",
                    "source": "loyalty.xlsx",
                },
                {
                    "month": 4,
                    "kind": "Выкуп",
                    "payer": "ООО «Ромашка»",
                    "inn": "7700000000",
                    "amount": 67.89,
                    "rate": 6,
                    "description": (
                        "Реализация товаров (выкуп маркетплейсом) за период "
                        "с 01.04.2025 по 15.04.2025 согласно отчёту"
                    ),
                    "source": "buyout.xlsx",
                },
                {
                    "month": 2,
                    "kind": "Реализация",
                    "payer": "",
                    "inn": "",
                    "amount": 50.0,
                    "rate": 4,
                    "description": "Реализация товаров физическому лицу от 28.02.2025",
                    "source": "realization.xlsx",
                },
            ],
        }

    def test_supports_individual_and_legal_and_dates(self) -> None:
        plan_data = adapter._plan(
            self.data,
            timezone_name="Europe/Moscow",
            plan_id="example-2025",
            legal_payment="WIRE",
            individual_payment="CASH",
        )
        plan = parse_plan(plan_data, ZoneInfo("Europe/Moscow"))
        self.assertEqual(len(plan.receipts), 3)
        summary = plan.to_summary()
        self.assertEqual(summary["individual_count"], 1)
        self.assertEqual(summary["legal_entity_count"], 2)
        self.assertEqual(plan.receipts[0].operation_time, datetime(2025, 1, 31, 12, tzinfo=ZoneInfo("Europe/Moscow")))
        self.assertEqual(plan.receipts[1].operation_time, datetime(2025, 4, 15, 12, tzinfo=ZoneInfo("Europe/Moscow")))
        self.assertEqual(plan.receipts[2].client.income_type, "FROM_INDIVIDUAL")
        self.assertEqual(plan.receipts[2].payment_type, "CASH")
        for receipt in plan.receipts:
            self.assertNotIn("7700000000", receipt.receipt_id)
            self.assertNotIn("123.45", receipt.receipt_id)
            self.assertNotIn("67.89", receipt.receipt_id)

    def test_legal_entity_without_inn_is_rejected(self) -> None:
        data = {
            "year": 2025,
            "rows": [
                {
                    "month": 1,
                    "kind": "Партнёры",
                    "payer": "ООО «ОЗОН Банк»",
                    "inn": "",
                    "amount": 10,
                    "rate": 6,
                    "description": "Выплата от 31.01.2025",
                    "source": "x.xlsx",
                }
            ],
        }
        with self.assertRaises(PlanValidationError):
            adapter._plan(
                data,
                timezone_name="Europe/Moscow",
                plan_id="bad",
                legal_payment="WIRE",
                individual_payment="CASH",
            )


if __name__ == "__main__":
    unittest.main()
