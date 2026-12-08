#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""
Minimal, deterministic cleaner and invariant verifier for pii_scan.py JSONL output.

Strictly preserves the 8 upstream openai/privacy-filter categories (never mutates
raw JSONL in place, never invents rows, never applies domain-specific retyping):
  1. Strip markdown/edge scaffolding and re-anchor col_start/col_end
  2. Obvious known-format checks (email shape, phone digits/non-date, date year/month,
     URL non-bare-scheme/non-version/valid-IPv4-octets)
  3. Canonical entity_key normalisation & same-line collision/nested-span dedup
  4. Logged mutations (errors.csv) + strict accounting & offset verification
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ALLOWED_CATEGORIES = {
    "PRIVATE_PERSON",
    "PRIVATE_EMAIL",
    "PRIVATE_PHONE",
    "PRIVATE_ADDRESS",
    "ACCOUNT_NUMBER",
    "PRIVATE_DATE",
    "PRIVATE_URL",
    "SECRET",
}

RE_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
RE_IPV4 = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?::(\d{1,5}))?$")
RE_VERSION = re.compile(r"^[vV]?\.?\d+(?:\.\d+){1,2}(?:-[A-Za-z0-9._-]+)?$")
RE_BARE_SCHEME = re.compile(r"^(?:https?|ftp|mailto|tel):/*$", re.IGNORECASE)
RE_ISO_DATE = re.compile(r"^\d{4}[-/]\d{2}[-/]\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?Z?)?$")
RE_YEAR_4 = re.compile(r"\b(?:19|20)\d{2}\b")
RE_MONTH_DAY = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b.{0,12}\b\d{1,2}\b"
    r"|\b\d{1,2}\b.{0,8}\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b",
    re.IGNORECASE,
)


class SourceCache:
    def __init__(self, corpus_root: Path | None):
        self.corpus_root = corpus_root.resolve() if corpus_root else None
        self._cache: dict[str, list[str] | None] = {}

    def get_line(self, file_ref: str, line_num: int) -> str | None:
        if not file_ref or file_ref == "<stdin>":
            return None
        if file_ref not in self._cache:
            p = Path(file_ref)
            if not p.is_file() and self.corpus_root is not None:
                p = self.corpus_root / p
            if p.is_file():
                try:
                    raw = p.read_text(encoding="utf-8", errors="replace")
                    self._cache[file_ref] = [
                        seg.rstrip("\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029")
                        for seg in raw.splitlines(keepends=True)
                    ]
                except OSError:
                    self._cache[file_ref] = None
            else:
                self._cache[file_ref] = None
        lines = self._cache[file_ref]
        if lines is None or line_num < 1 or line_num > len(lines):
            return None
        return lines[line_num - 1]


def strip_inline_markup(s: str) -> str:
    out = re.sub(r"\*\*|__|~~|`", "", s)
    out = re.sub(r"\]\((?:mailto|https?|tel):[^)]*\)", "", out, flags=re.IGNORECASE)
    return out.strip()


def trim_edge_scaffolding(text: str, category: str) -> tuple[str, int, int, bool]:
    """Strip markdown/punctuation scaffolding at span edges. Returns (cleaned, l_trim, r_trim, internal_stripped)."""
    orig = text
    left, right = 0, len(text)

    m_md = re.search(r"\]\((?:mailto|https?|tel):[^)]*\)?[.,;:\s]*$", text, flags=re.IGNORECASE)
    if m_md:
        right = m_md.start()

    left_chars = set(" \t\r\n*_`~[<{(\"'|")
    right_chars = set(" \t\r\n*_`~]>})\"'|,;:")
    if category in ("PRIVATE_URL", "PRIVATE_EMAIL", "PRIVATE_PHONE"):
        right_chars.add(".")

    while left < right and text[left] in left_chars:
        if category == "PRIVATE_PHONE" and text[left] == "(" and ")" in text[left:right]:
            break
        left += 1

    while right > left and text[right - 1] in right_chars:
        ch = text[right - 1]
        sub = text[left:right]
        if ch == ")" and sub.count("(") >= sub.count(")"):
            break
        right -= 1

    sliced = text[left:right]
    if "**" in sliced or "__" in sliced or "`" in sliced:
        cleaned = strip_inline_markup(sliced)
        if cleaned != sliced:
            return cleaned, left, len(orig) - right, True

    return sliced, left, len(orig) - right, False


