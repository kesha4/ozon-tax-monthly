#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Извлекает текст из PDF (УПД-2/УКД-2 и т.п.) с помощью pypdf.

pypdf установлен локально в scripts/pydeps:
  python -m pip install --target scripts/pydeps pypdf

Использование:
  python ozon_extract_pdf_text.py <файл.pdf> [выходной.txt]

Без второго аргумента пишет <имя>_text.txt рядом с PDF.
"""
import argparse
import sys
from pathlib import Path

# локальная зависимость
HERE = Path(__file__).resolve().parent
PYDEPS = HERE / "pydeps"
if PYDEPS.exists() and str(PYDEPS) not in sys.path:
    sys.path.insert(0, str(PYDEPS))

from pypdf import PdfReader  # noqa: E402


def extract(pdf_path: Path, out_path: Path) -> None:
    reader = PdfReader(str(pdf_path))
    chunks = []
    for i, page in enumerate(reader.pages, 1):
        chunks.append(f"\n===== PAGE {i} =====\n")
        chunks.append(page.extract_text() or "")
    out_path.write_text("".join(chunks), encoding="utf-8")
    print(f"Страниц: {len(reader.pages)}")
    print(f"Записано: {out_path}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("out", type=Path, nargs="?")
    args = ap.parse_args()
    out = args.out or args.pdf.with_name(args.pdf.stem + "_text.txt")
    extract(args.pdf, out)


if __name__ == "__main__":
    main()
