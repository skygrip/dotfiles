---
name: pii-detection
description: Audit logs, datasets, emails, and code for PII (names, emails, phones, SSNs, cards, addresses, IPs, secrets) using openai/privacy-filter, DuckDB SQL, and ripgrep.
---

# PII & Sensitive Data Detection Reference

Automated discovery and classification of Personally Identifiable Information (PII) across logs, emails, customer tickets, JSON/CSV datasets, and git repositories using the **`openai/privacy-filter`** token classification model (streaming JSONL to `stdout`), **DuckDB SQL**, and **ripgrep (`rg`)**.

---

## 1. Toolchain, Quarantine & Circuit Breakers

| Tool / Fast-Path | Operational Role & Capabilities | Safety Protocol / Circuit Breaker |
| :--- | :--- | :--- |
| **`uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py`** | Streams 1 JSONL finding per line to `stdout`; diagnostics/summary to `stderr` | Primary triage command for text, emails, and files (<400 KB); uses 8K-token sliding window (`stride=128`). |
| **Model Verification** | Typosquatted Hugging Face forks can execute malicious payloads | Use strictly the official upstream model: `openai/privacy-filter`. |
| **Offline / Memory Fallback** | 1.5B weights require HF cache/network and ~3–6 GB RAM | If `pii_scan.py` fails to load, immediately switch to Stage 1 (DuckDB) + Stage 2 (`rg`). |
| **Large Tabular Zero-Ingest** | Multi-megabyte CSV/Parquet dumps exceed single-pass ML context | Use DuckDB SQL regex scans first, or pipe `rg` candidate slices into `pii_scan.py -`. |
| **Binary Docs (`docling` skill)** | `pii_scan.py` skips PDFs, DOCX, PPTX, XLSX, and scanned images | Convert first via `docling` (`--image-export-mode placeholder`, or `--to chunks` for long docs), then scan `./extracted`. |
| **Outlook `.msg` / `.eml` Emails** | Binary `.msg` files are skipped; `.eml` embedded screenshots and attachments are not OCR'd | Convert first via `uv run ~/.pi/agent/skills/docling/scripts/docling_email.py FILE --output ./extracted --extract-attachments --ocr-images`, then scan `./extracted`. |
| **Secret Escalation** | NER flags UUIDs/high-entropy strings as `SECRET` without liveness checks | Escalate `SECRET` hits to `secret-scanning` (`trufflehog`) for verified credential auditing. |

---

## 2. Investigation Funnel Matrix

| Stage | Operation / Focus | Exact Tool Command | Finding Signal / Triaged Indicator |
| :--- | :--- | :--- | :--- |
| **Stage 1: DuckDB SQL Triage** | Tabular Pattern Matching | `duckdb -markdown -bail -c "SELECT ..."` | High-speed identification of SSN, Credit Card, and Email columns. |
| **Stage 2: Ripgrep Pre-Filter** | Raw Code & Compressed Log Scan | `rg -n -C 1 -e "REGEX" TARGET_DIR` | Rapid candidate line filtering across gigabytes of raw source text. |
| **Stage 3: Deep Privacy-Filter** | Contextual JSONL Stream Scan | `uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py TARGET_DIR` | Sliding 8K-token bidirectional detection (`stride=128`) of names, multi-line addresses, URLs, and medical dates. |

---

## 3. PII Taxonomy & `pii_scan.py` Flags Matrix

| Category | Target Entity Types | Real-World Examples & Patterns |
| :--- | :--- | :--- |
| **`PRIVATE_PERSON`** | Human names, handles, employee identities | `Marcus Sterling`, `Dr. Julian Bashir`, `@nadia_k_89` |
| **`PRIVATE_EMAIL`** | Personal and corporate direct emails | `marcus.sterling88@example.com`, `j.mercer@example.org` |
| **`PRIVATE_PHONE`** | Mobile, landline, international numbers | `+1 (650) 555-2948`, `+61 412 555 839` |
| **`PRIVATE_ADDRESS`** | Street and multi-line residential addresses | `1422 Victoria Street, Potts Point, NSW 2011`, `350 5th Ave, NY` |
| **`ACCOUNT_NUMBER`** | SSNs, Tax IDs, bank accounts, credit cards | `482-194-883`, `Visa 4532-8819-2049-1102` |
| **`PRIVATE_DATE`** | Dates of birth, medical treatment dates | `DOB: 1984-11-04`, `August 25, 2026` *(use `--exclude-categories PRIVATE_DATE` on timestamp-heavy logs)* |
| **`PRIVATE_URL`** | Personal URLs, user profile links, client IPs | `https://portal.example.net/users/j_mercer`, `203.0.113.42` |
| **`SECRET`** | Leaked bearer tokens, API keys, passwords | JWT headers, API tokens, private key anchors. |

**CLI flags (`pii_scan.py`):** `-C N` / `--context N` (default `1`; `0` omits context arrays), `--min-confidence 0.75`, `--exclude-categories CATS`, `--max-tokens 8192` (`0` = full 128K), `--max-file-kb 400`, `--device` (`auto`, `cpu`, `cuda`, `xpu`, `mps`), and `-` (read stdin).
**JSONL `stdout` schema:** `file` (path or `<stdin>`), `line_num`, `end_line`, `category`, `confidence` (4-decimal float), `text`, `line_content` (≤300-char centered line snippet), plus `context_before` and `context_after` string arrays (omitted with `-C 0`).

---

## 4. High-Leverage Composite Triage Examples

```bash
# Stage 1: Schema-agnostic DuckDB SQL triage across CSV columns
duckdb -markdown -bail -c "
SELECT * FROM read_csv('exports/support_tickets.csv', header=true)
WHERE regexp_matches(concat_ws(' ', *COLUMNS(*)), '\b\d{3}-\d{2}-\d{4}\b|\b(?:\d{4}[-\s]?){3}\d{4}\b|[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}')
LIMIT 20;
"

# Stage 2 -> Stage 3 Pipe: Ripgrep pre-filter -> pii_scan.py (JSONL) -> bounded jq view
rg -n -C 1 -e "\b\d{3}-\d{2}-\d{4}\b" -e "[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}" logs/ | uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py - --exclude-categories PRIVATE_DATE | jq -c '{line_num, category, text}' | head -n 25

# Stage 3: Save full JSONL stream, count rows, or convert to CSV via mlr
uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py exports/support_tickets/ --min-confidence 0.85 > findings.jsonl
wc -l findings.jsonl
mlr --ijsonl --ocsv cat findings.jsonl > findings.csv

# Git Pre-Push Audit: Scan latest commit diff via stdin (use git diff --staged before committing)
git show HEAD | uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py - --exclude-categories PRIVATE_DATE | jq -c '{line_num, category, confidence, text}' | head -n 25

# Binary Docs & Emails: Convert PDF/DOCX via docling or .msg/.eml via docling_email.py, then scan
docling ./contracts --output ./extracted --to chunks --no-ocr --image-export-mode placeholder
uv run ~/.pi/agent/skills/docling/scripts/docling_email.py ./mail/notice.msg --output ./extracted --extract-attachments --ocr-images
uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py ./extracted > doc_findings.jsonl
```

---

## 5. Appendix: GPU Verification & Recovery (NVIDIA / AMD / Intel / Apple)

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
