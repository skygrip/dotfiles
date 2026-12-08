---
name: pii-detection
description: Audit logs, datasets, emails, and document corpora for PII (names, emails, phones, SSNs, cards, addresses, IPs, URLs, secrets) using openai/privacy-filter, pii_clean.py verification, DuckDB SQL, and ripgrep.
---

# PII & Sensitive Data Detection Reference

Automated discovery, minimal deterministic cleaning, invariant verification, and corpus triage of Personally Identifiable Information (PII) across logs, emails, customer tickets, JSON/CSV datasets, and document corpora using **`openai/privacy-filter`** (`pii_scan.py`), minimal span/format cleaning and verification (`pii_clean.py`), **DuckDB SQL**, and **ripgrep (`rg`)**.

---

## 1. Toolchain, Quarantine & Circuit Breakers

| Tool / Fast-Path | Operational Role & Capabilities | Safety Protocol / Circuit Breaker |
| :--- | :--- | :--- |
| **`uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py`** | Streams 1 JSONL finding per line with exact offsets and sliding-window dedup; diagnostics to `stderr` | Primary triage scanner for text, emails, and files (<400 KB); defaults to `-C 0` and supports `-o FILE` for UTF-8 safety on PowerShell. |
| **`uv run ~/.pi/agent/skills/pii-detection/scripts/pii_clean.py`** | Minimal format/scaffolding cleaner + verifier (`clean_findings.jsonl` + `errors.csv`) preserving the 8 upstream categories | Never edit raw JSONL in place; always keep pristine raw scan as source of truth and regenerate downstream artefacts from it. |
| **Context-Flood Breaker** | Findings JSONL contains `line_content` snippets that quickly flood agent context | Never `cat` or read findings JSONL directly; inspect exclusively with `duckdb`, `mlr`, or bounded `jq \| head -n 25`. |
| **Model Verification** | Typosquatted Hugging Face forks can execute malicious payloads | Use strictly the official upstream model: `openai/privacy-filter`. |
| **Offline / Memory Fallback** | 1.5B weights require HF cache/network and ~3–6 GB RAM | If `pii_scan.py` fails to load, immediately switch to Stage 1 (DuckDB) + Stage 2 (`rg`). |
| **Large Tabular Zero-Ingest** | Multi-megabyte CSV/Parquet dumps exceed single-pass ML context | Use DuckDB SQL regex scans first, or pipe `rg` candidate slices into `pii_scan.py -`. |
| **Binary Docs (`docling` skill)** | `pii_scan.py` skips PDFs, DOCX, PPTX, XLSX, and scanned images | Convert first via `docling` (`--image-export-mode placeholder`, or `--to chunks` for long docs), then scan `./extracted`. |
| **Outlook `.msg` / `.eml` Emails** | Binary `.msg` files are skipped; embedded screenshots and attachments are not OCR'd | Convert first via `uv run ~/.pi/agent/skills/docling/scripts/docling_email.py FILE --output ./extracted --extract-attachments --ocr-images`, then scan `./extracted`. |
| **Secret Escalation** | NER flags UUIDs/high-entropy strings as `SECRET` without liveness checks | Escalate `SECRET` hits to `secret-scanning` (`trufflehog`) for verified credential auditing. |

---

## 2. Investigation & Cleaning Funnel Matrix

| Stage | Operation / Focus | Exact Tool Command | Finding Signal / Deliverable |
| :--- | :--- | :--- | :--- |
| **Stage 1: DuckDB SQL Triage** | Tabular Pattern Matching | `duckdb -markdown -bail -c "SELECT ..."` | High-speed identification of SSN, Credit Card, and Email columns. |
| **Stage 2: Ripgrep Pre-Filter** | Raw Code & Targeted Sweeps | `rg -n -C 1 -e "REGEX" TARGET_DIR` | Fast pre-filtering and targeted sweeps for model blind spots (cloud IDs, signature addresses). |
| **Stage 3: Deep Privacy-Filter** | Contextual JSONL Scan | `uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py TARGET_DIR -o raw.jsonl --manifest manifest.jsonl` | Sliding 8K-token bidirectional detection (`stride=128`) with exact offsets, exact/partial window dedup, and coverage manifest. |
| **Stage 4: Minimal Clean & Verify** | Obvious Format Checks & Invariants | `uv run ~/.pi/agent/skills/pii-detection/scripts/pii_clean.py raw.jsonl -o ./cleaned --corpus-root TARGET_DIR` | Strips scaffolding, re-anchors offsets, drops invalid formats, normalises `entity_key`, merges same-line dups, and verifies accounting/offsets. |
| **Stage 5: Corpus Edge Cases** | Domain Retyping, Resolution & Report | `duckdb -markdown -bail -c "SELECT ... FROM read_json_auto('./cleaned/clean_findings.jsonl')"` | Corpus-specific edge cases (tracking URL unwrapping, cloud DB / group mailbox triage, identity aliases, `doc_group` dedup, unrepresented-file audit). |

