#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "pytest",
# ]
# ///
"""
High-value unit tests for pii_scan.py.
Runs in milliseconds with zero PyTorch, Hugging Face, or network dependencies
because pii_scan.py lazily imports torch/transformers inside load_classifier().

Run:
    PYTHONDONTWRITEBYTECODE=1 uv run --with pytest pytest -p no:cacheprovider test_pii_scan.py
"""

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

# Import sibling pii_scan.py regardless of current working directory
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pii_scan


# ---------------------------------------------------------------------------
# 1. File classification & skip_reason
# ---------------------------------------------------------------------------

def test_is_binary_file_detects_null_bytes_and_allows_utf8(tmp_path: Path):
    text_file = tmp_path / "unicode.txt"
    text_file.write_text("José García-López — Frieda Müller — 東京都\n", encoding="utf-8")
    bin_file = tmp_path / "payload.bin"
    bin_file.write_bytes(b"header\x00binary_data")

    assert pii_scan.is_binary_file(text_file) is False
    assert pii_scan.is_binary_file(bin_file) is True


def test_skip_reason_all_categories(tmp_path: Path):
    lock = tmp_path / "package-lock.json"
    lock.write_text("{}", encoding="utf-8")
    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")
    big = tmp_path / "big.log"
    big.write_text("x" * 2048, encoding="utf-8")
    binary = tmp_path / "img.dat"
    binary.write_bytes(b"\x89PNG\x00\x00")
    normal = tmp_path / "credentials"
    normal.write_text("owner = Kenji Takahashi\n", encoding="utf-8")

    assert pii_scan.skip_reason(lock, max_file_bytes=1024) == "lockfile"
    assert pii_scan.skip_reason(empty, max_file_bytes=1024) == "empty"
    assert "> limit" in (pii_scan.skip_reason(big, max_file_bytes=1024) or "")
    assert pii_scan.skip_reason(binary, max_file_bytes=1024) == "binary"
    assert pii_scan.skip_reason(normal, max_file_bytes=1024) is None


# ---------------------------------------------------------------------------
# 2. Line-offset alignment (including CRLF, form-feed \f, Unicode \u2028)
# ---------------------------------------------------------------------------

def test_split_lines_with_offsets_stays_aligned_on_exotic_linebreaks():
    text = "line1\nline2\r\npage1\fpage2\u2028last_line"
    lines, offsets = pii_scan.split_lines_with_offsets(text)

    assert lines == ["line1", "line2", "page1", "page2", "last_line"]
    assert len(lines) == len(offsets)
    for line, off in zip(lines, offsets):
        assert text[off : off + len(line)] == line


# ---------------------------------------------------------------------------
# 3. BIOES span decoding (core model post-processing)
# ---------------------------------------------------------------------------

def test_decode_bioes_merges_subwords_and_splits_adjacent_space_separated_entities():
    text = "Cc: samir.patel91@example.net chloe.dubois77@example.org for Jordan Mercer"
    raw = [
        {"entity": "B-private_email", "start": 3, "end": 18, "score": 0.99},
        {"entity": "I-private_email", "start": 18, "end": 25, "score": 0.95},
        {"entity": "E-private_email", "start": 25, "end": 29, "score": 1.00},
        # Leading BPE space starts right at 29, touching previous entity end=29
        {"entity": "B-private_email", "start": 29, "end": 52, "score": 0.98},
        {"entity": "E-private_email", "start": 52, "end": 56, "score": 1.00},
        {"entity": "B-private_person", "start": 60, "end": 67, "score": 0.90},
        {"entity": "E-private_person", "start": 67, "end": 74, "score": 1.00},
    ]

    spans = pii_scan.decode_bioes_spans(raw, text)

    assert [s["text"] for s in spans] == [
        "samir.patel91@example.net",
        "chloe.dubois77@example.org",
        "Jordan Mercer",
    ]
    assert [s["category"] for s in spans] == [
        "PRIVATE_EMAIL",
        "PRIVATE_EMAIL",
        "PRIVATE_PERSON",
    ]
    # Trimmed start offsets must exclude leading BPE spaces
    for s in spans:
        assert text[s["start"] : s["end"]] == s["text"]
    assert spans[2]["score"] == pytest.approx(0.95)