def validate_known_format(text: str, category: str) -> tuple[bool, str]:
    """Apply minimal, logically obvious format checks without retyping."""
    if category == "PRIVATE_EMAIL":
        if not RE_EMAIL.match(text):
            return False, "invalid_email_shape"
    elif category == "PRIVATE_URL":
        m_ip = RE_IPV4.match(text)
        if m_ip and any(int(m_ip.group(i)) > 255 for i in range(1, 5)):
            return False, "invalid_ipv4_octet"
        if not m_ip and RE_VERSION.match(text):
            return False, "version_fragment"
    elif category == "PRIVATE_PHONE":
        if RE_ISO_DATE.match(text):
            return False, "iso_date_not_phone"
        if RE_IPV4.match(text):
            return False, "ipv4_not_phone"
        digits = re.sub(r"\D", "", text)
        if len(digits) < 7 or len(digits) > 15:
            return False, "phone_digit_count"
    elif category == "PRIVATE_DATE":
        if RE_VERSION.match(text):
            return False, "version_not_date"
        if not (RE_YEAR_4.search(text) or RE_MONTH_DAY.search(text)):
            return False, "invalid_date_shape"
    return True, ""


def compute_entity_key(category: str, text: str) -> str:
    t = text.strip()
    if category == "PRIVATE_EMAIL":
        return f"email:{t.lower()}"
    if category == "PRIVATE_PHONE":
        digits = re.sub(r"\D", "", t)
        return f"phone:{'+' if t.startswith('+') else ''}{digits}"
    if category == "PRIVATE_URL":
        u = re.sub(r"^(?:https?|ftp)://", "", t, flags=re.IGNORECASE)
        u = re.sub(r"^www\.", "", u, flags=re.IGNORECASE).rstrip("/").lower()
        return f"url:{u}"
    if category == "PRIVATE_ADDRESS":
        return f"address:{re.sub(r'[^a-z0-9]+', ' ', t.lower()).strip()}"
    return f"{category.lower()}:{re.sub(r'\s+', ' ', t).lower()}"


def _log_error(errors: list[dict], action: str, rule: str, rec: dict, old_text: str, new_text: str, note: str = "") -> None:
    errors.append({
        "action": action,
        "rule": rule,
        "raw_index": rec["raw_index"],
        "file": rec["file"],
        "line_num": rec["line_num"],
        "category": rec["category"],
        "old_text": old_text,
        "new_text": new_text,
        "note": note,
    })


def anchor_raw_row(raw: dict, raw_index: int, sources: SourceCache) -> dict:
    file_ref = str(raw.get("file", ""))
    line_num = int(raw.get("line_num", 1))
    end_line = int(raw.get("end_line", line_num))
    text = str(raw.get("text", ""))
    source_line = sources.get_line(file_ref, line_num)

    col_start = raw.get("col_start")
    col_end = raw.get("col_end")
    if (col_start is None or col_end is None) and source_line is not None and line_num == end_line:
        idx = source_line.find(text)
        if idx != -1:
            col_start, col_end = idx, idx + len(text)
    if col_start is None:
        col_start = 0
    if col_end is None:
        col_end = col_start + len(text)

    line_len = raw.get("line_len")
    if line_len is None and source_line is not None:
        line_len = len(source_line)

    return {
        "raw_index": raw_index,
        "file": file_ref,
        "line_num": line_num,
        "end_line": end_line,
        "col_start": int(col_start),
        "col_end": int(col_end),
        "line_len": int(line_len) if line_len is not None else None,
        "category": str(raw.get("category", "")).upper(),
        "confidence": float(raw.get("confidence", 0.0)),
        "text": text,
        "normalized_span": False,
        "merged_from": [],
        "entity_key": "",
        "window_dups": int(raw.get("window_dups", 0)),
    }