---

## 3. PII Taxonomy & CLI Flag Matrices

| Category | Target Entity Types | Real-World Examples & Minimal `pii_clean.py` Validation |
| :--- | :--- | :--- |
| **`PRIVATE_PERSON`** | Human names, handles, employee identities | `Marcus Sterling`, `Dr. Julian Bashir`, `@nadia_k_89` *(edge scaffolding stripped, nested same-line spans merged)* |
| **`PRIVATE_EMAIL`** | Personal and corporate direct emails | `marcus.sterling88@example.com`, `j.mercer@example.org` *(basic email regex; case-folded `entity_key`)* |
| **`PRIVATE_PHONE`** | Mobile, landline, international numbers | `+1 (650) 555-2948`, `+61 412 555 839` *(7–15 digits; drops ISO dates and IPv4s; digits/E.164 `entity_key`)* |
| **`PRIVATE_ADDRESS`** | Street and multi-line residential addresses | `1422 Victoria Street, Potts Point, NSW 2011`, `350 5th Ave, NY` *(punctuation-folded `entity_key`)* |
| **`ACCOUNT_NUMBER`** | SSNs, Tax IDs, bank accounts, credit cards | `482-194-883`, `Visa 4532-8819-2049-1102` |
| **`PRIVATE_DATE`** | Dates of birth, medical treatment dates | `DOB: 1984-11-04`, `August 25, 2026` *(requires 4-digit year or month+day; drop on ops logs via `--drop-categories PRIVATE_DATE`)* |
| **`PRIVATE_URL`** | Personal URLs, profile links, client IPs | `https://portal.example.net/users/j_mercer`, `203.0.113.42` *(drops bare schemes, version fragments, and IPv4 octets > 255)* |
| **`SECRET`** | Leaked bearer tokens, API keys, passwords | JWT headers, API tokens, private key anchors *(escalate to `secret-scanning`)* |

**`pii_scan.py` flags:** `-o FILE` / `--output FILE` (UTF-8 JSONL; streams to stdout if omitted), `--manifest FILE` (per-file scanned/skipped/unreadable/finding counts), `-C N` / `--context N` (default `0`; use `-C 1` for interactive triage), `--min-confidence 0.75`, `--exclude-categories CATS`, `--max-tokens 8192` (`0` = full 128K), `--max-file-kb 400`, `--device` (`auto`, `cpu`, `cuda`, `xpu`, `mps`), and `-` (read stdin).

**`pii_scan.py` JSONL schema:** `file`, `line_num`, `end_line`, `col_start`, `col_end` (full-line 0-based offsets; `col_end` indexes `end_line`), `char_start`, `char_end`, `line_len`, `category`, `confidence`, `text`, `window_dups` (count of exact/partial same-category sliding-window duplicates collapsed into this span), `line_content` (≤300-char centered snippet), `snippet_offset`, `line_content_truncated`, plus `context_before`/`context_after` only when `-C > 0`.

**`pii_clean.py` flags:** `RAW_JSONL`, `-o OUTPUT_DIR` (required; writes `clean_findings.jsonl` and `errors.csv`), `--corpus-root DIR` (resolves relative source paths for offset verification), `--drop-categories CATS`, and `--verify-only` (re-checks invariants on existing outputs).

**`pii_clean.py` JSONL fields:** `raw_index`, `file`, `line_num`, `end_line`, `col_start`, `col_end`, `line_len`, `category`, `confidence`, `text`, `normalized_span` (`true` when internal markdown was stripped so emitted text differs from raw slice), `merged_from`, `entity_key`, and `window_dups`.

