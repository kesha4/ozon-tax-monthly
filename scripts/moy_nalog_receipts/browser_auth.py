# -*- coding: utf-8 -*-
"""Вход через официальный веб-кабинет «Мой налог» с импортом сессии.

В декабре 2026 API запроса SMS стал требовать Yandex SmartCaptcha
(``captchaToken`` и ``deviceData``). Официальный сайт решает эту задачу
в браузере, поэтому инструмент предлагает альтернативный вход:

1. Открыть https://lknpd.nalog.ru/auth/login в отдельном окне Chrome.
2. Пользователь входит сам (телефон/SMS, ИНН/пароль или Госуслуги).
3. Забрать токены из localStorage/sessionStorage и записать их в
   локальный файл сессии в формате moy-nalog-api.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig
from .errors import AuthRequiredError
from .utils import utc_now_iso

LOGIN_URL = "https://lknpd.nalog.ru/auth/login"


def _expiry(value: Any) -> str | None:
    if not value:
        return None
    raw = str(value).strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.isoformat()
    except ValueError:
        pass
    try:
        timestamp = float(raw)
        if timestamp > 1_000_000_000_000:
            timestamp /= 1000.0
        return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def _pick(storage: dict[str, dict[str, Any]], key: str) -> Any:
    for bucket in ("local", "session"):
        value = (storage.get(bucket) or {}).get(key)
        if value:
            return value
    return None


def session_from_storage(storage: dict[str, dict[str, Any]], expected_inn: str | None) -> dict[str, Any]:
    """Преобразовать localStorage/sessionStorage веб-кабинета в формат сессии."""
    if not isinstance(storage, dict):
        raise AuthRequiredError("Браузер не вернул данные сессии.")
    token = _pick(storage, "auth.token")
    refresh = _pick(storage, "refresh.token")
    device_id = _pick(storage, "sourceDeviceId")
    if not token or not refresh or not device_id:
        raise AuthRequiredError(
            "В браузере не найдены токены сессии. Войдите в «Мой налог» полностью.",
            code="browser_session_incomplete",
        )
    if not expected_inn:
        raise AuthRequiredError(
            "В конфиге не задан expected_inn (или seller.inn) для проверки сессии.",
            code="expected_inn_missing",
        )
    return {
        "access_token": str(token),
        "refresh_token": str(refresh),
        "inn": str(expected_inn),
        "device_id": str(device_id),
        "token_expire_at": _expiry(_pick(storage, "auth.token.expires")),
        "created_at": utc_now_iso(),
    }


def write_session_file(path: Path, session: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(session, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _launch_browser(playwright: Any) -> Any:
    last_error: Exception | None = None
    for options in ({"channel": "chrome"}, {}):
        try:
            return playwright.chromium.launch(headless=False, **options)
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    raise AuthRequiredError(
        "Не удалось запустить Chrome для входа. Установите Playwright и браузер: "
        "`python -m pip install playwright` и `python -m playwright install chromium`.",
        code="browser_unavailable",
    ) from last_error


def login_via_browser(timeout_seconds: int = 600) -> dict[str, dict[str, Any]]:
    try:
        from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
    except ImportError as exc:
        raise AuthRequiredError(
            "Для входа через браузер нужен Playwright. Установите: "
            "`python -m pip install playwright` (или requirements-moy-nalog-images.txt).",
            code="playwright_missing",
        ) from exc

    sys.stderr.write(
        "Открываю «Мой налог» в отдельном окне Chrome.\n"
        "Войдите в кабинет (телефон/SMS, ИНН/пароль или Госуслуги).\n"
        "После входа сессия сохранится автоматически; окно закроется.\n"
    )
    sys.stderr.flush()

    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        try:
            page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
            deadline = time.monotonic() + timeout_seconds
            while time.monotonic() < deadline:
                try:
                    storage = page.evaluate(
                        """() => ({
                            local: Object.fromEntries(Object.entries(localStorage)),
                            session: Object.fromEntries(Object.entries(sessionStorage))
                        })"""
                    )
                except Exception:
                    storage = None
                if isinstance(storage, dict) and _pick(storage, "auth.token"):
                    return storage
                try:
                    page.wait_for_timeout(1000)
                except Exception:
                    time.sleep(1)
            raise AuthRequiredError(
                "Время ожидания входа через браузер истекло. Запустите команду снова.",
                code="browser_login_timeout",
            )
        finally:
            browser.close()


def import_session_from_browser(
    config: AppConfig,
    *,
    timeout_seconds: int = 600,
) -> dict[str, Any]:
    config.ensure_runtime_dirs()
    storage = login_via_browser(timeout_seconds=timeout_seconds)
    expected_inn = config.expected_inn or config.seller_inn
    session = session_from_storage(storage, expected_inn)
    write_session_file(config.session_file, session)
    return {
        "inn": session["inn"],
        "device_id": session["device_id"],
        "token_expire_at": session["token_expire_at"],
        "session_file": str(config.session_file),
    }
