# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.helpers import write_config

from moy_nalog_receipts.artifacts import ArtifactManager, detect_print_format


class ArtifactsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = write_config(Path(self.tmp.name))

    def test_detects_formats(self) -> None:
        self.assertEqual(detect_print_format(b"%PDF-1.4\n"), "pdf")
        self.assertEqual(detect_print_format(b"\x89PNG\r\n\x1a\nfake"), "png")
        self.assertEqual(detect_print_format(b"<!doctype html><html></html>"), "html")
        self.assertEqual(detect_print_format(b"some unknown bytes"), "bin")

    def test_saves_ready_png_without_renderer(self) -> None:
        manager = ArtifactManager(self.config)
        result = manager.save(
            "plan-1",
            "ul-1",
            "uuid-png",
            json_bytes=b'{"totalAmount":"1000.00"}',
            print_bytes=b"\x89PNG\r\n\x1a\nready",
        )
        self.assertTrue(result.is_complete)
        self.assertEqual(result.raw_format, "png")
        self.assertEqual(result.image_status, "saved")
        self.assertEqual(result.raw_path, result.image_path)
        self.assertTrue(result.image_path.exists())
        self.assertEqual(result.image_path.suffix, ".png")

    def test_saves_pdf_and_png_with_renderer(self) -> None:
        manager = ArtifactManager(self.config)

        def renderer(source: Path, target: Path, dpi: int) -> None:
            target.write_bytes(b"\x89PNG\r\n\x1a\nfake")

        result = manager.save(
            "plan-1",
            "ul-1",
            "uuid-1",
            json_bytes=b'{"totalAmount":"1000.00"}',
            print_bytes=b"%PDF-1.4 fake",
            renderers={"pdf": renderer},
        )
        self.assertTrue(result.is_complete)
        self.assertEqual(result.raw_format, "pdf")
        self.assertEqual(result.image_status, "saved")
        self.assertTrue(result.raw_path.exists())
        self.assertTrue(result.image_path.exists())
        self.assertTrue(result.json_path.exists())

    def test_saves_html_and_png_with_renderer(self) -> None:
        manager = ArtifactManager(self.config)

        def renderer(source: Path, target: Path, dpi: int) -> None:
            target.write_bytes(b"\x89PNG\r\n\x1a\nfake")

        result = manager.save(
            "plan-1",
            "fl-1",
            "uuid-2",
            json_bytes=None,
            print_bytes=b"<html><body>receipt</body></html>",
            renderers={"html": renderer},
        )
        self.assertTrue(result.is_complete)
        self.assertEqual(result.raw_format, "html")
        self.assertEqual(result.image_status, "saved")

    def test_missing_print_is_pending(self) -> None:
        manager = ArtifactManager(self.config)
        result = manager.save(
            "plan-1",
            "ul-1",
            "uuid-1",
            json_bytes=b"{}",
            print_bytes=None,
        )
        self.assertFalse(result.is_complete)
        self.assertEqual(result.image_status, "pending")
        self.assertIn("Печатная форма", result.error_message)

    def test_renderer_failure_keeps_raw_and_marks_pending(self) -> None:
        manager = ArtifactManager(self.config)

        def renderer(source: Path, target: Path, dpi: int) -> None:
            raise RuntimeError("нет рендерера")

        result = manager.save(
            "plan-1",
            "ul-1",
            "uuid-1",
            json_bytes=b"{}",
            print_bytes=b"%PDF-1.4 fake",
            renderers={"pdf": renderer},
        )
        self.assertFalse(result.is_complete)
        self.assertEqual(result.image_status, "failed")
        self.assertTrue(result.raw_path.exists())
        self.assertIsNone(result.image_path)

    def test_can_skip_image(self) -> None:
        config = write_config(Path(self.tmp.name) / "no-image", image_format="none")
        config.ensure_runtime_dirs()
        manager = ArtifactManager(config)
        result = manager.save(
            "plan-1",
            "ul-1",
            "uuid-1",
            json_bytes=b"{}",
            print_bytes=b"%PDF-1.4 fake",
        )
        self.assertTrue(result.is_complete)
        self.assertEqual(result.image_status, "skipped")
        self.assertIsNone(result.image_path)

    def test_removes_raw_when_save_raw_false(self) -> None:
        config = write_config(Path(self.tmp.name) / "no-raw", save_raw=False)
        config.ensure_runtime_dirs()
        manager = ArtifactManager(config)

        def renderer(source: Path, target: Path, dpi: int) -> None:
            target.write_bytes(b"\x89PNG fake")

        result = manager.save(
            "plan-1",
            "ul-1",
            "uuid-1",
            json_bytes=b"{}",
            print_bytes=b"%PDF-1.4 fake",
            renderers={"pdf": renderer},
        )
        self.assertTrue(result.is_complete)
        self.assertIsNone(result.raw_path)
        self.assertTrue(result.image_path.exists())


if __name__ == "__main__":
    unittest.main()
