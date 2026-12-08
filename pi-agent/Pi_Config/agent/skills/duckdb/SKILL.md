---
name: duckdb
description: Default in-process SQL engine for analytics, aggregations, and joins across Parquet, CSV, JSONL, XLSX, and SQLite files; always prefer -json for compact low-token output (e.g. duckdb -json -bail -c SELECT * FROM FILE.parquet LIMIT 10).
---

# DuckDB CLI & SQL Capabilities Reference

In-process vectorized SQL OLAP engine for querying Parquet, CSV, JSONL, XLSX, SQLite, Iceberg, Delta Lake, and remote files directly with zero ingestion setup.

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

Always run headlessly with `-json` (compact, lowest-token structured output), `-bail` (abort on first SQL error), and `-c` (or `-f FILE.sql` on Windows PowerShell when SQL has nested quotes or dollar signs):

| Primitive / Redirect / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit Redirects** | Overkill for single-pass edits, config trees, or prose docs | Route streaming CSV/JSONL edits to `mlr`, YAML/TOML/XML to `yq`, single JSON to `jq`, and PDF/DOCX/narrative spreadsheets to `docling`. |
| **Token-Efficient Output** | Default ASCII box tables and padded Markdown tables waste tokens on borders, alignment whitespace, and type headers | Always default to `duckdb -json -bail -c "SQL"` (including `DESCRIBE` and `COPY`); use `duckdb -jsonlines -bail -c "SQL"` only for large streaming results, and use Markdown tables only when the user explicitly requests rendered table output. |
| **Interactive Shell Hang** | Running DuckDB without a query flag opens a blocking TUI | Execute headlessly with `duckdb -json -bail -c "SQL"` or `duckdb -json -bail -f query.sql`. |
| **SQL Path Quoting** | Double-quoted paths parse as identifiers instead of files | Always wrap file paths in single quotes: `FROM 'FILE.parquet'`. |
| **Unbounded Query Buffer** | Unbounded scans flood terminal output and context windows | Inspect schema first with `DESCRIBE`, then append `LIMIT 25` to exploratory `SELECT` queries. |
| **Offline Extension Breaker** | `excel`, `spatial`, `httpfs`, `iceberg`, `delta`, `sqlite` auto-install on first use (`parquet`/`json` are built-in) | If `INSTALL`/`LOAD` fails offline, check `SELECT extension_name, installed FROM duckdb_extensions();` and pivot to built-in formats or `uv run`. |
| **OOM Circuit Breaker** | Large joins or sorts exceeding RAM abort the query | Prepend `SET max_memory = '4GB'; SET temp_directory = '.duckdb.tmp';` to spill cleanly to disk. |

## 2. Ingest Formats & Messy-File Recovery Matrix

DuckDB reads local, compressed, and remote files in-place with transparent decompression (`.gz`, `.zst`, `.bz2`, `.lz4`):

| Category | Formats / Schemes | Scan / Attach Syntax | Key & Messy-File Recovery Parameters |
| :--- | :--- | :--- | :--- |
| **Columnar** | `.parquet`, `.arrow` | `read_parquet('DIR/*.parquet')` | Predicate pushdown, `hive_partitioning=true`, `union_by_name=true`, `filename=true`. |
| **Delimited Text** | `.csv`, `.tsv`, `.psv` | `read_csv('FILE.csv')` | Auto-sniffer; recovery: `ignore_errors=true`, `all_varchar=true`, `sample_size=-1`, `strict_mode=false`, `null_padding=true`, `store_rejects=true`. |
| **Semi-Structured** | `.json`, `.jsonl`, `.ndjson` | `read_json_auto('FILE.jsonl')` | Nested struct inference; recovery: `ignore_errors=true`, `sample_size=-1`, `maximum_object_size=67108864`, `format='newline_delimited'`. |
| **Spreadsheets** | `.xlsx` (tabular) | `read_xlsx('FILE.xlsx')` | Core `excel` extension; params: `sheet='Sheet1'`, `header=true`, `range='A1:E50'`, `all_varchar=true`, `stop_at_empty=true`, `empty_as_varchar=true`, `ignore_errors=true`. |
| **Geospatial** | `.geojson`, `.shp`, `.gpkg` | `st_read('FILE.geojson', layer='LAYER')` | Vector GIS layers and geometry functions (`spatial` extension). |
| **Data Lakes** | Iceberg, Delta Lake | `iceberg_scan('DIR')`, `delta_scan('DIR')` | Manifest pruning and snapshot time-travel (`iceberg`, `delta` extensions). |
| **Attached DBs** | `.sqlite`, `.db`, Postgres, MySQL | `ATTACH 'FILE.sqlite' AS db (TYPE SQLITE, READ_ONLY)` | Live cross-engine SQL joins; list tables via `SHOW ALL TABLES;` (`sqlite_scanner`, alias `sqlite`). |
| **Remote Stores** | `https://`, `s3://`, `hf://`, `az://` | `FROM 'hf://datasets/ORG/REPO/FILE.parquet'` | Range-request reads via `httpfs` (handles `https://`, `s3://`, `hf://`) and `azure` extensions. |

