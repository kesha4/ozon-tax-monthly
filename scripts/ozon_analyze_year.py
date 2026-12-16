#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Годовой разбор недостающих чеков Ozon (только юрлица, 6%).

Сканирует папку года (например, «Документы Ozon\\2026») рекурсивно:
  * Отчёт по механикам лояльности партнёров -> чеки по каждому банку;
  * BuyoutDetails / RealizationReportCIS -> чеки по выкупам;
  * CompensationReport / DecompensationReport -> чеки по компенсациям.

Пример:
  python ozon_analyze_year.py --year-dir "Документы Ozon\\YYYY" --months 1-12 \\
      --exclude-period DD.MM.YYYY-DD.MM.YYYY \\
      --config config.json \\
      --json-out "missing-receipts.json" \\
      --md-out "missing-receipts.md"

Скрипт ничего не меняет в исходных файлах.
"""
import argparse
import csv
import json
import re
from datetime import datetime
from pathlib import Path

import ozon_analyze as oa
from ozon_config import contract_text, load_config

MONTHS_RU = {
    1: "январь",
    2: "февраль",
    3: "март",
    4: "апрель",
    5: "май",
    6: "июнь",
    7: "июль",
    8: "август",
    9: "сентябрь",
    10: "октябрь",
    11: "ноябрь",
    12: "декабрь",
}


def pretty_name(s: str) -> str:
    s = (s or "").strip()
    if s.count('"') == 2:
        s = s.replace('"', "«", 1).replace('"', "»", 1)
    return s


def parse_ddmmyyyy(s: str):
    if not s:
        return None
    m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", str(s))
    if not m:
        return None
    return int(m.group(3)), int(m.group(2)), int(m.group(1))


def parse_compensation(path: Path) -> dict:
    wb = oa.openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    title = str(ws.cell(2, 2).value or "")
    kind = "decompensation" if re.search(r"удержан|Декомпенсац", title, re.I) else "compensation"
    m = re.search(r"№\s*(\d+)\s*от\s*(\d{2}\.\d{2}\.\d{4})", title)
    number, date = (m.group(1), m.group(2)) if m else (None, None)
    total = None
    for r in range(1, ws.max_row + 1):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if isinstance(v, str) and (
                "Всего к начислению:" in v or "Всего к удержанию:" in v
            ):
                for cc in range(ws.max_column, 0, -1):
                    vv = ws.cell(r, cc).value
                    if isinstance(vv, (int, float)):
                        total = float(vv)
                        break
    return {
        "file": path.name,
        "kind": kind,
        "title": title,
        "number": number,
        "date": date,
        "total": round(total or 0.0, 2),
    }


def parse_buyout_description(d: dict, contract: str) -> str:
    meta = d.get("meta", {})
    frm = meta.get("period_from", "")
    to = meta.get("period_to", "")
    if meta.get("report_number"):
        return (
            f"Реализация товаров (выкуп маркетплейсом) за период с {frm} по {to} "
            f"{contract} "
            f"согласно Отчёту о выкупленных товарах № {meta['report_number']}"
        )
    nums = d.get("report_numbers", [])
    num_text = ", ".join(f"№ {x['number']} от {x['date']}" for x in nums)
    word = "отчёт" if len(nums) == 1 else "отчёты"
    return (
        f"Реализация товаров (выкуп маркетплейсом) за период с {frm} по {to} "
        f"{contract} "
        f"согласно Отчёту о выкупленных товарах за период с {frm} по {to} "
        f"({word} {num_text})"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--year-dir", type=Path, required=True)
    ap.add_argument("--year", type=int, default=datetime.now().year)
    ap.add_argument("--months", default="1-12")
    ap.add_argument("--exclude-period", action="append", default=[])
    ap.add_argument("--config", type=Path)
    ap.add_argument("--json-out", type=Path)
    ap.add_argument("--md-out", type=Path)
    ap.add_argument("--csv-out", type=Path)
    args = ap.parse_args()
    cfg = load_config(args.config)
    contract = contract_text(cfg)
    buyer = cfg["ozon"]["legal_entity"]
    buyer_inn = cfg["ozon"]["legal_entity_inn"]

    months = set()
    for part in args.months.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            months.update(range(int(a), int(b) + 1))
        elif part:
            months.add(int(part))

    excluded = set(args.exclude_period)
    loyalty_files, buyout_files, comp_files = [], [], []
    warnings = []
    format_notes = []
    for p in sorted(args.year_dir.rglob("*.xlsx")):
        name = p.name.lower()
        if "лояльност" in name:
            loyalty_files.append(p)
        elif name.startswith("compensationreport") or name.startswith("decompensationreport") or "компенсац" in name:
            comp_files.append(p)
        elif name.startswith("buyoutdetails") or name.startswith("realizationreportcis") or name.startswith("returnsreport"):
            buyout_files.append(p)
        else:
            warnings.append(f"{p.name}: файл не распознан по имени, пропущен.")
            continue

    rows = []
    loyalty_data = []
    for p in loyalty_files:
        d = oa.parse_loyalty(p)
        meta = d.get("meta", {})
        dt = parse_ddmmyyyy(meta.get("report_date", ""))
        if not dt:
            warnings.append(f"{p.name}: не найден месяц отчёта о реализации.")
            continue
        year, month, _ = dt
        if year != args.year or month not in months:
            continue
        loyalty_data.append((p, year, month, d))
        for partner in d.get("by_partner", []):
            if partner["total"] <= 0:
                continue
            programs = ", ".join(f"«{x}»" for x in partner.get("programs", []))
            rows.append(
                {
                    "month": month,
                    "month_name": MONTHS_RU[month],
                    "kind": "Партнёры",
                    "payer": pretty_name(partner["partner"]),
                    "inn": partner["inn"],
                    "amount": round(partner["total"], 2),
                    "rate": 6,
                    "description": (
                        f"Выплата по механикам лояльности партнёров (программы: {programs}) "
                        f"по отчёту о реализации № {meta.get('report_number', '')} "
                        f"от {meta.get('report_date', '')} за {MONTHS_RU[month]} {year}"
                    ),
                    "source": p.name,
                }
            )
        warnings.extend(d.get("warnings", []))

    buyout_data = []
    for p in buyout_files:
        d = oa.parse_buyout_like(p)
        meta = d.get("meta", {})
        frm = meta.get("period_from", "")
        to = meta.get("period_to", "")
        period_key = f"{frm}-{to}"
        if period_key in excluded:
            continue
        dt = parse_ddmmyyyy(frm)
        if not dt:
            warnings.append(f"{p.name}: не найден период выкупа.")
            continue
        year, month, _ = dt
        if year != args.year or month not in months:
            continue
        if d.get("title", "").startswith("Отчёт о возвращенных") or "возвращенных" in d.get("title", "").lower():
            warnings.append(
                f"{p.name}: найден отчёт о возвращённых товарах за месяц, который не исключён. "
                "Проверьте, нужно ли уменьшить выкуп."
            )
            continue
        buyout_data.append((p, year, month, d))
        rows.append(
            {
                "month": month,
                "month_name": MONTHS_RU[month],
                "kind": "Выкуп",
                "payer": buyer,
                "inn": buyer_inn,
                "amount": round(d["total"], 2),
                "rate": 6,
                "description": parse_buyout_description(d, contract),
                "source": p.name,
            }
        )
        warnings.extend(d.get("warnings", []))
        if meta.get("report_number_source") == "title" or any(
            "не найдены колонки «Номер»/«Дата»" in w for w in d.get("warnings", [])
        ):
            format_notes.append(
                f"{MONTHS_RU[month]} {year}: формат выкупа отличается от BuyoutDetails — "
                f"используется «Отчёт о выкупленных товарах» (файл {p.name}). Сумма распознана."
            )

    comp_data = []
    for p in comp_files:
        d = parse_compensation(p)
        dt = parse_ddmmyyyy(d.get("date", ""))
        if not dt:
            warnings.append(f"{p.name}: не найдена дата отчёта о компенсации.")
            continue
        year, month, _ = dt
        if year != args.year or month not in months:
            continue
        comp_data.append((p, year, month, d))

    for month in sorted(months):
        comps = [d for (_, y, m, d) in comp_data if y == args.year and m == month and d["kind"] == "compensation"]
        decomps = [d for (_, y, m, d) in comp_data if y == args.year and m == month and d["kind"] == "decompensation"]
        net = round(sum(d["total"] for d in comps) - sum(d["total"] for d in decomps), 2)
        if net <= 0:
            continue
        if len(comps) == 1:
            desc = (
                f"Компенсация по Отчёту о компенсациях № {comps[0]['number']} "
                f"от {comps[0]['date']}"
            )
        else:
            parts = ", ".join(
                f"№ {d['number']} от {d['date']}" for d in comps
            )
            desc = f"Компенсация по Отчётам о компенсациях {parts}"
        if decomps:
            if len(decomps) == 1:
                desc += (
                    f" за {MONTHS_RU[month]} {args.year} с учётом Отчёта об удержании "
                    f"излишне выплаченных компенсаций № {decomps[0]['number']} "
                    f"от {decomps[0]['date']}"
                )
            else:
                parts = ", ".join(
                    f"№ {d['number']} от {d['date']}" for d in decomps
                )
                desc += (
                    f" за {MONTHS_RU[month]} {args.year} с учётом Отчётов об удержании "
                    f"излишне выплаченных компенсаций {parts}"
                )
        else:
            desc += f" за {MONTHS_RU[month]} {args.year}"
        rows.append(
            {
                "month": month,
                "month_name": MONTHS_RU[month],
                "kind": "Компенсация",
                "payer": buyer,
                "inn": buyer_inn,
                "amount": net,
                "rate": 6,
                "description": desc,
                "source": "; ".join(
                    p.name for (p, y, m, d) in comp_data if y == args.year and m == month
                ),
            }
        )

    kind_order = {"Партнёры": 0, "Выкуп": 1, "Компенсация": 2}
    rows.sort(key=lambda r: (r["month"], kind_order.get(r["kind"], 9), r["payer"]))
    total = round(sum(r["amount"] for r in rows), 2)
    result = {
        "year": args.year,
        "months": sorted(months),
        "rows": rows,
        "receipts_count": len(rows),
        "total": total,
        "nominal_tax_6pct": round(total * 0.06, 2),
        "warnings": sorted(set(warnings)),
        "format_notes": sorted(set(format_notes)),
        "excluded_periods": sorted(excluded),
        "loyalty_files": [p.name for p in loyalty_files],
        "buyout_files": [p.name for p in buyout_files],
        "compensation_files": [p.name for p in comp_files],
    }

    json_out = args.json_out or args.year_dir / f"ozon_year_analysis_{args.year}.json"
    json_out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.csv_out:
        with args.csv_out.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Месяц", "Тип", "Плательщик / покупатель", "ИНН", "Сумма", "Ставка", "Описание"])
            for r in rows:
                w.writerow([r["month_name"], r["kind"], r["payer"], r["inn"], f"{r['amount']:.2f}", "6%", r["description"]])

    if args.md_out:
        lines = [
            "| Месяц | Плательщик / покупатель | ИНН | Сумма, ₽ | Ставка | Описание |",
            "|---|---|---|---:|---:|---|",
        ]
        for r in rows:
            lines.append(
                f"| {r['month_name']} | {r['payer']} | {r['inn']} | {r['amount']:.2f} | 6% | {r['description']} |"
            )
        lines.append(f"| **Итого** | | | **{total:.2f}** | | |")
        args.md_out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"Чеков: {len(rows)}, сумма: {total:.2f}, налог 6% номинально: {total * 0.06:.2f}")
    print(f"JSON: {json_out}")
    if args.md_out:
        print(f"MD: {args.md_out}")
    if result["format_notes"]:
        print("Изменения формата:")
        for x in result["format_notes"]:
            print(" -", x)
    if result["warnings"]:
        print("Предупреждения:")
        for x in result["warnings"]:
            print(" -", x)


if __name__ == "__main__":
    main()
