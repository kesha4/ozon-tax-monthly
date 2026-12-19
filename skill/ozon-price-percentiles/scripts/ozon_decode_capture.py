#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Восстанавливает бинарный файл из пакета site_capture (dom.html).

Как пользоваться:
  1. В странице выполнить JS-сниппет, который кладёт base64 в <pre id="ozdump">.
  2. Вызвать site_capture с selector="#ozdump".
  3. Запустить:
       python ozon_decode_capture.py <путь/dom.html> <выходной_файл> [--id ozdump]

Работает для xlsx/pdf/любых бинарных файлов. Для .xlsx проверяет целостность zip.
"""
import argparse
import base64
import re
import sys
import zipfile
from pathlib import Path


def decode(dom_path: Path, out_path: Path, element_id: str = "ozdump") -> int:
    html = dom_path.read_text(encoding="utf-8")
    pattern = re.compile(
        r'<pre[^>]*id="' + re.escape(element_id) + r'"[^>]*>(.*?)</pre>', re.S
    )
    match = pattern.search(html)
    if not match:
        raise SystemExit(f"В {dom_path} не найден <pre id='{element_id}'>")
    b64 = re.sub(r"\s+", "", match.group(1))
    data = base64.b64decode(b64, validate=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(data)

    if out_path.suffix.lower() == ".xlsx":
        with zipfile.ZipFile(out_path) as z:
            bad = z.testzip()
            if bad:
                raise SystemExit(f"Повреждён xlsx, первая ошибка: {bad}")
            print(f"OK xlsx: {len(data)} байт, {len(z.namelist())} записей zip")
    elif out_path.suffix.lower() == ".pdf":
        if not data.startswith(b"%PDF"):
            raise SystemExit("Файл не начинается с %PDF")
        print(f"OK pdf: {len(data)} байт")
    else:
        print(f"OK: {len(data)} байт")
    print(f"Записано: {out_path}")
    return len(data)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dom_html", type=Path)
    ap.add_argument("out_file", type=Path)
    ap.add_argument("--id", default="ozdump", dest="element_id")
    args = ap.parse_args()
    decode(args.dom_html, args.out_file, args.element_id)


if __name__ == "__main__":
    main()
