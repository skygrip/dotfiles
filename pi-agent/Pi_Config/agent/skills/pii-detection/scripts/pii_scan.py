#!/usr/bin/env python3
"""
OpenAI Privacy Filter - Contextual PII Scanner (JSONL stdout)
Scans files, directories, or stdin using openai/privacy-filter (8K sliding window,
stride=128) and streams 1 JSON object per finding to stdout; diagnostics go to stderr.
Uses system UV Python's GPU-enabled torch + transformers (auto-reexecing if invoked from
an isolated project .venv without torch/transformers).
"""

import argparse
import bisect
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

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


def skip_reason(fp: Path, max_file_bytes: int) -> str | None:
    """Return human-readable skip reason if file should be skipped, else None."""
    if fp.name in SKIP_FILENAMES:
        return "lockfile"
    size = fp.stat().st_size
    if size == 0:
        return "empty"
    if size > max_file_bytes:
        return f"{size / 1024:.0f} KB > limit; pre-filter with DuckDB or rg"
    if is_binary_file(fp):
        return "binary"
    return None


def split_lines_with_offsets(text: str) -> tuple[list[str], list[int]]:
    """Split text into lines and matching 0-based start offsets (1:1 aligned on all line breaks)."""
    lines: list[str] = []
    offsets: list[int] = []
    pos = 0
    for segment in text.splitlines(keepends=True):
        offsets.append(pos)
        lines.append(segment.rstrip("\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"))
        pos += len(segment)
    return lines, offsets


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

        if prefix in ("I", "E") and current and current["category"] == cat and current["start"] < start <= current["end"]:
            current["end"] = max(current["end"], end)
            current["scores"].append(score)
        else:
            if current:
                spans.append(current)
            current = {"category": cat, "start": start, "end": end, "scores": [score]}

        if prefix in ("S", "E"):
            spans.append(current)
            current = None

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


def dedupe_window_spans(spans: list[dict]) -> tuple[list[dict], int]:
    """Collapse exact and partial/nested overlapping spans of the same category (stride=128 dedup).

    Keeps the longest span first (tie-breaking on highest score, then earliest start) so full
    entities win over window-clipped fragments while adjacent non-overlapping spans remain intact.
    """
    if not spans:
        return [], 0

    ordered = sorted(
        spans,
        key=lambda m: (m["category"], -(m["end"] - m["start"]), -m["score"], m["start"]),
    )
    kept_by_cat: dict[str, list[dict]] = {}
    total_dups = 0

    for m in ordered:
        cat = m["category"]
        bucket = kept_by_cat.setdefault(cat, [])
        overlapping = None
        for existing in bucket:
            if m["start"] < existing["end"] and existing["start"] < m["end"]:
                overlapping = existing
                break
        if overlapping is not None:
            overlapping["window_dups"] += 1
            total_dups += 1
        else:
            kept = dict(m)
            kept["window_dups"] = 0
            bucket.append(kept)

    result = [item for bucket in kept_by_cat.values() for item in bucket]
    result.sort(key=lambda m: (m["start"], m["end"], m["category"]))
    return result, total_dups


