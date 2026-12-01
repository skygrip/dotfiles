#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Self-contained Docling CLI wrapper for rich email (.msg and .eml) conversion.

Replaces Docling's text-only EmailDocumentBackend with RichEmailDocumentBackend, which:
  - Converts Outlook .msg files natively in-process via extract-msg (preserving headers,
    plain/HTML/RTF-deencapsulated bodies, inline cid:/Content-Location/hidden images,
    S/MIME signed envelopes, regular attachments, and recursive nested .msg attachments)
  - Resolves local MIME inline images into native Docling PictureItems so
    --image-export-mode (referenced | placeholder | embedded) works identically to PDFs/DOCX
    (defaults to 'referenced' to avoid base64 context flooding)
  - Preserves HTML headings, lists, and real Markdown pipe tables (TableItems)
  - Strips external remote http(s):// image URLs by default (prevents tracking pixels & SSRF;
    opt-in via --allow-remote-images)
  - Lists attachments in an Attachments section (--no-list-attachments to omit) and optionally
    extracts non-inline attachments + nested .eml files to <output>/<stem>_attachments/
    (--extract-attachments)
  - Supports --ocr-images (opt-in local RapidOCR + TableFormer on inline and attached images
    larger than --ocr-min-size WxH, default 120x60, inserting OCR text/tables right below each image)
  - Supports --save-eml (also save converted .eml from .msg) and --eml-only (convert .msg to
    RFC 5322 .eml without running Docling export)
