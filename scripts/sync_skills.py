#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Синхронизация общего слоя Ozon Cabinet в навыки.

Что делает:
  - копирует shared/ozon-cabinet/bridge_core.js и декодеры в оба навыка
    и в рабочие scripts/ проекта;
  - копирует общий reference.md в навыки как reference-cabinet.md;
  - копирует расчётные скрипты и HTML-шаблон в навык цен;
  - собирает skill/ozon-price-percentiles/scripts/ozon_price_bridge.js
    из bridge_core.js + ozon_price_extension.js;
  - копирует tax-сниппеты bridge_snippets.js в навык ozon-tax-monthly;
  - устанавливает отдельный навык moy-nalog-receipts;
  - с флагом --install дополнительно обновляет установленные копии
    в ~/.dsh/skills/.

Пример:
    python scripts/sync_skills.py
    python scripts/sync_skills.py --install
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHARED = ROOT / "shared" / "ozon-cabinet"
SKILLS = ROOT / "skill"
PRICE_SKILL = SKILLS / "ozon-price-percentiles"
TAX_SKILL = SKILLS / "ozon-tax-monthly"
RECEIPTS_SKILL = SKILLS / "moy-nalog-receipts"
INSTALLED_ROOT = Path.home() / ".dsh" / "skills"

COMMON_FILES = (
    (SHARED / "bridge_core.js", "bridge_core.js"),
    (SHARED / "decode_batch.py", "ozon_decode_batch.py"),
    (SHARED / "decode_capture.py", "ozon_decode_capture.py"),
)

# Рабочие скрипты навыка цен: проект -> skill/ozon-price-percentiles/scripts.
PRICE_SCRIPT_FILES = (
    ("ozon_price_percentiles.py", "ozon_price_percentiles.py"),
    ("ozon_price_store_reports.py", "ozon_price_store_reports.py"),
    ("ozon_price_report_html.py", "ozon_price_report_html.py"),
    ("ozon_price_report_template.html", "ozon_price_report_template.html"),
)

GENERATED_HEADER = """/*
 * ВНИМАНИЕ: файл сгенерирован scripts/sync_skills.py.
 * Не редактируйте его вручную.
 * Исходники: shared/ozon-cabinet/bridge_core.js
 * и skill/ozon-price-percentiles/scripts/ozon_price_extension.js.
 */
"""


def write_text_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def copy_file(src: Path, dst: Path) -> None:
    if not src.exists():
        raise SystemExit(f"Нет исходного файла: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def sync_common_to_skill(skill_dir: Path) -> None:
    scripts = skill_dir / "scripts"
    for src, name in COMMON_FILES:
        copy_file(src, scripts / name)
    copy_file(SHARED / "reference.md", skill_dir / "reference-cabinet.md")


def sync_price_scripts() -> None:
    scripts = PRICE_SKILL / "scripts"
    for src_name, dst_name in PRICE_SCRIPT_FILES:
        copy_file(ROOT / "scripts" / src_name, scripts / dst_name)


def build_price_bridge() -> Path:
    core = (SHARED / "bridge_core.js").read_text(encoding="utf-8").strip()
    ext_path = PRICE_SKILL / "scripts" / "ozon_price_extension.js"
    ext = ext_path.read_text(encoding="utf-8").strip()
    combined = GENERATED_HEADER + "\n" + core + "\n\n" + ext + "\n"
    out = PRICE_SKILL / "scripts" / "ozon_price_bridge.js"
    write_text_lf(out, combined)
    # рабочий экземпляр в корне проекта
    write_text_lf(ROOT / "scripts" / "ozon_price_bridge.js", combined)
    return out


def copy_installed_price_skill() -> None:
    dst = INSTALLED_ROOT / PRICE_SKILL.name
    if not dst.is_dir():
        print(f"  ПРОПУСК (не установлен): {dst}")
        return
    for src in PRICE_SKILL.rglob("*"):
        if src.is_dir():
            continue
        rel = src.relative_to(PRICE_SKILL)
        copy_file(src, dst / rel)
    print(f"  обновлён установленный навык: {dst}")


def copy_installed_tax_common() -> None:
    dst = INSTALLED_ROOT / TAX_SKILL.name
    if not dst.is_dir():
        print(f"  ПРОПУСК (не установлен): {dst}")
        return
    sync_common_to_skill(dst)
    copy_file(
        ROOT / "scripts" / "bridge_snippets.js",
        dst / "scripts" / "bridge_snippets.js",
    )
    print(f"  обновлены общие файлы установленного навыка: {dst}")


def copy_installed_skill(skill_dir: Path) -> None:
    """Скопировать навык целиком в ~/.dsh/skills (включая новый)."""
    if not skill_dir.is_dir():
        print(f"  ПРОПУСК (нет навыка): {skill_dir}")
        return
    dst = INSTALLED_ROOT / skill_dir.name
    for src in skill_dir.rglob("*"):
        if src.is_dir():
            continue
        rel = src.relative_to(skill_dir)
        copy_file(src, dst / rel)
    print(f"  установлен/обновлён навык: {dst}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--install",
        action="store_true",
        help="также обновить копии в ~/.dsh/skills/",
    )
    args = ap.parse_args()

    if not SHARED.is_dir():
        raise SystemExit(f"Нет папки общего слоя: {SHARED}")

    print("Копирую общий слой в рабочие scripts/ проекта...")
    for src, name in COMMON_FILES:
        copy_file(src, ROOT / "scripts" / name)

    print(f"Обновляю навык {TAX_SKILL.name}...")
    sync_common_to_skill(TAX_SKILL)
    copy_file(
        ROOT / "scripts" / "bridge_snippets.js",
        TAX_SKILL / "scripts" / "bridge_snippets.js",
    )

    print(f"Обновляю навык {PRICE_SKILL.name}...")
    sync_common_to_skill(PRICE_SKILL)
    copy_file(
        SHARED / "config.example.json",
        PRICE_SKILL / "config.example.json",
    )
    sync_price_scripts()
    print("  обновлены расчётные скрипты навыка цен")

    print("Собираю ozon_price_bridge.js...")
    out = build_price_bridge()
    print(f"  {out}")
    print(f"  {ROOT / 'scripts' / 'ozon_price_bridge.js'}")

    if args.install:
        print("Обновляю установленные навыки...")
        copy_installed_price_skill()
        copy_installed_tax_common()
        copy_installed_skill(RECEIPTS_SKILL)

    print("Готово.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
