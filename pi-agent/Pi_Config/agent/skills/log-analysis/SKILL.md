---
name: log-analysis
description: Triage, search, and detect anomalies in large logs (JSONL, CSV, EVTX, CloudTrail, M365, Okta, UDM). Use rg for regex, DuckDB for time-series SQL, and mlr for streaming tabular records.
---

# Log & Telemetry Forensics Analysis Reference

Forensic schema discovery, multi-source timeline correlation, temporal anomaly detection, and statistical threat hunting across enterprise event streams (M365 Unified Audit Logs, Windows EVTX, AWS CloudTrail, Okta System Logs, Google SecOps UDM, and raw JSONL/CSV).

---

## 1. Toolchain, Better-Fit Redirects & Circuit Breakers

| Tool / Redirect / Reference | Capabilities & Target Scope | Safety Protocol / Circuit Breaker |
| :--- | :--- | :--- |
| **`duckdb`** | Zero-ingestion SQL analytics on JSONL, Parquet, and CSV archives | Single-quote file paths (`FROM 'logs.jsonl'`); always include `-bail` and `LIMIT 25`. |
| **`ripgrep` (`rg`)** | Streaming regex matching across cleartext and compressed files (`-z`) | Use `-z` for `.gz` logs; pair with `-C 1` and `head -n 25` to prevent context floods. |
| **`mlr` (Miller)** | In-stream schema unification and columnar transformations | Chain streaming verbs (`filter`, `cut`, `unsparsify`) before aggregations. |
| **Binary `.evtx` Pre-Flight** | Raw Windows `.evtx` files are binary and unreadable by DuckDB or rg | Convert first with `evtx_dump -o jsonl -f win_sec.jsonl Security.evtx` (avoids PowerShell redirection UTF-16 encoding traps). |
| **Better-Fit (`pii-detection`)** | Auditing logs for leaked PII (names, emails, SSNs, cards, addresses) | Route PII sweeps to `pii-detection` (`openai/privacy-filter` + DuckDB/rg) instead of ad-hoc regex. |
| **Better-Fit (`secret-scanning`)** | Detecting and live-verifying leaked API keys, tokens, or credentials | Route credential hunting to `secret-scanning` (`trufflehog filesystem . --results=verified`). |
| **Interactive TUI Isolation** | Interactive terminal viewers like lnav hang headless subshells | Use `rg` or `duckdb` in automation; leave interactive log viewers strictly to human users. |
| **[`references/google_secops_udm.md`](references/google_secops_udm.md)** | Google SecOps UDM schema, DuckDB typing rules, and YARA-L mapping | Consult when investigating Chronicle telemetry or converting YARA-L rules. |
| **[`references/okta_logs.md`](references/okta_logs.md)** | Okta identity events, MFA push bombing, typing rules, and ITDR recipes | Consult when investigating authentication storms or identity provider anomalies. |

---

## 2. Investigation Funnel Matrix

| Stage | Operation / Focus | Exact Tool Command | Finding Signal / Triaged Indicator |
| :--- | :--- | :--- | :--- |
| **Stage 1: Streaming Filter & Grep** | Regex & Stream Slice | `rg -z -i "PATTERN" logs/*.gz` | Fast discovery of critical exceptions, unauthorized codes, error floods. |
| **Stage 2: Behavioral SQL Correlation** | Timeline & Window Deltas | `duckdb -json -bail -c "SQL"` | Flags impossible travel (`LAG()`), brute-force spikes, and privilege grants. |
| **Stage 3: Statistical & ML Outliers** | Z-Score Anomaly Hunting | `duckdb -json -bail -c "SQL"` | Isolates exfiltration spikes (`ABS(z) > 3` via `AVG`/`STDDEV_POP`) and rare bursts. |

---

## 3. Telemetry Sources & Analytical Matrix