def test_decode_bioes_handles_standalone_s_tags_orphans_and_whitespace_spans():
    text = "Alice Bob   900-11-2222"
    raw = [
        {"entity": "S-private_person", "start": 0, "end": 5, "score": 0.99},
        {"entity": "S-private_person", "start": 5, "end": 9, "score": 0.97},
        # Whitespace-only noise token should be dropped
        {"entity": "S-secret", "start": 9, "end": 12, "score": 0.99},
        # Orphan I- followed by E- (e.g. stride boundary continuation) should stitch
        {"entity": "I-account_number", "start": 12, "end": 18, "score": 0.90},
        {"entity": "E-account_number", "start": 18, "end": 23, "score": 1.00},
    ]

    spans = pii_scan.decode_bioes_spans(raw, text)
    assert [(s["category"], s["text"]) for s in spans] == [
        ("PRIVATE_PERSON", "Alice"),
        ("PRIVATE_PERSON", "Bob"),
        ("ACCOUNT_NUMBER", "900-11-2222"),
    ]


def test_decode_bioes_does_not_fuse_backward_sliding_window_jump():
    # Window 1 leaves an unclosed B- at [40, 46]; Window 2 restarts earlier at [10, 15] with I-
    text = "x" * 10 + "Alice" + (" " * 25) + "Marcus"
    raw = [
        {"entity": "B-private_person", "start": 40, "end": 46, "score": 0.92},
        {"entity": "I-private_person", "start": 10, "end": 15, "score": 0.90},
    ]
    spans = pii_scan.decode_bioes_spans(raw, text)
    assert [(s["start"], s["end"], s["text"]) for s in spans] == [
        (40, 46, "Marcus"),
        (10, 15, "Alice"),
    ]


def test_dedupe_window_spans_collapses_exact_and_partial_overlaps_and_keeps_adjacent():
    spans = [
        # Exact sliding-window duplicate (higher score 0.99 should win)
        {"category": "PRIVATE_EMAIL", "start": 10, "end": 30, "score": 0.95, "text": "alice@example.org"},
        {"category": "PRIVATE_EMAIL", "start": 10, "end": 30, "score": 0.99, "text": "alice@example.org"},
        # Clipped boundary partial duplicate ("Marcus" inside "Marcus Sterling")
        {"category": "PRIVATE_PERSON", "start": 50, "end": 56, "score": 0.98, "text": "Marcus"},
        {"category": "PRIVATE_PERSON", "start": 50, "end": 65, "score": 0.93, "text": "Marcus Sterling"},
        # Partial wobble overlap on same category (longer wins)
        {"category": "PRIVATE_ADDRESS", "start": 100, "end": 120, "score": 0.94, "text": "1422 Victoria Street"},
        {"category": "PRIVATE_ADDRESS", "start": 110, "end": 140, "score": 0.92, "text": "ria Street, Potts Point, NSW"},
        # Adjacent non-overlapping same-category span must stay separate
        {"category": "PRIVATE_EMAIL", "start": 31, "end": 48, "score": 0.97, "text": "bob@example.org"},
        # Overlapping DIFFERENT category must stay separate
        {"category": "PRIVATE_PERSON", "start": 10, "end": 15, "score": 0.91, "text": "alice"},
    ]
    deduped, total_dups = pii_scan.dedupe_window_spans(spans)

    assert total_dups == 3
    assert [(s["category"], s["start"], s["end"], s["window_dups"]) for s in deduped] == [
        ("PRIVATE_PERSON", 10, 15, 0),
        ("PRIVATE_EMAIL", 10, 30, 1),
        ("PRIVATE_EMAIL", 31, 48, 0),
        ("PRIVATE_PERSON", 50, 65, 1),
        ("PRIVATE_ADDRESS", 110, 140, 1),
    ]
    # Exact dup kept higher confidence score
    assert deduped[1]["score"] == pytest.approx(0.99)


