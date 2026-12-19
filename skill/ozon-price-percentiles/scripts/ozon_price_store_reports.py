#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Раскладывает расшифрованные отчёты Ozon по папкам месяцев.

Зачем: site_capture + ozon_decode_batch.py восстанавливают файлы в одну
папку (имена файлов содержат дату). Аналитический скрипт
ozon_price_percentiles.py ищет отчёт за месяц в папке YYYY-MM или YYYY/MM.
Этот скрипт переносит/копирует файлы в нужную структуру.

Пример:
    python scripts/ozon_price_store_reports.py \
        --source-dir "Анализ цен Ozon/incoming" \
        --dest-root "Документы Ozon"

По умолчанию файлы копируются. Чтобы переместить — добавьте --move.
"""
from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path

ROOT = Path.cwd()

RE_DATE = re.compile(r"_(\d{4})(\d{2})\d{2}\.xlsx$", re.IGNORECASE)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source-dir", type=Path, required=True)
    ap.add_argument("--dest-root", type=Path, default=ROOT / "Документы Ozon")
    ap.add_argument(
        "--pattern",
        default="Позаказный отчет о реализации_*.xlsx",
        help="glob-шаблон имён файлов (по умолчанию — позаказные отчёты)",
    )
    ap.add_argument(
        "--layout",
        choices=("auto", "flat", "year"),
        default="auto",
        help="auto: YYYY/MM, если папка года уже есть, иначе YYYY-MM",
    )
    ap.add_argument("--move", action="store_true")
    args = ap.parse_args()

    if not args.source_dir.is_dir():
        raise SystemExit(f"Нет папки: {args.source_dir}")

    files = sorted(args.source_dir.glob(args.pattern))
    if not files:
        raise SystemExit(
            f"В {args.source_dir} не найдено файлов по шаблону {args.pattern!r}"
        )

    count = 0
    for src in files:
        m = RE_DATE.search(src.name)
        if not m:
            print(f"ПРОПУСК (нет даты в имени): {src.name}")
            continue
        year, month = m.group(1), m.group(2)
        if args.layout == "year":
            dest_dir = args.dest_root / year / month
        elif args.layout == "flat":
            dest_dir = args.dest_root / f"{year}-{month}"
        else:
            dest_dir = (
                args.dest_root / year / month
                if (args.dest_root / year).is_dir()
                else args.dest_root / f"{year}-{month}"
            )
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if dest.exists():
            print(f"УЖЕ ЕСТЬ: {dest}")
            continue
        if args.move:
            shutil.move(str(src), str(dest))
        else:
            shutil.copy2(src, dest)
        print(f"{'ПЕРЕНЕСЁН' if args.move else 'СКОПИРОВАН'}: {src.name} -> {dest}")
        count += 1

    print(f"Готово: обработано {count} из {len(files)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