---

## 4. Stage 5 Corpus Edge Cases & Trust Invariants

`pii_clean.py` deliberately stops at obvious format/scaffolding hygiene. On real operational/email corpora, handle tricky domain edge cases in a separate Stage 5 pass and log every custom mutation/addition:

| Defect Class | Model Failure Pattern | Stage 5 Corpus Handling Protocol |
| :--- | :--- | :--- |
| **Wrapper-URL Hidden PII** | Safelinks/Clicktime/Mimecast query params hide recipient emails behind double URL encoding (`data=05%257C01%257C...`) | Double percent-decode tracking URLs in Stage 5, extract `url_target`, and scan the decoded query string for hidden emails. |
| **Concatenated URLs & Ops IPs** | Converters glue two URLs together; table columns mix bare IPv4s with software versions next to `PROD`/`DEV`/`UAT`/`TEST` cells | Split on interior `https?://` outside query params; split valid IPs from URLs and suppress env-column version strings. |
| **Cloud DB & Group Mailboxes** | Model keys on `@`, tagging `user@*.rds.amazonaws.com`, support queues, and `@service-now.com` as `PRIVATE_EMAIL` | Separate cloud DB connect strings, group/role mailboxes, and service accounts at query/reporting time using corpus role lists. |
| **Ops Timestamps & Lexicon Noise** | CMDB timestamps (`PRIVATE_DATE`), common-noun surnames, suburb names, rack paths, and ticket-ref phone shapes | Drop `PRIVATE_DATE` via `--drop-categories PRIVATE_DATE`; maintain an auditable corpus stop-word list for lexicon false positives. |
| **Model Recall Blind Spots** | Model emits zero AWS account IDs, `i-` instance IDs, `AKIA` keys, or ARNs, and misses signature-block addresses and later repeat mentions (first-mention bias) | Run gated Stage 2 `rg` or custom backfill sweeps separately and log every invented row to a separate `additions.csv` (never inside `pii_clean.py`). |
| **Unrepresented Files** | Skipped spreadsheets, oversized files, or OCR blocks silently have zero findings | Diff `--manifest manifest.jsonl` (`status != 'scanned'` or `findings == 0`) against files on disk before signing off. |

### Corpus-Level Methodology & Invariants

1. **Immutable raw truth + exact accounting:** Never edit `raw.jsonl` in place. `pii_clean.py --verify-only` enforces exact disjoint accounting (`raw_count == kept + merged + dropped`), verbatim offset re-anchoring (`source_line[col_start:col_end] == text` for non-normalized single-line rows), allowed 8-category vocabulary, and zero same-line duplicate `entity_key` or nested same-category spans.
2. **Identity resolution (`person_id`):** Model output never merges `Alice`, `Alice Smith`, `Smith, Alice`, `ALICE SMITH`, `alice.smith@example.com`, and handles into one human. Maintain an explicit checked-in alias table, match mailbox local-parts against name tokens, and label unresolved residue (`handle_only`, `first_name_only`, `mailbox_only`). Never merge two people solely on a shared first name.
3. **Logical document deduplication (`doc_group`):** Multi-converter pipelines (`.msg` → `.md`, `.csv`, attachment dumps) produce duplicate paths for the same logical document. Key logical documents by basename minus trailing content hash, flag one `primary_copy` per `doc_group`, and report both logical document counts and `duplicate_copies`.
4. **Scope decisions live in flags, not prose:** Encode scope choices (`--drop-categories`, `--min-confidence`) as explicit CLI flags so every re-run is reproducible.

---

## 5. High-Leverage Composite Triage Examples