"""

from __future__ import annotations

import base64
import email
from email import policy
from email.message import EmailMessage, Message
from email.utils import format_datetime, formataddr
import html as html_lib
from io import BytesIO
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any
from urllib.parse import unquote


_MSG_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

_MAGIC_SIGNATURES: list[tuple[bytes, str, str]] = [
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    (b"GIF87a", "image/gif", ".gif"),
    (b"GIF89a", "image/gif", ".gif"),
    (b"BM", "image/bmp", ".bmp"),
    (b"II*\x00", "image/tiff", ".tiff"),
    (b"MM\x00*", "image/tiff", ".tiff"),
    (b"%PDF-", "application/pdf", ".pdf"),
    (b"PK\x03\x04", "application/zip", ".zip"),
    (_MSG_MAGIC, "application/vnd.ms-outlook", ".msg"),
]

_PIL_IMAGE_MIMES = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/gif",
    "image/webp",
    "image/bmp",
    "image/tiff",
}

_PRESERVED_SMTP_HEADERS = (
    "Message-ID",
    "In-Reply-To",
    "References",
    "Reply-To",
    "Return-Path",
    "Thread-Topic",
    "Thread-Index",
    "Importance",
    "Priority",
    "X-Priority",
    "Sensitivity",
)


# ---------------------------------------------------------------------------
# Shared utilities & Outlook .msg -> RFC 5322 EmailMessage conversion
# (defined before Docling bootstrap so --_internal-msg-to-eml works standalone)
# ---------------------------------------------------------------------------


def _clean_header(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(part.strip() for part in str(value).splitlines() if part.strip())


def _safe_filename(name: str | None, fallback: str = "attachment") -> str:
    if not name:
        return fallback
    leaf = Path(name.replace("\\", "/")).name
    cleaned = _INVALID_FILENAME_RE.sub("_", leaf).strip(". ")
    return cleaned or fallback


def _unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    idx = 2
    while True:
        alt = directory / f"{stem}_{idx}{suffix}"
        if not alt.exists():
            return alt
        idx += 1


def _sniff_mime(data: bytes, filename: str | None, declared: str | None) -> tuple[str, str]:
    """Return (mime_type, suggested_ext) from declared MIME, filename, or magic bytes."""
    mime = (declared or "").split(";")[0].strip().lower()
    if "/" not in mime or mime == "application/octet-stream":
        mime = ""

    ext = ""
    if not mime and filename:
        guessed, _ = mimetypes.guess_type(filename)
        if guessed:
            mime = guessed.lower()

    if not mime and data:
        if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            mime, ext = "image/webp", ".webp"
        else:
            for sig, sig_mime, sig_ext in _MAGIC_SIGNATURES:
                if data.startswith(sig):
                    mime, ext = sig_mime, sig_ext
                    break
        if not mime:
            head = data[:512].lstrip()
            if head.startswith((b"<svg", b"<?xml")) and b"<svg" in data[:1024].lower():
                mime, ext = "image/svg+xml", ".svg"

    if not mime or "/" not in mime:
        mime = "application/octet-stream"
    if not ext:
        ext = mimetypes.guess_extension(mime) or ""
        if ext == ".jpe":
            ext = ".jpg"
    return mime, ext


def _decode_html_bytes(raw: bytes | str | None, msg: Any = None) -> str | None:
    if not raw:
        return None
    if isinstance(raw, str):
        return raw
    encodings: list[str] = []
    if msg is not None:
        getter = getattr(msg, "_getHtmlEncoding", None)
        if callable(getter):
            try:
                enc = getter()
                if enc:
                    encodings.append(str(enc))
            except Exception:
                pass
    meta_match = re.search(rb"charset\s*=\s*['\"]?([a-zA-Z0-9._-]+)", raw[:4096], re.IGNORECASE)
    if meta_match:
        encodings.append(meta_match.group(1).decode("ascii", errors="ignore"))
    encodings.extend(["utf-8", "cp1252", "latin-1"])

    for enc in encodings:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _html_to_plain(html_text: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    lines = [line.strip() for line in soup.get_text("\n").splitlines()]
    return "\n".join(line for line in lines if line)


def _rtf_to_html_via_pandoc(rtf_bytes: bytes) -> str | None:
    pandoc = shutil.which("pandoc")
    if not pandoc:
        return None
    try:
        proc = subprocess.run(
            [pandoc, "-f", "rtf", "-t", "html"],
            input=rtf_bytes,
            capture_output=True,
            check=True,
            timeout=30,
        )
        text = proc.stdout.decode("utf-8", errors="replace").strip()
        return text or None
    except Exception:
        return None


def _extract_msg_bodies(msg: Any) -> tuple[str | None, str | None]:
    """Extract (plain_body, html_body), leveraging RTFDE de-encapsulation and pandoc RTF fallback."""
    plain_body: str | None = None
    html_body: str | None = None

    try:
        raw_plain = msg.body
        if raw_plain and str(raw_plain).strip():
            plain_body = str(raw_plain)
    except Exception:
        pass

    try:
        html_body = _decode_html_bytes(msg.htmlBody, msg)
    except Exception:
        pass

    if not html_body:
        try:
            deencap = getattr(msg, "deencapsulatedRtf", None)
            if deencap is not None:
                cand_html = getattr(deencap, "html", None)
                if cand_html:
                    html_body = _decode_html_bytes(cand_html, msg)
                if not plain_body:
                    cand_text = getattr(deencap, "text", None)
                    if cand_text:
                        plain_body = (
                            cand_text.decode("utf-8", errors="replace")
                            if isinstance(cand_text, bytes)
                            else str(cand_text)
                        )
        except Exception:
            pass

    if not html_body and not plain_body:
        try:
            rtf_bytes = getattr(msg, "rtfBody", None)
            if rtf_bytes:
                if isinstance(rtf_bytes, str):
                    rtf_bytes = rtf_bytes.encode("latin-1", errors="ignore")
                html_body = _rtf_to_html_via_pandoc(rtf_bytes)
        except Exception:
            pass

    if html_body and not plain_body:
        plain_body = _html_to_plain(html_body)

    return plain_body, html_body


def _format_msg_recipients(msg: Any) -> dict[str, str]:
    from extract_msg.enums import RecipientType

    grouped: dict[str, list[str]] = {"To": [], "Cc": [], "Bcc": []}
    try:
        for rec in getattr(msg, "recipients", None) or []:
            rtype = getattr(rec, "type", None)
            name = (getattr(rec, "name", None) or "").strip()
            addr = (getattr(rec, "email", None) or "").strip()
            formatted = formataddr((name, addr)) if addr else name
            if not formatted:
                continue
            if rtype == RecipientType.CC:
                grouped["Cc"].append(formatted)
            elif rtype == RecipientType.BCC:
                grouped["Bcc"].append(formatted)
            elif rtype == RecipientType.TO or rtype is None:
                grouped["To"].append(formatted)
    except Exception:
        pass

    result: dict[str, str] = {}
    for header, attr in (("To", "to"), ("Cc", "cc"), ("Bcc", "bcc")):
        if grouped[header]:
            result[header] = ", ".join(grouped[header])
        else:
            fallback = _clean_header(getattr(msg, attr, None))
            if fallback:
                result[header] = fallback
    return result


def _populate_msg_headers(eml: EmailMessage, msg: Any) -> None:
    header_dict: dict[str, Any] = {}
    try:
        raw_hd = getattr(msg, "headerDict", None)
        if isinstance(raw_hd, dict):
            header_dict = raw_hd
    except Exception:
        pass

    def _get_ci(name: str) -> str:
        target = name.lower()
        for k, v in header_dict.items():
            if str(k).lower() == target:
                if isinstance(v, list):
                    v = v[0] if v else None
                return _clean_header(v)
        return ""

    subject = _clean_header(getattr(msg, "subject", None)) or _get_ci("Subject")
    if subject:
        eml["Subject"] = subject

    sender = _clean_header(getattr(msg, "sender", None)) or _get_ci("From")
    if sender:
        eml["From"] = sender

    for header, value in _format_msg_recipients(msg).items():
        cleaned = _clean_header(value)
        if cleaned:
            eml[header] = cleaned

    date_val = getattr(msg, "date", None)
    if date_val is not None:
        try:
            eml["Date"] = format_datetime(date_val)
        except Exception:
            fallback_date = _clean_header(date_val) or _get_ci("Date")
            if fallback_date:
                eml["Date"] = fallback_date
    else:
        fallback_date = _get_ci("Date")
        if fallback_date:
            eml["Date"] = fallback_date

    msg_id = _clean_header(getattr(msg, "messageId", None)) or _get_ci("Message-ID")
    if msg_id:
        eml["Message-ID"] = msg_id

    in_reply_to = _clean_header(getattr(msg, "inReplyTo", None)) or _get_ci("In-Reply-To")
    if in_reply_to:
        eml["In-Reply-To"] = in_reply_to

    for hdr in _PRESERVED_SMTP_HEADERS:
        if hdr in eml:
            continue
        val = _get_ci(hdr)
        if val:
            eml[hdr] = val


def _get_msg_content_location(att: Any) -> str | None:
    getter = getattr(att, "getStringStream", None)
    if callable(getter):
        try:
            loc = getter("__substg1.0_3713")
            if loc:
                return str(loc).strip()
        except Exception:
            pass
    return None


def _is_msg_inline_attachment(
    att: Any,
    cid: str | None,
    content_location: str | None,
    filename: str,
    maintype: str,
    html_body: str | None,
) -> bool:
    if cid:
        return True
    if content_location and html_body and content_location in html_body:
        return True
    if getattr(att, "hidden", False) and maintype == "image":
        return True
    if html_body and maintype == "image" and f"cid:{filename}" in html_body:
        return True
    return False


def _msg_object_to_eml(msg: Any, depth: int = 0, max_depth: int = 8) -> Message:
    """Convert an open extract_msg Message object into a standards-compliant RFC 5322 Message."""
    from extract_msg.enums import AttachmentType

    # S/MIME signed .msg: preserve original signed MIME structure when valid.
    try:
        signed_eml = getattr(msg, "asEmailMessage", None)
    except Exception:
        signed_eml = None
    if isinstance(signed_eml, Message):
        return signed_eml

    eml = EmailMessage(policy=policy.default)
    _populate_msg_headers(eml, msg)

    plain_body, html_body = _extract_msg_bodies(msg)
    if plain_body and html_body:
        eml.set_content(plain_body, subtype="plain", charset="utf-8")
        eml.add_alternative(html_body, subtype="html", charset="utf-8")
    elif html_body:
        eml.set_content(html_body, subtype="html", charset="utf-8")
    else:
        eml.set_content(plain_body or "", subtype="plain", charset="utf-8")

    html_part = eml.get_body(preferencelist=("html",))

    for idx, att in enumerate(getattr(msg, "attachments", None) or [], start=1):
        att_type = getattr(att, "type", AttachmentType.DATA)

        if att_type == AttachmentType.MSG and depth < max_depth:
            nested_obj = getattr(att, "data", None)
            if nested_obj is not None:
                raw_name = (
                    getattr(att, "longFilename", None)
                    or getattr(att, "shortFilename", None)
                    or getattr(att, "name", None)
                    or getattr(nested_obj, "subject", None)
                    or f"nested_{idx}"
                )
                stem = _safe_filename(Path(str(raw_name)).stem, f"nested_{idx}")
                child_eml = _msg_object_to_eml(nested_obj, depth=depth + 1, max_depth=max_depth)
                eml.add_attachment(child_eml, filename=f"{stem}.eml")
                continue

        if att_type == AttachmentType.SIGNED_EMBEDDED:
            embedded_eml = getattr(att, "emailMessage", None)
            if isinstance(embedded_eml, Message):
                raw_name = getattr(att, "longFilename", None) or getattr(att, "name", None) or f"signed_{idx}"
                stem = _safe_filename(Path(str(raw_name)).stem, f"signed_{idx}")
                eml.add_attachment(embedded_eml, filename=f"{stem}.eml")
                continue

        try:
            raw_data = getattr(att, "data", None)
        except Exception:
            raw_data = None
        if raw_data is None:
            continue
        if isinstance(raw_data, str):
            raw_bytes = raw_data.encode("utf-8")
        elif isinstance(raw_data, (bytes, bytearray)):
            raw_bytes = bytes(raw_data)
        else:
            continue

        raw_name = (
            getattr(att, "longFilename", None)
            or getattr(att, "shortFilename", None)
            or getattr(att, "name", None)
            or getattr(att, "displayName", None)
        )
        cid_raw = getattr(att, "cid", None) or getattr(att, "contentId", None) or getattr(att, "contentID", None)
        clean_cid = str(cid_raw).strip().strip("<>") if cid_raw else None
        content_loc = _get_msg_content_location(att)

        mime, ext = _sniff_mime(raw_bytes, raw_name, getattr(att, "mimetype", None))
        maintype, _, subtype = mime.partition("/")
        fallback_name = f"inline_{idx}{ext}" if clean_cid else f"attachment_{idx}{ext}"
        filename = _safe_filename(raw_name, fallback_name)
        if not Path(filename).suffix and ext:
            filename += ext

        is_inline = _is_msg_inline_attachment(att, clean_cid, content_loc, filename, maintype, html_body)

        if is_inline and html_part is not None:
            cid_value = clean_cid or filename
            html_part.add_related(
                raw_bytes,
                maintype=maintype,
                subtype=subtype,
                cid=f"<{cid_value}>",
                filename=filename,
                disposition="inline",
            )
            if content_loc:
                related_parts = list(html_part.iter_parts())
                if related_parts:
                    related_parts[-1]["Content-Location"] = content_loc
        else:
            eml.add_attachment(
                raw_bytes,
                maintype=maintype,
                subtype=subtype,
                filename=filename,
            )

    return eml


def _msg_bytes_to_eml_bytes(raw_msg: bytes) -> bytes:
    """Convert raw Outlook .msg bytes to RFC 5322 .eml bytes (in-process or via uv fallback)."""
    try:
        import extract_msg
    except ModuleNotFoundError:
        uv_bin = shutil.which("uv")
        if not uv_bin:
            raise ModuleNotFoundError(
                "extract-msg is required for .msg files. Install into docling tool env or ensure uv is on PATH."
            )
        proc = subprocess.run(
            [
                uv_bin,
                "run",
                "-q",
                "--no-project",
                "--with",
                "extract-msg>=0.55",
                sys.executable if False else "python",
                __file__,
                "--_internal-msg-to-eml",
            ],
            input=raw_msg,
            capture_output=True,
            check=True,
            timeout=120,
        )
        return proc.stdout

    msg = extract_msg.openMsg(BytesIO(raw_msg))
    try:
        eml = _msg_object_to_eml(msg)
    finally:
        msg.close()
    return eml.as_bytes()


# Internal self-fallback entrypoint when extract-msg is absent from docling's venv.
if __name__ == "__main__" and "--_internal-msg-to-eml" in sys.argv:
    sys.stdout.buffer.write(_msg_bytes_to_eml_bytes(sys.stdin.buffer.read()))
    raise SystemExit(0)


# ---------------------------------------------------------------------------
# Docling Python bootstrap (matches docling_vlm.py pattern)
# ---------------------------------------------------------------------------


def _find_docling_python() -> Path | None:
    """Locate the Python interpreter inside the `docling` uv tool environment."""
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

    for candidate in candidates:
        if candidate.is_file():
            return candidate

    if shutil.which("uv"):
        try:
            res = subprocess.run(
                ["uv", "tool", "dir"],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            tool_dir = Path(res.stdout.strip())
            for candidate in (
                tool_dir / "docling" / "Scripts" / "python.exe",
                tool_dir / "docling" / "bin" / "python",
            ):
                if candidate.is_file():
                    return candidate
        except Exception:
            pass

    return None


try:
    import docling  # noqa: F401
except ModuleNotFoundError:
    docling_py = _find_docling_python()
    if docling_py is None:
        sys.stderr.write(
            "Error: 'docling' package not found and could not locate uv tool 'docling' Python.\n"
            "Install with: uv tool install docling\n"
        )
        sys.exit(1)
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "PYTHONHOME",
            "PYTHONPATH",
            "VIRTUAL_ENV",
            "UV_INTERNAL__PYTHONHOME",
            "__PYVENV_LAUNCHER__",
        )
    }
    completed = subprocess.run([str(docling_py), __file__, *sys.argv[1:]], env=clean_env)
    sys.exit(completed.returncode)


from bs4 import BeautifulSoup
from PIL import Image
from docling.backend.abstract_backend import DeclarativeDocumentBackend
from docling.backend.html_backend import HTMLDocumentBackend
from docling.datamodel.backend_options import EmailBackendOptions, HTMLBackendOptions
from docling.datamodel.base_models import InputFormat
from docling.datamodel.document import InputDocument
from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
from docling.document_converter import DocumentConverter, EmailFormatOption, ImageFormatOption
from docling.exceptions import DocumentLoadError
from docling_core.types.doc import DoclingDocument, DocumentOrigin, ImageRefMode
from docling_core.types.io import DocumentStream


# Runtime config set by CLI wrapper before DocumentConverter executes.
_CONFIG: dict[str, Any] = {
    "extract_attachments": False,
    "list_attachments": True,
    "allow_remote_images": False,
    "save_eml": False,
    "ocr_images": False,
    "ocr_min_width": 120,
    "ocr_min_height": 60,
    "output_dir": None,
}

_OCR_CONVERTER: DocumentConverter | None = None


def _get_ocr_converter() -> DocumentConverter:
    """Lazily initialize and cache a RapidOCR-enabled Docling Image DocumentConverter."""
    global _OCR_CONVERTER
    if _OCR_CONVERTER is None:
        opts = PdfPipelineOptions(
            do_ocr=True,
            do_table_structure=True,
            ocr_options=RapidOcrOptions(force_full_page_ocr=True),
        )
        _OCR_CONVERTER = DocumentConverter(
            allowed_formats=[InputFormat.IMAGE],
            format_options={InputFormat.IMAGE: ImageFormatOption(pipeline_options=opts)},
        )
    return _OCR_CONVERTER


def _image_dimensions(data: bytes) -> tuple[int, int] | None:
    try:
        with Image.open(BytesIO(data)) as img:
            return img.size
    except Exception:
        return None


def _ocr_texts_to_html(ocr_doc: Any) -> str | None:
    """Rebuild an HTML fragment from OCR text items that Docling's export dropped.

    Docling's layout model sometimes labels an entire screenshot a PICTURE cluster and
    attaches the OCR TextCells to it, so export_to_markdown()/export_to_html() emit only
    an image placeholder even though the OCR stage read the text with high confidence.
    Recovers those text items in reading order, joining cells that share a row so tabular
    screenshots stay readable.
    """
    texts = list(getattr(ocr_doc, "texts", None) or [])
    if not texts:
        return None

    positioned: list[tuple[float, float, float, int, str]] = []
    unpositioned: list[str] = []
    for index, item in enumerate(texts):
        text = (getattr(item, "text", "") or "").strip()
        if not text:
            continue
        bbox = None
        for prov in getattr(item, "prov", None) or []:
            bbox = getattr(prov, "bbox", None)
            if bbox is not None:
                break
        if bbox is None:
            unpositioned.append(text)
            continue
        origin_obj = getattr(bbox, "coord_origin", None)
        origin = str(getattr(origin_obj, "value", origin_obj) or "").upper()
        # BOTTOMLEFT grows upward, so negate to get a top-down reading order.
        top = -float(bbox.t) if origin == "BOTTOMLEFT" else float(bbox.t)
        height = abs(float(bbox.b) - float(bbox.t))
        positioned.append((top, float(bbox.l), height, index, text))

    if not positioned and not unpositioned:
        return None

    positioned.sort(key=lambda r: (r[0], r[1], r[3]))
    rows: list[list[tuple[float, int, str]]] = []
    row_top: float | None = None
    row_tol: float = 6.0
    for top, left, height, index, text in positioned:
        tol = max(6.0, 0.5 * height)
        if row_top is None or abs(top - row_top) > max(row_tol, tol):
            rows.append([(left, index, text)])
            row_top = top
            row_tol = tol
        else:
            rows[-1].append((left, index, text))
            row_tol = max(row_tol, tol)

    parts: list[str] = []
    for row in rows:
        row.sort(key=lambda c: (c[0], c[1]))
        cells = [html_lib.escape(c[2]) for c in row]
        parts.append("<p>" + (" | ".join(cells) if len(cells) > 1 else cells[0]) + "</p>")
    for text in unpositioned:
        parts.append(f"<p>{html_lib.escape(text)}</p>")
    return "<html><body>" + "".join(parts) + "</body></html>"


def _ocr_image_to_html(
    data: bytes,
    filename: str,
    min_width: int = 120,
    min_height: int = 60,
) -> str | None:
    """Run Docling RapidOCR on image bytes and return an HTML fragment (or None if skipped/empty)."""
    dims = _image_dimensions(data)
    if dims is None:
        return None
    w, h = dims
    if w < min_width or h < min_height:
        return None

    try:
        conv = _get_ocr_converter()
        res = conv.convert(DocumentStream(name=filename, stream=BytesIO(data)))
        ocr_doc = res.document
        plain_check = ocr_doc.export_to_markdown(image_mode=ImageRefMode.PLACEHOLDER)
        plain_clean = re.sub(r"<!--\s*image\s*-->", "", plain_check).strip()
        if plain_clean:
            raw_html = ocr_doc.export_to_html(image_mode=ImageRefMode.PLACEHOLDER)
        else:
            raw_html = _ocr_texts_to_html(ocr_doc)
            if raw_html is None:
                return None
        frag_soup = BeautifulSoup(raw_html, "html.parser")
        for tag in frag_soup(["script", "style", "img", "figure"]):
            tag.decompose()
        # Demote headings inside OCR snippets so they don't break email heading hierarchy.
        for htag in frag_soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
            htag.name = "p"
        body = frag_soup.body
        inner = "".join(str(c) for c in body.children).strip() if body else str(frag_soup).strip()
        if not inner:
            return None
        label = html_lib.escape(filename)
        return f"<blockquote><p><strong>[Image OCR: {label}]</strong></p>{inner}</blockquote>"
    except Exception:
        return None


def _is_valid_pil_image(data: bytes) -> bool:
    try:
        with Image.open(BytesIO(data)) as img:
            img.verify()
        return True
    except Exception:
        return False


def _decode_text_part(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        raw = part.get_payload()
        return str(raw) if isinstance(raw, str) else ""
    charset = part.get_content_charset()
    for enc in (charset, "utf-8", "cp1252", "latin-1"):
        if not enc:
            continue
        try:
            return payload.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", errors="replace")


def _extract_mime_parts(
    msg: Message,
) -> tuple[list[str], list[str], dict[str, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Walk an RFC 5322 Message without descending into nested message/rfc822 attachments."""
    html_parts: list[str] = []
    plain_parts: list[str] = []
    cid_lookup: dict[str, dict[str, Any]] = {}
    loc_lookup: dict[str, dict[str, Any]] = {}
    name_lookup: dict[str, dict[str, Any]] = {}
    inline_entries: list[dict[str, Any]] = []
    attachments: list[dict[str, Any]] = []

    def _visit(node: Message, is_root: bool = False) -> None:
        ctype = (node.get_content_type() or "").lower()
        disp = (node.get_content_disposition() or "").lower()
        filename = node.get_filename()

        if not is_root and ctype == "message/rfc822":
            sub_payload = node.get_payload()
            if isinstance(sub_payload, list) and sub_payload:
                raw_bytes = sub_payload[0].as_bytes()
            elif isinstance(sub_payload, Message):
                raw_bytes = sub_payload.as_bytes()
            else:
                raw_bytes = node.get_payload(decode=True) or b""
            safe_name = _safe_filename(filename, f"nested_{len(attachments) + 1}.eml")
            if not safe_name.lower().endswith(".eml"):
                safe_name += ".eml"
            attachments.append(
                {"filename": safe_name, "mime": "message/rfc822", "data": raw_bytes}
            )
            return

        if node.is_multipart():
            for child in node.get_payload() or []:
                if isinstance(child, Message):
                    _visit(child, is_root=False)
            return

        cid_raw = node.get("Content-ID")
        clean_cid = cid_raw.strip().strip("<>") if cid_raw else ""
        content_loc = (node.get("Content-Location") or "").strip()

        if ctype == "text/html" and disp != "attachment" and not filename:
            text = _decode_text_part(node)
            if text.strip():
                html_parts.append(text)
            return
        if ctype == "text/plain" and disp != "attachment" and not filename:
            text = _decode_text_part(node)
            if text.strip():
                plain_parts.append(text)
            return

        payload = node.get_payload(decode=True)
        if not payload:
            return

        mime, ext = _sniff_mime(payload, filename, ctype)
        is_inline = bool(
            clean_cid
            or content_loc
            or disp == "inline"
            or (disp == "" and mime.startswith("image/"))
        )

        if is_inline and mime in _PIL_IMAGE_MIMES and _is_valid_pil_image(payload):
            safe_name = _safe_filename(
                filename, f"inline_{len(inline_entries) + 1}{ext or '.png'}"
            )
            if not Path(safe_name).suffix and ext:
                safe_name += ext
            entry = {
                "id": len(inline_entries),
                "filename": safe_name,
                "mime": mime,
                "data": payload,
                "cid": clean_cid,
                "content_location": content_loc,
                "used": False,
            }
            inline_entries.append(entry)
            if clean_cid:
                cid_lookup.setdefault(clean_cid.lower(), entry)
            if content_loc:
                loc_lookup.setdefault(content_loc.lower(), entry)
            if filename:
                name_lookup.setdefault(filename.lower(), entry)
            name_lookup.setdefault(safe_name.lower(), entry)
            return

        safe_name = _safe_filename(filename, f"attachment_{len(attachments) + 1}{ext}")
        if not Path(safe_name).suffix and ext:
            safe_name += ext
        attachments.append({"filename": safe_name, "mime": mime, "data": payload})

    _visit(msg, is_root=True)
    inline_lookups = {"cid": cid_lookup, "loc": loc_lookup, "name": name_lookup}
    return html_parts, plain_parts, inline_lookups, inline_entries, attachments


