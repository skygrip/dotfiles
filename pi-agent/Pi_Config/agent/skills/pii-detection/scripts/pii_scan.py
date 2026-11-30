#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "transformers",
#     "torch",
# ]
# ///
"""
OpenAI Privacy Filter - Contextual PII Scanner
Scans files, directories, or stdin in a single whole-document pass using
openai/privacy-filter (128K token context, stride=128) with CSV/JSONL export.
"""

import argparse
import bisect
import csv
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

import torch
from transformers import AutoModelForTokenClassification, AutoTokenizer, logging as hf_logging, pipeline

# Ensure Windows terminal prints UTF-8 properly
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

MODEL_ID = "openai/privacy-filter"

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", "build", ".tox",
}

SKIP_FILENAMES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "uv.lock",
    "Cargo.lock", "poetry.lock", "composer.lock",
}


def is_binary_file(path: Path, sample_bytes: int = 8192) -> bool:
    """Detect binary files by checking for null bytes in the initial chunk."""
    with open(path, "rb") as f:
        return b"\x00" in f.read(sample_bytes)


def build_line_offsets(text: str) -> list[int]:
    """Return 0-based character start offset for every line in text."""
    offsets = [0]
    idx = text.find("\n")
    while idx != -1:
        offsets.append(idx + 1)
        idx = text.find("\n", idx + 1)
    return offsets


def offset_to_line(offsets: list[int], char_pos: int) -> int:
    """Map a 0-based character offset to a 1-based line number."""
    return bisect.bisect_right(offsets, char_pos)


def decode_bioes_spans(entities: list, text: str) -> list[dict]:
    """Decode raw BIOES (B-/I-/E-/S-) token predictions into clean, trimmed entity spans."""
    if not entities:
        return []

    spans = []
    current = None

    for e in entities:
        raw_tag = e.get("entity") or e.get("entity_group") or ""
        if len(raw_tag) > 2 and raw_tag[0] in ("B", "I", "E", "S") and raw_tag[1] == "-":
            prefix, cat = raw_tag[0], raw_tag[2:].upper()
        else:
            prefix, cat = "S", raw_tag.upper()

        start = int(e.get("start", 0))
        end = int(e.get("end", start))
        score = float(e.get("score", 0.0))
        token_span = {"category": cat, "start": start, "end": end, "scores": [score]}

        if prefix == "S":
            if current:
                spans.append(current)
                current = None
            spans.append(token_span)
        elif prefix == "B":
            if current:
                spans.append(current)
            current = token_span
        elif prefix in ("I", "E"):
            if current and current["category"] == cat and start <= current["end"]:
                current["end"] = max(current["end"], end)
                current["scores"].append(score)
                if prefix == "E":
                    spans.append(current)
                    current = None
            else:
                if current:
                    spans.append(current)
                if prefix == "E":
                    spans.append(token_span)
                    current = None
                else:
                    current = token_span

    if current:
        spans.append(current)

    results = []
    for m in spans:
        s, e = m["start"], m["end"]
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        span_text = text[s:e]
        if span_text:
            results.append({
                "category": m["category"],
                "start": s,
                "end": e,
                "score": sum(m["scores"]) / len(m["scores"]),
                "text": span_text,
            })
    return results


def scan_text(
    source_label: str,
    filename: str,
    text: str,
    classifier,
    min_conf: float = 0.75,
    exclude_categories: set[str] | None = None,
) -> list[dict]:
    """Run single-pass whole-document PII detection and map spans to line numbers."""
    if not text.strip():
        return []

    excluded = exclude_categories or set()
    raw_entities = classifier(text, aggregation_strategy="none")
    if not raw_entities:
        return []

    line_offsets = build_line_offsets(text)
    raw_lines = text.splitlines()
    findings = []

    for m in decode_bioes_spans(raw_entities, text):
        if m["score"] < min_conf or m["category"] in excluded:
            continue
        start_line = offset_to_line(line_offsets, m["start"])
        end_line = offset_to_line(line_offsets, max(m["start"], m["end"] - 1))
        line_idx = min(len(raw_lines) - 1, max(0, start_line - 1))

        findings.append({
            "file": source_label,
            "filename": filename,
            "line_num": start_line,
            "end_line": end_line,
            "category": m["category"],
            "confidence": round(m["score"], 4),
            "text": m["text"],
            "line_content": raw_lines[line_idx] if raw_lines else "",
        })

    return findings


def format_summary_line(source_label: str, findings: list[dict]) -> str:
    """Format a compact 1-line category summary for -q/--summary-only mode."""
    if not findings:
        return f"[CLEAN] {source_label}: No PII detected."
    cats: dict[str, int] = {}
    for f in findings:
        cats[f["category"]] = cats.get(f["category"], 0) + 1
    cat_str = ", ".join(f"{k}={v}" for k, v in sorted(cats.items()))
    return f"[FLAGGED] {source_label}: {len(findings)} ({cat_str})"


