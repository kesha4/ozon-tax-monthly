# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from moy_nalog.models import SessionData
from moy_nalog_receipts.browser_auth import session_from_storage, write_session_file
from moy_nalog_receipts.errors import AuthRequiredError


class BrowserAuthTest(unittest.TestCase):
    def test_extracts_tokens_from_local_storage(self) -> None:
        storage = {
            "local": {
                "auth.token": "access-token",
                "refresh.token": "refresh-token",
                "auth.token.expires": "2030-01-02T03:04:05Z",
                "sourceDeviceId": "device-1",
            },
            "session": {},
        }
        session = session_from_storage(storage, "123456789012")
        self.assertEqual(session["access_token"], "access-token")
        self.assertEqual(session["refresh_token"], "refresh-token")
        self.assertEqual(session["device_id"], "device-1")
        self.assertEqual(session["inn"], "123456789012")
        self.assertEqual(session["token_expire_at"], "2030-01-02T03:04:05+00:00")

    def test_extracts_tokens_from_session_storage(self) -> None:
        storage = {
            "local": {},
            "session": {
                "auth.token": "access-token",
                "refresh.token": "refresh-token",
                "sourceDeviceId": "device-2",
            },
        }
        session = session_from_storage(storage, "123456789012")
        self.assertEqual(session["device_id"], "device-2")
        self.assertIsNone(session["token_expire_at"])

    def test_missing_refresh_token_is_rejected(self) -> None:
        storage = {
            "local": {"auth.token": "access-token", "sourceDeviceId": "device-1"},
            "session": {},
        }
        with self.assertRaises(AuthRequiredError):
            session_from_storage(storage, "123456789012")

    def test_session_file_is_valid_for_library(self) -> None:
        storage = {
            "local": {
                "auth.token": "access-token",
                "refresh.token": "refresh-token",
                "auth.token.expires": "2030-01-02T03:04:05Z",
                "sourceDeviceId": "device-1",
            },
            "session": {},
        }
        session = session_from_storage(storage, "123456789012")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "session.json"
            write_session_file(path, session)
            data = json.loads(path.read_text(encoding="utf-8"))
            parsed = SessionData.model_validate(data)
            self.assertEqual(parsed.refresh_token, "refresh-token")
            self.assertEqual(parsed.device_id, "device-1")


if __name__ == "__main__":
    unittest.main()