| Telemetry Source | Formats | Ingestion Syntax / Path | Key Fields & Indicators to Extract |
| :--- | :--- | :--- | :--- |
| **M365 UAL** | `.csv`, `.json`, `.jsonl` | `read_csv('m365_*.csv', header=true)` | `CreationDate`, `Operations`, `CAST(AuditData AS JSON)->>'UserId'`, `json_extract_string(AuditData, '$.ClientIP')` |
| **Windows EVTX** | `.evtx` → `.jsonl`, `.csv` | `evtx_dump -o jsonl -f win_sec.jsonl Security.evtx` | `Event->'System'->>'EventID'` (`4624`, `4625`, `4688`, `4672`), `Event->'EventData'->>'TargetUserName'` |
| **AWS CloudTrail** | `.json.gz` | `FROM (SELECT unnest(Records) AS r FROM read_json('ct_*.json.gz'))` | `r.eventTime`, `r.eventName`, `r.userIdentity.arn` |
| **Okta System Logs** | `.jsonl`, `.json` | `FROM 'okta_*.jsonl'` | `published`, `eventType`, `actor->>'alternateId'`, `outcome->>'result'` |
| **Web / Access Logs** | `.csv`, `.tsv` | `read_csv('access.log', header=true)` | `timestamp`, `client_ip`, `request_uri`, `status_code`, `user_agent` |

M365 Purview CSV exports store `AuditData` as a nested JSON string column; always extract fields via `CAST(AuditData AS JSON)->>'Field'` or `json_extract_string(AuditData, '$.Field')` rather than direct dot notation.

---

## 4. High-Leverage Composite Triage Examples

```bash
# Stage 1: Streaming Filter & Grep on compressed logs
rg -z -i "(unauthorized|access denied|failed logon|elevateaccess)" logs/auth_*.json.gz | head -n 25

# Stage 2: Behavioral SQL Correlation for rate spikes & brute-force detection
duckdb -json -bail -c "
SELECT timestamp, client_ip,
    COUNT(*) OVER (PARTITION BY client_ip ORDER BY timestamp::TIMESTAMP
        RANGE BETWEEN INTERVAL '1 minute' PRECEDING AND CURRENT ROW) AS requests_per_min
FROM read_csv('auth_events.csv', header=true)
QUALIFY requests_per_min > 20
ORDER BY requests_per_min DESC LIMIT 25;
"

# Stage 3a: Statistical Z-score outlier hunt (AVG / STDDEV_POP with ABS(z) > 3)
duckdb -json -bail -c "
WITH totals AS (
    SELECT client_ip, SUM(bytes_out) AS total_bytes FROM read_csv('access_events.csv', header=true) GROUP BY client_ip
),
scored AS (
    SELECT client_ip, total_bytes,
        (total_bytes - AVG(total_bytes) OVER ()) / NULLIF(STDDEV_POP(total_bytes) OVER (), 0) AS z
    FROM totals
)
SELECT client_ip, total_bytes, ROUND(z, 2) AS z_score FROM scored WHERE ABS(z) > 3 ORDER BY ABS(z) DESC LIMIT 25;
"

# Stage 3b: Multi-source M365 CSV (nested AuditData JSON string) + Okta timeline merge with verification
duckdb -bail -c "
COPY (
    SELECT 'M365' AS source, CreationDate::TIMESTAMP AS event_time,
        CAST(AuditData AS JSON)->>'ClientIP' AS client_ip, Operations AS detail
    FROM read_csv('m365_audit.csv', header=true)
    UNION ALL
    SELECT 'OKTA' AS source, published::TIMESTAMP AS event_time,
        client->>'ipAddress' AS client_ip, eventType AS detail
    FROM read_json('okta_logs.jsonl')
) TO 'triage_timeline.parquet' (FORMAT PARQUET, COMPRESSION ZSTD);
"
duckdb -bail -c "SELECT count(*) AS total_rows FROM 'triage_timeline.parquet';"
```