def format_grep_output(
    source_label: str,
    text: str,
    findings: list[dict],
    context: int = 1,
    remaining_limit: int | None = None,
) -> int:
    """Print bounded grep-style contextual findings. Returns count printed."""
    if not findings:
        return 0

    lines = text.splitlines()
    lines_with_findings: dict[int, list[dict]] = {}
    printed = 0

    for f in findings:
        if remaining_limit is not None and printed >= remaining_limit:
            break
        lines_with_findings.setdefault(f["line_num"], []).append(f)
        printed += 1

    if not lines_with_findings:
        return 0

    print(f"\n{'=' * 75}")
    print(f"  FILE: {source_label}")
    print(f"{'=' * 75}")

    for line_num, ents in sorted(lines_with_findings.items()):
        labels_summary = ", ".join(
            f"{e['category']} ({e['confidence']:.0%}): '{e['text']}'" for e in ents
        )
        print(f"\n{source_label}:{line_num}: [{labels_summary}]")
        print("-" * 75)

        start_idx = max(0, line_num - 1 - context)
        for i in range(start_idx, line_num - 1):
            print(f"  {i + 1:3d}- {lines[i]}")

        print(f"> {line_num:3d}: {lines[line_num - 1]}")

        end_idx = min(len(lines), line_num + context)
        for i in range(line_num, end_idx):
            print(f"  {i + 1:3d}- {lines[i]}")

    return printed


def iter_target_files(paths: list[str], max_file_bytes: int) -> tuple[list[Path], int, int]:
    """Discover unique scannable text files. Returns (files, skipped_count, unreadable_count)."""
    discovered: list[Path] = []
    seen: set[Path] = set()
    skipped = 0
    unreadable = 0

    for raw in paths:
        p = Path(raw)
        if not p.exists():
            print(f"[WARN] Path does not exist: {p}", file=sys.stderr)
            unreadable += 1
            continue

        if p.is_file():
            candidates = [p]
        else:
            candidates = []
            for root, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                for fname in sorted(files):
                    candidates.append(Path(root) / fname)

        for fp in candidates:
            try:
                resolved = fp.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                if fp.name in SKIP_FILENAMES:
                    skipped += 1
                    continue
                size = fp.stat().st_size
                if size == 0:
                    skipped += 1
                    continue
                if size > max_file_bytes:
                    print(
                        f"[SKIP] {fp} ({size / 1024:.0f} KB > limit; pre-filter with DuckDB or rg)",
                        file=sys.stderr,
                    )
                    skipped += 1
                    continue
                if is_binary_file(fp):
                    skipped += 1
                    continue
            except OSError as exc:
                print(f"[WARN] Cannot read {fp}: {exc}", file=sys.stderr)
                unreadable += 1
                continue
            discovered.append(fp)

    return discovered, skipped, unreadable


def resolve_device(device_arg: str) -> tuple[str, int | str, torch.dtype]:
    """Resolve target inference device and dtype across NVIDIA CUDA, Intel XPU, Apple MPS, and CPU."""
    if device_arg == "auto":
        if torch.cuda.is_available():
            device_arg = "cuda"
        elif hasattr(torch, "xpu") and torch.xpu.is_available():
            device_arg = "xpu"
        elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            device_arg = "mps"
        else:
            device_arg = "cpu"

    if device_arg == "cuda":
        dtype = torch.bfloat16 if torch.cuda.is_available() and torch.cuda.is_bf16_supported() else torch.float16
        return "cuda", 0, dtype
    if device_arg == "xpu":
        return "xpu", "xpu", torch.bfloat16
    if device_arg == "mps":
        return "mps", "mps", torch.float16
    return "cpu", -1, torch.float32


def load_classifier(device_arg: str, local_files_only: bool, max_tokens: int = 8192):
    """Initialize openai/privacy-filter with clean logging and cross-vendor GPU/CPU selection."""
    hf_logging.set_verbosity_error()
    dev_name, device, dtype = resolve_device(device_arg)
    print(f"[*] Loading {MODEL_ID} (device={dev_name}, dtype={str(dtype).split('.')[-1]}, max_tokens={max_tokens}, offline={local_files_only})...", file=sys.stderr)

    tokenizer = AutoTokenizer.from_pretrained(MODEL_ID, local_files_only=local_files_only)
    if max_tokens > 0:
        tokenizer.model_max_length = min(tokenizer.model_max_length, max_tokens)
    model = AutoModelForTokenClassification.from_pretrained(
        MODEL_ID, dtype=dtype, local_files_only=local_files_only
    )
    return pipeline(
        task="token-classification",
        model=model,
        tokenizer=tokenizer,
        device=device,
        stride=128,
    )


