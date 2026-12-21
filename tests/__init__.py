# -*- coding: utf-8 -*-
"""Тесты инструмента «Мой налог» (без обращения к реальному API)."""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
_PYDEPS = _SCRIPTS / "pydeps"
if _PYDEPS.exists() and str(_PYDEPS) not in sys.path:
    sys.path.insert(0, str(_PYDEPS))
