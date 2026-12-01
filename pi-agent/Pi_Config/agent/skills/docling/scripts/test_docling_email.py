#!/usr/bin/env python3
"""Unified unit & integration tests for docling_email.py.

Automatically bootstraps into the installed `docling` uv tool Python.
Run with:
    uv run pi-agent/Pi_Config/agent/skills/docling/scripts/test_docling_email.py
"""

from __future__ import annotations

import datetime
import email
from email import policy
from email.message import EmailMessage
import importlib.util
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from typing import Any
from unittest import mock


def _find_docling_python() -> Path | None:
    candidates: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "uv" / "tools" / "docling" / "Scripts" / "python.exe")
    home = Path.home()
    candidates.extend(
        [
            home / "AppData" / "Roaming" / "uv" / "tools" / "docling" / "Scripts" / "python.exe",
            home / ".local" / "share" / "uv" / "tools" / "docling" / "bin" / "python",
        ]
    )
    for c in candidates:
        if c.is_file():
            return c
    return None


try:
    import docling  # noqa: F401
except ModuleNotFoundError:
    docling_py = _find_docling_python()
    if docling_py is None:
        sys.stderr.write("Error: docling uv tool Python not found.\n")
        sys.exit(1)
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "UV_INTERNAL__PYTHONHOME", "__PYVENV_LAUNCHER__")
    }
    sys.exit(subprocess.run([str(docling_py), __file__, *sys.argv[1:]], env=clean_env).returncode)


import tempfile
import unittest
from PIL import Image, ImageDraw
from extract_msg.enums import AttachmentType, RecipientType
from docling.document_converter import DocumentConverter, EmailFormatOption
from docling.datamodel.base_models import InputFormat
from docling_core.types.doc import ImageRefMode


# Never write __pycache__ into the synced skill scripts/ directory.
sys.dont_write_bytecode = True

_SCRIPT_PATH = Path(__file__).resolve().with_name("docling_email.py")
_SPEC = importlib.util.spec_from_file_location("docling_email", _SCRIPT_PATH)
assert _SPEC and _SPEC.loader
docling_email = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(docling_email)


def _make_png(color: str = "blue", size: tuple[int, int] = (24, 24)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="PNG")
    return buf.getvalue()