## 3. Schema Inspection & SQL Dialect Matrix

Prefer metadata/header inspection before running full-dataset profiling (`SUMMARIZE`) or heavy aggregations:

| Category | Feature | Syntax Pattern | Behavioral Rule / Purpose |
| :--- | :--- | :--- | :--- |
| **Zero-Scan Inspect** | Schema & Catalog | `DESCRIBE SELECT * FROM 'FILE.parquet';` | Zero-row-scan schema/type check on Parquet (header/sample on CSV/JSON); use `SHOW ALL TABLES;` after `ATTACH`. |
| **Full-Scan Profile** | Statistical Summary | `SUMMARIZE SELECT * FROM 'FILE.parquet';` | Full dataset scan computing min, max, approx_unique, avg, std, quantiles, and null %. |
| **Projection** | Wildcard Modifiers | `SELECT * EXCLUDE (col_a) REPLACE (expr AS col_b)` | Drops or transforms columns without listing all names; use `COLUMNS('regex')` for bulk expressions. |
| **Friendly SQL** | `FROM`-First & Filters | `FROM 'FILE.parquet' WHERE status = 'err'` | Omits `SELECT *`; combine `GROUP BY ALL` and `QUALIFY row_number() OVER (...) = 1` without CTEs. |
| **Joins & Reshape** | Time-Series & Pivot | `ASOF JOIN ... ON t.ts >= q.ts`, `PIVOT`, `UNPIVOT` | Nearest-timestamp joins and declarative wide/long table reshaping. |
| **JSON & Vectors** | Arrows & Cosine Sim | `payload->'$.user.id'`, `payload->>'$.user.name'` | `->` returns JSON, `->>` returns VARCHAR; `array_cosine_similarity(v1, v2)` scores `FLOAT[N]` vectors. |
| **Partitioned Export** | Compressed Sink | `COPY (SELECT * FROM tbl) TO 'out/' (FORMAT PARQUET, COMPRESSION ZSTD, PARTITION_BY (dt))` | Streams query results into ZSTD-compressed Hive-partitioned Parquet directories. |

## 4. High-Leverage Composite Examples

```bash
# Stage 1: Zero-scan schema check, then multi-file Parquet triage with QUALIFY and lineage
duckdb -json -bail -c "DESCRIBE SELECT * FROM 'logs/2026/*.parquet';"
duckdb -json -bail -c "
  FROM read_parquet('logs/*/*.parquet', union_by_name=true, filename=true)
  SELECT * EXCLUDE (internal_hash), payload->>'$.endpoint' AS endpoint
  WHERE status_code >= 400
  QUALIFY row_number() OVER (PARTITION BY client_ip ORDER BY ts DESC) = 1
  LIMIT 25;
"

# Stage 2: Messy CSV recovery into ZSTD Hive-partitioned Parquet with row-count verification
duckdb -json -bail -c "
  SET max_memory = '4GB'; SET temp_directory = '.duckdb.tmp';
  COPY (
    SELECT * FROM read_csv('raw/*.csv.gz', ignore_errors=true, all_varchar=true, sample_size=-1, strict_mode=false)
    WHERE event_type IS NOT NULL
  ) TO 'lake/' (FORMAT PARQUET, COMPRESSION ZSTD, PARTITION_BY (service, dt), OVERWRITE_OR_IGNORE);
"
duckdb -json -bail -c "SELECT count(*) AS rows FROM 'lake/*/*.parquet';"

# Stage 3: Tabular Excel workbook & read-only SQLite cross-join inspection
duckdb -json -bail -c "
  ATTACH 'inventory.sqlite' AS inv (TYPE SQLITE, READ_ONLY);
  SHOW ALL TABLES;
  SELECT x.sku, x.qty, i.owner
  FROM read_xlsx('q1_stock.xlsx', sheet='Summary', header=true, range='A1:D200', stop_at_empty=true, empty_as_varchar=true) AS x
  JOIN inv.items AS i ON x.sku = i.sku
  LIMIT 25;
"
```
