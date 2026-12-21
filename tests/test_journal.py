# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.helpers import plan_data, test_plan, write_config

from moy_nalog_receipts.errors import PlanChangedError, ReceiptStateError
from moy_nalog_receipts.journal import Journal
from moy_nalog_receipts.plan import parse_plan


class JournalTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = write_config(Path(self.tmp.name))
        self.plan = test_plan(self.config)
        self.journal = Journal(self.config.journal_db)
        self.addCleanup(self.journal.close)

    def test_syncs_pending_receipts_and_counts(self) -> None:
        self.journal.ensure_plan(self.plan, "test")
        self.assertEqual(self.journal.counts(self.plan.plan_id)["pending"], 2)
        self.assertEqual(len(self.journal.list_receipts(self.plan.plan_id)), 2)

    def test_changed_plan_is_rejected(self) -> None:
        self.journal.ensure_plan(self.plan, "test")
        changed = plan_data()
        changed["receipts"][0]["items"][0]["amount"] = "1000.01"
        plan2 = parse_plan(changed, self.config.tz)
        with self.assertRaises(PlanChangedError):
            self.journal.ensure_plan(plan2, "test")

    def test_unresolved_blocks_and_keeps_payload(self) -> None:
        self.journal.ensure_plan(self.plan, "test")
        payload = {"operationTime": "2025-10-31T12:00:00+03:00", "totalAmount": "1000.00"}
        self.journal.mark_sending(self.plan.plan_id, "ul-1", payload)
        self.assertEqual(self.journal.counts(self.plan.plan_id)["sending"], 1)
        self.journal.mark_unresolved(
            self.plan.plan_id,
            "ul-1",
            error_code="receipt_duplicate",
            error_message="дубль",
            payload=payload,
        )
        self.assertEqual(self.journal.counts(self.plan.plan_id)["unresolved"], 1)
        self.assertEqual(len(self.journal.list_blocking(self.plan.plan_id)), 1)

    def test_candidates_are_stored(self) -> None:
        self.journal.ensure_plan(self.plan, "test")
        self.journal.save_candidates(
            self.plan.plan_id,
            "ul-1",
            [{"uuid": "candidate-1", "totalAmount": "1000.00"}],
        )
        candidates = self.journal.list_candidates(self.plan.plan_id, "ul-1")
        self.assertEqual(candidates[0]["uuid"], "candidate-1")

    def test_created_receipt_cannot_be_reset(self) -> None:
        self.journal.ensure_plan(self.plan, "test")
        self.journal.mark_created(self.plan.plan_id, "ul-1", "uuid-1")
        with self.assertRaises(ReceiptStateError):
            self.journal.reset_receipt(self.plan.plan_id, "ul-1", reason="test", force=True)

    def test_reset_requires_force_for_unresolved(self) -> None:
        self.journal.ensure_plan(self.plan, "test")
        self.journal.mark_unresolved(
            self.plan.plan_id,
            "ul-1",
            error_code="unknown",
            error_message="unknown",
        )
        with self.assertRaises(ReceiptStateError):
            self.journal.reset_receipt(self.plan.plan_id, "ul-1", reason="test")
        self.journal.reset_receipt(self.plan.plan_id, "ul-1", reason="test", force=True)
        self.assertEqual(self.journal.get_receipt(self.plan.plan_id, "ul-1")["status"], "pending")


if __name__ == "__main__":
    unittest.main()
