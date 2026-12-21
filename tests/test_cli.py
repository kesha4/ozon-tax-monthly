# -*- coding: utf-8 -*-
from __future__ import annotations

import contextlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.helpers import FakeGateway, plan_data, write_config

from moy_nalog_receipts import cli


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.config = write_config(self.tmp_path)
        self.plan_path = self.tmp_path / "plan.json"
        self.plan_path.write_text(json.dumps(plan_data(), ensure_ascii=False), encoding="utf-8")

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_plan_validate_ok(self) -> None:
        code, out, err = self.run_cli(
            "plan",
            "validate",
            "--plan",
            str(self.plan_path),
            "--config",
            str(self.config.config_path),
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["summary"]["receipts_count"], 2)

    def test_global_options_can_be_before_command(self) -> None:
        code, out, err = self.run_cli(
            "--config",
            str(self.config.config_path),
            "--pretty",
            "plan",
            "validate",
            "--plan",
            str(self.plan_path),
        )
        self.assertEqual(code, 0, err)
        self.assertIn("\n", out)
        self.assertTrue(json.loads(out)["ok"])

    def test_plan_validate_rejects_future(self) -> None:
        data = plan_data()
        data["receipts"][0]["operation_time"] = "2099-01-01T00:00:00+03:00"
        self.plan_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        code, out, err = self.run_cli(
            "plan",
            "validate",
            "--plan",
            str(self.plan_path),
            "--config",
            str(self.config.config_path),
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("plan_validation_error", err)

    def test_issue_without_confirm_returns_10(self) -> None:
        gateway = FakeGateway()
        with patch("moy_nalog_receipts.cli.build_gateway", return_value=gateway):
            code, out, err = self.run_cli(
                "issue",
                "--plan",
                str(self.plan_path),
                "--config",
                str(self.config.config_path),
            )
        self.assertEqual(code, 10)
        self.assertEqual(out, "")
        self.assertIn("confirmation_required", err)
        self.assertEqual(gateway.create_calls, [])

    def test_auth_login_with_fake_gateway(self) -> None:
        gateway = FakeGateway()
        with patch("moy_nalog_receipts.cli.build_gateway", return_value=gateway), patch(
            "moy_nalog_receipts.cli.getpass.getpass", return_value="123456"
        ):
            code, out, err = self.run_cli(
                "auth",
                "login",
                "--config",
                str(self.config.config_path),
                "--phone",
                "+79000000000",
            )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "authenticated")
        self.assertNotIn("123456", out)
        self.assertNotIn("challenge-token", out)

    def test_export_year_with_fake_gateway(self) -> None:
        gateway = FakeGateway()
        gateway.print_bytes = b"\x89PNG\r\n\x1a\nfake"
        gateway.incomes = [
            {
                "uuid": "u-1",
                "total_amount": "100.00",
                "operation_time": "2026-01-31T12:00:00+03:00",
                "payment_type": "WIRE",
                "income_type": "FROM_LEGAL_ENTITY",
                "services": [{"name": "Услуга", "amount": "100.00", "quantity": 1}],
                "cancellation_info": None,
            }
        ]
        gateway.receipt_data = {
            "u-1": {
                "receiptId": "u-1",
                "totalAmount": "100.00",
                "operationTime": "2026-01-31T12:00:00+03:00",
                "paymentType": "WIRE",
                "incomeType": "FROM_LEGAL_ENTITY",
                "clientInn": "7700000000",
                "clientDisplayName": "ООО «Ромашка»",
                "services": [{"name": "Услуга", "amount": "100.00", "quantity": 1}],
                "cancellationInfo": None,
            }
        }
        output = self.tmp_path / "export-cli"
        with patch("moy_nalog_receipts.cli.build_gateway", return_value=gateway):
            code, out, err = self.run_cli(
                "export",
                "--year",
                "2026",
                "--output",
                str(output),
                "--delay",
                "0",
                "--config",
                str(self.config.config_path),
            )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["receipts"], 1)
        self.assertEqual(payload["total_amount"], "100.00")
        self.assertTrue((output / "2026-01-31__u-1.png").exists())
        self.assertTrue((output / "README.md").exists())

    def test_auth_status_with_fake_gateway(self) -> None:
        gateway = FakeGateway()
        with patch("moy_nalog_receipts.cli.build_gateway", return_value=gateway):
            code, out, err = self.run_cli(
                "auth",
                "status",
                "--config",
                str(self.config.config_path),
            )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertTrue(payload["authenticated"])
        self.assertNotIn("123456789012", out)


if __name__ == "__main__":
    unittest.main()
