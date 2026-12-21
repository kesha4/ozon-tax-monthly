# -*- coding: utf-8 -*-
"""Загрузка локальной конфигурации инструмента «Мой налог»."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import ConfigError

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.json"


@dataclass(frozen=True)
class PrintConfig:
    save_raw: bool = True
    image_format: str = "png"
    pdf_renderer: str = "pymupdf"
    html_renderer: str = "playwright"
    dpi: int = 150


@dataclass(frozen=True)
class AppConfig:
    project_root: Path
    config_path: Path
    seller_inn: str | None
    phone: str
    expected_inn: str | None
    timezone: str
    tz: ZoneInfo
    session_file: Path
    journal_db: Path
    receipts_dir: Path
    plans_dir: Path
    lock_file: Path
    timeout: float
    max_retries: int
    strict_api_errors: bool
    print: PrintConfig

    def ensure_runtime_dirs(self) -> None:
        """Создать каталоги для сессии, журнала и чеков.

        Каталоги с секретами создаются с правами владельца; на Windows
        режим доступа задаёт ACL, а не POSIX-права.
        """
        for path in (
            self.session_file.parent,
            self.journal_db.parent,
            self.lock_file.parent,
            self.receipts_dir,
            self.plans_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
        for path in {
            self.session_file.parent,
            self.journal_db.parent,
            self.lock_file.parent,
            self.receipts_dir,
            self.plans_dir,
        }:
            try:
                os.chmod(path, 0o700)
            except OSError:
                pass


def _resolve(base: Path, value: str | None, default: str) -> Path:
    raw = value or default
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = base / path
    return path.resolve()


def _as_bool(value: object, name: str, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ConfigError(f"{name} должен быть true или false.")
    return value


def _as_int(value: object, name: str, default: int, *, minimum: int, maximum: int | None = None) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} должен быть целым числом.")
    if value < minimum or (maximum is not None and value > maximum):
        limit = f"от {minimum} до {maximum}" if maximum is not None else f"не меньше {minimum}"
        raise ConfigError(f"{name} должен быть {limit}.")
    return value


def _as_float(value: object, name: str, default: float) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{name} должен быть числом.")
    value = float(value)
    if value <= 0:
        raise ConfigError(f"{name} должен быть больше нуля.")
    return value


def load_config(path: str | os.PathLike[str] | None = None) -> AppConfig:
    cfg_path = Path(path).expanduser() if path else DEFAULT_CONFIG_PATH
    if not cfg_path.exists():
        raise ConfigError(
            f"Не найден конфиг {cfg_path}. Скопируйте config.example.json в config.json "
            "и заполните секцию moy_nalog."
        )
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Ошибка JSON в {cfg_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: корень конфига должен быть объектом.")

    section = raw.get("moy_nalog") or {}
    if not isinstance(section, dict):
        raise ConfigError("config.json: секция moy_nalog должна быть объектом.")

    seller = raw.get("seller") or {}
    if not isinstance(seller, dict):
        raise ConfigError("config.json: секция seller должна быть объектом.")
    seller_inn = str(seller.get("inn") or "").strip() or None

    base = cfg_path.parent
    seller_inn_value = seller_inn
    expected_inn = str(section.get("expected_inn") or "").strip() or seller_inn_value
    phone = str(section.get("phone") or "").strip()

    timezone_name = str(section.get("timezone") or "Europe/Moscow").strip()
    try:
        tz = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(f"Неизвестный часовой пояс: {timezone_name}") from exc

    print_raw = section.get("print") or {}
    if not isinstance(print_raw, dict):
        raise ConfigError("config.json: moy_nalog.print должен быть объектом.")
    image_format = str(print_raw.get("image_format") or "png").strip().lower()
    if image_format not in ("png", "none"):
        raise ConfigError("moy_nalog.print.image_format поддерживает только png или none.")

    print_cfg = PrintConfig(
        save_raw=_as_bool(print_raw.get("save_raw"), "moy_nalog.print.save_raw", True),
        image_format=image_format,
        pdf_renderer=str(print_raw.get("pdf_renderer") or "pymupdf").strip().lower(),
        html_renderer=str(print_raw.get("html_renderer") or "playwright").strip().lower(),
        dpi=_as_int(print_raw.get("dpi"), "moy_nalog.print.dpi", 150, minimum=72, maximum=600),
    )

    return AppConfig(
        project_root=base,
        config_path=cfg_path.resolve(),
        seller_inn=seller_inn,
        phone=phone,
        expected_inn=expected_inn,
        timezone=timezone_name,
        tz=tz,
        session_file=_resolve(base, section.get("session_file"), ".secrets/moy-nalog-session.json"),
        journal_db=_resolve(base, section.get("journal_db"), ".secrets/moy-nalog-journal.sqlite3"),
        receipts_dir=_resolve(base, section.get("receipts_dir"), "receipts"),
        plans_dir=_resolve(base, section.get("plans_dir"), "plans"),
        lock_file=_resolve(base, section.get("lock_file"), ".secrets/moy-nalog.lock"),
        timeout=_as_float(section.get("timeout"), "moy_nalog.timeout", 30.0),
        max_retries=_as_int(section.get("max_retries"), "moy_nalog.max_retries", 3, minimum=1, maximum=10),
        strict_api_errors=_as_bool(
            section.get("strict_api_errors"), "moy_nalog.strict_api_errors", True
        ),
        print=print_cfg,
    )
