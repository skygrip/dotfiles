#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "pytest",
# ]
# ///
"""
Unit tests for pii_clean.py (minimal cleaner and invariant verifier).

Run:
    PYTHONDONTWRITEBYTECODE=1 uv run --with pytest pytest -p no:cacheprovider test_pii_clean.py
"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pii_clean  # noqa: E402


def _raw(file: str, line_num: int, line_text: str, text: str, category: str, confidence: float = 0.99) -> dict:
    col_start = line_text.index(text)
    return {
        "file": file,
        "line_num": line_num,
        "end_line": line_num,
        "col_start": col_start,
        "col_end": col_start + len(text),
        "line_len": len(line_text),
        "category": category,
        "confidence": confidence,
        "text": text,
    }


def test_strip_scaffolding_reanchors_and_flags_internal_markup(tmp_path: Path):
    doc = tmp_path / "email.md"
    lines = [
        "Contact **Alice Smith** via [alice@example.org](mailto:alice@example.org).",
        "Phone: +**61 412 555 839** or **",
        "Bare link: https://",
    ]
    doc.write_text("\n".join(lines) + "\n", encoding="utf-8")

    raw_rows = [
        _raw("email.md", 1, lines[0], "**Alice Smith**", "PRIVATE_PERSON"),
        _raw("email.md", 1, lines[0], "[alice@example.org](mailto:alice@example.org).", "PRIVATE_EMAIL"),
        _raw("email.md", 2, lines[1], "+**61 412 555 839**", "PRIVATE_PHONE"),
        _raw("email.md", 2, lines[1], "**", "PRIVATE_PERSON"),
        _raw("email.md", 3, lines[2], "https://", "PRIVATE_URL"),
    ]

    clean, errors = pii_clean.clean_findings(raw_rows, corpus_root=tmp_path)
    passed, failures, warnings = pii_clean.verify_artefacts(raw_rows, clean, errors, corpus_root=tmp_path)

    assert passed is True, failures
    assert warnings == []
    assert [(r["category"], r["text"], r["normalized_span"]) for r in clean] == [
        ("PRIVATE_PERSON", "Alice Smith", False),
        ("PRIVATE_EMAIL", "alice@example.org", False),
        ("PRIVATE_PHONE", "+61 412 555 839", True),
    ]
    assert lines[0][clean[0]["col_start"]:clean[0]["col_end"]] == "Alice Smith"
    assert lines[0][clean[1]["col_start"]:clean[1]["col_end"]] == "alice@example.org"
    assert lines[1][clean[2]["col_start"]:clean[2]["col_end"]] == "+**61 412 555 839"


def test_minimal_known_format_validation_preserves_categories(tmp_path: Path):
    doc = tmp_path / "ops.md"
    lines = [
        "Emails: alice@example.org and not_an_email",
        "URLs: https://portal.example.net/ | 203.0.113.42 | 999.1.1.1 | .7.14",
        "Phones: (650) 555-2948 | 12345 | 2026-11-01 | 203.0.113.42",
        "Dates: 1984-11-04 | August 25 | 88 | 21 | .7.14",
    ]
    doc.write_text("\n".join(lines) + "\n", encoding="utf-8")

    raw_rows = [
        _raw("ops.md", 1, lines[0], "alice@example.org", "PRIVATE_EMAIL"),
        _raw("ops.md", 1, lines[0], "not_an_email", "PRIVATE_EMAIL"),
        _raw("ops.md", 2, lines[1], "https://portal.example.net/", "PRIVATE_URL"),
        _raw("ops.md", 2, lines[1], "203.0.113.42", "PRIVATE_URL"),
        _raw("ops.md", 2, lines[1], "999.1.1.1", "PRIVATE_URL"),
        _raw("ops.md", 2, lines[1], ".7.14", "PRIVATE_URL"),
        _raw("ops.md", 3, lines[2], "(650) 555-2948", "PRIVATE_PHONE"),
        _raw("ops.md", 3, lines[2], "12345", "PRIVATE_PHONE"),
        _raw("ops.md", 3, lines[2], "2026-11-01", "PRIVATE_PHONE"),
        _raw("ops.md", 3, lines[2], "203.0.113.42", "PRIVATE_PHONE"),
        _raw("ops.md", 4, lines[3], "1984-11-04", "PRIVATE_DATE"),
        _raw("ops.md", 4, lines[3], "August 25", "PRIVATE_DATE"),
        _raw("ops.md", 4, lines[3], "88", "PRIVATE_DATE"),
        _raw("ops.md", 4, lines[3], "21", "PRIVATE_DATE"),
        _raw("ops.md", 4, lines[3], ".7.14", "PRIVATE_DATE"),
    ]

    clean, errors = pii_clean.clean_findings(raw_rows, corpus_root=tmp_path)
    passed, failures, _ = pii_clean.verify_artefacts(raw_rows, clean, errors, corpus_root=tmp_path)

    assert passed is True, failures
    assert [(r["category"], r["text"]) for r in clean] == [
        ("PRIVATE_EMAIL", "alice@example.org"),
        ("PRIVATE_URL", "https://portal.example.net/"),
        ("PRIVATE_URL", "203.0.113.42"),
        ("PRIVATE_PHONE", "(650) 555-2948"),
        ("PRIVATE_DATE", "1984-11-04"),
        ("PRIVATE_DATE", "August 25"),
    ]
    assert clean[1]["entity_key"] == "url:portal.example.net"
    drop_rules = {e["rule"] for e in errors if e["action"] == "DROP"}
    assert drop_rules == {
        "invalid_email_shape",
        "invalid_ipv4_octet",
        "version_fragment",
        "phone_digit_count",
        "iso_date_not_phone",
        "ipv4_not_phone",
        "invalid_date_shape",
        "version_not_date",
    }


def test_same_line_entity_key_merge_and_cross_line_retention(tmp_path: Path):
    doc = tmp_path / "phones.txt"
    lines = [
        "Call +61 412 555 839 or +61412555839 (Marcus Sterling)",
        "Repeat: +61 412 555 839",
    ]
    doc.write_text("\n".join(lines) + "\n", encoding="utf-8")

    raw_rows = [
        _raw("phones.txt", 1, lines[0], "+61 412 555 839", "PRIVATE_PHONE"),
        _raw("phones.txt", 1, lines[0], "+61412555839", "PRIVATE_PHONE"),
        _raw("phones.txt", 1, lines[0], "Marcus Sterling", "PRIVATE_PERSON"),
        {**_raw("phones.txt", 1, lines[0], "Marcus Sterling", "PRIVATE_PERSON"), "text": "Marcus", "col_end": lines[0].index("Marcus Sterling") + 6},
        _raw("phones.txt", 2, lines[1], "+61 412 555 839", "PRIVATE_PHONE"),
    ]

    clean, errors = pii_clean.clean_findings(raw_rows, corpus_root=tmp_path)
    passed, failures, _ = pii_clean.verify_artefacts(raw_rows, clean, errors, corpus_root=tmp_path)

    assert passed is True, failures
    assert len(clean) == 3
    assert clean[0]["entity_key"] == "phone:+61412555839"
    assert clean[0]["merged_from"] == ["+61412555839"]
    assert clean[1]["text"] == "Marcus Sterling"
    assert clean[1]["merged_from"] == ["Marcus"]
    assert clean[2]["line_num"] == 2


def test_cli_end_to_end_and_verify_only_catches_tampering(tmp_path: Path, monkeypatch, capsys):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    sample = corpus / "note.txt"
    line = "Email: alice@example.org on 2026-11-01"
    sample.write_text(line + "\n", encoding="utf-8")

    raw_path = tmp_path / "raw.jsonl"
    raw_rows = [
        _raw("note.txt", 1, line, "alice@example.org", "PRIVATE_EMAIL"),
        _raw("note.txt", 1, line, "2026-11-01", "PRIVATE_DATE"),
    ]
    pii_clean.write_jsonl(raw_path, raw_rows)
    out_dir = tmp_path / "cleaned"

    monkeypatch.setattr(
        sys, "argv",
        ["pii_clean.py", str(raw_path), "-o", str(out_dir), "--corpus-root", str(corpus), "--drop-categories", "PRIVATE_DATE"],
    )
    try:
        pii_clean.main()
    except SystemExit as exc:
        assert exc.code == 0

    assert "Complete (PASS)" in capsys.readouterr().err
    clean_rows = pii_clean.read_jsonl(out_dir / "clean_findings.jsonl")
    assert len(clean_rows) == 1 and clean_rows[0]["category"] == "PRIVATE_EMAIL"

    # --verify-only passes on untouched artefacts
    monkeypatch.setattr(
        sys, "argv",
        ["pii_clean.py", str(raw_path), "-o", str(out_dir), "--corpus-root", str(corpus), "--drop-categories", "PRIVATE_DATE", "--verify-only"],
    )
    try:
        pii_clean.main()
    except SystemExit as exc:
        assert exc.code == 0
    assert "Verify: PASS" in capsys.readouterr().err

    # Tamper with col_start -> --verify-only MUST fail
    clean_rows[0]["col_start"] = 0
    pii_clean.write_jsonl(out_dir / "clean_findings.jsonl", clean_rows)
    try:
        pii_clean.main()
    except SystemExit as exc:
        assert exc.code == 1
    assert "Offset re-anchoring failed" in capsys.readouterr().err