# ---------------------------------------------------------------------------
# 4. Line snippet truncation & offset metadata
# ---------------------------------------------------------------------------

def test_line_snippet_passthrough_and_centered_truncation():
    short = "email: alice@example.org"
    snip, off, trunc = pii_scan.line_snippet(short, 7, 24, max_len=300)
    assert (snip, off, trunc) == (short, 0, False)

    needle = "alice@example.org"
    long_line = ("a" * 250) + needle + ("z" * 250)
    snip, off, trunc = pii_scan.line_snippet(long_line, 250, 250 + len(needle), max_len=100)
    assert needle in snip
    assert trunc is True
    assert off > 0
    assert long_line[off : off + 100] == snip[3:-3]
    assert snip.startswith("...") and snip.endswith("...")
    assert len(snip) == 106  # 100 chars + "..." + "..."

    start_snip, start_off, start_trunc = pii_scan.line_snippet(needle + ("z" * 300), 0, len(needle), max_len=50)
    assert start_off == 0 and start_trunc is True
    assert not start_snip.startswith("...") and start_snip.endswith("...")

    end_snip, end_off, end_trunc = pii_scan.line_snippet(("a" * 300) + needle, 300, 300 + len(needle), max_len=50)
    assert end_off == len(("a" * 300) + needle) - 50 and end_trunc is True
    assert end_snip.startswith("...") and not end_snip.endswith("...")


# ---------------------------------------------------------------------------
# 5. scan_text (filtering, multiline context_after, blank fast-path)
# ---------------------------------------------------------------------------

def test_scan_text_multiline_context_after_and_filtering():
    text = (
        "Header line\n"
        "Apartment 12B, 88 Harbour View Road\n"
        "North Sydney, NSW 2060\n"
        "Australia\n"
        "After address line\n"
        "Date: 2026-11-01\n"
        "LowConf: Ghost\n"
    )
    addr_start = text.index("Apartment 12B")
    addr_end = text.index("Australia") + len("Australia")
    date_start = text.index("2026-11-01")
    low_start = text.index("Ghost")

    def fake_classifier(inp, aggregation_strategy="none"):
        assert aggregation_strategy == "none"
        return [
            {"entity": "B-private_address", "start": addr_start, "end": addr_start + 35, "score": 0.99},
            {"entity": "E-private_address", "start": addr_start + 35, "end": addr_end, "score": 0.99},
            {"entity": "S-private_date", "start": date_start, "end": date_start + 10, "score": 0.99},
            {"entity": "S-private_person", "start": low_start, "end": low_start + 5, "score": 0.50},
        ]

    findings = pii_scan.scan_text(
        "email.eml",
        text,
        fake_classifier,
        min_conf=0.75,
        exclude_categories={"PRIVATE_DATE"},
        context=1,
    )

    assert len(findings) == 1
    f = findings[0]
    assert f["line_num"] == 2
    assert f["end_line"] == 4
    assert f["col_start"] == 0
    assert f["col_end"] == len("Australia")
    assert f["char_start"] == addr_start
    assert f["char_end"] == addr_end
    assert f["line_len"] == len("Apartment 12B, 88 Harbour View Road")
    assert f["line_content_truncated"] is False
    assert f["snippet_offset"] == 0
    assert f["category"] == "PRIVATE_ADDRESS"
    assert f["context_before"] == ["Header line"]
    # Must slice AFTER end_line (line 4 -> line 5), NOT after start_line (line 2 -> line 3)
    assert f["context_after"] == ["After address line"]

    # Default context is now 0 (omits context arrays)
    no_ctx = pii_scan.scan_text("email.eml", text, fake_classifier)
    assert "context_before" not in no_ctx[0]
    assert "context_after" not in no_ctx[0]


