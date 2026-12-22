#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ozon XLSX -> самодостаточный HTML-отчёт.

Читает готовый XLSX, собранный scripts/ozon_price_percentiles.py, и формирует
один HTML-файл: годовая страница с графиками по месяцам, 12 месячных страниц
с таблицами и страница «Памятка». Внешние библиотеки и сеть не нужны.

Пример:
    python scripts/ozon_price_report_html.py `
        --xlsx "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.xlsx" `
        --out "Анализ цен Ozon\Анализ цен Ozon 2025-12_2026-11.html"
"""
from __future__ import annotations

import argparse
import json
import math
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import openpyxl

ROOT = Path.cwd()
DEFAULT_XLSX = ROOT / "Анализ цен Ozon" / "Анализ цен Ozon 2025-12_2026-11.xlsx"
DEFAULT_TEMPLATE = Path(__file__).resolve().parent / "ozon_price_report_template.html"

MONTH_NAMES_RU = {
    1: "Январь",
    2: "Февраль",
    3: "Март",
    4: "Апрель",
    5: "Май",
    6: "Июнь",
    7: "Июль",
    8: "Август",
    9: "Сентябрь",
    10: "Октябрь",
    11: "Ноябрь",
    12: "Декабрь",
}
MONTH_SHORT_RU = {
    1: "янв",
    2: "фев",
    3: "мар",
    4: "апр",
    5: "май",
    6: "июн",
    7: "июл",
    8: "авг",
    9: "сен",
    10: "окт",
    11: "ноя",
    12: "дек",
}

# (ключ, предикат по заголовку, тип значения)
COLUMN_MATCHERS = [
    ("article", lambda h: h == "Артикул", "text"),
    ("name", lambda h: h == "Название товара", "text"),
    ("sku", lambda h: h == "SKU", "text"),
    ("qty", lambda h: h.startswith("Продано"), "int"),
    ("p25", lambda h: h.startswith("25-й процентиль цены реализации"), "money"),
    ("median", lambda h: h.startswith("Медиана цены реализации"), "money"),
    ("p75", lambda h: h.startswith("75-й процентиль цены реализации"), "money"),
    ("iqr", lambda h: h.startswith("IQR цены реализации"), "money"),
    ("p90", lambda h: h.startswith("90-й процентиль цены реализации"), "money"),
    ("seller_p25", lambda h: h.startswith("25-й процентиль предельной цены"), "money"),
    ("seller_median", lambda h: h.startswith("Медиана предельной цены"), "money"),
    ("seller_p75", lambda h: h.startswith("75-й процентиль предельной цены"), "money"),
    ("seller_iqr", lambda h: h.startswith("IQR предельной цены"), "money"),
    ("seller_p90", lambda h: h.startswith("90-й процентиль предельной цены"), "money"),
    ("co_invest_median", lambda h: h.startswith("Соинвест по медиане"), "percent"),
    ("promo_used", lambda h: "Оплата за клик использовалась" in h, "text"),
    ("months_used", lambda h: h.startswith("Месяцев с"), "int"),
    ("ad_expenses", lambda h: h.startswith("Расход на оплату за клик"), "money"),
    ("clicks", lambda h: h.startswith("Клики"), "int"),
    ("views", lambda h: h.startswith("Показы"), "int"),
    ("promo_sales", lambda h: h.startswith("Продажи в продвижении"), "money"),
    ("ozon_revenue", lambda h: h.startswith("Выручка Ozon"), "money"),
    ("net_revenue", lambda h: h.startswith("Выручка нетто"), "money"),
    ("drr", lambda h: "ДРР" in h and "общий" in h, "percent"),
    ("drr_promo", lambda h: "ДРР" in h and "продвижении" in h, "percent"),
]

ADDITIVE_KEYS = [
    "qty",
    "ad_expenses",
    "clicks",
    "views",
    "promo_sales",
    "ozon_revenue",
    "net_revenue",
]
PRICE_KEYS = [
    "p25",
    "median",
    "p75",
    "iqr",
    "p90",
    "seller_p25",
    "seller_median",
    "seller_p75",
    "seller_iqr",
    "seller_p90",
]
CHART_KEYS = [
    "qty",
    "p25",
    "median",
    "p75",
    "iqr",
    "p90",
    "seller_p25",
    "seller_median",
    "seller_p75",
    "seller_iqr",
    "seller_p90",
    "co_invest_median",
    "promo_used",
    "ad_expenses",
    "clicks",
    "views",
    "promo_sales",
    "ozon_revenue",
    "net_revenue",
    "drr",
    "drr_promo",
]


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def norm_sku(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not value.is_integer():
            return str(value).strip()
        return str(int(value))
    text = str(value).strip()
    if re.fullmatch(r"\d+\.0+", text):
        text = text.split(".", 1)[0]
    return text


def to_num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
        if math.isnan(result):
            return None
        return result
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("\u00a0", "").replace(" ", "").replace(",", ".")
    try:
        result = float(text)
    except ValueError:
        return None
    return None if math.isnan(result) else result


def json_value(value: Any, kind: str) -> Any:
    if value is None:
        return None
    if kind in {"int", "money", "percent"}:
        return to_num(value)
    return clean_text(value)


def column_key(header: str) -> tuple[str, str]:
    for key, predicate, kind in COLUMN_MATCHERS:
        if predicate(header):
            return key, kind
    return "", "text"


def parse_table_sheet(ws) -> dict[str, Any]:
    title = clean_text(ws.cell(row=1, column=1).value)
    notes = [
        clean_text(ws.cell(row=2, column=1).value),
        clean_text(ws.cell(row=3, column=1).value),
    ]
    notes = [note for note in notes if note]

    max_col = ws.max_column
    max_row = ws.max_row

    columns: list[dict[str, Any]] = []
    for col_idx in range(1, max_col + 1):
        label = clean_text(ws.cell(row=5, column=col_idx).value)
        key, kind = column_key(label)
        if not key:
            key = f"col_{col_idx - 1}"
        columns.append({"key": key, "label": label, "kind": kind})

    groups: list[dict[str, Any]] = []
    for merged in ws.merged_cells.ranges:
        if merged.min_row == 4 and merged.max_row == 4:
            label = clean_text(ws.cell(row=4, column=merged.min_col).value)
            if not label:
                continue
            low = label.lower()
            kind = "buyer" if "покупател" in low else "seller" if "продавц" in low else "group"
            groups.append(
                {
                    "start": merged.min_col - 1,
                    "end": merged.max_col - 1,
                    "label": label,
                    "kind": kind,
                }
            )
    groups.sort(key=lambda item: item["start"])

    def read_row(row_idx: int) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for col_idx, col in enumerate(columns, start=1):
            result[col["key"]] = json_value(
                ws.cell(row=row_idx, column=col_idx).value, col["kind"]
            )
        return result

    rows: list[dict[str, Any]] = []
    for row_idx in range(6, max_row):
        if all(ws.cell(row=row_idx, column=c).value is None for c in range(1, max_col + 1)):
            continue
        rows.append(read_row(row_idx))

    total = read_row(max_row)
    return {
        "title": title,
        "notes": notes,
        "columns": columns,
        "groups": groups,
        "rows": rows,
        "total": total,
    }


def parse_memo(ws) -> dict[str, Any]:
    title = clean_text(ws.cell(row=1, column=1).value)
    intro = clean_text(ws.cell(row=2, column=1).value)
    headers = [clean_text(ws.cell(row=4, column=c).value) for c in range(1, 5)]
    table_rows: list[list[str]] = []
    for row_idx in range(5, 10):
        row = [clean_text(ws.cell(row=row_idx, column=c).value) for c in range(1, 5)]
        if any(row):
            table_rows.append(row)

    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    sources = ""
    for row_idx in range(11, ws.max_row + 1):
        text = clean_text(ws.cell(row=row_idx, column=1).value)
        if not text:
            continue
        if text in {"Как считается", "Продвижение и ДРР"}:
            current = {"title": text, "bullets": []}
            sections.append(current)
        elif text.startswith("•"):
            if current is not None:
                current["bullets"].append(text.lstrip("• ").strip())
        elif text.startswith("Источники:"):
            sources = text

    return {
        "title": title,
        "intro": intro,
        "table": {"headers": headers, "rows": table_rows},
        "sections": sections,
        "sources": sources,
    }


def month_label(month: str) -> tuple[str, str]:
    dt = datetime.strptime(month, "%Y-%m")
    full = f"{MONTH_NAMES_RU[dt.month]} {dt.year}"
    short = f"{MONTH_SHORT_RU[dt.month]} {str(dt.year)[-2:]}"
    return full, short


def weighted_average(rows: list[dict[str, Any]], key: str) -> float | None:
    total_weight = 0.0
    total = 0.0
    for row in rows:
        value = to_num(row.get(key))
        weight = to_num(row.get("qty")) or 0.0
        if value is None or weight <= 0:
            continue
        total += value * weight
        total_weight += weight
    if total_weight <= 0:
        return None
    return total / total_weight


def aggregate_month(rows: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in ADDITIVE_KEYS:
        result[key] = sum((to_num(row.get(key)) or 0.0) for row in rows)
    for key in PRICE_KEYS:
        result[key] = weighted_average(rows, key)
    buyer_median = result.get("median")
    seller_median = result.get("seller_median")
    result["co_invest_median"] = (
        buyer_median / seller_median
        if buyer_median is not None and seller_median not in (None, 0)
        else None
    )
    result["promo_used"] = sum(
        1 for row in rows if clean_text(row.get("promo_used")) == "Да"
    )
    ad_expenses = result.get("ad_expenses") or 0.0
    ozon_revenue = result.get("ozon_revenue") or 0.0
    promo_sales = result.get("promo_sales") or 0.0
    result["drr"] = ad_expenses / ozon_revenue if ozon_revenue > 0 else None
    result["drr_promo"] = ad_expenses / promo_sales if promo_sales > 0 else None
    return result


def build_report(xlsx_path: Path) -> dict[str, Any]:
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    try:
        month_names = sorted(
            name for name in wb.sheetnames if re.fullmatch(r"\d{4}-\d{2}", name)
        )
        if not month_names:
            raise SystemExit("В книге не найдены листы месяцев YYYY-MM")
        annual_name = next(
            (name for name in wb.sheetnames if name.startswith("За ") and "мес" in name),
            None,
        )
        if annual_name is None:
            raise SystemExit("В книге не найден годовой лист «За 12 месяцев»")
        memo_name = "Памятка" if "Памятка" in wb.sheetnames else None

        monthly: dict[str, Any] = {}
        for name in month_names:
            monthly[name] = parse_table_sheet(wb[name])
        annual_table = parse_table_sheet(wb[annual_name])
        memo = parse_memo(wb[memo_name]) if memo_name else {
            "title": "Памятка",
            "intro": "",
            "table": {"headers": [], "rows": []},
            "sections": [],
            "sources": "",
        }

        month_labels: dict[str, str] = {}
        month_short: dict[str, str] = {}
        for name in month_names:
            full, short = month_label(name)
            month_labels[name] = full
            month_short[name] = short

        monthly_rows: dict[str, dict[str, dict[str, Any]]] = {}
        for name, table in monthly.items():
            by_sku: dict[str, dict[str, Any]] = {}
            for row in table["rows"]:
                sku = norm_sku(row.get("sku"))
                if sku:
                    by_sku[sku] = row
            monthly_rows[name] = by_sku

        annual_by_sku: dict[str, dict[str, Any]] = {}
        for row in annual_table["rows"]:
            sku = norm_sku(row.get("sku"))
            if sku:
                annual_by_sku[sku] = row

        all_skus = set(annual_by_sku)
        for by_sku in monthly_rows.values():
            all_skus |= set(by_sku)

        article_info: dict[str, dict[str, str]] = {}
        for name in month_names:
            for sku, row in monthly_rows[name].items():
                article_info.setdefault(
                    sku,
                    {
                        "article": clean_text(row.get("article")),
                        "name": clean_text(row.get("name")),
                    },
                )
        for sku, row in annual_by_sku.items():
            article_info.setdefault(
                sku,
                {
                    "article": clean_text(row.get("article")),
                    "name": clean_text(row.get("name")),
                },
            )
            if clean_text(row.get("article")):
                article_info[sku]["article"] = clean_text(row.get("article"))
            if clean_text(row.get("name")):
                article_info[sku]["name"] = clean_text(row.get("name"))

        def empty_series() -> dict[str, list[float | int | None]]:
            return {key: [] for key in CHART_KEYS}

        by_sku_series: dict[str, dict[str, list[float | int | None]]] = {}
        for sku in sorted(all_skus):
            series = empty_series()
            for name in month_names:
                row = monthly_rows.get(name, {}).get(sku)
                for key in CHART_KEYS:
                    if row is None:
                        value = None
                    elif key == "promo_used":
                        promo = clean_text(row.get("promo_used"))
                        value = 1 if promo == "Да" else 0 if promo == "Нет" else None
                    else:
                        value = to_num(row.get(key))
                    series[key].append(value)
            by_sku_series[sku] = series

        all_series = empty_series()
        for name in month_names:
            agg = aggregate_month(list(monthly_rows.get(name, {}).values()))
            for key in CHART_KEYS:
                all_series[key].append(agg.get(key))

        annual_qty_by_sku: dict[str, float] = {}
        for sku, row in annual_by_sku.items():
            annual_qty_by_sku[sku] = to_num(row.get("qty")) or 0.0

        articles: list[dict[str, Any]] = []
        for row in annual_table["rows"]:
            sku = norm_sku(row.get("sku"))
            if not sku:
                continue
            info = article_info.get(sku, {})
            articles.append(
                {
                    "sku": sku,
                    "article": clean_text(row.get("article")) or info.get("article", ""),
                    "name": clean_text(row.get("name")) or info.get("name", ""),
                    "annual_qty": annual_qty_by_sku.get(sku, 0.0),
                }
            )
        known = {item["sku"] for item in articles}
        for sku in sorted(all_skus - known):
            info = article_info.get(sku, {})
            articles.append(
                {
                    "sku": sku,
                    "article": info.get("article", ""),
                    "name": info.get("name", ""),
                    "annual_qty": sum(
                        (value or 0.0) for value in by_sku_series[sku]["qty"]
                    ),
                }
            )

        annual_total = annual_table["total"]
        co_invest_numerator = 0.0
        co_invest_denominator = 0.0
        for row in annual_table["rows"]:
            qty = to_num(row.get("qty")) or 0.0
            median = to_num(row.get("median"))
            seller_median = to_num(row.get("seller_median"))
            if qty > 0 and median is not None and seller_median is not None and seller_median > 0:
                co_invest_numerator += median * qty
                co_invest_denominator += seller_median * qty
        aggregate_co_invest = (
            co_invest_numerator / co_invest_denominator
            if co_invest_denominator > 0
            else None
        )

        return {
            "meta": {
                "source": xlsx_path.name,
                "generated_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
                "period": f"{month_names[0]} — {month_names[-1]}",
                "months": month_names,
                "month_labels": month_labels,
                "month_short": month_short,
                "article_count": len(annual_table["rows"]),
            },
            "kpi": {
                "all": {
                    "qty": to_num(annual_total.get("qty")),
                    "ozon_revenue": to_num(annual_total.get("ozon_revenue")),
                    "net_revenue": to_num(annual_total.get("net_revenue")),
                    "ad_expenses": to_num(annual_total.get("ad_expenses")),
                    "drr": to_num(annual_total.get("drr")),
                    "drr_promo": to_num(annual_total.get("drr_promo")),
                    "co_invest_median": aggregate_co_invest,
                }
            },
            "monthly": monthly,
            "annual_table": annual_table,
            "memo": memo,
            "articles": articles,
            "series": {"all": all_series, "bySku": by_sku_series},
        }
    finally:
        wb.close()


def json_for_script(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    # JSON внутри <script>: закрывающий тег и разделители строк не должны ломать разметку.
    return (
        text.replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--xlsx", type=Path, default=DEFAULT_XLSX, help="Исходный XLSX")
    ap.add_argument("--out", type=Path, default=None, help="Куда сохранить HTML")
    ap.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE, help="HTML-шаблон")
    args = ap.parse_args(argv)

    xlsx = args.xlsx
    if not xlsx.exists():
        raise SystemExit(f"Не найден XLSX: {xlsx}")
    out = args.out or xlsx.with_suffix(".html")
    if not args.template.exists():
        raise SystemExit(f"Не найден шаблон: {args.template}")

    print(f"Читаю {xlsx}")
    report = build_report(xlsx)
    template = args.template.read_text(encoding="utf-8")
    if "__REPORT_DATA__" not in template:
        raise SystemExit("В шаблоне нет плейсхолдера __REPORT_DATA__")
    html = template.replace("__REPORT_DATA__", json_for_script(report))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")

    months = report["meta"]["months"]
    print(f"Месяцев: {len(months)}")
    print(f"Артикулов: {report['meta']['article_count']}")
    print(f"Годовых графиков: {len(CHART_KEYS)}")
    print(f"Сохранено: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
