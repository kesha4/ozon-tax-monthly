#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Точка входа CLI инструмента «Мой налог».

Примеры:
    python scripts/moy_nalog_tool.py auth login
    python scripts/moy_nalog_tool.py plan validate --plan plans/2026.json
    python scripts/moy_nalog_tool.py issue --plan plans/2026.json --confirm
    python scripts/moy_nalog_tool.py reconcile --plan plans/2026.json
"""
from __future__ import annotations

import sys
from pathlib import Path

# При запуске файлом scripts/ доступен как sys.path[0]; при импорте из тестов
# корень scripts/ может отсутствовать.
_SCRIPTS_DIR = Path(__file__).resolve().parent
_PYDEPS = _SCRIPTS_DIR / "pydeps"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
if _PYDEPS.exists() and str(_PYDEPS) not in sys.path:
    sys.path.insert(0, str(_PYDEPS))

from moy_nalog_receipts.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