def test_scan_text_filters_low_confidence_before_dedup():
    text = "Contact Marcus Sterling today"
    start = text.index("Marcus Sterling")

    def fake_clf(_inp, aggregation_strategy="none"):
        return [
            # Longer low-confidence span must NOT shadow shorter high-confidence span
            {"entity": "S-private_person", "start": start, "end": start + 15, "score": 0.40},
            {"entity": "S-private_person", "start": start, "end": start + 6, "score": 0.99},
        ]

    findings = pii_scan.scan_text("doc.txt", text, fake_clf, min_conf=0.75)
    assert len(findings) == 1
    assert findings[0]["text"] == "Marcus"
    assert findings[0]["col_start"] == start
    assert findings[0]["col_end"] == start + 6
    assert text[findings[0]["col_start"]:findings[0]["col_end"]] == "Marcus"


def test_scan_text_skips_classifier_on_whitespace_only():
    called = False

    def boom(_text, **_kwargs):
        nonlocal called
        called = True
        return []

    assert pii_scan.scan_text("blank.txt", "   \n\t\n", boom) == []
    assert called is False


# ---------------------------------------------------------------------------
# 6. iter_target_files (SKIP_DIRS, deduplication, skip/warn counts)
# ---------------------------------------------------------------------------

def test_iter_target_files_dedupes_skips_dirs_and_counts_accurately(tmp_path: Path, capsys):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "COMMIT_EDITMSG").write_text("secret leak", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "pkg.js").write_text("secret leak", encoding="utf-8")

    creds = tmp_path / "credentials"
    creds.write_text("user = Alice\n", encoding="utf-8")
    binary = tmp_path / "blob.bin"
    binary.write_bytes(b"\x00\x01\x02")
    big = tmp_path / "huge.log"
    big.write_text("a" * 2048, encoding="utf-8")
    missing = tmp_path / "missing.txt"

    # Pass both directory AND explicit duplicate file + missing path
    files, skipped, unreadable = pii_scan.iter_target_files(
        [str(tmp_path), str(creds), str(missing)],
        max_file_bytes=1024,
    )

    err = capsys.readouterr().err
    assert files == [creds]
    assert skipped == 2  # blob.bin + huge.log
    assert unreadable == 1  # missing.txt
    assert err.count("[SKIP]") == skipped
    assert err.count("[WARN]") == unreadable


# ---------------------------------------------------------------------------
# 7. resolve_device (CUDA bf16/fp16, Intel XPU, Apple MPS, CPU)
# ---------------------------------------------------------------------------

def _fake_torch(cuda=False, bf16=False, xpu=False, mps=False):
    return SimpleNamespace(
        bfloat16="bf16",
        float16="fp16",
        float32="fp32",
        cuda=SimpleNamespace(is_available=lambda: cuda, is_bf16_supported=lambda: bf16),
        xpu=SimpleNamespace(is_available=lambda: xpu),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: mps)),
    )


def test_resolve_device_priority_and_explicit_override():
    assert pii_scan.resolve_device(_fake_torch(cuda=True, bf16=True, xpu=True), "auto") == ("cuda", 0, "bf16")
    assert pii_scan.resolve_device(_fake_torch(cuda=True, bf16=False), "auto") == ("cuda", 0, "fp16")
    assert pii_scan.resolve_device(_fake_torch(xpu=True, mps=True), "auto") == ("xpu", "xpu", "bf16")
    assert pii_scan.resolve_device(_fake_torch(mps=True), "auto") == ("mps", "mps", "fp16")
    assert pii_scan.resolve_device(_fake_torch(), "auto") == ("cpu", -1, "fp32")
    # Explicit override ignores available GPU
    assert pii_scan.resolve_device(_fake_torch(cuda=True, bf16=True), "cpu") == ("cpu", -1, "fp32")


