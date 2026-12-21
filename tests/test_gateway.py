# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.helpers import test_plan, write_config

from moy_nalog_receipts.errors import DuplicateReceipt, GatewayReceiptUnknown, PlanValidationError
from moy_nalog_receipts.gateway import MoyNalogGateway


class GatewayTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = write_config(Path(self.tmp.name))
        self.plan = test_plan(self.config)
        self.gateway = MoyNalogGateway(self.config)
        self.addCleanup(self.gateway.close)

    def test_models_are_converted(self) -> None:
        class FakeClient:
            def __init__(self) -> None:
                self.kwargs = None

            def create_receipt_multi(self, **kwargs):
                self.kwargs = kwargs
                return object()

            def close(self):
                pass

        fake = FakeClient()
        self.gateway._client = fake
        self.gateway.create_receipt(self.plan.receipts[0])
        self.assertEqual(fake.kwargs["client"].income_type.value, "FROM_LEGAL_ENTITY")
        self.assertEqual(fake.kwargs["client"].inn, "7700000000")
        self.assertEqual(fake.kwargs["client"].display_name, "ООО «Ромашка»")
        self.assertEqual(fake.kwargs["payment_type"].value, "WIRE")
        self.assertEqual(fake.kwargs["items"][0].name, "Реализация товаров по договору")
        self.assertEqual(str(fake.kwargs["items"][0].amount), "1000.00")

    def test_duplicate_is_translated(self) -> None:
        from moy_nalog import DuplicateReceiptError

        payload = self.plan.receipts[0].to_api_payload()

        class FakeClient:
            def close(self):
                pass

            def create_receipt_multi(self, **kwargs):
                raise DuplicateReceiptError("дубль", code="receipt.duplication", payload=payload)

        self.gateway._client = FakeClient()
        with self.assertRaises(DuplicateReceipt) as context:
            self.gateway.create_receipt(self.plan.receipts[0])
        self.assertEqual(context.exception.api_code, "receipt.duplication")
        self.assertEqual(context.exception.payload["totalAmount"], "1000.00")

    def test_unknown_is_translated(self) -> None:
        from moy_nalog import ReceiptCreationUnknownError

        class FakeClient:
            def close(self):
                pass

            def create_receipt_multi(self, **kwargs):
                raise ReceiptCreationUnknownError(
                    "неизвестно",
                    payload=self.plan.receipts[0].to_api_payload(),
                )

        self.gateway._client = FakeClient()
        with self.assertRaises(GatewayReceiptUnknown) as context:
            self.gateway.create_receipt(self.plan.receipts[0])
        self.assertEqual(context.exception.payload["totalAmount"], "1000.00")

    def test_captcha_error_has_clear_hint(self) -> None:
        from moy_nalog import SMSError

        from moy_nalog_receipts.errors import AuthRequiredError

        class FakeClient:
            def close(self):
                pass

            def request_sms_code(self, phone: str):
                raise SMSError("captchaToken не может быть пустым", code="captcha.check.empty")

        self.gateway._client = FakeClient()
        with self.assertRaises(AuthRequiredError) as context:
            self.gateway.request_sms_code("79000000000")
        self.assertEqual(context.exception.code, "sms_captcha_required")

    def test_income_list_is_converted(self) -> None:
        from datetime import datetime, timezone

        from moy_nalog import IncomeList

        class FakeClient:
            def __init__(self) -> None:
                self.kwargs = None

            def close(self):
                pass

            def get_incomes(self, **kwargs):
                self.kwargs = kwargs
                return IncomeList.model_validate(
                    {
                        "content": [
                            {
                                "approvedReceiptUuid": "u-1",
                                "totalAmount": 100.5,
                                "operationTime": "2026-01-31T12:00:00+03:00",
                                "paymentType": "WIRE",
                                "incomeType": "FROM_LEGAL_ENTITY",
                                "services": [
                                    {"name": "Услуга", "amount": 100.5, "quantity": 1}
                                ],
                            }
                        ],
                        "hasMore": True,
                        "currentOffset": 0,
                        "currentLimit": 50,
                        "totalCount": 2,
                    }
                )

        fake = FakeClient()
        self.gateway._client = fake
        result = self.gateway.list_incomes(
            from_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
            to_date=datetime(2026, 12, 31, tzinfo=timezone.utc),
            offset=0,
            limit=50,
        )
        self.assertEqual(result["items"][0]["uuid"], "u-1")
        self.assertEqual(result["items"][0]["total_amount"], "100.5")
        self.assertTrue(result["has_more"])
        self.assertEqual(result["total"], 2)
        self.assertEqual(fake.kwargs["limit"], 50)

    def test_validation_is_translated(self) -> None:
        from moy_nalog import ValidationError

        class FakeClient:
            def close(self):
                pass

            def create_receipt_multi(self, **kwargs):
                raise ValidationError("плохой ИНН")

        self.gateway._client = FakeClient()
        with self.assertRaises(PlanValidationError):
            self.gateway.create_receipt(self.plan.receipts[0])


if __name__ == "__main__":
    unittest.main()
