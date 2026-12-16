#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Локальный HTTP-приёмник файлов (использовался как попытка обойти диалог
скачивания Chrome). ВАЖНО: на seller.ozon.ru CSP запрещает connect-src на
localhost, поэтому этот способ там не срабатывает. Оставлен для других сайтов
и как пример.

Запуск:
  python ozon_upload_server.py --out-dir "Документы Ozon/2026-11" --port 8765

Из страницы:
  fetch('http://127.0.0.1:8765/upload?name=file.xlsx', {method:'POST', body: blob})
"""
import argparse
import json
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OUT_DIR = "."
PORT = 8765


class Handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_POST(self):
        try:
            q = urllib.parse.urlparse(self.path)
            params = urllib.parse.parse_qs(q.query)
            name = os.path.basename(params.get("name", ["upload.bin"])[0])
            length = int(self.headers.get("Content-Length", "0"))
            data = self.rfile.read(length)
            dest = os.path.join(OUT_DIR, name)
            os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
            with open(dest, "wb") as f:
                f.write(data)
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"saved": dest, "size": len(data)}).encode())
            print("SAVED", dest, len(data), flush=True)
        except Exception as e:  # noqa: BLE001
            self.send_response(500)
            self._cors()
            self.end_headers()
            self.wfile.write(str(e).encode())
            print("ERROR", e, flush=True)

    def log_message(self, fmt, *args):
        print(fmt % args, flush=True)


class Server(ThreadingHTTPServer):
    allow_reuse_address = True


def main() -> None:
    global OUT_DIR, PORT
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    OUT_DIR, PORT = args.out_dir, args.port
    print("listening", PORT, "->", OUT_DIR, flush=True)
    with Server(("127.0.0.1", PORT), Handler) as httpd:
        httpd.serve_forever()


if __name__ == "__main__":
    main()