def clean_findings(
    raw_rows: list[dict],
    corpus_root: Path | None = None,
    drop_categories: set[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Clean raw pii_scan.py rows. Returns (clean_rows, errors)."""
    sources = SourceCache(corpus_root)
    dropped_cats = {c.upper() for c in (drop_categories or set())}
    errors: list[dict] = []
    by_line: dict[tuple[str, int], list[dict]] = defaultdict(list)

    for idx, raw in enumerate(raw_rows):
        rec = anchor_raw_row(raw, idx, sources)
        source_line = sources.get_line(rec["file"], rec["line_num"])
        old_text, cat = rec["text"], rec["category"]

        if cat in dropped_cats:
            _log_error(errors, "DROP", "drop_category_flag", rec, old_text, "", "Dropped via --drop-categories")
            continue

        cleaned, l_trim, r_trim, internal_stripped = trim_edge_scaffolding(old_text, cat)
        if not cleaned or len(cleaned) <= 1 or RE_BARE_SCHEME.match(cleaned):
            _log_error(errors, "DROP", "empty_or_scaffolding", rec, old_text, "", "Empty, single-char, or bare scheme")
            continue

        if cleaned != old_text:
            rec["text"] = cleaned
            rec["col_start"] += l_trim
            rec["col_end"] = max(rec["col_start"] if rec["line_num"] == rec["end_line"] else 0, rec["col_end"] - r_trim)
            if rec["line_num"] == rec["end_line"] and source_line is not None:
                if source_line[rec["col_start"]:rec["col_end"]] == cleaned:
                    rec["normalized_span"] = False
                elif internal_stripped:
                    rec["normalized_span"] = True
                else:
                    found = source_line.find(cleaned, max(0, rec["col_start"] - 4))
                    if found != -1 and abs(found - rec["col_start"]) <= 8:
                        rec["col_start"], rec["col_end"] = found, found + len(cleaned)
                        rec["normalized_span"] = False
                    else:
                        rec["normalized_span"] = True
            elif internal_stripped:
                rec["normalized_span"] = True
            _log_error(errors, "REPAIR", "strip_scaffolding", rec, old_text, cleaned,
                       "normalized_span=True" if rec["normalized_span"] else "re-anchored")

        ok, reason = validate_known_format(rec["text"], cat)
        if not ok:
            _log_error(errors, "DROP", reason, rec, rec["text"], "", "Failed format validation")
            continue

        rec["entity_key"] = compute_entity_key(cat, rec["text"])
        by_line[(rec["file"], rec["line_num"])].append(rec)

    # Same-line collision & nested same-category dedup (longest wins)
    clean_rows: list[dict] = []
    for _key, recs in sorted(by_line.items()):
        ordered = sorted(recs, key=lambda r: (-len(r["text"]), -r["confidence"], r["col_start"]))
        kept: list[dict] = []
        for rec in ordered:
            target = None
            rule = ""
            for existing in kept:
                if rec["entity_key"] == existing["entity_key"]:
                    target, rule = existing, "same_line_entity_key"
                    break
                if rec["category"] == existing["category"] and rec["col_start"] < existing["col_end"] and existing["col_start"] < rec["col_end"]:
                    target, rule = existing, "nested_same_category_span"
                    break

            if target is not None:
                if rec["text"] != target["text"] and rec["text"] not in target["merged_from"]:
                    target["merged_from"].append(rec["text"])
                _log_error(errors, "MERGE", rule, rec, rec["text"], target["text"],
                           f"Merged into col {target['col_start']}:{target['col_end']}")
            else:
                kept.append(rec)

        kept.sort(key=lambda r: (r["col_start"], r["col_end"], r["category"]))
        clean_rows.extend(kept)

    clean_rows.sort(key=lambda r: (r["file"], r["line_num"], r["col_start"], r["category"]))
    return clean_rows, errors


def verify_artefacts(
    raw_rows: list[dict],
    clean_rows: list[dict],
    error_rows: list[dict],
    corpus_root: Path | None = None,
    drop_categories: set[str] | None = None,
) -> tuple[bool, list[str], list[str]]:
    """Verify exact accounting, offset re-anchoring, category vocabulary, and same-line dedup."""
    failures: list[str] = []
    warnings: list[str] = []
    dropped_cats = {c.upper() for c in (drop_categories or set())}
    sources = SourceCache(corpus_root)

    # 1. Exact disjoint accounting: raw == kept + merged + dropped
    kept_ids = [int(r["raw_index"]) for r in clean_rows]
    merged_ids = [int(e["raw_index"]) for e in error_rows if e.get("action") == "MERGE"]
    dropped_ids = [int(e["raw_index"]) for e in error_rows if e.get("action") == "DROP"]
    kept_s, merged_s, dropped_s = set(kept_ids), set(merged_ids), set(dropped_ids)

    if len(kept_ids) != len(kept_s):
        failures.append(f"Duplicate raw_index in clean output ({len(kept_ids)} vs {len(kept_s)})")
    for name, overlap in (("KEPT/MERGE", kept_s & merged_s), ("KEPT/DROP", kept_s & dropped_s), ("MERGE/DROP", merged_s & dropped_s)):
        if overlap:
            failures.append(f"Accounting overlap ({name}): {sorted(overlap)[:5]}")
    if (kept_s | merged_s | dropped_s) != set(range(len(raw_rows))):
        failures.append(f"Accounting mismatch: raw={len(raw_rows)}, kept={len(kept_s)}, merged={len(merged_s)}, dropped={len(dropped_s)}")

    # 2. Category vocabulary
    bad_cats = sorted({r["category"] for r in clean_rows if r["category"] not in ALLOWED_CATEGORIES})
    if bad_cats:
        failures.append(f"Unknown categories: {bad_cats}")
    leaked = sorted({r["category"] for r in clean_rows if r["category"] in dropped_cats})
    if leaked:
        failures.append(f"Dropped categories still present: {leaked}")

    # 3. Same-line dedup & nested same-category spans
    seen_lk: set[tuple[str, int, str]] = set()
    dup_lk = 0
    by_line: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for r in clean_rows:
        lk = (r["file"], int(r["line_num"]), r["entity_key"])
        if lk in seen_lk:
            dup_lk += 1
        seen_lk.add(lk)
        by_line[(r["file"], int(r["line_num"]))].append(r)
    if dup_lk:
        failures.append(f"Found {dup_lk} same-line duplicate entity_key rows")

    nested = 0
    for recs in by_line.values():
        for i in range(len(recs)):
            for j in range(i + 1, len(recs)):
                a, b = recs[i], recs[j]
                if a["category"] == b["category"] and int(a["col_start"]) < int(b["col_end"]) and int(b["col_start"]) < int(a["col_end"]):
                    nested += 1
    if nested:
        failures.append(f"Found {nested} overlapping same-category spans on the same line")

    # 4. Offset re-anchoring
    mismatches = 0
    unchecked = 0
    for r in clean_rows:
        if int(r["line_num"]) != int(r.get("end_line", r["line_num"])):
            continue
        source_line = sources.get_line(r["file"], int(r["line_num"]))
        if source_line is None:
            unchecked += 1
            continue
        cs, ce = int(r["col_start"]), int(r["col_end"])
        if cs < 0 or ce > len(source_line) or cs > ce:
            mismatches += 1
            continue
        raw_slice = source_line[cs:ce]
        if r.get("normalized_span"):
            if strip_inline_markup(raw_slice) != r["text"]:
                mismatches += 1
        elif raw_slice != r["text"]:
            mismatches += 1

    if mismatches:
        failures.append(f"Offset re-anchoring failed on {mismatches} single-line rows")
    if unchecked and corpus_root is not None:
        warnings.append(f"{unchecked} rows had unreadable/missing source files under {corpus_root}")

    return len(failures) == 0, failures, warnings


def read_jsonl(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in fieldnames})


def read_csv(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def main():
    parser = argparse.ArgumentParser(
        description="Minimal cleaner and invariant verifier for pii_scan.py JSONL output."
    )
    parser.add_argument("raw_jsonl", help="Pristine raw findings JSONL emitted by pii_scan.py")
    parser.add_argument("-o", "--output-dir", required=True, help="Directory for clean_findings.jsonl and errors.csv")
    parser.add_argument("--corpus-root", type=str, default=None, help="Root directory for resolving source files during offset verification")
    parser.add_argument("--drop-categories", type=str, default="", help="Comma-separated categories to drop cleanly (e.g. PRIVATE_DATE)")
    parser.add_argument("--verify-only", action="store_true", help="Skip cleaning; verify existing artefacts in --output-dir against raw_jsonl")
    args = parser.parse_args()

    raw_path = Path(args.raw_jsonl)
    out_dir = Path(args.output_dir)
    corpus_root = Path(args.corpus_root) if args.corpus_root else None
    drop_cats = {c.strip().upper() for c in args.drop_categories.split(",") if c.strip()}

    if not raw_path.is_file():
        print(f"[ERROR] Raw findings file not found: {raw_path}", file=sys.stderr)
        sys.exit(1)

    raw_rows = read_jsonl(raw_path)

    if args.verify_only:
        clean_path = out_dir / "clean_findings.jsonl"
        if not clean_path.is_file():
            print(f"[ERROR] Missing {clean_path} for --verify-only", file=sys.stderr)
            sys.exit(1)
        clean_rows = read_jsonl(clean_path)
        error_rows = read_csv(out_dir / "errors.csv")
        passed, failures, warnings = verify_artefacts(raw_rows, clean_rows, error_rows, corpus_root, drop_cats)
        for w in warnings:
            print(f"[WARN] {w}", file=sys.stderr)
        for f_msg in failures:
            print(f"[FAIL] {f_msg}", file=sys.stderr)
        print(f"[*] Verify: {'PASS' if passed else 'FAIL'} (raw={len(raw_rows)}, clean={len(clean_rows)}, errors={len(error_rows)})", file=sys.stderr)
        sys.exit(0 if passed else 1)

    clean_rows, errors = clean_findings(raw_rows, corpus_root, drop_cats)
    passed, failures, warnings = verify_artefacts(raw_rows, clean_rows, errors, corpus_root, drop_cats)

    write_jsonl(out_dir / "clean_findings.jsonl", clean_rows)
    write_csv(
        out_dir / "errors.csv",
        ["action", "rule", "raw_index", "file", "line_num", "category", "old_text", "new_text", "note"],
        errors,
    )

    for w in warnings:
        print(f"[WARN] {w}", file=sys.stderr)
    for f_msg in failures:
        print(f"[FAIL] {f_msg}", file=sys.stderr)

    print(
        f"[*] Complete ({'PASS' if passed else 'FAIL'}): raw={len(raw_rows)} -> clean={len(clean_rows)} "
        f"(errors={len(errors)}, keys={len({(r['category'], r['entity_key']) for r in clean_rows})}).",
        file=sys.stderr,
    )
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
