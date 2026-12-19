#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ozon: медиана, 25/75/90-й процентили цен по артикулам — по цене реализации
(покупатель) и по предельной цене (продавец), отметка продвижения «Оплата за
клик» и ДРР по месяцам и за 12 месяцев.

Источник цен:
    «Позаказный отчет о реализации_YYYYMMDD.xlsx» (или «Отчет о реализации товара»)
    из Ozon Seller → Финансы → Документы → Отчёты о реализации → Справочные.
    В отчёте берётся колонка «Цена реализации, руб.» из блока «Реализовано».
Источник рекламы:
    JSON, сохранённый из Ozon Seller → Продвижение → Аналитика продвижения
    (POST /performance-api/seller-api/adv-performance-adrev/adrev/v1/stats,
     groupBy=GROUP_BY_SKU, promotionTypes=[PROMOTION_TYPE_COST_PER_CLICK]).
Источник цены продавца:
    месячные «Отчеты по начислениям» (accruals_YYYY-MM.xlsx), строки
    «Тип начисления = Сумма реализации», колонка «Предельная цена».
    Это цена продавца на единицу, а не сумма, которую платит покупатель.
Источник выручки для ДРР:
    JSON из Ozon Seller → Финансы → Экономика магазина → Юнит-экономика
    (POST /api/site/self-unit-economics-gateway/items/page).
    Берётся total_sales_amount — «Продажи» по предельной цене (с бонусами
    и соинвестированием), а не цена, которую платит покупатель.

Пример:
    python scripts/ozon_price_percentiles.py
    python scripts/ozon_price_percentiles.py \
        --reports-dir "Документы Ozon" \
        --promo-json "Анализ цен Ozon/data/ozon_promo_ppc_2025-12_2026-11.json" \
        --unit-econ-json "Анализ цен Ozon/data/ozon_unit_economics_2025-12_2026-11.json" \
        --accruals-dir "Анализ цен Ozon/data/accruals" \
        --out "Анализ цен Ozon/Анализ цен Ozon 2025-12_2026-11.xlsx"
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path.cwd()

DEFAULT_REPORTS_DIR = ROOT / "Документы Ozon"
OUTPUT_DIR = ROOT / "Анализ цен Ozon"
PROMO_DIR = OUTPUT_DIR / "data"

REPORT_GLOBS = (
    "Позаказный отчет о реализации*.xlsx",
    "Отчет о реализации товара*.xlsx",
)

