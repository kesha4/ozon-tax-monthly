#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Загрузка локального конфига проекта.

config.json лежит в корне проекта и не коммитится.
Шаблон: config.example.json.
"""
import json
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config.json"


def load_config(path=None) -> dict:
    cfg_path = Path(path) if path else DEFAULT_CONFIG
    if not cfg_path.exists():
        raise SystemExit(
            f"Не найден конфиг {cfg_path}. Скопируйте config.example.json в config.json "
            "и заполните данные продавца, договора и кабинета Ozon."
        )
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit(f"Ошибка JSON в {cfg_path}: {e}") from e

    required = {
        "seller.name": cfg.get("seller", {}).get("name"),
        "seller.inn": cfg.get("seller", {}).get("inn"),
        "contract.title": cfg.get("contract", {}).get("title"),
        "contract.number": cfg.get("contract", {}).get("number"),
        "contract.date": cfg.get("contract", {}).get("date"),
        "ozon.legal_entity": cfg.get("ozon", {}).get("legal_entity"),
        "ozon.legal_entity_inn": cfg.get("ozon", {}).get("legal_entity_inn"),
        "ozon.company_id": cfg.get("ozon", {}).get("company_id"),
    }
    missing = [k for k, v in required.items() if not v]
    if missing:
        raise SystemExit(
            f"В {cfg_path} не заполнены поля: {', '.join(missing)}. "
            "Посмотрите config.example.json."
        )
    return cfg


def contract_text(cfg: dict) -> str:
    c = cfg["contract"]
    return f"по {c['title']} № {c['number']} от {c['date']}"
