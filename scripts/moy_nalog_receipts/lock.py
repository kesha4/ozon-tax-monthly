# -*- coding: utf-8 -*-
"""Межпроцессная блокировка на запись.

Используется advisory-lock средствами ОС: на Windows — msvcrt, на
POSIX — fcntl. Блокировка снимается ядром даже при аварийном завершении
процесса, поэтому отдельного «протухшего» lock-файла не возникает.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import IO

from .errors import LockError


class LockFile:
    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self._fp: IO[str] | None = None

    def acquire(self) -> "LockFile":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fp = self.path.open("a+", encoding="utf-8")
        try:
            if os.name == "nt":
                import msvcrt

                fp.seek(0)
                fp.write("\0")
                fp.flush()
                fp.seek(0)
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            fp.close()
            raise LockError(
                f"Не удалось захватить блокировку {self.path}. "
                "Возможно, уже выполняется другой экземпляр инструмента.",
                details={"path": str(self.path)},
            ) from exc

        self._fp = fp
        try:
            fp.seek(0)
            fp.truncate()
            fp.write(
                json.dumps(
                    {"pid": os.getpid(), "started_at": time.time()},
                    ensure_ascii=False,
                )
            )
            fp.flush()
        except OSError:
            # Метаданные не влияют на саму блокировку.
            pass
        return self

    def release(self) -> None:
        fp = self._fp
        self._fp = None
        if fp is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                fp.seek(0)
                msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            fp.close()

    def __enter__(self) -> "LockFile":
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()
