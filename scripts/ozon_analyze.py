#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Разбор отчётов Ozon для целей НПД и расчёта 1% по KCBRAIN.

Поддерживает:
  * Отчет о реализации товара (xlsx) — суммы реализации/возвратов/лояльности,
    итоговые строки, разрез KCBRAIN;
  * BuyoutDetails_*.xlsx — детализация по выкупленным товарам;
  * ReturnsReport_*.xlsx — отчёт о возвращённых товарах (выкупы).

Пример:
  python ozon_analyze.py --dir "Документы Ozon/2026-11"

Скрипт ничего не меняет в исходных файлах. Результат — JSON и краткий текст.
"""
import argparse
import json
import math
import re
from datetime import date, datetime
from pathlib import Path

import openpyxl


def num(v) -> float:
    if v is None or v == "":
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace("\xa0", " ").replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def iso(v):
    if isinstance(v, (datetime, date)):
        return v.strftime("%Y-%m-%d")
    if v is None:
        return None
    s = str(v)
    return s


def find_cell(ws, needle, max_row=30):
    for r in range(1, min(ws.max_row, max_row) + 1):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if isinstance(v, str) and needle in v:
                return r, c, v
    return None


def parse_realization(path: Path) -> dict:
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    meta = {}
    warnings = []
    for r in range(1, min(ws.max_row, 15) + 1):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if not isinstance(v, str):
                continue
            m = re.search(r"Отчет о реализации\s*№\s*(\d+)\s*от\s*(\d{2}\.\d{2}\.\d{4})", v)
            if m:
                meta["report_number"] = m.group(1)
                meta["report_date"] = m.group(2)
            m = re.search(r"период с\s*(\d{2}\.\d{2}\.\d{4})\s*по\s*(\d{2}\.\d{2}\.\d{4})", v, re.I)
            if m:
                meta["period_from"] = m.group(1)
                meta["period_to"] = m.group(2)
            if "Договор" in v and "OZON" in v.upper():
                meta["contract"] = v

    if not meta.get("report_number"):
        warnings.append("Отчёт о реализации: не найден номер/дата в шапке.")
    if not meta.get("period_from"):
        warnings.append("Отчёт о реализации: не найден период в шапке.")

    rows = []
    for r in range(1, ws.max_row + 1):
        a = ws.cell(r, 1).value
        art = ws.cell(r, 3).value
        if isinstance(a, (int, float)) and art not in (None, ""):
            rows.append([ws.cell(r, c).value for c in range(1, ws.max_column + 1)])
    if not rows:
        warnings.append("Отчёт о реализации: не найдено строк товаров.")

    def s(idx):
        return sum(num(row[idx]) for row in rows)

    realized = s(5)
    loyalty = s(6)
    returned = s(9)
    loyalty_return = s(10)

    kcbrain_rows = []
    for row in rows:
        art = str(row[2] or "")
        if art.upper().startswith("KCBRAIN"):
            kcbrain_rows.append(
                {
                    "article": art,
                    "sku": row[3],
                    "name": row[1],
                    "realized": num(row[5]),
                    "returned": num(row[9]),
                    "loyalty": num(row[6]),
                    "loyalty_return": num(row[10]),
                    "quantity": num(row[7]),
                    "return_quantity": num(row[11]),
                }
            )

    by_article = {}
    for item in kcbrain_rows:
        a = by_article.setdefault(
            item["article"],
            {
                "realized": 0.0,
                "returned": 0.0,
                "quantity": 0.0,
                "return_quantity": 0.0,
            },
        )
        a["realized"] += item["realized"]
        a["returned"] += item["returned"]
        a["quantity"] += item["quantity"]
        a["return_quantity"] += item["return_quantity"]

    totals = {}
    for r in range(1, ws.max_row + 1):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if isinstance(v, str) and ("Итого реализовано" in v or "Всего выплат от партнёров" in v):
                label = v.strip()
                value = None
                for cc in range(c + 1, ws.max_column + 1):
                    vv = ws.cell(r, cc).value
                    if isinstance(vv, (int, float)):
                        value = float(vv)
                        break
                totals[label] = value

    total_net_label = next((k for k in totals if "Итого реализовано" in k), None)
    if total_net_label is None:
        warnings.append(
            "Отчёт о реализации: не найдена итоговая строка «Итого реализовано (за вычетом возвратов)»."
        )
    elif totals[total_net_label] is not None and abs(
        totals[total_net_label] - (realized - returned)
    ) > 0.01:
        warnings.append(
            "Отчёт о реализации: сумма расчёта не совпала с итоговой строкой: "
            f"расчёт {realized - returned:.2f}, итог {totals[total_net_label]:.2f}."
        )
    if not any("Всего выплат от партнёров" in k for k in totals):
        warnings.append(
            "Отчёт о реализации: не найдена итоговая строка «Всего выплат от партнёров»."
        )

    return {
        "file": path.name,
        "meta": meta,
        "warnings": warnings,
        "totals_from_report": totals,
        "rows": len(rows),
        "realized_total": round(realized, 2),
        "loyalty_total": round(loyalty, 2),
        "returned_total": round(returned, 2),
        "loyalty_return_total": round(loyalty_return, 2),
        "net_realized": round(realized - returned, 2),
        "net_loyalty": round(loyalty - loyalty_return, 2),
        "net_realized_plus_loyalty": round(realized - returned + loyalty - loyalty_return, 2),
        "kcbrain": {
            "lines": len(kcbrain_rows),
            "realized": round(sum(x["realized"] for x in kcbrain_rows), 2),
            "returned": round(sum(x["returned"] for x in kcbrain_rows), 2),
            "net_realized": round(
                sum(x["realized"] - x["returned"] for x in kcbrain_rows), 2
            ),
            "loyalty": round(sum(x["loyalty"] for x in kcbrain_rows), 2),
            "loyalty_return": round(
                sum(x["loyalty_return"] for x in kcbrain_rows), 2
            ),
            "quantity": round(sum(x["quantity"] for x in kcbrain_rows), 2),
            "return_quantity": round(
                sum(x["return_quantity"] for x in kcbrain_rows), 2
            ),
            "by_article": by_article,
            "items": kcbrain_rows,
        },
    }


def detect_report_cols(ws):
    """Ищет в шапке колонки 'Номер'/'Дата' отчёта о выкупленных товарах и 'Кол-во'."""
    report_no_col = None
    report_date_col = None
    qty_col = None
    article_col = None
    total_col = ws.max_column
    for r in range(1, min(ws.max_row, 20) + 1):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if not isinstance(v, str):
                continue
            if v.strip() == "Код товара продавца" or v.strip() == "Артикул":
                if article_col is None:
                    article_col = c
            if v.strip() == "Кол-во" and qty_col is None:
                qty_col = c
            if "Отчёт о выкупленных товарах" in v or "Отчет о выкупленных товарах" in v:
                j = c
                for rr in range(r, min(ws.max_row, r + 3) + 1):
                    for cc in range(j, ws.max_column + 1):
                        vv = ws.cell(rr, cc).value
                        if isinstance(vv, str) and vv.strip() == "Номер" and report_no_col is None:
                            report_no_col = cc
                        if isinstance(vv, str) and vv.strip() == "Дата" and report_date_col is None:
                            report_date_col = cc
    if report_no_col is None or report_date_col is None:
        # запасной вариант: ищем колонки 'Номер' и 'Дата' в первых 20 строках
        for r in range(1, min(ws.max_row, 20) + 1):
            for c in range(1, ws.max_column + 1):
                v = ws.cell(r, c).value
                if isinstance(v, str) and v.strip() == "Номер" and report_no_col is None:
                    report_no_col = c
                if isinstance(v, str) and v.strip() == "Дата" and report_date_col is None:
                    report_date_col = c
    return article_col, qty_col, report_no_col, report_date_col, total_col


def parse_buyout_like(path: Path) -> dict:
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    meta = {}
    title = None
    for r in range(1, min(ws.max_row, 8) + 1):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if isinstance(v, str) and v.strip():
                if title is None:
                    title = v.strip()
                m = re.search(
                    r"период[у]?\s*с\s*(\d{2}\.\d{2}\.\d{4})\s*по\s*(\d{2}\.\d{2}\.\d{4})",
                    v,
                    re.I,
                )
                if m:
                    meta["period_from"] = m.group(1)
                    meta["period_to"] = m.group(2)
                m = re.search(r"№\s*(\d+)", v)
                if m and "Отчёт" in v and ("возвращ" in v.lower() or "выкупленных товарах" in v.lower()):
                    meta["report_number"] = m.group(1)
                    # формат «Отчёт о выкупленных товарах № ...» содержит номер
                    # отчёта в заголовке, а не в отдельных колонках строк
                    if "выкупленных товарах" in v.lower():
                        meta["report_number_source"] = "title"
    article_col, qty_col, report_no_col, report_date_col, total_col = detect_report_cols(ws)
    warnings = []
    if not title or not (
        "Детализация" in title or "Отчёт" in title or "Отчет" in title
    ):
        warnings.append(
            f"{path.name}: заголовок не похож на детализацию выкупов или отчёт о возвратах: {title!r}."
        )
    if article_col is None:
        warnings.append(
            f"{path.name}: не найдена колонка артикула («Код товара продавца» / «Артикул»)."
        )
    if qty_col is None:
        warnings.append(f"{path.name}: не найдена колонка «Кол-во».")
    if report_no_col is None or report_date_col is None:
        warnings.append(
            f"{path.name}: не найдены колонки «Номер»/«Дата» отчёта о выкупленных товарах."
        )
    total_header_values = [
        str(ws.cell(r, total_col).value or "") for r in range(1, min(21, ws.max_row + 1))
    ]
    if not any(
        "Итого к начислению" in v or "Возвращено на сумму" in v
        for v in total_header_values
    ):
        warnings.append(
            f"{path.name}: в последней колонке не найдено «Итого к начислению»/«Возвращено на сумму»."
        )

    rows = []
    for r in range(1, ws.max_row + 1):
        b = ws.cell(r, 2).value
        total = ws.cell(r, total_col).value
        name = ws.cell(r, 3).value
        article = ws.cell(r, article_col).value if article_col else None
        # Строка-нумерация колонок шапки тоже содержит числа в B и в последней
        # колонке, поэтому дополнительно требуем текстовые название и артикул.
        if (
            isinstance(b, (int, float))
            and isinstance(total, (int, float))
            and isinstance(name, str)
            and name.strip()
            and isinstance(article, str)
            and article.strip()
        ):
            row = {
                "article": article.strip(),
                "name": name,
                "qty": num(ws.cell(r, qty_col).value) if qty_col else None,
                "amount": num(total),
                "report_number": ws.cell(r, report_no_col).value if report_no_col else None,
                "report_date": iso(ws.cell(r, report_date_col).value)
                if report_date_col
                else None,
            }
            rows.append(row)
    if not rows:
        warnings.append(f"{path.name}: не найдено ни одной строки товаров.")
    kc = [x for x in rows if x["article"].upper().startswith("KCBRAIN")]
    return {
        "file": path.name,
        "title": title,
        "meta": meta,
        "warnings": warnings,
        "article_col": article_col,
        "qty_col": qty_col,
        "report_no_col": report_no_col,
        "report_date_col": report_date_col,
        "total_col": total_col,
        "lines": len(rows),
        "total": round(sum(x["amount"] for x in rows), 2),
        "kcbrain_total": round(sum(x["amount"] for x in kc), 2),
        "report_numbers": list(
            {
                (str(x["report_number"]), x["report_date"]): {
                    "number": str(x["report_number"]),
                    "date": x["report_date"],
                }
                for x in rows
                if x["report_number"] not in (None, "")
            }.values()
        ),
        "items": rows,
    }


def parse_mutual(path: Path) -> dict:
    """Доходы из «Отчёта о взаиморасчётах», которые не попали в отчёт о
    реализации: строка «Выкуп товара у селлера» (кредит)."""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    meta = {}
    warnings = []
    title_found = False
    for r in range(1, min(ws.max_row, 12) + 1):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if isinstance(v, str):
                if "Отчет о взаиморасчетах" in v or "Отчёт о взаиморасчётах" in v:
                    title_found = True
                m = re.search(
                    r"период\s*с\s*(\d{2}\.\d{2}\.\d{4})\s*по\s*(\d{2}\.\d{2}\.\d{4})",
                    v,
                    re.I,
                )
                if m:
                    meta["period_from"] = m.group(1)
                    meta["period_to"] = m.group(2)
    if not title_found:
        warnings.append(
            f"{path.name}: не найден заголовок «Отчет о взаиморасчетах»."
        )
    if not meta.get("period_from"):
        warnings.append(
            f"{path.name}: не найден период в шапке отчёта о взаиморасчётах."
        )
    items = []
    for r in range(1, ws.max_row + 1):
        name = ws.cell(r, 2).value
        if isinstance(name, str) and name.strip().startswith("Выкуп товара у селлера"):
            doc = ws.cell(r, 5).value
            doc_date = iso(ws.cell(r, 7).value)
            debit = num(ws.cell(r, 9).value)
            credit = num(ws.cell(r, 12).value)
            items.append(
                {
                    "name": name.strip(),
                    "document": str(doc or ""),
                    "document_date": doc_date,
                    "debit": round(debit, 2),
                    "credit": round(credit, 2),
                }
            )
    return {
        "file": path.name,
        "meta": meta,
        "warnings": warnings,
        "items": items,
        "total": round(sum(x["credit"] for x in items), 2),
    }


def parse_loyalty(path: Path) -> dict:
    """Расшифровка выплат по механикам лояльности партнёров."""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    meta = {}
    warnings = []
    for r in range(1, min(ws.max_row, 12) + 1):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if isinstance(v, str) and "Отчету реализации" in v:
                m = re.search(r"№\s*(\d+)\s*от\s*(\d{2}\.\d{2}\.\d{4})", v)
                if m:
                    meta["report_number"] = m.group(1)
                    meta["report_date"] = m.group(2)
    # ищем строку шапки
    header_row = None
    cols = {}
    for r in range(1, min(ws.max_row, 30) + 1):
        for c in range(1, ws.max_column + 1):
            v = ws.cell(r, c).value
            if not isinstance(v, str):
                continue
            if "Партнерская программа лояльности" in v:
                header_row = r
                cols["program"] = c
            if "Наименование партнера" in v:
                cols["partner"] = c
            if "ИНН партнера" in v:
                cols["inn"] = c
            if "К начислению" in v:
                cols["accrued"] = c
            if "К возврату" in v:
                cols["returned"] = c
            if v.strip() == "Итого, руб.":
                cols["total"] = c
    if not header_row:
        warnings.append(
            f"{path.name}: не найдена шапка «Партнерская программа лояльности»."
        )
    elif not all(k in cols for k in ("program", "partner", "inn", "total")):
        missing = [
            k for k in ("program", "partner", "inn", "total") if k not in cols
        ]
        warnings.append(
            f"{path.name}: в шапке не найдены колонки: {', '.join(missing)}."
        )
    if not meta.get("report_number"):
        warnings.append(
            f"{path.name}: не найден номер отчёта о реализации в шапке расшифровки."
        )
    items = []
    if header_row and all(k in cols for k in ("program", "partner", "inn", "total")):
        for r in range(header_row + 1, ws.max_row + 1):
            no = ws.cell(r, 2).value
            total = ws.cell(r, cols["total"]).value
            if isinstance(no, (int, float)) and isinstance(total, (int, float)):
                items.append(
                    {
                        "program": str(ws.cell(r, cols["program"]).value or ""),
                        "partner": str(ws.cell(r, cols["partner"]).value or ""),
                        "inn": str(ws.cell(r, cols["inn"]).value or ""),
                        "accrued": num(ws.cell(r, cols["accrued"]).value)
                        if "accrued" in cols
                        else None,
                        "returned": num(ws.cell(r, cols["returned"]).value)
                        if "returned" in cols
                        else None,
                        "total": round(num(total), 2),
                    }
                )
    by_partner = {}
    for item in items:
        key = (item["partner"], item["inn"])
        p = by_partner.setdefault(
            key, {"partner": item["partner"], "inn": item["inn"], "total": 0.0, "programs": []}
        )
        p["total"] += item["total"]
        if item["program"] not in p["programs"]:
            p["programs"].append(item["program"])
    if not items:
        warnings.append(
            f"{path.name}: не найдено строк выплат по механикам лояльности."
        )
    return {
        "file": path.name,
        "meta": meta,
        "warnings": warnings,
        "items": items,
        "by_partner": [
            {**v, "total": round(v["total"], 2)} for v in by_partner.values()
        ],
        "total": round(sum(x["total"] for x in items), 2),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", type=Path, dest="dir")
    ap.add_argument("--realization", type=Path)
    ap.add_argument("--buyout", type=Path, action="append", default=[])
    ap.add_argument("--returns", type=Path, action="append", default=[])
    ap.add_argument("--mutual", type=Path, action="append", default=[])
    ap.add_argument("--loyalty", type=Path, action="append", default=[])
    ap.add_argument("--json-out", type=Path)
    args = ap.parse_args()

    if args.dir:
        d = args.dir
        if args.realization is None:
            cands = [
                p
                for p in d.glob("*.xlsx")
                if re.search(r"реализац", p.name, re.I) and "выкуп" not in p.name.lower()
            ]
            if len(cands) != 1:
                raise SystemExit(
                    f"В {d} найдено {len(cands)} файлов реализации: {[p.name for p in cands]}. "
                    "Укажите --realization явно."
                )
            args.realization = cands[0]
        if not args.buyout:
            args.buyout = sorted(d.glob("BuyoutDetails*.xlsx"))
        if not args.returns:
            args.returns = sorted(d.glob("ReturnsReport*.xlsx"))
        if not args.mutual:
            args.mutual = sorted(
                p for p in d.glob("*.xlsx") if "взаиморасчет" in p.name.lower()
            )
        if not args.loyalty:
            args.loyalty = sorted(
                p for p in d.glob("*.xlsx") if "лояльност" in p.name.lower()
            )

    result = {}
    if args.realization:
        result["realization"] = parse_realization(args.realization)
    buyouts = [parse_buyout_like(p) for p in args.buyout]
    returns = [parse_buyout_like(p) for p in args.returns]
    if buyouts or returns:
        buyout_total = round(sum(x["total"] for x in buyouts), 2)
        returns_total = round(sum(x["total"] for x in returns), 2)
        kcbrain_buyout = round(sum(x["kcbrain_total"] for x in buyouts), 2)
        kcbrain_returns = round(sum(x["kcbrain_total"] for x in returns), 2)
        result["buyouts"] = {
            "files": buyouts,
            "total": buyout_total,
            "returns_total": returns_total,
            "net": round(buyout_total - returns_total, 2),
            "kcbrain_buyout": kcbrain_buyout,
            "kcbrain_returns": kcbrain_returns,
            "kcbrain_net": round(kcbrain_buyout - kcbrain_returns, 2),
        }
        result["returns"] = {"files": returns}

    mutual = [parse_mutual(p) for p in args.mutual]
    loyalty = [parse_loyalty(p) for p in args.loyalty]
    if mutual:
        result["mutual"] = {
            "files": mutual,
            "buyout_upd_total": round(sum(m["total"] for m in mutual), 2),
        }
    if loyalty:
        by_partner = {}
        for l in loyalty:
            for p in l["by_partner"]:
                key = (p["partner"], p["inn"])
                cur = by_partner.setdefault(
                    key,
                    {"partner": p["partner"], "inn": p["inn"], "total": 0.0, "programs": []},
                )
                cur["total"] += p["total"]
                for prog in p["programs"]:
                    if prog not in cur["programs"]:
                        cur["programs"].append(prog)
        result["loyalty"] = {
            "files": loyalty,
            "total": round(sum(l["total"] for l in loyalty), 2),
            "by_partner": [
                {**v, "total": round(v["total"], 2)} for v in by_partner.values()
            ],
        }

    if "realization" in result:
        r = result["realization"]
        kc = r["kcbrain"]
        kc_buyout = result.get("buyouts", {}).get("kcbrain_net", 0.0)
        kc_all = round(kc["net_realized"] + kc_buyout, 2)
        result["kcbrain_summary"] = {
            "retail_net": kc["net_realized"],
            "buyout_net": kc_buyout,
            "all_net": kc_all,
            "one_percent_retail": round(kc["net_realized"] * 0.01, 2),
            "one_percent_buyout": round(kc_buyout * 0.01, 2),
            "one_percent_all": round(kc_all * 0.01, 2),
            # Авторская комиссия по решению пользователя округляется ВВЕРХ до рублей.
            "one_percent_retail_rounded_up": math.ceil(
                round(kc["net_realized"] * 0.01, 6)
            ),
            "one_percent_buyout_rounded_up": math.ceil(round(kc_buyout * 0.01, 6)),
            "one_percent_all_exact": round(kc_all * 0.01, 4),
            "one_percent_all_rounded_up": math.ceil(round(kc_all * 0.01, 6)),
        }
        realization_net = r["net_realized"]
        buyout_net = result.get("buyouts", {}).get("net", 0.0)
        upd_income = result.get("mutual", {}).get("buyout_upd_total", 0.0)
        loyalty_total = result.get("loyalty", {}).get("total", 0.0)
        tax6_base = round(buyout_net + upd_income + loyalty_total, 2)
        tax4 = round(realization_net * 0.04, 2)
        tax6 = round(tax6_base * 0.06, 2)
        total_income = round(realization_net + tax6_base, 2)
        result["income_summary"] = {
            "realization_4pct_base": realization_net,
            "buyout_net_6pct": buyout_net,
            "additional_buyout_upd_6pct": upd_income,
            "loyalty_partners_6pct": loyalty_total,
            "tax_6pct_base": tax6_base,
            "total_income": total_income,
            "nominal_tax_4pct": tax4,
            "nominal_tax_6pct": tax6,
            "nominal_tax_total": round(tax4 + tax6, 2),
            "financial_report_check": round(
                r["net_realized_plus_loyalty"]
                + result.get("buyouts", {}).get("total", 0.0)
                - result.get("buyouts", {}).get("returns_total", 0.0)
                + upd_income,
                2,
            ),
        }

    warnings = []
    if "realization" in result:
        warnings.extend(result["realization"].get("warnings", []))
    for group in ("buyouts", "returns", "mutual", "loyalty"):
        for f in result.get(group, {}).get("files", []):
            warnings.extend(f.get("warnings", []))
    if "income_summary" in result:
        inc = result["income_summary"]
        if abs(inc["total_income"] - inc["financial_report_check"]) > 0.01:
            warnings.append(
                "Итог дохода не совпал со сверкой по финансовой отчётности: "
                f"итог {inc['total_income']:.2f}, сверка {inc['financial_report_check']:.2f}."
            )
    result["warnings"] = warnings

    text = json.dumps(result, ensure_ascii=False, indent=2)
    out = args.json_out or (
        args.dir / "ozon_analysis.json" if args.dir else Path("ozon_analysis.json")
    )
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\nJSON сохранён: {out}")
    if warnings:
        print(
            "\nВНИМАНИЕ: возможны изменения формата отчётов Ozon или расхождение данных. "
            "Проверьте warnings и сообщите пользователю явно."
        )
        for w in warnings:
            print(" - " + w)
    else:
        print("\nФормат документов распознан без предупреждений.")


if __name__ == "__main__":
    main()