```bash
# Stage 1: Schema-agnostic DuckDB SQL triage across CSV columns
duckdb -markdown -bail -c "
SELECT * FROM read_csv('exports/support_tickets.csv', header=true)
WHERE regexp_matches(concat_ws(' ', *COLUMNS(*)), '\b\d{3}-\d{2}-\d{4}\b|\b(?:\d{4}[-\s]?){3}\d{4}\b|[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}')
LIMIT 20;
"

# Stage 2 -> Stage 3 Pipe: Ripgrep pre-filter -> interactive pii_scan.py (-C 1) -> bounded jq view
rg -n -C 1 -e "\b\d{3}-\d{2}-\d{4}\b" -e "[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}" logs/ | uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py - -C 1 --exclude-categories PRIVATE_DATE | jq -c '{line_num, col_start, col_end, category, text}' | head -n 25

# Stage 3 -> Stage 4 Corpus Pipeline: Pristine raw scan + manifest -> minimal clean + verify (UTF-8 safe on PowerShell)
uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py ./extracted -o ./out/raw.jsonl --manifest ./out/manifest.jsonl --min-confidence 0.80
uv run ~/.pi/agent/skills/pii-detection/scripts/pii_clean.py ./out/raw.jsonl -o ./out/cleaned --corpus-root ./extracted --drop-categories PRIVATE_DATE
uv run ~/.pi/agent/skills/pii-detection/scripts/pii_clean.py ./out/raw.jsonl -o ./out/cleaned --corpus-root ./extracted --drop-categories PRIVATE_DATE --verify-only

# Stage 5 DuckDB Inspection: Category summary and unrepresented-file audit (never cat JSONL!)
duckdb -markdown -bail -c "
SELECT category, COUNT(*) AS mentions, COUNT(DISTINCT entity_key) AS distinct_keys
FROM read_json_auto('./out/cleaned/clean_findings.jsonl')
GROUP BY category ORDER BY mentions DESC;
"
duckdb -markdown -bail -c "
SELECT file, status, reason, findings FROM read_json_auto('./out/manifest.jsonl')
WHERE status != 'scanned' OR findings = 0 LIMIT 25;
"

# Targeted Stage 2 Blind-Spot Sweep: AWS IDs / keys / ARNs missed by NER
rg -n -o -e "\b(?:AKIA|ASIA)[0-9A-Z]{16}\b" -e "\b(?:i|vpc|sg|vol)-[0-9a-f]{8,17}\b" -e "\barn:aws[a-z-]*:[a-z0-9-]+:[^\s\"'<>|]+" ./extracted | head -n 25

# Git Pre-Push Audit: Scan latest commit diff via stdin (use git diff --staged before committing)
git show HEAD | uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py - --exclude-categories PRIVATE_DATE | jq -c '{line_num, category, confidence, text}' | head -n 25

# Binary Docs & Emails: Convert PDF/DOCX via docling or .msg/.eml via docling_email.py, then scan
docling ./contracts --output ./extracted --to chunks --no-ocr --image-export-mode placeholder
uv run ~/.pi/agent/skills/docling/scripts/docling_email.py ./mail/notice.msg --output ./extracted --extract-attachments --ocr-images
uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py ./extracted -o ./out/doc_raw.jsonl --manifest ./out/doc_manifest.jsonl
```

---

## 6. Appendix: GPU Verification & Recovery (NVIDIA / AMD / Intel / Apple)

`pii_scan.py` uses system `uv` Python's `torch` and `transformers` (auto-reexecing out of project `.venv`s) across NVIDIA CUDA, AMD ROCm (via HIP `cuda`), Intel Arc/XPU (`xpu`), and Apple Silicon (`mps`). Verify and restore GPU acceleration:

```bash
# 1. Verify system UV Python torch build (expect cuda_or_rocm, xpu, or mps to be True)
UV_PY="$(uv python find --managed-python)"
"$UV_PY" -c "import torch, transformers; print('torch:', torch.__version__, 'cuda_or_rocm:', torch.cuda.is_available(), 'xpu:', hasattr(torch, 'xpu') and torch.xpu.is_available(), 'mps:', hasattr(torch.backends, 'mps') and torch.backends.mps.is_available(), 'transformers:', transformers.__version__)"

# 2. If all GPU flags are False, reinstall with auto-detected GPU backend (or pin: cu128 | rocm6.4 [AMD Linux] | xpu [Intel Arc Win/Linux])
uv pip install --python 3.13 --system --break-system-packages --reinstall --torch-backend=auto -U torch transformers

# 3. Live smoke test (confirm stderr logs device=cuda, device=xpu, or device=mps; note AMD Windows without ROCm falls back to cpu)
echo "Contact Alice Smith at alice.smith@example.com" | uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py -
```
