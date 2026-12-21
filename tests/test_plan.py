# -*- coding: utf-8 -*-
from __future__ import annotations

import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.helpers import plan_data, test_plan, write_config

from moy_nalog_receipts.errors import PlanValidationError
from moy_nalog_receipts.plan import parse_plan


class PlanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = write_config(Path(self.tmp.name))

    def test_accepts_individual_and_legal(self) -> None:
        plan = test_plan(self.config)
        self.assertEqual(len(plan.receipts), 2)
        summary = plan.to_summary()
        self.assertEqual(summary["individual_count"], 1)
        self.assertEqual(summary["legal_entity_count"], 1)
        self.assertEqual(summary["total_amount"], "2001.00")

    def test_hash_is_stable_for_semantically_equal_amounts(self) -> None:
        first = plan_data()
        second = copy.deepcopy(first)
        second["receipts"][0]["items"][0]["amount"] = "1000.0"
        plan1 = parse_plan(first, self.config.tz)
        plan2 = parse_plan(second, self.config.tz)
        self.assertEqual(plan1.plan_hash, plan2.plan_hash)

    def test_hash_changes_when_amount_changes(self) -> None:
        first = plan_data()
        second = copy.deepcopy(first)
        second["receipts"][0]["items"][0]["amount"] = "1000.01"
        plan1 = parse_plan(first, self.config.tz)
        plan2 = parse_plan(second, self.config.tz)
        self.assertNotEqual(plan1.plan_hash, plan2.plan_hash)

    def test_legal_entity_requires_inn_and_name(self) -> None:
        data = plan_data(individual=False)
        del data["receipts"][0]["client"]["inn"]
        with self.assertRaises(PlanValidationError):
            parse_plan(data, self.config.tz)
        data = plan_data(individual=False)
        del data["receipts"][0]["client"]["display_name"]
        with self.assertRaises(PlanValidationError):
            parse_plan(data, self.config.tz)

    def test_individual_does_not_require_inn(self) -> None:
        plan = test_plan(self.config, plan_data(individual=True, legal=False))
        self.assertEqual(plan.receipts[0].client.inn, None)
        self.assertEqual(plan.receipts[0].client.income_type, "FROM_INDIVIDUAL")

    def test_rejects_invalid_inn(self) -> None:
        data = plan_data(individual=False)
        data["receipts"][0]["client"]["inn"] = "12345"
        with self.assertRaises(PlanValidationError):
            parse_plan(data, self.config.tz)

    def test_rejects_duplicate_ids(self) -> None:
        data = plan_data()
        data["receipts"][1]["id"] = data["receipts"][0]["id"]
        with self.assertRaises(PlanValidationError):
            parse_plan(data, self.config.tz)

    def test_service_name_is_limited_to_255_chars(self) -> None:
        data = plan_data()
        data["receipts"][0]["items"][0]["name"] = "я" * 255
        plan = parse_plan(data, self.config.tz)
        self.assertEqual(len(plan.receipts[0].items[0].name), 255)

        data = plan_data()
        data["receipts"][0]["items"][0]["name"] = "я" * 256
        with self.assertRaises(PlanValidationError):
            parse_plan(data, self.config.tz)

    def test_rejects_zero_and_too_precise_amounts(self) -> None:
        data = plan_data()
        data["receipts"][0]["items"][0]["amount"] = "0"
        with self.assertRaises(PlanValidationError):
            parse_plan(data, self.config.tz)
        data = plan_data()
        data["receipts"][0]["items"][0]["amount"] = "10.001"
        with self.assertRaises(PlanValidationError):
            parse_plan(data, self.config.tz)

    def test_rejects_future_operation_time(self) -> None:
        data = plan_data()
        data["receipts"][0]["operation_time"] = "2099-01-01T00:00:00+03:00"
        with self.assertRaises(PlanValidationError):
            parse_plan(data, self.config.tz)

    def test_rejects_unknown_payment_type(self) -> None:
        data = plan_data()
        data["receipts"][0]["payment_type"] = "CRYPTO"
        with self.assertRaises(PlanValidationError):
            parse_plan(data, self.config.tz)


if __name__ == "__main__":
    unittest.main()