MONTH_NAMES_RU = {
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


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------


def month_range(start: str, end: str) -> list[str]:
    """Список месяцев YYYY-MM от start до end включительно."""
    sm, em = parse_month(start), parse_month(end)
    if em < sm:
        raise ValueError("Конечный месяц раньше начального")
    out: list[str] = []
    y, m = sm
    while (y, m) <= em:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def parse_month(s: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d{4})-(\d{2})", s.strip())
    if not m:
        raise ValueError(f"Месяц должен быть в формате YYYY-MM: {s!r}")
    y, mm = int(m.group(1)), int(m.group(2))
    if not 1 <= mm <= 12:
        raise ValueError(f"Некорректный месяц: {s!r}")
    return y, mm


def default_period(today: datetime | None = None) -> tuple[str, str]:
    """Период по умолчанию: 12 полных месяцев до предыдущего календарного.

    Например, если сегодня 2026-12-19, возвращается ('2025-12', '2026-11').
    """
    today = today or datetime.now()
    y, m = today.year, today.month
    if m == 1:
        end_y, end_m = y - 1, 12
    else:
        end_y, end_m = y, m - 1
    start_y, start_m = end_y, end_m - 11
    while start_m <= 0:
        start_m += 12
        start_y -= 1
    return f"{start_y:04d}-{start_m:02d}", f"{end_y:04d}-{end_m:02d}"


def month_human(month: str) -> str:
    y, m = parse_month(month)
    return f"{MONTH_NAMES_RU[m]} {y}"


def month_period(month: str) -> tuple[str, str]:
    y, m = parse_month(month)
    if m == 12:
        end = datetime(y, 12, 31)
    else:
        end = datetime(y, m + 1, 1)
        end = datetime.fromordinal(end.toordinal() - 1)
    start = datetime(y, m, 1)
    return start.strftime("%d.%m.%Y"), end.strftime("%d.%m.%Y")


def clean_text(v: Any) -> str:
    if v is None:
        return ""
    return str(v).replace("\xa0", " ").strip()


def norm_id(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def to_num(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    s = clean_text(v).replace(" ", "").replace("\xa0", "").replace(",", ".")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def percentile_linear(sorted_values: list[float], p: float) -> float | None:
    """Процентиль с линейной интерполяцией (метод numpy.percentile(..., method='linear'))."""
    n = len(sorted_values)
    if n == 0:
        return None
    if n == 1:
        return sorted_values[0]
    rank = (n - 1) * (p / 100.0)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return sorted_values[lo]
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (rank - lo)


def price_metrics(prices: list[float]) -> dict[str, float | None]:
    if not prices:
        return {"median": None, "p25": None, "p75": None, "iqr": None, "p90": None}
    values = sorted(prices)
    p25 = percentile_linear(values, 25)
    median = percentile_linear(values, 50)
    p75 = percentile_linear(values, 75)
    p90 = percentile_linear(values, 90)
    iqr = (p75 - p25) if p25 is not None and p75 is not None else None
    return {
        "median": round(median, 2) if median is not None else None,
        "p25": round(p25, 2) if p25 is not None else None,
        "p75": round(p75, 2) if p75 is not None else None,
        "iqr": round(iqr, 2) if iqr is not None else None,
        "p90": round(p90, 2) if p90 is not None else None,
    }


def safe_ratio(num: float, denom: float) -> float | None:
    """Доля (0..1); None, если знаменатель не положительный."""
    if denom is None or denom <= 0:
        return None
    return num / denom


# ---------------------------------------------------------------------------
# Чтение отчёта о реализации
# ---------------------------------------------------------------------------


@dataclass
class SaleRow:
    article: str
    sku: str
    name: str
    sale_qty: float
    sale_price: float | None
    sale_amount: float
    return_qty: float
    return_price: float | None
    return_amount: float
    posting_number: str = ""


@dataclass
class Report:
    path: Path
    report_no: str = ""
    report_date: str = ""
    period_text: str = ""
    period_start: str = ""
    period_end: str = ""
    rows: list[SaleRow] = field(default_factory=list)


def find_report_file(reports_dir: Path, month: str) -> Path | None:
    """Ищет отчёт за месяц в структуре reports_dir/YYYY-MM или reports_dir/YYYY/MM."""
    y, m = parse_month(month)
    dirs = [reports_dir / f"{y:04d}-{m:02d}", reports_dir / f"{y:04d}" / f"{m:02d}"]
    candidates: list[Path] = []
    for d in dirs:
        if not d.is_dir():
            continue
        for pattern in REPORT_GLOBS:
            candidates.extend(sorted(d.glob(pattern)))
    # убираем дубли, сохраняя порядок
    candidates = list(dict.fromkeys(candidates))
    if not candidates:
        return None
    per_order = [p for p in candidates if "Позаказный" in p.name]
    monthly = [p for p in candidates if "Отчет о реализации товара" in p.name]
    pool = per_order or monthly
    if len(pool) > 1:
        print(
            f"ВНИМАНИЕ: за {month} найдено несколько отчётов, беру первый: "
            f"{pool[0].name}",
            file=sys.stderr,
        )
    return pool[0]


def read_report(path: Path) -> Report:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()

    rep = Report(path=path)

    # Метаданные: номер, дата, период
    for r in rows[:8]:
        for cell in r:
            s = clean_text(cell)
            if not s:
                continue
            if s.startswith("Отчет о реализации") and "№" in s:
                m = re.search(r"№\s*(\d+)\s*от\s*([0-9.]+)", s)
                if m:
                    rep.report_no = m.group(1)
                    rep.report_date = m.group(2)
            if "Реализация товаров за период" in s:
                rep.period_text = s
                m = re.search(r"с\s*([0-9.]+)\s*по\s*([0-9.]+)", s)
                if m:
                    rep.period_start, rep.period_end = m.group(1), m.group(2)

    # Заголовок: строка с «Артикул»/«SKU», затем строка с «Цена реализации, руб.»
    name_header_idx: int | None = None
    for i, r in enumerate(rows[:40]):
        vals = [clean_text(c) for c in r]
        if "Артикул" in vals and "SKU" in vals:
            name_header_idx = i
            break
    if name_header_idx is None:
        raise ValueError(f"{path.name}: не найдена строка заголовка «Артикул» / «SKU»")

    header_idx: int | None = None
    for i in range(name_header_idx, min(len(rows), name_header_idx + 5)):
        vals = [clean_text(c) for c in rows[i]]
        if "Цена реализации, руб." in vals and "Реализовано на сумму, руб." in vals:
            header_idx = i
            break
    if header_idx is None:
        raise ValueError(
            f"{path.name}: не найдена строка заголовка «Цена реализации, руб.» / "
            "«Реализовано на сумму, руб.»"
        )

    name_header = [clean_text(c) for c in rows[name_header_idx]]
    header = [clean_text(c) for c in rows[header_idx]]

    def idx_of(vals: list[str], name: str) -> int:
        try:
            return vals.index(name)
        except ValueError:
            raise ValueError(f"{path.name}: не найдена колонка {name!r}")

    article_idx = idx_of(name_header, "Артикул")
    sku_idx = idx_of(name_header, "SKU")
    name_idx = idx_of(name_header, "Название товара")

    sale_amount_idx = idx_of(header, "Реализовано на сумму, руб.")
    return_amount_idx = idx_of(header, "Возвращено на сумму, руб.")
    posting_idx = header.index("Номер") if "Номер" in header else None

    def first_between(name: str, start: int, end: int | None = None) -> int:
        stop = len(header) if end is None else end
        for i in range(start + 1, stop):
            if header[i] == name:
                return i
        raise ValueError(
            f"{path.name}: не найдена колонка {name!r} в ожидаемом блоке "
            f"(после индекса {start}, до {stop})"
        )

    sale_qty_idx = first_between("Кол-во", sale_amount_idx, return_amount_idx)
    sale_price_idx = first_between(
        "Цена реализации, руб.", sale_amount_idx, return_amount_idx
    )
    return_qty_idx = first_between("Кол-во", return_amount_idx)
    return_price_idx = first_between("Цена реализации, руб.", return_amount_idx)

    # Строки данных: начинаются с числового № п/п, заканчиваются итоговой строкой.
    started = False
    for r in rows[header_idx + 1 :]:
        if not r:
            continue
        first = r[0] if len(r) > 0 else None
        is_numbered = isinstance(first, (int, float)) or (
            isinstance(first, str) and first.strip().isdigit()
        )
        if is_numbered:
            started = True
            def cell(idx: int) -> Any:
                return r[idx] if idx < len(r) else None

            article = clean_text(cell(article_idx))
            sku = norm_id(cell(sku_idx))
            if not article or not sku:
                continue
            sale_qty = to_num(cell(sale_qty_idx)) or 0.0
            sale_price = to_num(cell(sale_price_idx))
            sale_amount = to_num(cell(sale_amount_idx)) or 0.0
            return_qty = to_num(cell(return_qty_idx)) or 0.0
            return_price = to_num(cell(return_price_idx))
            return_amount = to_num(cell(return_amount_idx)) or 0.0
            rep.rows.append(
                SaleRow(
                    article=article,
                    sku=sku,
                    name=clean_text(cell(name_idx)),
                    sale_qty=sale_qty,
                    sale_price=sale_price,
                    sale_amount=sale_amount,
                    return_qty=return_qty,
                    return_price=return_price,
                    return_amount=return_amount,
                    posting_number=clean_text(cell(posting_idx)) if posting_idx is not None else "",
                )
            )
        else:
            text = " ".join(clean_text(x) for x in r if x is not None)
            if started and (
                "Итого" in text or "Всего" in text or "М.П." in text
            ):
                break

    if not rep.rows:
        raise ValueError(f"{path.name}: не найдено строк с продажами")

    return rep


def find_accruals_file(accruals_dir: Path, month: str) -> Path | None:
    """Ищет месячный «Отчет по начислениям» (accruals_YYYY-MM.xlsx)."""
    exact = accruals_dir / f"accruals_{month}.xlsx"
    if exact.exists():
        return exact
    if not accruals_dir.is_dir():
        return None
    candidates = sorted(accruals_dir.glob(f"*{month}*.xlsx"))
    return candidates[0] if candidates else None


def read_accruals_month(path: Path) -> dict[str, Any]:
    """Из «Отчета по начислениям» достаёт строки «Сумма реализации».

    «Предельная цена» — цена продавца на единицу товара. Возвращает список
    строк; повторение цены по количеству и сопоставление с реализацией
    выполняет вызывающий код. Возвраты («Возврат суммы реализации»)
    не входят — как и в ценах реализации.
    """
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb["Начисления"] if "Начисления" in wb.sheetnames else wb.worksheets[0]
        header: list[str] | None = None
        header_row = 0
        for i, row in enumerate(ws.iter_rows(values_only=True), 1):
            cells = [clean_text(c) for c in row]
            if "Тип начисления" in cells and "Предельная цена" in cells:
                header = cells
                header_row = i
                break
            if i > 20:
                break
        if not header:
            raise ValueError(
                f"{path.name}: не найдена шапка «Тип начисления» / «Предельная цена»"
            )
        idx = {name: i for i, name in enumerate(header) if name}
        required = (
            "ID начисления",
            "Тип начисления",
            "Предельная цена",
            "SKU",
            "Артикул",
            "Название товара",
            "Количество",
            "Сумма итого, руб.",
        )
        missing = [name for name in required if name not in idx]
        if missing:
            raise ValueError(f"{path.name}: нет колонок {missing}")

        sale_rows: list[dict[str, Any]] = []
        meta: dict[str, dict[str, str]] = {}
        sale_qty = 0.0
        buyer_total = 0.0

        def cell(row, name: str):
            i = idx[name]
            return row[i] if i < len(row) else None

        for row in ws.iter_rows(min_row=header_row + 1, values_only=True):
            if not row:
                continue
            if clean_text(cell(row, "Тип начисления")) != "Сумма реализации":
                continue
            sku = norm_id(cell(row, "SKU"))
            if not sku:
                continue
            qty = to_num(cell(row, "Количество")) or 0.0
            price = to_num(cell(row, "Предельная цена")) or 0.0
            if qty <= 0 or price <= 0:
                continue
            row_buyer = to_num(cell(row, "Сумма итого, руб.")) or 0.0
            sale_rows.append(
                {
                    "posting": clean_text(cell(row, "ID начисления")),
                    "sku": sku,
                    "article": clean_text(cell(row, "Артикул")),
                    "name": clean_text(cell(row, "Название товара")),
                    "qty": qty,
                    "price": price,
                    "buyer_total": row_buyer,
                }
            )
            sale_qty += qty
            buyer_total += row_buyer
            if sku not in meta:
                meta[sku] = {
                    "article": clean_text(cell(row, "Артикул")),
                    "name": clean_text(cell(row, "Название товара")),
                }
        return {
            "rows": sale_rows,
            "meta": meta,
            "sale_qty": sale_qty,
            "buyer_total": buyer_total,
        }
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# Данные
# ---------------------------------------------------------------------------


@dataclass
class SkuInfo:
    articles: Counter = field(default_factory=Counter)
    names: dict[str, str] = field(default_factory=dict)  # month -> name
    promo_names: dict[str, str] = field(default_factory=dict)


EMPTY_STATS = {
    "prices": [],
    "qty": 0.0,
    "gross": 0.0,
    "returns": 0.0,
    "sale_rows": 0,
}


def read_months_json(path: Path) -> dict[str, Any]:
    """Читает JSON с ключом months (промо, юнит-экономика)."""
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if "months" not in data or not isinstance(data["months"], dict):
        raise ValueError(f"{path}: ожидается объект с ключом 'months'")
    return data


def normalize_promo_month(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Агрегирует строки промо по SKU (на случай дублей)."""
    out: dict[str, dict[str, Any]] = {}
    for r in raw.get("rows", []):
        sku = norm_id(r.get("sku"))
        if not sku:
            continue
        cur = out.setdefault(
            sku,
            {
                "sku": sku,
                "name": clean_text(r.get("name")),
                "expenses": 0.0,
                "clicks": 0.0,
                "views": 0.0,
                "orders": 0.0,
                "sales": 0.0,
            },
        )
        if not cur["name"] and r.get("name"):
            cur["name"] = clean_text(r.get("name"))
        for key in ("expenses", "clicks", "views", "orders", "sales"):
            cur[key] += to_num(r.get(key)) or 0.0
    return out


def normalize_unit_economics_month(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Агрегирует строки юнит-экономики по SKU (на случай дублей).

    total_sales_amount — «Продажи» Ozon (выручка по предельной цене с учётом
    бонусов/соинвестирования). Именно она используется в методике Ozon для ДРР.
    """
    out: dict[str, dict[str, Any]] = {}
    for r in raw.get("items", []):
        sku = norm_id(r.get("sku"))
        if not sku:
            continue
        cur = out.setdefault(
            sku,
            {
                "sku": sku,
                "article": clean_text(r.get("article")),
                "name": clean_text(r.get("name")),
                "revenue": 0.0,
                "bonus": 0.0,
                "coinvestment": 0.0,
                "total_sales_amount": 0.0,
                "delivered_qty": 0.0,
                "orders_qty": 0.0,
                "pay_per_click": 0.0,
                "item_profit": 0.0,
            },
        )
        if not cur["article"] and r.get("article"):
            cur["article"] = clean_text(r.get("article"))
        if not cur["name"] and r.get("name"):
            cur["name"] = clean_text(r.get("name"))
        for key in (
            "revenue",
            "bonus",
            "coinvestment",
            "total_sales_amount",
            "delivered_qty",
            "orders_qty",
            "pay_per_click",
            "item_profit",
        ):
            cur[key] += to_num(r.get(key)) or 0.0
    return out


def promo_used(row: dict[str, Any] | None) -> bool:
    """Товар присутствует в отчёте «Оплата за клик» с ненулевой активностью.

    Учитываем показы, клики, расход, заказы и продажи: Ozon иногда отдаёт
    строку только с атрибутированными продажами без кликов и расхода.
    """
    if not row:
        return False
    return any(
        (row.get(key) or 0) > 0
        for key in ("expenses", "clicks", "views", "orders", "sales")
    )


# ---------------------------------------------------------------------------
# Оформление XLSX
# ---------------------------------------------------------------------------

FILL_TITLE = PatternFill("solid", fgColor="1F4E78")
FILL_ID = PatternFill("solid", fgColor="1F4E78")
FILL_PRICE = PatternFill("solid", fgColor="1F6F6B")
FILL_BUYER = PatternFill("solid", fgColor="2F5597")
FILL_SELLER = PatternFill("solid", fgColor="548235")
FILL_PROMO = PatternFill("solid", fgColor="7F6000")
FILL_REVENUE = PatternFill("solid", fgColor="375623")
FILL_TOTAL = PatternFill("solid", fgColor="DDEBF7")
FILL_YES = PatternFill("solid", fgColor="C6EFCE")
FONT_TITLE = Font(bold=True, size=14, color="FFFFFF")
FONT_HEADER = Font(bold=True, size=10, color="FFFFFF")
FONT_NOTE = Font(italic=True, size=9, color="404040")
FONT_TOTAL = Font(bold=True, size=10)
FONT_YES = Font(bold=True, color="006100")
FONT_NORMAL = Font(size=10)
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
TOTAL_BORDER = Border(
    left=THIN, right=THIN, top=Side(style="double", color="808080"), bottom=THIN
)

HEADER_ROW = 5
GROUP_HEADER_ROW = HEADER_ROW - 1
DATA_START_ROW = HEADER_ROW + 1

# (ключ, заголовок, ширина, формат, тип)
COMMON_COLS = [
    ("article", "Артикул", 14, None, "id"),
    ("name", "Название товара", 60, None, "id"),
    ("sku", "SKU", 14, None, "id"),
]
QTY_COL = [
    ("qty", "Продано, шт", 11, "#,##0", "price"),
]
BUYER_PRICE_COLS = [
    ("p25", "25-й процентиль цены реализации (покупатель), ₽", 18, "#,##0.00", "buyer"),
    ("median", "Медиана цены реализации (покупатель), ₽", 18, "#,##0.00", "buyer"),
    ("p75", "75-й процентиль цены реализации (покупатель), ₽", 18, "#,##0.00", "buyer"),
    ("iqr", "IQR цены реализации (P75−P25), ₽", 18, "#,##0.00", "buyer"),
    ("p90", "90-й процентиль цены реализации (покупатель), ₽", 18, "#,##0.00", "buyer"),
]
SELLER_PRICE_COLS = [
    ("seller_p25", "25-й процентиль предельной цены (продавец), ₽", 18, "#,##0.00", "seller"),
    ("seller_median", "Медиана предельной цены (продавец), ₽", 18, "#,##0.00", "seller"),
    ("seller_p75", "75-й процентиль предельной цены (продавец), ₽", 18, "#,##0.00", "seller"),
    ("seller_iqr", "IQR предельной цены (P75−P25), ₽", 18, "#,##0.00", "seller"),
    ("seller_p90", "90-й процентиль предельной цены (продавец), ₽", 18, "#,##0.00", "seller"),
]
COINVEST_COL = [
    ("co_invest_median", "Соинвест по медиане", 14, "0.00%", "price"),
]
GROUP_HEADERS = [
    ("Цена реализации (покупатель)", "p25", "p90", "buyer"),
    ("Предельная цена (продавец)", "seller_p25", "seller_p90", "seller"),
]
MONTH_PROMO_COLS = [
    ("promo_used", "Оплата за клик использовалась", 18, None, "promo"),
    ("ad_expenses", "Расход на оплату за клик, ₽", 16, "#,##0.00", "promo"),
    ("clicks", "Клики, шт", 11, "#,##0", "promo"),
    ("views", "Показы, шт", 11, "#,##0", "promo"),
    ("promo_sales", "Продажи в продвижении, ₽", 16, "#,##0.00", "promo"),
]
YEAR_PROMO_COLS = [
    ("promo_used", "Оплата за клик использовалась за 12 мес", 20, None, "promo"),
    ("months_used", "Месяцев с «Оплатой за клик»", 13, "#,##0", "promo"),
    ("ad_expenses", "Расход на оплату за клик за 12 мес, ₽", 17, "#,##0.00", "promo"),
    ("clicks", "Клики, шт", 11, "#,##0", "promo"),
    ("views", "Показы, шт", 11, "#,##0", "promo"),
    ("promo_sales", "Продажи в продвижении за 12 мес, ₽", 17, "#,##0.00", "promo"),
]
REVENUE_COLS = [
    ("ozon_revenue", "Выручка Ozon (по предельной цене), ₽", 18, "#,##0.00", "revenue"),
    ("net_revenue", "Выручка нетто (реализация − возвраты), ₽", 18, "#,##0.00", "revenue"),
    ("drr", "ДРР (общий), % (расход / выручка Ozon)", 20, "0.00%", "revenue"),
    ("drr_promo", "ДРР в продвижении, % (расход / продажи в продвижении)", 22, "0.00%", "revenue"),
]

MONTH_COLS = (
    COMMON_COLS
    + QTY_COL
    + BUYER_PRICE_COLS
    + SELLER_PRICE_COLS
    + COINVEST_COL
    + MONTH_PROMO_COLS
    + REVENUE_COLS
)
YEAR_QTY_COL = [
    ("qty", "Продано за 12 мес, шт", 12, "#,##0", "price"),
]
YEAR_COLS = COMMON_COLS + YEAR_QTY_COL + BUYER_PRICE_COLS + SELLER_PRICE_COLS + COINVEST_COL + YEAR_PROMO_COLS + [
    ("ozon_revenue", "Выручка Ozon за 12 мес (по предельной цене), ₽", 20, "#,##0.00", "revenue"),
    ("net_revenue", "Выручка нетто за 12 мес, ₽", 17, "#,##0.00", "revenue"),
    ("drr", "ДРР за 12 мес (общий), %", 18, "0.00%", "revenue"),
    ("drr_promo", "ДРР в продвижении за 12 мес, %", 20, "0.00%", "revenue"),
]

SUM_KEYS = {
    "qty",
    "ad_expenses",
    "clicks",
    "views",
    "promo_sales",
    "net_revenue",
    "ozon_revenue",
}


def header_fill(kind: str) -> PatternFill:
    if kind == "price":
        return FILL_PRICE
    if kind == "buyer":
        return FILL_BUYER
    if kind == "seller":
        return FILL_SELLER
    if kind == "promo":
        return FILL_PROMO
    if kind == "revenue":
        return FILL_REVENUE
    return FILL_ID


def write_sheet(
    ws,
    *,
    title: str,
    notes: list[str],
    columns: list[tuple[str, str, int, str | None, str]],
    rows: list[dict[str, Any]],
    totals: dict[str, Any],
    total_label: str,
    year_sheet: bool,
) -> None:
    ncols = len(columns)
    last_col = get_column_letter(ncols)
    if len(notes) > GROUP_HEADER_ROW - 2:
        raise ValueError(
            "Слишком много строк пояснений: они перекроют общий заголовок блоков"
        )

    # Заголовок
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
    c = ws.cell(row=1, column=1, value=title)
    c.font = FONT_TITLE
    c.fill = FILL_TITLE
    c.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 26

    # Пояснения
    for i, note in enumerate(notes, start=2):
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=ncols)
        c = ws.cell(row=i, column=1, value=note)
        c.font = FONT_NOTE
        c.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        ws.row_dimensions[i].height = 32 if i == 2 else 64

    # Общие заголовки над блоками покупателя и продавца
    key_to_col = {key: i for i, (key, *_rest) in enumerate(columns, start=1)}
    for label, start_key, end_key, kind in GROUP_HEADERS:
        if start_key not in key_to_col or end_key not in key_to_col:
            continue
        start_col = key_to_col[start_key]
        end_col = key_to_col[end_key]
        if end_col < start_col:
            start_col, end_col = end_col, start_col
        for col_idx in range(start_col, end_col + 1):
            cell = ws.cell(row=GROUP_HEADER_ROW, column=col_idx)
            cell.border = BORDER
            cell.fill = header_fill(kind)
            cell.font = FONT_HEADER
        ws.merge_cells(
            start_row=GROUP_HEADER_ROW,
            start_column=start_col,
            end_row=GROUP_HEADER_ROW,
            end_column=end_col,
        )
        cell = ws.cell(row=GROUP_HEADER_ROW, column=start_col, value=label)
        cell.font = FONT_HEADER
        cell.fill = header_fill(kind)
        cell.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True
        )
    ws.row_dimensions[GROUP_HEADER_ROW].height = 22

    # Шапка таблицы
    for col_idx, (_, header, width, _, kind) in enumerate(columns, start=1):
        cell = ws.cell(row=HEADER_ROW, column=col_idx, value=header)
        cell.font = FONT_HEADER
        cell.fill = header_fill(kind)
        cell.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True
        )
        cell.border = BORDER
        ws.column_dimensions[get_column_letter(col_idx)].width = width
    ws.row_dimensions[HEADER_ROW].height = 55

    # Данные
    r = DATA_START_ROW
    for row in rows:
        for col_idx, (key, _, _, num_fmt, _) in enumerate(columns, start=1):
            value = row.get(key)
            cell = ws.cell(row=r, column=col_idx, value=value)
            cell.border = BORDER
            cell.font = FONT_NORMAL
            if num_fmt:
                cell.number_format = num_fmt
            if key == "promo_used":
                cell.alignment = Alignment(horizontal="center", vertical="center")
                if value == "Да":
                    cell.fill = FILL_YES
                    cell.font = FONT_YES
            elif key == "name":
                cell.alignment = Alignment(
                    horizontal="left", vertical="center", wrap_text=True
                )
            elif isinstance(value, (int, float)):
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[r].height = 30
        r += 1

    last_data_row = r - 1

    # Итоговая строка
    total_row = r
    for col_idx, (key, _, _, num_fmt, _) in enumerate(columns, start=1):
        value: Any = None
        if col_idx == 1:
            value = total_label
        elif key in SUM_KEYS:
            value = totals.get(key)
        elif key in ("drr", "drr_promo"):
            value = totals.get(key)
        cell = ws.cell(row=total_row, column=col_idx, value=value)
        cell.font = FONT_TOTAL
        cell.fill = FILL_TOTAL
        cell.border = TOTAL_BORDER
        if num_fmt:
            cell.number_format = num_fmt
        if isinstance(value, (int, float)):
            cell.alignment = Alignment(horizontal="right", vertical="center")
        else:
            cell.alignment = Alignment(horizontal="left", vertical="center")

    # Фильтр и закрепление
    if last_data_row >= DATA_START_ROW:
        ws.auto_filter.ref = (
            f"A{HEADER_ROW}:{last_col}{last_data_row}"
        )
    ws.freeze_panes = f"D{DATA_START_ROW}"
    ws.sheet_view.showGridLines = False


# ---------------------------------------------------------------------------
# Основная логика
# ---------------------------------------------------------------------------


def build_rows(
    *,
    months: list[str],
    month_sales: dict[str, dict[str, dict[str, Any]]],
    month_present: dict[str, set[str]],
    promo_by_month: dict[str, dict[str, dict[str, Any]]],
    unit_econ_by_month: dict[str, dict[str, dict[str, Any]]],
    seller_prices_by_month: dict[str, dict[str, list[float]]],
    sku_info: dict[str, SkuInfo],
    year: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if year:
        skus = set()
        for m in months:
            skus |= month_present[m]
            skus |= set(promo_by_month.get(m, {}).keys())
            skus |= set(unit_econ_by_month.get(m, {}).keys())
            skus |= set(seller_prices_by_month.get(m, {}).keys())
        # только SKU, у которых была активность (продажи/возвраты/промо/выручка Ozon)
        active = set()
        for m in months:
            for sku, st in month_sales.get(m, {}).items():
                if st["qty"] > 0 or st["returns"] > 0 or promo_used(promo_by_month.get(m, {}).get(sku)):
                    active.add(sku)
            for sku, pr in promo_by_month.get(m, {}).items():
                if promo_used(pr):
                    active.add(sku)
            for sku, ue in unit_econ_by_month.get(m, {}).items():
                if (ue.get("total_sales_amount") or 0) > 0 or (ue.get("delivered_qty") or 0) > 0:
                    active.add(sku)
            for sku, prices in seller_prices_by_month.get(m, {}).items():
                if prices:
                    active.add(sku)
        skus = active
    else:
        m = months[0]
        skus = set()
        for sku, st in month_sales.get(m, {}).items():
            if st["qty"] > 0 or st["returns"] > 0 or promo_used(promo_by_month.get(m, {}).get(sku)):
                skus.add(sku)
        for sku, pr in promo_by_month.get(m, {}).items():
            if promo_used(pr):
                skus.add(sku)
        for sku, ue in unit_econ_by_month.get(m, {}).items():
            if (ue.get("total_sales_amount") or 0) > 0 or (ue.get("delivered_qty") or 0) > 0:
                skus.add(sku)
        for sku, prices in seller_prices_by_month.get(m, {}).items():
            if prices:
                skus.add(sku)

    result: list[dict[str, Any]] = []
    for sku in skus:
        info = sku_info.get(sku, SkuInfo())
        article = info.articles.most_common(1)[0][0] if info.articles else ""
        # Название: самое свежее из отчётов, иначе из промо или юнит-экономики
        name = ""
        if info.names:
            name = info.names[max(info.names)]
        if not name and info.promo_names:
            name = info.promo_names[max(info.promo_names)]
        if not name:
            for m in months:
                ue = unit_econ_by_month.get(m, {}).get(sku)
                if ue and ue.get("name"):
                    name = ue["name"]
                    break
        if not name:
            for m in months:
                pr = promo_by_month.get(m, {}).get(sku)
                if pr and pr.get("name"):
                    name = pr["name"]
                    break

        prices: list[float] = []
        seller_prices: list[float] = []
        qty = gross = returns = 0.0
        ad_exp = clicks = views = promo_sales = 0.0
        ozon_revenue = ozon_delivered = 0.0
        months_used = 0
        for m in months:
            st = month_sales.get(m, {}).get(sku)
            if st:
                prices.extend(st["prices"])
                qty += st["qty"]
                gross += st["gross"]
                returns += st["returns"]
            seller_prices.extend(seller_prices_by_month.get(m, {}).get(sku, []))
            pr = promo_by_month.get(m, {}).get(sku)
            if pr:
                ad_exp += pr["expenses"]
                clicks += pr["clicks"]
                views += pr["views"]
                promo_sales += pr["sales"]
                if promo_used(pr):
                    months_used += 1
            ue = unit_econ_by_month.get(m, {}).get(sku)
            if ue:
                ozon_revenue += ue.get("total_sales_amount") or 0.0
                ozon_delivered += ue.get("delivered_qty") or 0.0

        net = gross - returns
        metrics = price_metrics(prices)
        seller_metrics = price_metrics(seller_prices)
        seller_metrics = {
            f"seller_{key}": value for key, value in seller_metrics.items()
        }
        buyer_median = metrics.get("median")
        seller_median = seller_metrics.get("seller_median")
        co_invest_median = None
        if buyer_median is not None and seller_median not in (None, 0):
            co_invest_median = round(buyer_median / seller_median, 4)
        result.append(
            {
                "article": article,
                "name": name,
                "sku": sku,
                "qty": int(round(qty)) if abs(qty - round(qty)) < 1e-6 else qty,
                **metrics,
                **seller_metrics,
                "co_invest_median": co_invest_median,
                "promo_used": "Да" if months_used > 0 else "Нет",
                "months_used": months_used,
                "ad_expenses": round(ad_exp, 2),
                "clicks": int(round(clicks)) if abs(clicks - round(clicks)) < 1e-6 else round(clicks, 2),
                "views": int(round(views)) if abs(views - round(views)) < 1e-6 else round(views, 2),
                "promo_sales": round(promo_sales, 2),
                "ozon_revenue": round(ozon_revenue, 2),
                "ozon_delivered_qty": int(round(ozon_delivered)) if abs(ozon_delivered - round(ozon_delivered)) < 1e-6 else ozon_delivered,
                "net_revenue": round(net, 2),
                "drr": safe_ratio(ad_exp, ozon_revenue),
                "drr_promo": safe_ratio(ad_exp, promo_sales),
            }
        )

    result.sort(key=lambda x: (-(x["qty"] or 0), x["article"] or "", x["sku"]))

    totals = {
        "qty": sum((x["qty"] or 0) for x in result),
        "ad_expenses": round(sum(x["ad_expenses"] for x in result), 2),
        "clicks": sum(x["clicks"] for x in result),
        "views": sum(x["views"] for x in result),
        "promo_sales": round(sum(x["promo_sales"] for x in result), 2),
        "ozon_revenue": round(sum(x["ozon_revenue"] for x in result), 2),
        "net_revenue": round(sum(x["net_revenue"] for x in result), 2),
        "ozon_delivered_qty": sum(x["ozon_delivered_qty"] for x in result),
    }
    totals["drr"] = safe_ratio(totals["ad_expenses"], totals["ozon_revenue"])
    totals["drr_promo"] = safe_ratio(totals["ad_expenses"], totals["promo_sales"])
    if isinstance(totals["qty"], float) and totals["qty"].is_integer():
        totals["qty"] = int(totals["qty"])
    if isinstance(totals["clicks"], float) and totals["clicks"].is_integer():
        totals["clicks"] = int(totals["clicks"])
    if isinstance(totals["views"], float) and totals["views"].is_integer():
        totals["views"] = int(totals["views"])
    if isinstance(totals["ozon_delivered_qty"], float) and totals["ozon_delivered_qty"].is_integer():
        totals["ozon_delivered_qty"] = int(totals["ozon_delivered_qty"])
    return result, totals


MEMO_ROWS = [
    (
        "1",
        "Медианная цена (50-й процентиль)",
        "Показывает реальную «середину» рынка — ровно половина товаров "
        "продается дороже этой отметки, а половина дешевле. Это лучший "
        "ориентир базовой справедливой цены.",
        "Ориентир базовой справедливой цены.",
    ),
    (
        "2",
        "25-й и 75-й процентили (межквартильный размах)",
        "Определяют «коридор» основной массы сделок (50% всех покупок).",
        "Коридор основной массы сделок.",
    ),
    (
        "2.1",
        "25-й процентиль",
        "Цена быстрого выкупа (порог, ниже которого товар уходит мгновенно).",
        "Цена быстрого выкупа.",
    ),
    (
        "2.2",
        "75-й процентиль",
        "Верхняя граница комфортной цены для платежеспособного сегмента.",
        "Верхняя граница комфортной цены.",
    ),
    (
        "3",
        "90-й процентиль",
        "Показывает потолок цены, по которой все еще возможны единичные "
        "продажи, но скорость падает до минимума.",
        "Потолок для единичных продаж.",
    ),
]

MEMO_HOW = [
    "• Цена реализации (покупатель) — «Цена реализации, руб.» из блока "
    "«Реализовано» отчёта о реализации. Это фактические цены продажи "
    "покупателям после скидок.",
    "• Предельная цена (продавец) — колонка «Предельная цена» из месячного "
    "«Отчета по начислениям», строки «Сумма реализации». Это цена продавца "
    "на единицу товара, а не сумма, которую платит покупатель.",
    "• Процентили рассчитаны отдельно по обеим базам: сначала по цене "
    "реализации, затем по предельной цене. Внутри каждого блока порядок: "
    "25-й процентиль, медиана, 75-й процентиль, IQR, 90-й процентиль.",
    "• «Соинвест по медиане» = медиана цены реализации (покупатель) / медиана "
    "предельной цены (продавец). Отображается в процентах: 100% — цены "
    "совпадают, меньше 100% — покупатель платит меньше предельной цены.",
    "• Каждая цена учитывается столько раз, сколько единиц товара продано "
    "по ней (взвешивание по количеству). Возвраты в распределение не входят.",
    "• Процентили — линейная интерполяция (аналог numpy.percentile(..., "
    "method=\"linear\")). IQR = P75 − P25.",
    "• Годовой лист — по объединённой выборке всех месяцев, а не среднее "
    "месячных медиан.",
    "• Сумма предельных цен не равна выручке Ozon для ДРР (total_sales_amount "
    "из юнит-экономики): это разные показатели и разные источники.",
]

MEMO_PROMO = [
    "• «Оплата за клик» — инструмент Ozon с типом PROMOTION_TYPE_COST_PER_CLICK "
    "(включает «Оплата за клик: поиск» и «Оплата за клик: поиск и рекомендации»).",
    "• «Оплата за клик использовалась» = «Да», если товар есть в отчёте "
    "«Оплата за клик» за месяц с ненулевыми показателями (показы, клики, "
    "расход, заказы или продажи). Расход при этом может быть 0 ₽.",
    "• Выручка Ozon в этом отчёте — «Продажи» из юнит-экономики по предельной "
    "цене (включает бонусы и соинвестирование), а не цена, которую платит "
    "покупатель. Она может заметно отличаться от выручки нетто.",
    "• Процентили считаются в двух базах: по «Цене реализации» (покупатель) "
    "и по «Предельной цене» (продавец). Это разные величины.",
    "• ДРР (общий) = расход на «Оплату за клик» / выручка Ozon × 100%.",
    "• ДРР в продвижении = расход / продажи в продвижении × 100% (продажи "
    "в продвижении Ozon тоже считает по предельной цене).",
    "• Выручка нетто (реализация − возвраты) приведена справочно и в ДРР по "
    "методике Ozon не используется.",
    "• Пустые процентили — в месяце не было реализованных продаж; пустой ДРР — "
    "нет базы для расчёта (выручка Ozon или продажи в продвижении = 0).",
    "• В месячных листах могут быть артикулы с 0 продаж, если по ним была "
    "активность в «Оплате за клик»: это видно по отметке «Да» и расходу.",
]


def add_memo_sheet(wb, months: list[str]) -> None:
    """Лист-памятка: что означают 4 показателя и как они считаются."""
    ws = wb.create_sheet("Памятка")
    ws.sheet_view.showGridLines = False

    for col, width in (("A", 5), ("B", 38), ("C", 90), ("D", 36)):
        ws.column_dimensions[col].width = width

    # Заголовок
    ws.merge_cells("A1:D1")
    c = ws["A1"]
    c.value = "Памятка: что показывают 4 показателя"
    c.font = FONT_TITLE
    c.fill = FILL_TITLE
    c.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 28

    # Вводная строка
    ws.merge_cells("A2:D2")
    c = ws["A2"]
    c.value = (
        "Показатели рассчитаны в двух вариантах: по фактическим ценам реализации "
        "(покупатель, колонка «Цена реализации, руб.») и по предельной цене "
        "(продавец, колонка «Предельная цена» из месячного «Отчета по "
        "начислениям»), с учётом количества проданных единиц; возвраты "
        "в распределение не входят. "
        f"Период: {months[0]} — {months[-1]}."
    )
    c.font = FONT_NOTE
    c.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    ws.row_dimensions[2].height = 48

    # Шапка таблицы показателей
    headers = ["№", "Показатель", "Что показывает", "Практический ориентир"]
    for j, h in enumerate(headers, start=1):
        cell = ws.cell(row=4, column=j, value=h)
        cell.font = FONT_HEADER
        cell.fill = FILL_ID
        cell.border = BORDER
        cell.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True
        )
    ws.row_dimensions[4].height = 32

    # 4 показателя (5 строк с подпунктами 2.1 / 2.2)
    r = 5
    for num, name, desc, guide in MEMO_ROWS:
        for j, value in enumerate((num, name, desc, guide), start=1):
            cell = ws.cell(row=r, column=j, value=value)
            cell.border = BORDER
            cell.font = FONT_NORMAL
            if j == 1:
                cell.alignment = Alignment(horizontal="center", vertical="top")
            else:
                cell.alignment = Alignment(
                    horizontal="left", vertical="top", wrap_text=True
                )
        ws.cell(row=r, column=2).font = Font(bold=True, size=10)
        ws.row_dimensions[r].height = 58 if len(desc) > 100 else 40
        r += 1

    def add_section_header(row: int, text: str) -> None:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)
        cell = ws.cell(row=row, column=1, value=text)
        cell.font = FONT_HEADER
        cell.fill = FILL_PRICE
        cell.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[row].height = 24

    def add_bullet_rows(start_row: int, bullets: list[str]) -> int:
        row = start_row
        for text in bullets:
            ws.merge_cells(
                start_row=row, start_column=1, end_row=row, end_column=4
            )
            cell = ws.cell(row=row, column=1, value=text)
            cell.font = FONT_NORMAL
            cell.alignment = Alignment(
                horizontal="left", vertical="top", wrap_text=True
            )
            ws.row_dimensions[row].height = 45 if len(text) > 160 else 30
            row += 1
        return row

    r += 1  # пустая строка
    add_section_header(r, "Как считается")
    r += 1
    r = add_bullet_rows(r, MEMO_HOW)

    r += 1
    add_section_header(r, "Продвижение и ДРР")
    r += 1
    r = add_bullet_rows(r, MEMO_PROMO)

    r += 1
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=4)
    cell = ws.cell(
        row=r,
        column=1,
        value=(
            "Источники: «Позаказный отчет о реализации» за каждый месяц "
            "(или «Отчет о реализации товара»), «Отчет по начислениям» за каждый "
            "месяц (цены продавца), юнит-экономика (выручка Ozon для ДРР) и "
            "«Аналитика продвижения» Ozon → «Оплата за клик»."
        ),
    )
    cell.font = FONT_NOTE
    cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    ws.row_dimensions[r].height = 48