def main():
    parser = argparse.ArgumentParser(
        description="Whole-document contextual PII scanner powered by openai/privacy-filter"
    )
    parser.add_argument("paths", nargs="+", help="File(s), directory(s), or '-' to read from stdin")
    parser.add_argument("-C", "--context", type=int, default=1, help="Context lines before/after (default: 1)")
    parser.add_argument("--min-confidence", type=float, default=0.75, help="Minimum confidence 0.0-1.0 (default: 0.75)")
    parser.add_argument("--limit", type=int, default=50, help="Max findings printed to stdout; 0=unlimited (default: 50)")
    parser.add_argument("-q", "--summary-only", action="store_true", help="Print per-file counts only")
    parser.add_argument("--output-csv", type=str, default="", help="Export all findings to CSV (always created)")
    parser.add_argument("--output-jsonl", type=str, default="", help="Export all findings to JSONL (always created)")
    parser.add_argument("--max-file-kb", type=int, default=400, help="Skip files larger than N KB (default: 400)")
    parser.add_argument("--max-tokens", type=int, default=8192, help="Sliding-window token cap; 0=full 128K (default: 8192)")
    parser.add_argument("--device", choices=["auto", "cpu", "cuda", "xpu", "mps"], default="auto", help="Inference device")
    parser.add_argument("--exclude-categories", type=str, default="", help="Comma-separated categories to ignore (e.g. PRIVATE_DATE)")
    parser.add_argument("--local-files-only", action="store_true", help="Use cached HF weights only (offline mode)")
    parser.add_argument("--fail-on-findings", action="store_true", help="Exit with code 2 if any PII is detected")
    args = parser.parse_args()

    exclude_cats = {c.strip().upper() for c in args.exclude_categories.split(",") if c.strip()}

    try:
        classifier = load_classifier(args.device, args.local_files_only, args.max_tokens)
    except Exception as exc:
        print(
            f"[ERROR] Failed to load {MODEL_ID}: {exc}\n"
            f"[HINT] Fall back to Stage 1 (DuckDB) + Stage 2 (rg) for air-gapped/offline triage.",
            file=sys.stderr,
        )
        sys.exit(1)

    skipped_count = 0
    unreadable_count = 0
    targets: list[Path | None]

    if args.paths == ["-"]:
        targets = [None]
    else:
        files, skipped_count, unreadable_count = iter_target_files(args.paths, args.max_file_kb * 1024)
        if not files:
            print("[!] No scannable text files found.", file=sys.stderr)
            sys.exit(1)
        targets = files

    all_findings: list[dict] = []
    flagged_files = 0
    scanned_files = 0
    printed_total = 0
    limit = None if args.limit <= 0 else args.limit

    for target in targets:
        if target is None:
            label, fname, text = "<stdin>", "<stdin>", sys.stdin.read()
        else:
            try:
                text = target.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                print(f"[WARN] Cannot read {target}: {exc}", file=sys.stderr)
                unreadable_count += 1
                continue
            label, fname = str(target), target.name

        scanned_files += 1
        findings = scan_text(label, fname, text, classifier, args.min_confidence, exclude_cats)
        all_findings.extend(findings)

        if findings:
            flagged_files += 1
            if args.summary_only:
                print(format_summary_line(label, findings))
            else:
                rem = None if limit is None else max(0, limit - printed_total)
                if rem is None or rem > 0:
                    printed_total += format_grep_output(label, text, findings, args.context, rem)
        else:
            print(f"[CLEAN] {label}: No PII detected.")

    if limit is not None and len(all_findings) > printed_total and not args.summary_only:
        print(f"\n[!] Stdout truncated at --limit {limit} ({len(all_findings) - printed_total} more findings; export via --output-csv/--output-jsonl).")

    extra = [s for s in (f"skipped: {skipped_count}" if skipped_count else "", f"unreadable: {unreadable_count}" if unreadable_count else "") if s]
    extra_str = f" ({', '.join(extra)})" if extra else ""

    print(f"\n{'=' * 75}")
    print(f"SCAN COMPLETE: {len(all_findings)} PII entities found across {flagged_files}/{scanned_files} files{extra_str}.")
    print(f"{'=' * 75}")

    csv_fields = ["file", "line_num", "end_line", "category", "confidence", "text", "line_content"]
    if args.output_csv:
        out_csv = Path(args.output_csv)
        out_csv.parent.mkdir(parents=True, exist_ok=True)
        with open(out_csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=csv_fields)
            w.writeheader()
            for row in all_findings:
                w.writerow({k: row[k] for k in csv_fields})
        print(f"[+] Exported {len(all_findings)} findings to CSV: {out_csv}")

    if args.output_jsonl:
        out_jsonl = Path(args.output_jsonl)
        out_jsonl.parent.mkdir(parents=True, exist_ok=True)
        with open(out_jsonl, "w", encoding="utf-8") as f:
            for item in all_findings:
                f.write(json.dumps(item) + "\n")
        print(f"[+] Exported {len(all_findings)} findings to JSONL: {out_jsonl}")

    if args.fail_on_findings and all_findings:
        sys.exit(2)


if __name__ == "__main__":
    main()
