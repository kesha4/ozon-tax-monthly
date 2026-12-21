# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from moy_nalog_receipts.errors import LockError
from moy_nalog_receipts.lock import LockFile


class LockTest(unittest.TestCase):
    def test_second_lock_is_blocked_and_released(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "moy-nalog.lock"
            first = LockFile(path)
            first.acquire()
            try:
                with self.assertRaises(LockError):
                    LockFile(path).acquire()
            finally:
                first.release()
            second = LockFile(path)
            second.acquire()
            second.release()


if __name__ == "__main__":
    unittest.main()
