# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.helpers import (
    FakeArtifacts,
    FakeGateway,
    plan_data,
    receipt_data_for,
    test_plan,
    write_config,
)

from moy_nalog_receipts.errors import (
    AuthRequiredError,
    ConfirmationRequiredError,
    DuplicateReceipt,
    GatewayReceiptUnknown,
    UnresolvedReceiptError,
)
from moy_nalog_receipts.journal import Journal
from moy_nalog_receipts.service import ReceiptService


class ServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = write_config(Path(self.tmp.name))
        self.plan = test_plan(self.config)
        self.journal = Journal(self.config.journal_db)
        self.addCleanup(self.journal.close)
        self.gateway = FakeGateway()
        self.artifacts = FakeArtifacts(Path(self.tmp.name))
        self.service = ReceiptService(
            self.config,
            self.plan,
            self.journal,
            self.gateway,
            self.artifacts,
        )

    def test_issue_creates_individual_and_legal(self) -> None:
        result = self.service.issue(confirm=True)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.gateway.create_calls, ["ul-1", "fl-1"])
        self.assertEqual(len(result.created), 2)
        self.assertEqual(self.journal.counts(self.plan.plan_id)["created"], 2)
        ul = self.journal.find_receipt(self.plan.plan_id, "ul-1")
        fl = self.journal.find_receipt(self.plan.plan_id, "fl-1")
        self.assertEqual(ul["payload"]["client"]["incomeType"], "FROM_LEGAL_ENTITY")
        self.assertEqual(ul["payload"]["client"]["inn"], "7700000000")
        self.assertEqual(fl["payload"]["client"]["incomeType"], "FROM_INDIVIDUAL")

    def test_issue_waits_three_seconds_between_requests(self) -> None:
        with patch("moy_nalog_receipts.service.time.sleep") as sleep:
            result = self.service.issue(confirm=True)
        self.assertEqual(result.exit_code, 0)
        sleep.assert_called_once_with(3.0)

    def test_issue_requires_confirmation(self) -> None:
        with self.assertRaises(ConfirmationRequiredError):
            self.service.issue(confirm=False)
        self.assertEqual(self.gateway.create_calls, [])

    def test_limit_processes_only_requested_receipts(self) -> None:
        result = self.service.issue(confirm=True, limit=1)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.gateway.create_calls, ["ul-1"])
        self.assertEqual(self.journal.counts(self.plan.plan_id)["created"], 1)
        self.assertEqual(self.journal.counts(self.plan.plan_id)["pending"], 1)

    def test_duplicate_stops_and_blocks_second_issue(self) -> None:
        payload = self.plan.receipts[0].to_api_payload()
        self.gateway.raise_on_create = DuplicateReceipt(
            "дубликат",
            payload=payload,
            api_code="receipt.duplication",
        )
        result = self.service.issue(confirm=True)
        self.assertEqual(result.exit_code, 4)
        self.assertEqual(self.gateway.create_calls, ["ul-1"])
        self.assertEqual(result.unresolved[0].status, "unresolved")
        self.assertEqual(self.journal.counts(self.plan.plan_id)["unresolved"], 1)
        with self.assertRaises(UnresolvedReceiptError):
            self.service.issue(confirm=True)
        self.assertEqual(self.gateway.create_calls, ["ul-1"])

    def test_unknown_outcome_stops_and_saves_payload(self) -> None:
        payload = self.plan.receipts[0].to_api_payload()
        self.gateway.raise_on_create = GatewayReceiptUnknown(
            "неизвестно",
            payload=payload,
        )
        result = self.service.issue(confirm=True)
        self.assertEqual(result.exit_code, 4)
        self.assertEqual(self.gateway.create_calls, ["ul-1"])
        row = self.journal.find_receipt(self.plan.plan_id, "ul-1")
        self.assertEqual(row["status"], "unresolved")
        self.assertEqual(row["payload"]["totalAmount"], "1000.00")

    def test_reconcile_and_resolve_candidate(self) -> None:
        payload = self.plan.receipts[0].to_api_payload()
        self.gateway.raise_on_create = GatewayReceiptUnknown("неизвестно", payload=payload)
        self.service.issue(confirm=True)
        candidate_uuid = "existing-1"
        self.gateway.receipt_data[candidate_uuid] = receipt_data_for(
            self.plan.receipts[0], candidate_uuid
        )
        self.gateway.candidates = [{"uuid": candidate_uuid, "totalAmount": "1000.00"}]
        reconcile = self.service.reconcile()
        self.assertEqual(reconcile["exit_code"], 4)
        self.assertEqual(len(reconcile["unresolved"][0]["candidates"]), 1)
        self.assertEqual(self.gateway.create_calls, ["ul-1"])
        self.assertEqual(self.journal.get_receipt(self.plan.plan_id, "ul-1")["status"], "unresolved")

        outcome = self.service.resolve(
            receipt_id="ul-1",
            receipt_uuid=candidate_uuid,
            confirm=True,
        )
        self.assertEqual(outcome.status, "created")
        self.assertEqual(self.journal.get_receipt(self.plan.plan_id, "ul-1")["status"], "created")
        self.assertEqual(self.gateway.create_calls, ["ul-1"])

    def test_resolve_rejects_mismatched_candidate(self) -> None:
        payload = self.plan.receipts[0].to_api_payload()
        self.gateway.raise_on_create = GatewayReceiptUnknown("неизвестно", payload=payload)
        self.service.issue(confirm=True)
        candidate_uuid = "wrong-1"
        wrong = receipt_data_for(self.plan.receipts[0], candidate_uuid)
        wrong["totalAmount"] = "999.00"
        self.gateway.receipt_data[candidate_uuid] = wrong
        with self.assertRaises(UnresolvedReceiptError):
            self.service.resolve(receipt_id="ul-1", receipt_uuid=candidate_uuid, confirm=True)
        self.assertEqual(self.journal.get_receipt(self.plan.plan_id, "ul-1")["status"], "unresolved")

    def test_resolve_rejects_cancelled_candidate(self) -> None:
        payload = self.plan.receipts[0].to_api_payload()
        self.gateway.raise_on_create = GatewayReceiptUnknown("неизвестно", payload=payload)
        self.service.issue(confirm=True)
        candidate_uuid = "cancelled-1"
        cancelled = receipt_data_for(self.plan.receipts[0], candidate_uuid)
        cancelled["cancellationInfo"] = {"comment": "Возврат средств"}
        self.gateway.receipt_data[candidate_uuid] = cancelled
        with self.assertRaises(UnresolvedReceiptError):
            self.service.resolve(receipt_id="ul-1", receipt_uuid=candidate_uuid, confirm=True)
        self.assertEqual(self.journal.get_receipt(self.plan.plan_id, "ul-1")["status"], "unresolved")

    def test_fetch_downloads_missing_artifacts_without_new_receipt(self) -> None:
        self.artifacts.complete = False
        result = self.service.issue(confirm=True, limit=1)
        self.assertEqual(result.exit_code, 6)
        self.assertEqual(self.journal.counts(self.plan.plan_id)["created_artifact_pending"], 1)
        self.assertEqual(self.gateway.create_calls, ["ul-1"])
        self.artifacts.complete = True
        outcome = self.service.fetch(receipt_id="ul-1")
        self.assertEqual(outcome.status, "created")
        self.assertEqual(self.gateway.create_calls, ["ul-1"])
        self.assertEqual(self.journal.counts(self.plan.plan_id)["created"], 1)

    def test_expected_inn_mismatch_is_rejected(self) -> None:
        self.gateway.inn = "999999999999"
        with self.assertRaises(AuthRequiredError):
            self.service.issue(confirm=True)
        self.assertEqual(self.gateway.create_calls, [])

    def test_unauthenticated_session_is_rejected(self) -> None:
        self.gateway.is_authenticated = False
        with self.assertRaises(AuthRequiredError):
            self.service.issue(confirm=True)
        self.assertEqual(self.gateway.create_calls, [])

    def test_reset_unresolved_with_force(self) -> None:
        payload = self.plan.receipts[0].to_api_payload()
        self.gateway.raise_on_create = GatewayReceiptUnknown("неизвестно", payload=payload)
        self.service.issue(confirm=True)
        result = self.service.reset(
            receipt_id="ul-1",
            reason="ручная проверка",
            force=True,
            confirm=True,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(self.journal.get_receipt(self.plan.plan_id, "ul-1")["status"], "pending")

    def test_status_reflects_journal(self) -> None:
        self.service.issue(confirm=True)
        status = self.service.status()
        self.assertEqual(status["exit_code"], 0)
        self.assertEqual(status["counts"]["created"], 2)
        self.assertEqual(status["blocking"], [])


if __name__ == "__main__":
    unittest.main()
