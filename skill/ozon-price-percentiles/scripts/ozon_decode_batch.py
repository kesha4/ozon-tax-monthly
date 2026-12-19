#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Пакетная расшифровка нескольких файлов из одного site_capture.

В <pre id="ozdump"> кладётся несколько блоков:

@@@FILE:имя_файла.xlsx@@@
<base64>
@@@FILE:имя_файла2.pdf@@@
<base64>

Скрипт читает dom.html, режет по маркерам и сохраняет файлы в --out-dir.
Проверяет xlsx (zip) и pdf (%PDF).
"""
import argparse
import base64
import re
import zipfile
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dom_html", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--id", default="ozdump", dest="element_id")
    args = ap.parse_args()

    html = args.dom_html.read_text(encoding="utf-8")
    m = re.search(
        r'<pre[^>]*id="' + re.escape(args.element_id) + r'"[^>]*>(.*?)</pre>',
        html,
        re.S,
    )
    if not m:
        raise SystemExit(f"Не найден <pre id='{args.element_id}'>")
    text = m.group(1)
    # В HTML кавычки и амперсанды могут быть экранированы; base64 их не содержит,
    # а имена файлов — могут. Достаточно убрать &amp; и &#39; для имён.
    parts = re.split(r"@@@FILE:(.*?)@@@\s*", text)
    if len(parts) < 3:
        raise SystemExit("Не найдены маркеры @@@FILE:...@@@")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    # parts: [prefix, name1, body1, name2, body2, ...]
    for i in range(1, len(parts) - 1, 2):
        name = parts[i].strip().replace("&amp;", "&").replace("&#39;", "'")
        body = re.sub(r"\s+", "", parts[i + 1])
        if not name or not body:
            continue
        data = base64.b64decode(body, validate=True)
        dst = args.out_dir / Path(name).name
        dst.write_bytes(data)
        if dst.suffix.lower() == ".xlsx":
            with zipfile.ZipFile(dst) as z:
                z.testzip()
        elif dst.suffix.lower() == ".pdf" and not data.startswith(b"%PDF"):
            raise SystemExit(f"{name}: не PDF")
        print(f"OK {name}: {len(data)} байт")
        count += 1
    print(f"Готово: {count} файлов -> {args.out_dir}")


if __name__ == "__main__":
    main()