def _to_data_uri(mime: str, data: bytes) -> str:
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _rewrite_html_body(
    html_body: str,
    inline_lookup: dict[str, dict[str, Any]],
    allow_remote_images: bool,
    ocr_images: bool = False,
    ocr_min_width: int = 120,
    ocr_min_height: int = 60,
) -> str:
    """Resolve local cid:/Content-Location images to data: URIs, strip trackers, and optionally OCR."""
    soup = BeautifulSoup(html_body, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    def _insert_ocr_after(img_tag: Any, raw_bytes: bytes, filename: str) -> None:
        if not ocr_images:
            return
        snippet = _ocr_image_to_html(
            raw_bytes,
            filename=filename,
            min_width=ocr_min_width,
            min_height=ocr_min_height,
        )
        if snippet:
            frag = BeautifulSoup(snippet, "html.parser")
            img_tag.insert_after(frag)

    for idx, img in enumerate(list(soup.find_all("img")), start=1):
        src = (img.get("src") or "").strip()
        if not src:
            img.decompose()
            continue

        cid_lookup = inline_lookup["cid"]
        loc_lookup = inline_lookup["loc"]
        name_lookup = inline_lookup["name"]
        matched: dict[str, Any] | None = None
        src_lower = src.lower()
        if src_lower.startswith("cid:"):
            cid_key = unquote(src[4:]).strip().strip("<>").lower()
            matched = cid_lookup.get(cid_key) or name_lookup.get(cid_key)
        elif src_lower in loc_lookup:
            matched = loc_lookup[src_lower]
        elif Path(src).name.lower() in name_lookup and not src_lower.startswith(
            ("http://", "https://", "data:", "file:")
        ):
            matched = name_lookup[Path(src).name.lower()]

        if matched is not None:
            matched["used"] = True
            img["src"] = _to_data_uri(matched["mime"], matched["data"])
            _insert_ocr_after(img, matched["data"], matched["filename"])
            continue

        if src_lower.startswith("data:image/"):
            if ";base64," in src_lower:
                try:
                    raw = base64.b64decode(src.split(",", 1)[1], validate=False)
                    if _is_valid_pil_image(raw):
                        _insert_ocr_after(img, raw, f"embedded_image_{idx}.png")
                        continue
                except Exception:
                    pass
            img.decompose()
            continue

        if not allow_remote_images:
            alt = (img.get("alt") or "").strip()
            if alt:
                img.replace_with(alt)
            else:
                img.decompose()

    body_el = soup.body
    if body_el is not None:
        return "".join(str(child) for child in body_el.children)
    return str(soup)


def _assemble_email_html(
    msg: Message,
    stem: str,
    extract_attachments: bool,
    list_attachments: bool,
    allow_remote_images: bool,
    output_dir: Path | None,
    ocr_images: bool = False,
    ocr_min_width: int = 120,
    ocr_min_height: int = 60,
) -> bytes:
    """Build self-contained HTML representing headers, body with inline images, and attachments."""
    html_parts, plain_parts, inline_lookup, inline_entries, attachments = _extract_mime_parts(msg)

    sections: list[str] = []

    subject = _clean_header(msg.get("Subject"))
    if subject:
        sections.append(f"<h1>{html_lib.escape(subject)}</h1>")

    header_lines: list[str] = []
    for label in ("From", "To", "Cc", "Date"):
        val = _clean_header(msg.get(label))
        if val:
            header_lines.append(f"<p><strong>{label}:</strong> {html_lib.escape(val)}</p>")
    if header_lines:
        sections.append("\n".join(header_lines))

    if html_parts:
        for part_html in html_parts:
            rewritten = _rewrite_html_body(
                part_html,
                inline_lookup=inline_lookup,
                allow_remote_images=allow_remote_images,
                ocr_images=ocr_images,
                ocr_min_width=ocr_min_width,
                ocr_min_height=ocr_min_height,
            )
            if rewritten.strip():
                sections.append(rewritten)
    elif plain_parts:
        for part_plain in plain_parts:
            paras = [p.strip() for p in re.split(r"\r?\n\s*\r?\n", part_plain) if p.strip()]
            for para in paras:
                escaped = "<br/>".join(html_lib.escape(line) for line in para.splitlines())
                sections.append(f"<p>{escaped}</p>")

    unused_inline = [entry for entry in inline_entries if not entry["used"]]
    if unused_inline:
        imgs_html = []
        for entry in unused_inline:
            uri = _to_data_uri(entry["mime"], entry["data"])
            alt = html_lib.escape(entry["filename"])
            imgs_html.append(f'<p><img src="{uri}" alt="{alt}"/></p>')
            if ocr_images:
                ocr_frag = _ocr_image_to_html(
                    entry["data"],
                    filename=entry["filename"],
                    min_width=ocr_min_width,
                    min_height=ocr_min_height,
                )
                if ocr_frag:
                    imgs_html.append(ocr_frag)
        sections.append("\n".join(imgs_html))

    saved_map: dict[int, Path] = {}
    if extract_attachments and attachments:
        base_out = output_dir if output_dir is not None else Path.cwd()
        att_dir = base_out / f"{stem}_attachments"
        att_dir.mkdir(parents=True, exist_ok=True)
        for idx, att in enumerate(attachments):
            dest = _unique_path(att_dir, att["filename"])
            dest.write_bytes(att["data"])
            saved_map[idx] = dest

    if list_attachments and attachments:
        items_html: list[str] = []
        ocr_att_blocks: list[str] = []
        for idx, att in enumerate(attachments):
            label = f"{att['filename']} ({att['mime']})"
            if idx in saved_map:
                rel = saved_map[idx].name
                label += f" [saved: {stem}_attachments/{rel}]"
            items_html.append(f"<li>{html_lib.escape(label)}</li>")
            if ocr_images and att["mime"] in _PIL_IMAGE_MIMES and _is_valid_pil_image(att["data"]):
                ocr_frag = _ocr_image_to_html(
                    att["data"],
                    filename=att["filename"],
                    min_width=ocr_min_width,
                    min_height=ocr_min_height,
                )
                if ocr_frag:
                    ocr_att_blocks.append(ocr_frag)
        sections.append(
            f"<h2>Attachments</h2>\n<ul>\n{''.join(items_html)}\n</ul>"
            + ("\n" + "\n".join(ocr_att_blocks) if ocr_att_blocks else "")
        )

    full_html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'></head><body>\n"
        + "\n".join(sections)
        + "\n</body></html>"
    )
    return full_html.encode("utf-8")


