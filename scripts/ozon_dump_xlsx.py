#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Выгружает все листы xlsx в текстовый файл (UTF-8), по строке на строку листа.

Использование:
  python ozon_dump_xlsx.py <файл.xlsx> [папка-для-выгрузки]

Без папки выгружает рядом с xlsx в <имя>_dump.txt.
"""
import argparse
from pathlib import Path

import openpyxl


def dump(xlsx_path: Path, out_path: Path) -> None:
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as out:
        out.write(f"FILE {xlsx_path.name}\n")
        for ws in wb.worksheets:
            out.write(
                f"=== SHEET: {ws.title} rows={ws.max_row} cols={ws.max_column} ===\n"
            )
            for i, row in enumerate(ws.iter_rows(values_only=True), 1):
                vals = ["" if v is None else str(v).replace("\n", " ") for v in row]
                while vals and vals[-1] == "":
                    vals.pop()
                out.write(f"{i}: " + " | ".join(vals) + "\n")
    print(f"Листы: {wb.sheetnames}")
    print(f"Записано: {out_path}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("xlsx", type=Path)
    ap.add_argument("out_dir", type=Path, nargs="?")
    args = ap.parse_args()
    out_dir = args.out_dir or args.xlsx.parent
    dump(args.xlsx, out_dir / (args.xlsx.stem + "_dump.txt"))


if __name__ == "__main__":
    main()