def _make_text_png(text: str, size: tuple[int, int] = (460, 120)) -> bytes:
    img = Image.new("RGB", size, color="white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 45), text, fill="black")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_msg(**overrides: Any) -> SimpleNamespace:
    defaults: dict[str, Any] = {
        "subject": "Test Subject",
        "sender": "Sender <sender@example.com>",
        "recipients": [
            SimpleNamespace(type=RecipientType.TO, name="Alice", email="alice@example.com")
        ],
        "to": None,
        "cc": None,
        "bcc": None,
        "date": datetime.datetime(2026, 12, 1, 9, 0, tzinfo=datetime.timezone.utc),
        "messageId": "<msg-1@example.com>",
        "inReplyTo": None,
        "headerDict": {},
        "body": "Hello plain world.",
        "htmlBody": None,
        "deencapsulatedRtf": None,
        "rtfBody": None,
        "attachments": [],
        "close": lambda: None,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _make_attachment(**overrides: Any) -> SimpleNamespace:
    defaults: dict[str, Any] = {
        "type": AttachmentType.DATA,
        "data": b"sample-bytes",
        "longFilename": "file.bin",
        "shortFilename": None,
        "name": None,
        "displayName": None,
        "cid": None,
        "mimetype": None,
        "hidden": False,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _roundtrip(eml_msg: email.message.Message) -> email.message.Message:
    return email.message_from_bytes(eml_msg.as_bytes(), policy=policy.default)


def _build_rich_eml(include_tracker: bool = True) -> bytes:
    eml = EmailMessage()
    eml["Subject"] = "Q4 Incident Summary"
    eml["From"] = "Alice <alice@example.com>"
    eml["To"] = "Bob <bob@example.com>"
    eml["Cc"] = "Carol <carol@example.com>"
    eml["Date"] = "Tue, 01 Dec 2026 10:00:00 +0000"

    eml.set_content("Plain fallback body.")
    tracker_tag = '<img src="https://tracker.invalid/open.gif" alt=""/>' if include_tracker else ""
    remote_alt_tag = '<img src="https://tracker.invalid/banner.png" alt="External Banner"/>' if include_tracker else ""
    html = (
        "<html><head><style>.hidden{display:none}</style></head><body>"
        "<h2>Overview</h2>"
        "<p>See embedded chart below:</p>"
        '<img src="cid:chart01@example.com" alt="Latency Chart"/>'
        f"{tracker_tag}{remote_alt_tag}"
        "<table><tr><th>Metric</th><th>Value</th></tr><tr><td>P95</td><td>120ms</td></tr></table>"
        "<script>evil()</script>"
        "</body></html>"
    )
    eml.add_alternative(html, subtype="html")
    html_part = eml.get_body(preferencelist=("html",))
    html_part.add_related(
        _make_png("green", (40, 20)),
        maintype="image",
        subtype="png",
        cid="<chart01@example.com>",
        filename="chart.png",
        disposition="inline",
    )

    eml.add_attachment(
        b"%PDF-1.4\n%%EOF\n",
        maintype="application",
        subtype="pdf",
        filename="../../evil/postmortem.pdf",
    )

    nested = EmailMessage()
    nested["Subject"] = "Original Alert"
    nested["From"] = "alerts@example.com"
    nested.set_content("Alert fired at 09:55 UTC.")
    eml.add_attachment(nested, filename="original_alert.eml")

    return eml.as_bytes()


class TestMsgToEmlConversion(unittest.TestCase):
    def test_headers_sanitization_and_smtp_preservation(self) -> None:
        msg = _make_msg(
            subject="Quarterly\r\nInjected: Bad\nReview",
            recipients=[
                SimpleNamespace(type=RecipientType.TO, name="Alice", email="alice@example.com"),
                SimpleNamespace(type=RecipientType.CC, name="Bob", email="bob@example.com"),
                SimpleNamespace(type=RecipientType.BCC, name="Carol", email="carol@example.com"),
            ],
            inReplyTo="<parent@example.com>",
            headerDict={
                "References": "<root@example.com> <parent@example.com>",
                "Reply-To": "reply@example.com",
                "Importance": "high",
            },
        )
        parsed = _roundtrip(docling_email._msg_object_to_eml(msg))
        self.assertEqual(parsed["Subject"], "Quarterly Injected: Bad Review")
        self.assertEqual(parsed["To"], "Alice <alice@example.com>")
        self.assertEqual(parsed["Cc"], "Bob <bob@example.com>")
        self.assertEqual(parsed["Bcc"], "Carol <carol@example.com>")
        self.assertEqual(parsed["References"], "<root@example.com> <parent@example.com>")
        self.assertEqual(parsed["Reply-To"], "reply@example.com")
        self.assertEqual(parsed["Importance"], "high")

    def test_html_only_cp1252_and_rtf_fallbacks(self) -> None:
        cp1252_html = (
            b'<html><head><meta charset="windows-1252"><style>body{color:red}</style></head>'
            b"<body><p>Smart \x93quotes\x94 &amp; price \x8010</p><script>alert(1)</script></body></html>"
        )
        parsed = _roundtrip(docling_email._msg_object_to_eml(_make_msg(body=None, htmlBody=cp1252_html)))
        plain_text = parsed.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("Smart \u201cquotes\u201d & price \u20ac10", plain_text)
        self.assertNotIn("color:red", plain_text)
        self.assertNotIn("alert(1)", plain_text)

        # RTF-deencapsulated HTML
        msg_deencap = _make_msg(
            body=None,
            htmlBody=None,
            deencapsulatedRtf=SimpleNamespace(html=b"<html><body><p>From RTFDE</p></body></html>", text=None),
        )
        parsed_rtf = _roundtrip(docling_email._msg_object_to_eml(msg_deencap))
        self.assertIn("From RTFDE", parsed_rtf.get_body(preferencelist=("html",)).get_content())

        # Pure RTF fallback via pandoc
        with (
            mock.patch.object(docling_email.shutil, "which", return_value="/usr/bin/pandoc"),
            mock.patch.object(
                docling_email.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(["pandoc"], 0, stdout=b"<p>From Pandoc RTF</p>", stderr=b""),
            ),
        ):
            msg_p = _make_msg(body=None, htmlBody=None, deencapsulatedRtf=None, rtfBody=b"{\\rtf1 Hi}")
            parsed_p = _roundtrip(docling_email._msg_object_to_eml(msg_p))
            self.assertIn("From Pandoc RTF", parsed_p.get_body(preferencelist=("html",)).get_content())

    def test_msg_inline_images_nested_msg_and_smime_signed(self) -> None:
        png_bytes = _make_png("red", (16, 16))
        nested_child = _make_msg(subject="Nested Child", body="Inner body")

        msg = _make_msg(
            body="Outer",
            htmlBody=b'<html><body><img src="cid:img001@01DA"><img src="https://x.test/b.jpg"></body></html>',
            attachments=[
                _make_attachment(data=png_bytes, longFilename="logo_no_ext", cid="<img001@01DA>"),
                _make_attachment(
                    data=b"\xff\xd8\xff\xe0\x00\x10JFIF",
                    longFilename="banner",
                    getStringStream=lambda k: "https://x.test/b.jpg" if k == "__substg1.0_3713" else None,
                ),
                SimpleNamespace(type=AttachmentType.MSG, data=nested_child, longFilename="Child.msg", shortFilename=None, name=None),
            ],
        )
        parsed = _roundtrip(docling_email._msg_object_to_eml(msg))
        inline_parts = [p for p in parsed.walk() if p.get_content_disposition() == "inline"]
        self.assertEqual(len(inline_parts), 2)
        by_fn = {p.get_filename(): p for p in inline_parts}
        self.assertEqual(by_fn["logo_no_ext.png"]["Content-ID"], "<img001@01DA>")
        self.assertEqual(by_fn["banner.jpg"]["Content-Location"], "https://x.test/b.jpg")
        rfc822_parts = [p for p in parsed.walk() if p.get_content_type() == "message/rfc822"]
        self.assertEqual(len(rfc822_parts), 1)
        self.assertEqual(rfc822_parts[0].get_filename(), "Child.eml")

        # S/MIME passthrough + broken signature fallback
        signed_inner = EmailMessage()
        signed_inner["Subject"] = "Signed Memo"
        signed_inner.set_content("Signed body")
        self.assertEqual(_roundtrip(docling_email._msg_object_to_eml(_make_msg(asEmailMessage=signed_inner)))["Subject"], "Signed Memo")

        class BrokenSigned:
            subject = "Recovered"
            sender = "a@b.com"
            recipients: list[Any] = []
            to = "c@d.com"
            cc = None
            bcc = None
            date = None
            messageId = None
            inReplyTo = None
            headerDict: dict[str, Any] = {}
            body = "Recovered body"
            htmlBody = None
            deencapsulatedRtf = None
            rtfBody = None
            attachments: list[Any] = []

            @property
            def asEmailMessage(self) -> Any:
                raise ValueError("corrupt signature")

        self.assertEqual(_roundtrip(docling_email._msg_object_to_eml(BrokenSigned()))["Subject"], "Recovered")


class TestDoclingEmailBackendAndCLI(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_cfg = dict(docling_email._CONFIG)
        self.tmp = Path(tempfile.mkdtemp(prefix="test_docling_email_"))

    def tearDown(self) -> None:
        docling_email._CONFIG.clear()
        docling_email._CONFIG.update(self._orig_cfg)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_rich_eml_pictures_tables_tracker_stripping_and_attachments(self) -> None:
        eml_path = self.tmp / "incident.eml"
        eml_path.write_bytes(_build_rich_eml(include_tracker=True))
        out_dir = self.tmp / "out"
        out_dir.mkdir()

        docling_email._CONFIG.update(
            {
                "extract_attachments": True,
                "list_attachments": True,
                "allow_remote_images": False,
                "save_eml": False,
                "output_dir": out_dir,
            }
        )

        conv = DocumentConverter(
            format_options={InputFormat.EMAIL: EmailFormatOption(backend=docling_email.RichEmailDocumentBackend)}
        )
        doc = conv.convert(eml_path).document

        self.assertEqual(len(doc.pictures), 1)
        self.assertIsNotNone(doc.pictures[0].image)
        self.assertEqual(doc.pictures[0].image.size.width, 40.0)
        self.assertEqual(doc.pictures[0].image.size.height, 20.0)
        self.assertEqual(len(doc.tables), 1)

        ref_md_path = out_dir / "incident.md"
        doc.save_as_markdown(ref_md_path, image_mode=ImageRefMode.REFERENCED)
        ref_md = ref_md_path.read_text(encoding="utf-8")

        self.assertIn("# Q4 Incident Summary", ref_md)
        self.assertIn("alice@example.com", ref_md)
        self.assertIn("| Metric", ref_md)
        self.assertIn("120ms", ref_md)
        self.assertIn("![Image](", ref_md)
        self.assertIn("External Banner", ref_md)
        self.assertNotIn("tracker.invalid", ref_md)
        self.assertNotIn("evil()", ref_md)
        self.assertIn("## Attachments", ref_md)
        self.assertIn("postmortem.pdf", ref_md)
        self.assertEqual(len(list((out_dir / "incident_artifacts").glob("*.png"))), 1)

        ph_md_path = out_dir / "incident_placeholder.md"
        doc.save_as_markdown(ph_md_path, image_mode=ImageRefMode.PLACEHOLDER)
        ph_md = ph_md_path.read_text(encoding="utf-8")
        self.assertIn("<!-- image -->", ph_md)
        self.assertNotIn("data:image/", ph_md)

        att_dir = out_dir / "incident_attachments"
        self.assertTrue((att_dir / "postmortem.pdf").is_file())
        self.assertTrue((att_dir / "original_alert.eml").is_file())

    def test_msg_end_to_end_through_rich_backend_with_save_eml(self) -> None:
        # Feed fake .msg magic bytes and mock _msg_bytes_to_eml_bytes to return our rich EML
        msg_path = self.tmp / "outlook_notice.msg"
        msg_path.write_bytes(docling_email._MSG_MAGIC + b"\x00" * 64)
        out_dir = self.tmp / "msg_out"
        out_dir.mkdir()

        docling_email._CONFIG.update(
            {
                "extract_attachments": True,
                "list_attachments": True,
                "allow_remote_images": False,
                "save_eml": True,
                "output_dir": out_dir,
            }
        )

        with mock.patch.object(docling_email, "_msg_bytes_to_eml_bytes", return_value=_build_rich_eml()):
            conv = DocumentConverter(
                format_options={InputFormat.EMAIL: EmailFormatOption(backend=docling_email.RichEmailDocumentBackend)}
            )
            doc = conv.convert(msg_path).document

        self.assertEqual(len(doc.pictures), 1)
        self.assertEqual(len(doc.tables), 1)
        self.assertTrue((out_dir / "outlook_notice.eml").is_file())
        self.assertTrue((out_dir / "outlook_notice_attachments" / "postmortem.pdf").is_file())

    def test_plain_text_email_with_unreferenced_inline_image(self) -> None:
        eml = EmailMessage()
        eml["Subject"] = "Plain With Screenshot"
        eml["From"] = "ops@example.com"
        eml.set_content("First paragraph.\n\nSecond paragraph.")
        eml.add_attachment(
            _make_png("red", (16, 16)),
            maintype="image",
            subtype="png",
            filename="screen.png",
            disposition="inline",
        )
        eml_path = self.tmp / "plain.eml"
        eml_path.write_bytes(eml.as_bytes())

        docling_email._CONFIG.update(
            {"extract_attachments": False, "list_attachments": True, "allow_remote_images": False, "save_eml": False, "output_dir": self.tmp}
        )
        conv = DocumentConverter(
            format_options={InputFormat.EMAIL: EmailFormatOption(backend=docling_email.RichEmailDocumentBackend)}
        )
        doc = conv.convert(eml_path).document
        self.assertEqual(len(doc.pictures), 1)
        md = doc.export_to_markdown(image_mode=ImageRefMode.PLACEHOLDER)
        self.assertIn("First paragraph.", md)
        self.assertIn("<!-- image -->", md)

    def test_cli_end_to_end_eml_defaults_to_referenced_images(self) -> None:
        eml_path = self.tmp / "cli_case.eml"
        eml_path.write_bytes(_build_rich_eml(include_tracker=True))
        out_dir = self.tmp / "cli_out"

        proc = subprocess.run(
            [
                sys.executable,
                str(_SCRIPT_PATH),
                str(eml_path),
                "--output",
                str(out_dir),
                "--extract-attachments",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        md_file = out_dir / "cli_case.md"
        self.assertTrue(md_file.is_file())
        md = md_file.read_text(encoding="utf-8")
        self.assertIn("![Image](", md)
        self.assertNotIn("data:image/", md)
        self.assertTrue(list((out_dir / "cli_case_artifacts").glob("*.png")))
        self.assertTrue((out_dir / "cli_case_attachments" / "postmortem.pdf").is_file())
        self.assertTrue((out_dir / "cli_case_attachments" / "original_alert.eml").is_file())

    def test_ocr_images_flag_skips_tiny_icons_and_ocrs_inline_and_attached_screenshots(self) -> None:
        eml = EmailMessage()
        eml["Subject"] = "Invoice Screenshot"
        eml["From"] = "billing@example.com"
        eml.set_content("See inline invoice screenshot.")
        eml.add_alternative(
            '<html><body><p>Logo:</p><img src="cid:logo@ex" alt="Logo"/>'
            '<p>Invoice:</p><img src="cid:inv@ex" alt="Invoice"/></body></html>',
            subtype="html",
        )
        html_part = eml.get_body(preferencelist=("html",))
        # Tiny 32x32 logo -> must be skipped by default 120x60 threshold
        html_part.add_related(
            _make_png("navy", (32, 32)),
            maintype="image",
            subtype="png",
            cid="<logo@ex>",
            filename="sig_logo.png",
            disposition="inline",
        )
        # Large screenshot -> must be OCR'd
        html_part.add_related(
            _make_text_png("INVOICE 99412 TOTAL 450"),
            maintype="image",
            subtype="png",
            cid="<inv@ex>",
            filename="invoice_shot.png",
            disposition="inline",
        )
        # Attached image screenshot -> must also be OCR'd
        eml.add_attachment(
            _make_text_png("RECEIPT APPROVED 771"),
            maintype="image",
            subtype="png",
            filename="receipt.png",
        )

        eml_path = self.tmp / "ocr_case.eml"
        eml_path.write_bytes(eml.as_bytes())
        out_dir = self.tmp / "ocr_out"

        proc = subprocess.run(
            [
                sys.executable,
                str(_SCRIPT_PATH),
                str(eml_path),
                "--output",
                str(out_dir),
                "--ocr-images",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        md = (out_dir / "ocr_case.md").read_text(encoding="utf-8")

        # Both image links AND OCR text present
        self.assertIn("![Image](", md)
        self.assertIn("invoice", md.lower())
        self.assertIn("99412", md)
        self.assertIn("771", md)
        # Tiny signature logo was NOT OCR'd
        self.assertNotIn("sig_logo.png", md)

    def test_duplicate_filenames_for_inline_images_and_attachments(self) -> None:
        eml = EmailMessage()
        eml["Subject"] = "Duplicate Filenames"
        eml["From"] = "dup@example.com"
        eml.set_content("Duplicate filenames test.")
        eml.add_alternative(
            '<html><body><img src="cid:image.png"/><img src="cid:second@ex"/></body></html>',
            subtype="html",
        )
        html_part = eml.get_body(preferencelist=("html",))
        # First inline image has CID == "image.png" (16x16 red)
        html_part.add_related(
            _make_png("red", (16, 16)),
            maintype="image",
            subtype="png",
            cid="<image.png>",
            filename="image.png",
            disposition="inline",
        )
        # Second inline image has DIFFERENT CID but SAME filename "image.png" (32x20 green)
        html_part.add_related(
            _make_png("green", (32, 20)),
            maintype="image",
            subtype="png",
            cid="<second@ex>",
            filename="image.png",
            disposition="inline",
        )
        # Two regular attachments with identical filename "report.pdf"
        eml.add_attachment(b"%PDF-1.4 A", maintype="application", subtype="pdf", filename="report.pdf")
        eml.add_attachment(b"%PDF-1.4 B", maintype="application", subtype="pdf", filename="report.pdf")

        eml_path = self.tmp / "dups.eml"
        eml_path.write_bytes(eml.as_bytes())
        out_dir = self.tmp / "dups_out"
        out_dir.mkdir()

        docling_email._CONFIG.update(
            {
                "extract_attachments": True,
                "list_attachments": True,
                "allow_remote_images": False,
                "save_eml": False,
                "ocr_images": False,
                "output_dir": out_dir,
            }
        )
        conv = DocumentConverter(
            format_options={InputFormat.EMAIL: EmailFormatOption(backend=docling_email.RichEmailDocumentBackend)}
        )
        doc = conv.convert(eml_path).document

        # Both inline images preserved with their distinct dimensions (not clobbered!)
        self.assertEqual(len(doc.pictures), 2)
        sizes = [(p.image.size.width, p.image.size.height) for p in doc.pictures]
        self.assertEqual(sizes, [(16.0, 16.0), (32.0, 20.0)])

        # Both duplicate PDF attachments saved cleanly as report.pdf and report_2.pdf
        att_dir = out_dir / "dups_attachments"
        self.assertEqual((att_dir / "report.pdf").read_bytes(), b"%PDF-1.4 A")
        self.assertEqual((att_dir / "report_2.pdf").read_bytes(), b"%PDF-1.4 B")

    def test_ocr_texts_to_html_handles_bottomleft_jitter_retina_and_unpositioned(self) -> None:
        from types import SimpleNamespace

        def _item(text: str, *, l: float | None = None, t: float | None = None, b: float | None = None, origin: Any = None) -> Any:
            if l is None:
                return SimpleNamespace(text=text, prov=[])
            bbox = SimpleNamespace(l=l, t=t, b=b, coord_origin=origin)
            return SimpleNamespace(text=text, prov=[SimpleNamespace(bbox=bbox)])

        # Enum-style BOTTOMLEFT (higher t is higher on page) + same-row jitter where
        # right column sits 10px higher than left column on a 30px Retina-height line.
        bl_enum = SimpleNamespace(value="BOTTOMLEFT")
        ocr_doc = SimpleNamespace(
            texts=[
                _item("Footer note"),
                _item("Second row", l=20, t=100, b=70, origin="BOTTOMLEFT"),
                _item("Right <val>", l=400, t=510, b=480, origin=bl_enum),
                _item("Left col", l=20, t=500, b=470, origin=bl_enum),
                _item("Another unpositioned"),
                _item("   "),
            ]
        )

        out = docling_email._ocr_texts_to_html(ocr_doc)
        self.assertEqual(
            out,
            "<html><body>"
            "<p>Left col | Right &lt;val&gt;</p>"
            "<p>Second row</p>"
            "<p>Footer note</p>"
            "<p>Another unpositioned</p>"
            "</body></html>",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