def line_snippet(line: str, col_start: int, col_end: int, max_len: int = 300) -> tuple[str, int, bool]:
    """Return (snippet, snippet_offset, truncated) for a line centered around [col_start, col_end)."""
    if len(line) <= max_len:
        return line, 0, False
    mid = (col_start + col_end) // 2
    s = max(0, mid - max_len // 2)
    e = min(len(line), s + max_len)
    s = max(0, e - max_len)
    prefix = "..." if s > 0 else ""
    suffix = "..." if e < len(line) else ""
    return f"{prefix}{line[s:e]}{suffix}", s, True


def scan_text(
    source_label: str,
    text: str,
    classifier,
    min_conf: float = 0.75,
    exclude_categories: set[str] | None = None,
    context: int = 0,
) -> list[dict]:
    """Run whole-document PII detection and return structured finding dicts with exact offsets."""
    if not text.strip():
        return []

    excluded = exclude_categories or set()
    raw_entities = classifier(text, aggregation_strategy="none")
    if not raw_entities:
        return []

    # Filter before overlap dedup so low-confidence noise never shadows a valid finding
    filtered = [
        m for m in decode_bioes_spans(raw_entities, text)
        if m["score"] >= min_conf and m["category"] not in excluded
    ]
    if not filtered:
        return []

    deduped, _ = dedupe_window_spans(filtered)
    raw_lines, line_offsets = split_lines_with_offsets(text)
    findings = []

    for m in deduped:
        char_start = m["start"]
        char_end = m["end"]
        start_line = bisect.bisect_right(line_offsets, char_start)
        end_line = bisect.bisect_right(line_offsets, max(char_start, char_end - 1))
        start_idx = min(len(raw_lines) - 1, max(0, start_line - 1))
        end_idx = min(len(raw_lines) - 1, max(0, end_line - 1))

        start_line_text = raw_lines[start_idx]
        end_line_text = raw_lines[end_idx]
        col_start = max(0, char_start - line_offsets[start_idx])
        if start_idx == end_idx:
            col_end = min(len(start_line_text), max(col_start, char_end - line_offsets[start_idx]))
            snippet_col_end = col_end
        else:
            col_end = min(len(end_line_text), max(0, char_end - line_offsets[end_idx]))
            snippet_col_end = len(start_line_text)

        snippet, snippet_offset, truncated = line_snippet(start_line_text, col_start, snippet_col_end)

        item = {
            "file": source_label,
            "line_num": start_line,
            "end_line": end_line,
            "col_start": col_start,
            "col_end": col_end,
            "char_start": char_start,
            "char_end": char_end,
            "line_len": len(start_line_text),
            "category": m["category"],
            "confidence": round(m["score"], 4),
            "text": m["text"],
            "window_dups": m["window_dups"],
            "line_content": snippet,
            "snippet_offset": snippet_offset,
            "line_content_truncated": truncated,
        }
        if context > 0:
            item["context_before"] = raw_lines[max(0, start_idx - context):start_idx]
            item["context_after"] = raw_lines[end_idx + 1:min(len(raw_lines), end_idx + 1 + context)]
        findings.append(item)

    return findings


def iter_target_files(
    paths: list[str],
    max_file_bytes: int,
    manifest_records: list[dict] | None = None,
) -> tuple[list[Path], int, int]:
    """Discover unique scannable text files. Returns (files, skipped_count, unreadable_count)."""
    discovered: list[Path] = []
    seen: set[Path] = set()
    skipped = 0
    unreadable = 0

    for raw in paths:
        p = Path(raw)
        if not p.exists():
            print(f"[WARN] Path does not exist: {p}", file=sys.stderr)
            if manifest_records is not None:
                manifest_records.append({"file": str(p), "status": "unreadable", "reason": "not found", "findings": 0, "window_dups": 0})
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
                reason = skip_reason(fp, max_file_bytes)
                if reason:
                    print(f"[SKIP] {fp} ({reason})", file=sys.stderr)
                    if manifest_records is not None:
                        manifest_records.append({"file": str(fp), "status": "skipped", "reason": reason, "findings": 0, "window_dups": 0})
                    skipped += 1
                    continue
            except OSError as exc:
                print(f"[WARN] Cannot read {fp}: {exc}", file=sys.stderr)
                if manifest_records is not None:
                    manifest_records.append({"file": str(fp), "status": "unreadable", "reason": str(exc), "findings": 0, "window_dups": 0})
                unreadable += 1
                continue
            discovered.append(fp)

    return discovered, skipped, unreadable


def resolve_device(torch_mod, device_arg: str):
    """Resolve target inference device and dtype across NVIDIA CUDA, Intel XPU, Apple MPS, and CPU."""
    if device_arg == "auto":
        if torch_mod.cuda.is_available():
            device_arg = "cuda"
        elif hasattr(torch_mod, "xpu") and torch_mod.xpu.is_available():
            device_arg = "xpu"
        elif hasattr(torch_mod.backends, "mps") and torch_mod.backends.mps.is_available():
            device_arg = "mps"
        else:
            device_arg = "cpu"

    if device_arg == "cuda":
        dtype = torch_mod.bfloat16 if torch_mod.cuda.is_available() and torch_mod.cuda.is_bf16_supported() else torch_mod.float16
        return "cuda", 0, dtype
    if device_arg == "xpu":
        return "xpu", "xpu", torch_mod.bfloat16
    if device_arg == "mps":
        return "mps", "mps", torch_mod.float16
    return "cpu", -1, torch_mod.float32


def load_classifier(device_arg: str, max_tokens: int = 8192):
    """Lazily import torch/transformers and initialize openai/privacy-filter."""
    import torch
    from transformers import AutoModelForTokenClassification, AutoTokenizer, logging as hf_logging, pipeline

    hf_logging.set_verbosity_error()
    dev_name, device, dtype = resolve_device(torch, device_arg)
    print(
        f"[*] Loading {MODEL_ID} (device={dev_name}, dtype={str(dtype).split('.')[-1]}, max_tokens={max_tokens})...",
        file=sys.stderr,
    )

    tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
    if max_tokens > 0:
        tokenizer.model_max_length = min(tokenizer.model_max_length, max_tokens)
    model = AutoModelForTokenClassification.from_pretrained(MODEL_ID, dtype=dtype)
    return pipeline(
        task="token-classification",
        model=model,
        tokenizer=tokenizer,
        device=device,
        stride=128,
    )


def main():
    parser = argparse.ArgumentParser(
        description="Contextual PII scanner powered by openai/privacy-filter (streams JSONL to stdout or -o FILE)"
    )
    parser.add_argument("paths", nargs="+", help="File(s), directory(s), or '-' to read from stdin")
    parser.add_argument("-o", "--output", type=str, default=None, help="Write UTF-8 JSONL output to FILE instead of stdout (safe on PowerShell)")
    parser.add_argument("--manifest", type=str, default=None, help="Write per-file coverage manifest JSONL (scanned/skipped/unreadable/finding counts)")
    parser.add_argument("-C", "--context", type=int, default=0, help="Include N context lines before/after in JSONL (default: 0; use -C 1 for interactive triage)")
    parser.add_argument("--min-confidence", type=float, default=0.75, help="Minimum confidence 0.0-1.0 (default: 0.75)")
    parser.add_argument("--exclude-categories", type=str, default="", help="Comma-separated categories to ignore (e.g. PRIVATE_DATE)")
    parser.add_argument("--max-file-kb", type=int, default=400, help="Skip files larger than N KB (default: 400)")
    parser.add_argument("--max-tokens", type=int, default=8192, help="Sliding-window token cap; 0=full 128K (default: 8192)")
    parser.add_argument("--device", choices=["auto", "cpu", "cuda", "xpu", "mps"], default="auto", help="Inference device")
    args = parser.parse_args()

    exclude_cats = {c.strip().upper() for c in args.exclude_categories.split(",") if c.strip()}
    skipped_count = 0
    unreadable_count = 0
    stdin_text: str | None = None
    manifest_records: list[dict] | None = [] if args.manifest else None
    targets: list[Path | None]

    # Fail fast before importing/loading PyTorch and 1.5B weights
    if args.paths == ["-"]:
        stdin_text = sys.stdin.read()
        if not stdin_text.strip():
            print("[*] Complete: 0 findings across 0/1 files.", file=sys.stderr)
            return
        targets = [None]
    else:
        files, skipped_count, unreadable_count = iter_target_files(
            args.paths, args.max_file_kb * 1024, manifest_records=manifest_records
        )
        if not files:
            if args.manifest and manifest_records is not None:
                mpath = Path(args.manifest)
                mpath.parent.mkdir(parents=True, exist_ok=True)
                with mpath.open("w", encoding="utf-8", newline="\n") as mf:
                    for rec in manifest_records:
                        mf.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print("[!] No scannable text files found.", file=sys.stderr)
            sys.exit(1)
        targets = files

    try:
        classifier = load_classifier(args.device, args.max_tokens)
    except Exception as exc:
        print(
            f"[ERROR] Failed to load {MODEL_ID}: {exc}\n"
            f"[HINT] Fall back to Stage 1 (DuckDB) + Stage 2 (rg) for air-gapped/offline triage.",
            file=sys.stderr,
        )
        sys.exit(1)

    total_findings = 0
    total_window_dups = 0
    flagged_files = 0
    scanned_files = 0

    out_fh = None
    try:
        if args.output:
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_fh = out_path.open("w", encoding="utf-8", newline="\n")
        stream = out_fh if out_fh is not None else sys.stdout

        for target in targets:
            if target is None:
                label, text = "<stdin>", stdin_text or ""
            else:
                try:
                    text = target.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:
                    print(f"[WARN] Cannot read {target}: {exc}", file=sys.stderr)
                    if manifest_records is not None:
                        manifest_records.append({"file": str(target), "status": "unreadable", "reason": str(exc), "findings": 0, "window_dups": 0})
                    unreadable_count += 1
                    continue
                label = str(target)

            scanned_files += 1
            findings = scan_text(label, text, classifier, args.min_confidence, exclude_cats, args.context)
            file_dups = sum(item.get("window_dups", 0) for item in findings)
            total_window_dups += file_dups
            if manifest_records is not None:
                manifest_records.append({
                    "file": label,
                    "status": "scanned",
                    "reason": "",
                    "findings": len(findings),
                    "window_dups": file_dups,
                })
            if findings:
                flagged_files += 1
                total_findings += len(findings)
                for item in findings:
                    stream.write(json.dumps(item, ensure_ascii=False) + "\n")
                stream.flush()
    except BrokenPipeError:
        # Allow clean truncation when piped into head/jq
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        sys.exit(0)
    finally:
        if out_fh is not None:
            out_fh.close()

    if args.manifest and manifest_records is not None:
        mpath = Path(args.manifest)
        mpath.parent.mkdir(parents=True, exist_ok=True)
        with mpath.open("w", encoding="utf-8", newline="\n") as mf:
            for rec in manifest_records:
                mf.write(json.dumps(rec, ensure_ascii=False) + "\n")

    extra = [
        s for s in (
            f"window_dups: {total_window_dups}" if total_window_dups else "",
            f"skipped: {skipped_count}" if skipped_count else "",
            f"unreadable: {unreadable_count}" if unreadable_count else "",
        )
        if s
    ]
    extra_str = f" ({', '.join(extra)})" if extra else ""
    print(
        f"[*] Complete: {total_findings} findings across {flagged_files}/{scanned_files} files{extra_str}.",
        file=sys.stderr,
    )


def _ensure_ml_runtime() -> None:
    """Re-exec under system UV Python when invoked from a project .venv lacking torch/transformers."""
    if os.environ.get("_PII_SCAN_REEXEC") == "1":
        return
    if importlib.util.find_spec("torch") is not None and importlib.util.find_spec("transformers") is not None:
        return

    uv_bin = shutil.which("uv")
    if not uv_bin:
        return

    for cmd in ([uv_bin, "python", "find", "--managed-python"], [uv_bin, "python", "find", "3.13"]):
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=5)
            candidate = Path(res.stdout.strip())
            if candidate.is_file() and candidate.resolve() != Path(sys.executable).resolve():
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if k not in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "UV_INTERNAL__PYTHONHOME", "__PYVENV_LAUNCHER__")
                }
                env["_PII_SCAN_REEXEC"] = "1"
                completed = subprocess.run([str(candidate), __file__, *sys.argv[1:]], env=env)
                sys.exit(completed.returncode)
        except Exception:
            continue


if __name__ == "__main__":
    _ensure_ml_runtime()
    main()
