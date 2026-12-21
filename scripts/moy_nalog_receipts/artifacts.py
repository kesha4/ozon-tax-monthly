# -*- coding: utf-8 -*-
"""Сохранение печатной формы чека и её PNG-изображения.

Печатная форма «Моего налога» может прийти как PDF, HTML или готовый PNG.
Исходные байты сохраняются всегда (если не отключено конфигом), а
PNG получается через PyMuPDF/pdftoppm или Playwright/Chromium.
Если API вернул готовый PNG, он сохраняется сразу без рендерера.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import AppConfig


@dataclass
class ArtifactResult:
    raw_path: Path | None = None
    image_path: Path | None = None
    json_path: Path | None = None
    raw_format: str | None = None
    image_status: str = "pending"
    error_message: str | None = None

    @property
    def is_complete(self) -> bool:
        if self.raw_path is None and self.image_path is None:
            return False
        if self.image_path is not None:
            return True
        return self.raw_path is not None and self.image_status == "skipped"


def _safe_part(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return value or "receipt"


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def detect_print_format(data: bytes) -> str:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    sample = data[:8192].decode("utf-8", errors="ignore").lower()
    if "<html" in sample or "<!doctype html" in sample:
        return "html"
    return "bin"


class ArtifactManager:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.print_config = config.print

    def save(
        self,
        plan_id: str,
        receipt_id: str,
        receipt_uuid: str,
        *,
        json_bytes: bytes | None,
        print_bytes: bytes | None,
        renderers: dict[str, Callable[[Path, Path, int], None]] | None = None,
        target_dir: Path | None = None,
    ) -> ArtifactResult:
        result = ArtifactResult()
        plan_part = _safe_part(plan_id)
        receipt_part = _safe_part(receipt_id)
        uuid_part = _safe_part(receipt_uuid)
        base = f"{receipt_part}__{uuid_part}"
        target_dir = (
            Path(target_dir) if target_dir is not None else self.config.receipts_dir / plan_part
        )
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            result.error_message = f"Не удалось создать каталог чеков {target_dir}: {exc}"
            result.image_status = "pending"
            return result

        if json_bytes:
            result.json_path = target_dir / f"{base}.json"
            try:
                _write_atomic(result.json_path, json_bytes)
            except OSError as exc:
                result.json_path = None
                result.error_message = f"Не удалось сохранить JSON чека: {exc}"

        if not print_bytes:
            result.image_status = "pending"
            if not result.error_message:
                result.error_message = "Печатная форма чека не получена."
            return result

        result.raw_format = detect_print_format(print_bytes)
        suffix = {"pdf": ".pdf", "html": ".html", "png": ".png", "bin": ".bin"}[result.raw_format]
        raw_path = target_dir / f"{base}{suffix}"
        try:
            _write_atomic(raw_path, print_bytes)
            result.raw_path = raw_path
        except OSError as exc:
            result.image_status = "pending"
            result.error_message = f"Не удалось сохранить печатную форму: {exc}"
            return result

        if self.print_config.image_format == "none":
            result.image_status = "skipped"
            return result

        if result.raw_format == "png":
            # API может вернуть печатную форму сразу готовым PNG:
            # это одновременно исходная форма и изображение чека.
            result.image_path = raw_path
            result.image_status = "saved"
            return result

        if result.raw_format not in ("pdf", "html"):
            result.image_status = "failed"
            result.error_message = (
                result.error_message
                or "Неизвестный формат печатной формы; PNG не сформирован."
            )
            return result

        image_path = target_dir / f"{base}.png"
        renderers = renderers or {}
        renderer = renderers.get(result.raw_format)
        try:
            if renderer is not None:
                renderer(raw_path, image_path, self.print_config.dpi)
            elif result.raw_format == "pdf":
                self._render_pdf(
                    raw_path,
                    image_path,
                    self.print_config.dpi,
                    renderer=self.print_config.pdf_renderer,
                )
            else:
                self._render_html(
                    raw_path,
                    image_path,
                    renderer=self.print_config.html_renderer,
                )
            if not image_path.exists() or image_path.stat().st_size == 0:
                raise RuntimeError("рендерер не создал PNG-файл")
            result.image_path = image_path
            result.image_status = "saved"
        except Exception as exc:  # noqa: BLE001 - сохранение чека не должно падать из-за рендера
            result.image_status = "failed"
            message = str(exc) or exc.__class__.__name__
            result.error_message = result.error_message or f"Не удалось сформировать PNG: {message}"

        if not self.print_config.save_raw and result.image_path is not None:
            try:
                raw_path.unlink()
                result.raw_path = None
            except OSError:
                pass
        return result

    def _render_pdf(self, source: Path, target: Path, dpi: int, *, renderer: str = "pymupdf") -> None:
        fitz = None
        if renderer not in ("pdftoppm",):
            try:
                import pymupdf as fitz  # type: ignore[import-not-found]
            except ImportError:
                try:
                    import fitz  # type: ignore[import-not-found]
                except ImportError:
                    fitz = None
        if fitz is not None:
            doc = fitz.open(str(source))
            try:
                if doc.page_count < 1:
                    raise RuntimeError("PDF не содержит страниц")
                page = doc.load_page(0)
                pix = page.get_pixmap(dpi=dpi)
                pix.save(str(target))
            finally:
                doc.close()
            return

        pdftoppm = shutil.which("pdftoppm")
        if not pdftoppm:
            raise RuntimeError(
                "Не установлен PDF-рендерер: установите PyMuPDF или Poppler (pdftoppm)."
            )
        prefix = target.with_suffix("")
        completed = subprocess.run(
            [pdftoppm, "-png", "-r", str(dpi), "-singlefile", str(source), str(prefix)],
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"pdftoppm завершился с кодом {completed.returncode}: "
                f"{(completed.stderr or '').strip()}"
            )

    def _render_html(self, source: Path, target: Path, *, renderer: str = "playwright") -> None:
        if renderer not in ("playwright", "auto"):
            raise RuntimeError(f"Неподдерживаемый HTML-рендерер: {renderer!r}.")
        try:
            from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "Не установлен HTML-рендерер: установите playwright и выполните "
                "`playwright install chromium`."
            ) from exc
        with sync_playwright() as playwright:
            browser = None
            last_error: Exception | None = None
            for options in ({}, {"channel": "chrome"}):
                try:
                    browser = playwright.chromium.launch(headless=True, **options)
                    break
                except Exception as exc:  # noqa: BLE001 - пробуем системный Chrome
                    last_error = exc
            if browser is None:
                raise RuntimeError(
                    "Не удалось запустить Chromium. Установите браузер: "
                    "`python -m playwright install chromium`."
                ) from last_error
            try:
                page = browser.new_page(viewport={"width": 1200, "height": 1600})
                page.goto(source.as_uri(), wait_until="load")
                page.screenshot(path=str(target), full_page=True)
            finally:
                browser.close()
