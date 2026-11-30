---
name: pii-detection
description: Audit logs, datasets, emails, and code for PII (names, emails, phones, SSNs, credit cards, physical addresses, personal URLs, secrets) using OpenAI Privacy Filter (openai/privacy-filter), DuckDB SQL, and ripgrep.
---

# PII & Sensitive Data Detection Reference

Automated discovery and classification of Personally Identifiable Information (PII) across logs, emails, customer tickets, JSON/CSV datasets, and git repositories using the **`openai/privacy-filter`** 128K-context token classification model, **DuckDB SQL**, and **ripgrep (`rg`)**.

---

## 1. Toolchain, Quarantine & Circuit Breakers

| Tool / Fast-Path | Operational Role & Capabilities | Safety Protocol / Circuit Breaker |
| :--- | :--- | :--- |
| **`uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py`** | Whole-document contextual scanner (`-C 1`, stdin `-`, CSV/JSONL export, CUDA/XPU/MPS/CPU) | Primary triage command for unstructured text, emails, and files (<400 KB); uses 8K-token sliding window (`stride=128`). |
| **Model Verification** | Typosquatted Hugging Face forks can execute malicious payloads | Use strictly the official upstream model: `openai/privacy-filter`. |
| **Offline / Memory Fallback** | 1.5B weights require HF cache/network and ~3–6 GB RAM | If `pii_scan.py` fails to load, immediately switch to Stage 1 (DuckDB) + Stage 2 (`rg`). |
| **Large Tabular Zero-Ingest** | Multi-megabyte CSV/Parquet dumps exceed single-pass ML context | Use DuckDB SQL regex scans first, or pipe `rg` candidate slices into `pii_scan.py -`. |
| **Binary Docs (`docling` skill)** | `pii_scan.py` skips PDFs, DOCX, PPTX, XLSX, and scanned images | Convert first via `docling` (`--image-export-mode placeholder`, or `--to chunks` for long docs), then scan output. |
| **Secret Escalation** | NER flags UUIDs/high-entropy strings as `SECRET` without liveness checks | Escalate `SECRET` hits to `secret-scanning` (`trufflehog`) for verified credential auditing. |

---

## 2. Investigation Funnel Matrix

| Stage | Operation / Focus | Exact Tool Command | Finding Signal / Triaged Indicator |
| :--- | :--- | :--- | :--- |
| **Stage 1: DuckDB SQL Triage** | Tabular Pattern Matching | `duckdb -markdown -bail -c "SELECT ..."` | High-speed identification of SSN, Credit Card, and Email columns. |
| **Stage 2: Ripgrep Pre-Filter** | Raw Code & Compressed Log Scan | `rg -n -C 1 -e "REGEX" TARGET_DIR` | Rapid candidate line filtering across gigabytes of raw source text. |
| **Stage 3: Deep Privacy-Filter** | Whole-Document Contextual Scan | `uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py TARGET_DIR` | Sliding 8K-token bidirectional detection (`stride=128`) of names, multi-line addresses, URLs, and medical dates. |

---

## 3. PII Taxonomy & `pii_scan.py` Flags Matrix

| Category | Target Entity Types | Real-World Examples & Patterns |
| :--- | :--- | :--- |
| **`PRIVATE_PERSON`** | Human names, handles, employee identities | `Marcus Sterling`, `Dr. Julian Bashir`, `@nadia_k_89` |
| **`PRIVATE_EMAIL`** | Personal and corporate direct emails | `marcus.sterling88@gmail.com`, `richard@piedpiper.com` |
| **`PRIVATE_PHONE`** | Mobile, landline, international numbers | `+1 (650) 555-2948`, `+61 412 555 839` |
| **`PRIVATE_ADDRESS`** | Street and multi-line residential addresses | `1422 Victoria Street, Potts Point, NSW 2011`, `350 5th Ave, NY` |
| **`ACCOUNT_NUMBER`** | SSNs, Tax IDs, bank accounts, credit cards | `482-194-883`, `Visa 4532-8819-2049-1102` |
| **`PRIVATE_DATE`** | Dates of birth, medical treatment dates | `DOB: 1984-11-04`, `August 25, 2026` *(use `--exclude-categories PRIVATE_DATE` on timestamp-heavy logs)* |
| **`PRIVATE_URL`** | Personal URLs, user profile links, client IPs | `https://portal.example.net/users/j_mercer`, `203.0.113.42` |
| **`SECRET`** | Leaked bearer tokens, API keys, passwords | JWT headers, API tokens, private key anchors. |

Key `pii_scan.py` flags: `-C N` (context lines, default `1`), `--min-confidence 0.75`, `--max-tokens 8192`, `--limit 50` (`0` unlimited), `-q` (per-file summary), `--exclude-categories CATS`, `--output-csv FILE`, `--output-jsonl FILE`, `--local-files-only`, `--fail-on-findings` (exit `2`), and `-` (read stdin).

---

## 4. High-Leverage Composite Triage Examples

```bash
# Stage 1: Schema-agnostic DuckDB SQL triage across CSV columns
duckdb -markdown -bail -c "
SELECT * FROM read_csv('exports/support_tickets.csv', header=true)
WHERE regexp_matches(concat_ws(' ', *COLUMNS(*)), '\b\d{3}-\d{2}-\d{4}\b|\b(?:\d{4}[-\s]?){3}\d{4}\b|[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}')
LIMIT 20;
"

# Stage 2 -> Stage 3 Pipe: Ripgrep pre-filter piped directly into pii_scan.py via stdin
rg -n -C 1 -e "\b\d{3}-\d{2}-\d{4}\b" -e "[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}" logs/ | uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py - --exclude-categories PRIVATE_DATE

# Stage 3: Whole-document scan with summary or CSV export
uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py exports/support_tickets/ -C 1 --min-confidence 0.85 --output-csv findings.csv
wc -l findings.csv

# Binary Docs (PDF/DOCX): Convert via docling (--to chunks preserves section headers on long docs), then scan
docling ./contracts --output ./extracted --to chunks --no-ocr --image-export-mode placeholder
uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py ./extracted --output-csv doc_findings.csv
```