class RichEmailDocumentBackend(DeclarativeDocumentBackend):
    """Docling email backend handling both .msg and .eml with inline PictureItems & attachments."""

    def __init__(
        self,
        in_doc: InputDocument,
        path_or_stream: BytesIO | Path,
        options: EmailBackendOptions | None = None,
    ):
        if options is None:
            options = EmailBackendOptions()
        super().__init__(in_doc, path_or_stream, options)
        self.options = options
        self.valid = False
        self.is_msg = False
        self.eml_bytes: bytes = b""
        self.msg: Message | None = None

        try:
            if isinstance(path_or_stream, BytesIO):
                raw = path_or_stream.getvalue()
            elif isinstance(path_or_stream, Path):
                raw = path_or_stream.read_bytes()
            else:
                raise TypeError(f"Unsupported input type: {type(path_or_stream)}")

            self.is_msg = raw.startswith(_MSG_MAGIC)
            self.eml_bytes = _msg_bytes_to_eml_bytes(raw) if self.is_msg else raw
            self.msg = email.message_from_bytes(self.eml_bytes, policy=policy.default)
            self.valid = self.msg is not None
        except Exception as exc:
            raise DocumentLoadError(
                f"Could not initialize rich email backend for {self.document_hash}."
            ) from exc

    def is_valid(self) -> bool:
        return self.valid

    @classmethod
    def supports_pagination(cls) -> bool:
        return False

    @classmethod
    def supported_formats(cls) -> set[InputFormat]:
        return {InputFormat.EMAIL}

    def convert(self) -> DoclingDocument:
        if not self.is_valid() or self.msg is None:
            raise RuntimeError(f"Cannot convert email {self.document_hash}: backend invalid.")

        stem = self.file.stem or "email"
        out_dir: Path | None = _CONFIG["output_dir"]

        if self.is_msg and _CONFIG["save_eml"] and self.eml_bytes:
            target_dir = out_dir if out_dir is not None else Path.cwd()
            target_dir.mkdir(parents=True, exist_ok=True)
            (target_dir / f"{stem}.eml").write_bytes(self.eml_bytes)

        html_bytes = _assemble_email_html(
            self.msg,
            stem=stem,
            extract_attachments=bool(_CONFIG["extract_attachments"]),
            list_attachments=bool(_CONFIG["list_attachments"]),
            allow_remote_images=bool(_CONFIG["allow_remote_images"]),
            output_dir=out_dir,
            ocr_images=bool(_CONFIG["ocr_images"]),
            ocr_min_width=int(_CONFIG["ocr_min_width"]),
            ocr_min_height=int(_CONFIG["ocr_min_height"]),
        )

        html_in_doc = InputDocument(
            path_or_stream=BytesIO(html_bytes),
            format=InputFormat.HTML,
            backend=HTMLDocumentBackend,
            filename=f"{stem}.html",
        )
        html_backend = HTMLDocumentBackend(
            in_doc=html_in_doc,
            path_or_stream=BytesIO(html_bytes),
            options=HTMLBackendOptions(
                fetch_images=True,
                add_title=False,
                infer_furniture=False,
            ),
        )
        doc = html_backend.convert()
        doc.name = stem
        doc.origin = DocumentOrigin(
            filename=self.file.name or (f"{stem}.msg" if self.is_msg else f"{stem}.eml"),
            mimetype="message/rfc822",
            binary_hash=self.document_hash,
        )
        return doc