# ---------------------------------------------------------------------------
# 8. main() CLI contract: fail-fast & pure JSONL stdout / stderr separation
# ---------------------------------------------------------------------------

def test_main_fails_fast_without_loading_model_on_missing_path(monkeypatch, capsys):
    def should_not_run(*_args, **_kwargs):
        raise AssertionError("load_classifier should not be called when no files exist")

    monkeypatch.setattr(pii_scan, "load_classifier", should_not_run)
    monkeypatch.setattr(sys, "argv", ["pii_scan.py", "definitely_missing_12345.txt"])

    with pytest.raises(SystemExit) as exc:
        pii_scan.main()

    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "[WARN]" in captured.err


def test_main_empty_stdin_exits_cleanly_without_loading_model(monkeypatch, capsys):
    def should_not_run(*_args, **_kwargs):
        raise AssertionError("load_classifier should not be called on empty stdin")

    monkeypatch.setattr(pii_scan, "load_classifier", should_not_run)
    monkeypatch.setattr(sys, "argv", ["pii_scan.py", "-"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("   \n"))

    pii_scan.main()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "0 findings" in captured.err


def test_main_streams_pure_jsonl_to_stdout_and_summary_to_stderr(tmp_path: Path, monkeypatch, capsys):
    sample = tmp_path / "note.txt"
    sample.write_text("Owner: Alice Smith\nEmail: alice@example.org\n", encoding="utf-8")

    def fake_loader(_device, _max_tokens):
        def fake_clf(text, aggregation_strategy="none"):
            s = text.index("alice@example.org")
            return [
                {"entity": "S-private_email", "start": s, "end": s + 17, "score": 0.99},
                # Simulate sliding-window duplicate
                {"entity": "S-private_email", "start": s, "end": s + 17, "score": 0.95},
            ]
        return fake_clf

    monkeypatch.setattr(pii_scan, "load_classifier", fake_loader)
    monkeypatch.setattr(sys, "argv", ["pii_scan.py", str(sample)])

    pii_scan.main()
    captured = capsys.readouterr()

    out_lines = [l for l in captured.out.splitlines() if l.strip()]
    assert len(out_lines) == 1
    record = json.loads(out_lines[0])
    assert record["category"] == "PRIVATE_EMAIL"
    assert record["text"] == "alice@example.org"
    assert record["line_num"] == 2
    assert record["col_start"] == 7
    assert record["col_end"] == 24
    assert record["window_dups"] == 1
    assert "context_before" not in record
    assert "window_dups: 1" in captured.err
    assert "[*] Complete: 1 findings across 1/1 files (window_dups: 1)." in captured.err


def test_main_writes_output_file_and_manifest(tmp_path: Path, monkeypatch, capsys):
    sample = tmp_path / "doc.txt"
    sample.write_text("Email: alice@example.org\n", encoding="utf-8")
    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")
    out_file = tmp_path / "out" / "raw.jsonl"
    manifest_file = tmp_path / "out" / "manifest.jsonl"

    def fake_loader(_device, _max_tokens):
        def fake_clf(text, aggregation_strategy="none"):
            s = text.index("alice@example.org")
            return [{"entity": "S-private_email", "start": s, "end": s + 17, "score": 0.99}]
        return fake_clf

    monkeypatch.setattr(pii_scan, "load_classifier", fake_loader)
    monkeypatch.setattr(
        sys, "argv",
        ["pii_scan.py", str(tmp_path), "-o", str(out_file), "--manifest", str(manifest_file), "-C", "1"],
    )

    pii_scan.main()
    captured = capsys.readouterr()
    assert captured.out == ""
    rows = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1
    assert rows[0]["context_before"] == []
    manifest = [json.loads(line) for line in manifest_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    statuses = {Path(m["file"]).name: m["status"] for m in manifest}
    assert statuses == {"doc.txt": "scanned", "empty.txt": "skipped"}