def main(argv: list[str] | None = None) -> int:
    default_start, default_end = default_period()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--start-month",
        default=default_start,
        help="Первый месяц периода в формате YYYY-MM (по умолчанию — 12 месяцев назад от прошлого месяца)",
    )
    ap.add_argument(
        "--end-month",
        default=default_end,
        help="Последний месяц периода в формате YYYY-MM (по умолчанию — предыдущий календарный месяц)",
    )
    ap.add_argument("--reports-dir", type=Path, default=DEFAULT_REPORTS_DIR)
    ap.add_argument(
        "--promo-json",
        type=Path,
        default=None,
        help="JSON с аналитикой «Оплата за клик» (по умолчанию — data/ozon_promo_ppc_<start>_<end>.json)",
    )
    ap.add_argument(
        "--unit-econ-json",
        type=Path,
        default=None,
        help="JSON с юнит-экономикой Ozon по SKU и месяцам (по умолчанию — data/ozon_unit_economics_<start>_<end>.json)",
    )
    ap.add_argument(
        "--accruals-dir",
        type=Path,
        default=None,
        help="Папка с месячными «Отчетами по начислениям» accruals_YYYY-MM.xlsx (по умолчанию — data/accruals)",
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Итоговый XLSX (по умолчанию — «Анализ цен Ozon <start>_<end>.xlsx»)",
    )
    ap.add_argument("--json-out", type=Path, default=None)
    args = ap.parse_args(argv)

    months = month_range(args.start_month, args.end_month)
    if args.promo_json is None:
        args.promo_json = PROMO_DIR / (
            f"ozon_promo_ppc_{months[0]}_{months[-1]}.json"
        )
    if args.unit_econ_json is None:
        args.unit_econ_json = PROMO_DIR / (
            f"ozon_unit_economics_{months[0]}_{months[-1]}.json"
        )
    if args.accruals_dir is None:
        args.accruals_dir = PROMO_DIR / "accruals"
    if args.out is None:
        args.out = OUTPUT_DIR / (
            f"Анализ цен Ozon {months[0]}_{months[-1]}.xlsx"
        )
    warnings: list[str] = []

    # ----- Цены -----
    month_sales: dict[str, dict[str, dict[str, Any]]] = {}
    month_present: dict[str, set[str]] = {}
    sku_info: dict[str, SkuInfo] = defaultdict(SkuInfo)
    report_meta: dict[str, Report] = {}

    for month in months:
        path = find_report_file(args.reports_dir, month)
        if path is None:
            raise SystemExit(
                f"Не найден отчёт о реализации за {month} в {args.reports_dir} "
                f"(ожидаются папки YYYY-MM или YYYY/MM)"
            )
        print(f"Читаю {month}: {path}")
        rep = read_report(path)
        report_meta[month] = rep

        y, m = parse_month(month)
        # Проверка периода отчёта
        if rep.period_start and rep.period_end:
            try:
                ps = datetime.strptime(rep.period_start, "%d.%m.%Y")
                pe = datetime.strptime(rep.period_end, "%d.%m.%Y")
                if (ps.year, ps.month) != (y, m) or (pe.year, pe.month) != (y, m):
                    warnings.append(
                        f"{month}: период отчёта {rep.period_start}–{rep.period_end} "
                        "не совпадает с папкой месяца"
                    )
            except ValueError:
                warnings.append(f"{month}: не удалось разобрать период отчёта")
        else:
            warnings.append(f"{month}: не найден период в шапке отчёта")

        stats: dict[str, dict[str, Any]] = {}
        present: set[str] = set()
        for row in rep.rows:
            sku = row.sku
            present.add(sku)
            info = sku_info[sku]
            if row.article:
                info.articles[row.article] += 1
            if row.name:
                info.names[month] = row.name
            st = stats.setdefault(
                sku,
                {
                    "prices": [],
                    "qty": 0.0,
                    "gross": 0.0,
                    "returns": 0.0,
                    "sale_rows": 0,
                },
            )
            st["qty"] += row.sale_qty
            st["gross"] += row.sale_amount
            st["returns"] += row.return_amount
            if row.sale_qty > 0:
                if row.sale_price is None:
                    warnings.append(
                        f"{month} / {row.article} ({sku}): продано {row.sale_qty} шт, "
                        "но не указана цена реализации — строка пропущена в распределении"
                    )
                    continue
                q = int(round(row.sale_qty))
                if abs(row.sale_qty - q) > 1e-6:
                    warnings.append(
                        f"{month} / {row.article} ({sku}): дробное количество "
                        f"{row.sale_qty} — округлено до {q} для распределения цен"
                    )
                if row.sale_price < 0:
                    warnings.append(
                        f"{month} / {row.article} ({sku}): отрицательная цена "
                        f"{row.sale_price}"
                    )
                if row.sale_amount and abs(row.sale_price * row.sale_qty - row.sale_amount) > 0.05:
                    warnings.append(
                        f"{month} / {row.article} ({sku}): цена {row.sale_price} × "
                        f"кол-во {row.sale_qty} ≠ сумма {row.sale_amount}"
                    )
                st["prices"].extend([row.sale_price] * q)
                st["sale_rows"] += 1

        month_sales[month] = stats
        month_present[month] = present

    # ----- Промо -----
    promo_by_month: dict[str, dict[str, dict[str, Any]]] = {}
    if not args.promo_json.exists():
        warnings.append(f"Не найден JSON промо: {args.promo_json}")
        promo_raw: dict[str, Any] = {"months": {}}
    else:
        promo_raw = read_months_json(args.promo_json)

    for month in months:
        raw_month = promo_raw.get("months", {}).get(month)
        if raw_month is None:
            warnings.append(f"{month}: нет данных промо в JSON")
            promo_by_month[month] = {}
            continue
        promo_by_month[month] = normalize_promo_month(raw_month)
        for sku, pr in promo_by_month[month].items():
            info = sku_info[sku]
            if pr.get("name"):
                info.promo_names[month] = pr["name"]

    # ----- Юнит-экономика (выручка Ozon по предельной цене) -----
    unit_econ_by_month: dict[str, dict[str, dict[str, Any]]] = {}
    if not args.unit_econ_json.exists():
        warnings.append(f"Не найден JSON юнит-экономики: {args.unit_econ_json}")
        ue_raw: dict[str, Any] = {"months": {}}
    else:
        ue_raw = read_months_json(args.unit_econ_json)
    for month in months:
        raw_month = ue_raw.get("months", {}).get(month)
        if raw_month is None:
            warnings.append(f"{month}: нет данных юнит-экономики в JSON")
            unit_econ_by_month[month] = {}
            continue
        unit_econ_by_month[month] = normalize_unit_economics_month(raw_month)
        for sku, ue in unit_econ_by_month[month].items():
            info = sku_info[sku]
            if ue.get("article"):
                info.articles[ue["article"]] += 1
            if ue.get("name"):
                info.names.setdefault(month, ue["name"])

    # ----- Предельная цена (цена продавца) из «Отчета по начислениям» -----
    seller_prices_by_month: dict[str, dict[str, list[float]]] = {}
    for month in months:
        accruals_path = find_accruals_file(args.accruals_dir, month)
        if accruals_path is None:
            warnings.append(
                f"{month}: не найден «Отчет по начислениям» в {args.accruals_dir} "
                f"(ожидается accruals_{month}.xlsx)"
            )
            seller_prices_by_month[month] = {}
            continue
        try:
            acc = read_accruals_month(accruals_path)
        except Exception as e:  # noqa: BLE001 - предупреждаем и продолжаем
            warnings.append(f"{month}: не удалось прочитать {accruals_path.name}: {e}")
            seller_prices_by_month[month] = {}
            continue

        rep = report_meta[month]
        has_postings = any(row.posting_number for row in rep.rows if row.sale_qty > 0)
        if has_postings:
            allowed = {
                (row.posting_number, row.sku)
                for row in rep.rows
                if row.sale_qty > 0 and row.posting_number
            }
            if any(row.sale_qty > 0 and not row.posting_number for row in rep.rows):
                warnings.append(
                    f"{month}: у части строк отчёта о реализации нет номера отправления — "
                    "сопоставление с «Отчетом по начислениям» может быть неполным"
                )
            sale_rows = acc["rows"]
            matched = [r for r in sale_rows if (r["posting"], r["sku"]) in allowed]
            unmatched = [r for r in sale_rows if (r["posting"], r["sku"]) not in allowed]
        else:
            allowed_skus = {row.sku for row in rep.rows if row.sale_qty > 0}
            sale_rows = acc["rows"]
            matched = [r for r in sale_rows if r["sku"] in allowed_skus]
            unmatched = [r for r in sale_rows if r["sku"] not in allowed_skus]
            warnings.append(
                f"{month}: в отчёте о реализации нет номеров отправлений — цены "
                "продавца сопоставлены только по SKU; проверь количество"
            )
        prices: dict[str, list[float]] = {}
        matched_buyer = 0.0
        for r in matched:
            q = int(round(r["qty"]))
            if abs(r["qty"] - q) > 1e-6:
                q = max(1, q)
            prices.setdefault(r["sku"], []).extend([r["price"]] * q)
            matched_buyer += r["buyer_total"]
        seller_prices_by_month[month] = prices

        for sku, meta in acc["meta"].items():
            info = sku_info[sku]
            if meta.get("article"):
                info.articles[meta["article"]] += 1
            if meta.get("name"):
                info.names.setdefault(month, meta["name"])

        if unmatched:
            example = unmatched[0]
            warnings.append(
                f"{month}: {len(unmatched)} строк(и) «Сумма реализации» из «Отчета "
                "по начислениям» нет в отчёте о реализации — исключены из "
                f"распределения (например, {example['posting']} / "
                f"{example['article'] or example['sku']})"
            )
        buyer_qty = sum(st["qty"] for st in month_sales.get(month, {}).values())
        buyer_gross = sum(st["gross"] for st in month_sales.get(month, {}).values())
        seller_qty = sum(len(v) for v in prices.values())
        if abs(buyer_qty - seller_qty) > 1e-6:
            warnings.append(
                f"{month}: количество по «Отчету по начислениям» ({seller_qty:g}) "
                f"не совпало с реализацией ({buyer_qty:g})"
            )
        if abs(buyer_gross - matched_buyer) > 0.05:
            warnings.append(
                f"{month}: сумма реализации по «Отчету по начислениям» "
                f"({matched_buyer:.2f}) не совпала с отчётом о реализации "
                f"({buyer_gross:.2f})"
            )
        for sku in set(prices) | set(month_sales.get(month, {})):
            a = month_sales.get(month, {}).get(sku, {}).get("qty", 0.0)
            b = len(prices.get(sku, []))
            if abs(a - b) > 1e-6:
                info = sku_info[sku]
                article = info.articles.most_common(1)[0][0] if info.articles else sku
                warnings.append(
                    f"{month} / {article} ({sku}): продано {a:g} шт, "
                    f"цен продавца {b} — распределение по предельной цене не совпадает"
                )

    # Проверка соответствия SKU → артикул
    for sku, info in sku_info.items():
        if len(info.articles) > 1:
            warnings.append(
                f"SKU {sku}: несколько артикулов {dict(info.articles)} — "
                f"беру самый частый {info.articles.most_common(1)[0][0]}"
            )
        if not info.articles:
            warnings.append(
                f"SKU {sku}: нет артикула в отчётах о реализации "
                "(возможно, товар только в промо-данных)"
            )

    # ----- Сборка книги -----
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    for month in months:
        y, m = parse_month(month)
        start, end = month_period(month)
        rep = report_meta[month]
        source = f"«{rep.path.name}»"
        if rep.report_no:
            source += f" (отчёт № {rep.report_no} от {rep.report_date})"
        title = f"Ozon. Цены продаж: покупатель и продавец — {month} ({start}–{end})"
        notes = [
            f"Цены покупателя: {source}, «Цена реализации, руб.» × количество. "
            "Цены продавца: месячный «Отчет по начислениям», строки «Сумма "
            "реализации», колонка «Предельная цена» × количество. В распределении — "
            "только реализованные продажи; возвраты не входят. Обе базы взвешены "
            "по количеству. Процентили — линейная интерполяция; P25/P75 — границы "
            "коридора 50% продаж, P90 — потолок. Блоки покупателя и продавца "
            "объединены общими заголовками.",
            "Продвижение: «Оплата за клик» (PROMOTION_TYPE_COST_PER_CLICK). "
            "«Да» — товар есть в отчёте «Оплата за клик» с ненулевыми показателями "
            "(показы, клики, расход, заказы или продажи); расход при этом может "
            "быть 0 ₽. Процентили рассчитаны по двум базам: цена реализации "
            "(покупатель) и предельная цена (продавец); внутри блока порядок: "
            "25-й процентиль, медиана, 75-й процентиль, IQR, 90-й процентиль. "
            "«Соинвест по медиане» = медиана покупателя / медиана продавца, "
            "в процентах. "
            "Для ДРР используется "
            "выручка Ozon: «Продажи» из юнит-экономики по предельной цене "
            "(с бонусами/соинвестированием), а не выручка нетто. ДРР (общий) = "
            "расход / выручка Ozon × 100%, ДРР в продвижении = расход / продажи "
            "в продвижении. Выручка нетто — справочно. Пусто — нет базы для "
            "расчёта; пусто в процентилях — не было реализованных продаж.",
        ]
        rows, totals = build_rows(
            months=[month],
            month_sales=month_sales,
            month_present=month_present,
            promo_by_month=promo_by_month,
            unit_econ_by_month=unit_econ_by_month,
            seller_prices_by_month=seller_prices_by_month,
            sku_info=sku_info,
            year=False,
        )
        ws = wb.create_sheet(month)
        write_sheet(
            ws,
            title=title,
            notes=notes,
            columns=MONTH_COLS,
            rows=rows,
            totals=totals,
            total_label="ИТОГО по листу",
            year_sheet=False,
        )
        print(f"  {month}: артикулов {len(rows)}, продано {totals['qty']} шт")

    # Годовой лист
    year_rows, year_totals = build_rows(
        months=months,
        month_sales=month_sales,
        month_present=month_present,
        promo_by_month=promo_by_month,
        unit_econ_by_month=unit_econ_by_month,
        seller_prices_by_month=seller_prices_by_month,
        sku_info=sku_info,
        year=True,
    )
    year_title = (
        f"Ozon. Цены продаж: покупатель и продавец за {len(months)} мес. "
        f"({months[0]} — {months[-1]})"
    )
    year_notes = [
        f"Период: {months[0]} — {months[-1]} ({len(months)} мес.). "
        "Цены покупателя: позаказные отчёты о реализации за каждый месяц. "
        "Цены продавца: месячные «Отчеты по начислениям», строки «Сумма "
        "реализации», колонка «Предельная цена». В распределении — все "
        "реализованные продажи за период; возвраты не входят; обе базы взвешены "
        "по количеству. Процентили — по объединённой выборке, а не как среднее "
        "месячных. Блоки покупателя и продавца объединены общими заголовками.",
        "Продвижение: «Оплата за клик» (PROMOTION_TYPE_COST_PER_CLICK). "
        "«Да» — был хотя бы один месяц, где товар есть в отчёте «Оплата за клик» "
        "с ненулевыми показателями (показы, клики, расход, заказы или продажи). "
        "Процентили — по двум базам: цена реализации (покупатель) и предельная "
        "цена (продавец); внутри блока порядок: 25-й процентиль, медиана, 75-й "
        "процентиль, IQR, 90-й процентиль. «Соинвест по медиане» = медиана "
        "покупателя / медиана продавца, в процентах. Для ДРР используется выручка Ozon по предельной цене "
        "из юнит-экономики («Продажи» с бонусами/соинвестированием), а не "
        "выручка нетто. ДРР (общий) = суммарный расход / суммарная выручка Ozon "
        "× 100%. ДРР в продвижении = суммарный расход / суммарные продажи "
        "в продвижении. Пусто — нет базы для расчёта.",
    ]
    sheet_name = (
        "За 12 месяцев"
        if len(months) == 12
        else f"За {len(months)} мес."
    )
    ws_year = wb.create_sheet(sheet_name)
    write_sheet(
        ws_year,
        title=year_title,
        notes=year_notes,
        columns=YEAR_COLS,
        rows=year_rows,
        totals=year_totals,
        total_label="ИТОГО за период",
        year_sheet=True,
    )

    # Лист-памятка с расшифровкой показателей (добавляется последним)
    add_memo_sheet(wb, months)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.out)

    print()
    print(f"Сохранено: {args.out}")
    print(f"Листов: {len(wb.sheetnames)} — {', '.join(wb.sheetnames)}")
    print(
        f"Артикулов в годовом листе: {len(year_rows)}; продано {year_totals['qty']} шт; "
        f"выручка Ozon {year_totals['ozon_revenue']:,.2f} ₽; "
        f"выручка нетто {year_totals['net_revenue']:,.2f} ₽; "
        f"расход на оплату за клик {year_totals['ad_expenses']:,.2f} ₽"
    )
    if year_totals["drr"] is not None:
        print(f"ДРР (общий, выручка Ozon): {year_totals['drr'] * 100:.2f}%")
    if year_totals["drr_promo"] is not None:
        print(f"ДРР в продвижении: {year_totals['drr_promo'] * 100:.2f}%")
    if warnings:
        print(f"\nПредупреждения ({len(warnings)}):")
        for w in warnings:
            print(" -", w)
    else:
        print("\nПредупреждений нет.")

    if args.json_out:
        payload = {
            "start_month": months[0],
            "end_month": months[-1],
            "months": months,
            "year": year_rows,
            "year_totals": year_totals,
            "monthly": {},
            "warnings": warnings,
        }
        # Для JSON-выгрузки повторяем расчёт по месяцам (для контроля)
        for month in months:
            rows, totals = build_rows(
                months=[month],
                month_sales=month_sales,
                month_present=month_present,
                promo_by_month=promo_by_month,
                unit_econ_by_month=unit_econ_by_month,
                seller_prices_by_month=seller_prices_by_month,
                sku_info=sku_info,
                year=False,
            )
            payload["monthly"][month] = {"rows": rows, "totals": totals}
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        with args.json_out.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print(f"JSON: {args.json_out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