def _install_rich_email_backend() -> None:
    """Patch DocumentConverter so InputFormat.EMAIL always uses RichEmailDocumentBackend."""
    orig_init = DocumentConverter.__init__

    def _patched_init(self: DocumentConverter, allowed_formats=None, format_options=None):
        opts = dict(format_options) if format_options else {}
        if allowed_formats is None or InputFormat.EMAIL in allowed_formats:
            opts[InputFormat.EMAIL] = EmailFormatOption(backend=RichEmailDocumentBackend)
        return orig_init(self, allowed_formats=allowed_formats, format_options=opts)

    DocumentConverter.__init__ = _patched_init  # type: ignore[method-assign]


def _parse_min_size(spec: str) -> tuple[int, int]:
    parts = spec.lower().split("x", 1)
    if len(parts) != 2:
        raise ValueError(f"Expected WxH (e.g. 120x60), got: {spec}")
    return max(0, int(parts[0])), max(0, int(parts[1]))


def _parse_wrapper_flags(
    argv: list[str],
) -> tuple[list[str], dict[str, Any]]:
    opts: dict[str, Any] = {
        "extract_attachments": False,
        "list_attachments": True,
        "allow_remote_images": False,
        "save_eml": False,
        "eml_only": False,
        "ocr_images": False,
        "ocr_min_width": 120,
        "ocr_min_height": 60,
        "output_dir": None,
    }

    cleaned: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--extract-attachments":
            opts["extract_attachments"] = True
            i += 1
        elif arg == "--no-list-attachments":
            opts["list_attachments"] = False
            i += 1
        elif arg == "--allow-remote-images":
            opts["allow_remote_images"] = True
            i += 1
        elif arg == "--save-eml":
            opts["save_eml"] = True
            i += 1
        elif arg == "--eml-only":
            opts["eml_only"] = True
            i += 1
        elif arg == "--ocr-images":
            opts["ocr_images"] = True
            i += 1
        elif arg == "--ocr-min-size" and i + 1 < len(argv):
            opts["ocr_min_width"], opts["ocr_min_height"] = _parse_min_size(argv[i + 1])
            i += 2
        elif arg.startswith("--ocr-min-size="):
            opts["ocr_min_width"], opts["ocr_min_height"] = _parse_min_size(arg.split("=", 1)[1])
            i += 1
        else:
            if arg in ("-o", "--output") and i + 1 < len(argv):
                opts["output_dir"] = Path(argv[i + 1])
            elif arg.startswith("--output="):
                opts["output_dir"] = Path(arg.split("=", 1)[1])
            cleaned.append(arg)
            i += 1

    return cleaned, opts


def _run_eml_only(cleaned_args: list[str], output_dir: Path | None, extract_attachments: bool) -> int:
    """Convert .msg files directly to .eml (plus optional attachment extraction) without Docling export."""
    inputs: list[Path] = []
    skip_next = False
    for arg in cleaned_args:
        if skip_next:
            skip_next = False
            continue
        if arg in ("-o", "--output"):
            skip_next = True
            continue
        if arg.startswith("-"):
            continue
        p = Path(arg)
        if p.is_dir():
            inputs.extend(sorted(p.glob("*.msg")))
        elif p.is_file():
            inputs.append(p)
        else:
            sys.stderr.write(f"Error: Input path not found: {arg}\n")
            return 1

    if not inputs:
        sys.stderr.write("Error: No .msg files found.\n")
        return 1

    for src in inputs:
        raw = src.read_bytes()
        eml_bytes = _msg_bytes_to_eml_bytes(raw) if raw.startswith(_MSG_MAGIC) else raw
        target_dir = output_dir if output_dir is not None else src.parent
        target_dir.mkdir(parents=True, exist_ok=True)
        out_eml = target_dir / f"{src.stem}.eml"
        out_eml.write_bytes(eml_bytes)
        if extract_attachments:
            parsed = email.message_from_bytes(eml_bytes, policy=policy.default)
            _, _, _, _, attachments = _extract_mime_parts(parsed)
            if attachments:
                att_dir = target_dir / f"{src.stem}_attachments"
                att_dir.mkdir(parents=True, exist_ok=True)
                for att in attachments:
                    _unique_path(att_dir, att["filename"]).write_bytes(att["data"])
        print(f"Converted: {out_eml}")
    return 0


def main() -> None:
    cleaned_args, opts = _parse_wrapper_flags(sys.argv[1:])

    if opts["eml_only"]:
        raise SystemExit(_run_eml_only(cleaned_args, opts["output_dir"], opts["extract_attachments"]))

    _CONFIG.update(
        {
            "extract_attachments": opts["extract_attachments"],
            "list_attachments": opts["list_attachments"],
            "allow_remote_images": opts["allow_remote_images"],
            "save_eml": opts["save_eml"],
            "ocr_images": opts["ocr_images"],
            "ocr_min_width": opts["ocr_min_width"],
            "ocr_min_height": opts["ocr_min_height"],
            "output_dir": opts["output_dir"],
        }
    )

    _install_rich_email_backend()

    is_meta_flag = any(
        a in ("-h", "--help", "--version", "options", "convert-remote") for a in cleaned_args
    )

    if cleaned_args and not is_meta_flag:
        if "--from" not in cleaned_args and not any(a.startswith("--from=") for a in cleaned_args):
            cleaned_args.extend(["--from", "email"])
        if "--image-export-mode" not in cleaned_args and not any(
            a.startswith("--image-export-mode=") for a in cleaned_args
        ):
            cleaned_args.extend(["--image-export-mode", "referenced"])

    sys.argv = [sys.argv[0], *cleaned_args]
    from docling.cli.main import app

    app()


if __name__ == "__main__":
    main()
