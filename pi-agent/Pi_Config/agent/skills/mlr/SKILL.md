---
name: mlr
description: Streaming record transformation, field cleansing, summary stats, and format conversion across CSV, TSV, and JSONL (e.g. mlr --csv cut -f COL FILE.csv, mlr --ijsonl --ocsv cat FILE.jsonl).
---

# Miller (`mlr`) Streaming Tabular Capabilities Reference

High-performance streaming engine for name-indexed tabular data (CSV, TSV, JSONL, JSON). Operates on gigabyte-scale streams with minimal memory overhead, chaining verbs in a single pass via `then`.

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

| Primitive / Redirect / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit Redirects** | Multi-file SQL joins, Parquet/Arrow, `.xlsx`, window functions, or GB OLAP exceed `mlr`; YAML/TOML/XML or deep JSON need dedicated engines | Route SQL/Parquet/`.xlsx`/OLAP to `duckdb`, YAML/TOML/XML to `yq`, and deeply nested JSON to `jq` |
| **Shell Dollar & Hyphen Fields** | Double-quoted dollar variables expand in Bash/PowerShell; unbraced hyphenated or spaced names parse as subtraction | Single-quote all DSL expressions (`'$status >= 400'`) and brace special names (`'${http-status} >= 400'`) |
| **`join` Sort & Memory Trap** | Streaming sorted joins silently drop unmatched rows if inputs are unsorted; unsorted joins load the left file into RAM | Pass `join -u -j KEY -f LEFT RIGHT` for unsorted joins (default in Miller 6+, required in older versions), or pre-sort both files (`sort -f KEY`) before `join -s` |
| **In-Memory Verb Exhaustion** | Non-streaming verbs (`sort`, `stats1`, `unsparsify`, `fraction`) buffer all records and can OOM on huge files | Chain streaming verbs (`filter`, `cut`, `put`) before non-streaming verbs (`sort`, `stats1`) |
| **Silent Header Mismatch** | Heterogeneous JSONL records drop or misalign keys when converted directly to CSV | Prepend `unsparsify` (fills absent keys with empty string by default; avoids PowerShell empty-arg stripping) then `regularize` |
| **Destructive In-Place Edit** | Passing `-I` on a failing verb chain can corrupt target files; PowerShell redirection writes UTF-16LE | Preview to stdout first, then run `mlr -I --csv VERB FILE` (on PowerShell avoid shell redirection for UTF-8 CSV) |
| **Malformed Quote Recovery** | Irregular or unescaped quotes in raw CSV crash the strict RFC 4180 parser | If CSV parsing fails on quotes, prepend `--lazy-quotes` (and `--ragged` for uneven column counts) |

## 2. Format Flags, Compression & Conversion Matrix

| Flag / Shortcut | Input | Output | Behavioral Capability |
| :--- | :--- | :--- | :--- |
| `--csv` / `--tsv` | CSV / TSV | CSV / TSV | Symmetric delimited processing (mix with `--icsv --opprint`). |
| `--jsonl` / `--json` | JSONL / JSON | JSONL / JSON | Streaming JSON Lines or JSON array records. |
| `--c2j` / `--j2c` | CSV / JSON | JSON / CSV | Instant format conversion shortcuts (`--l2c` for JSONL → CSV). |
| `--c2m` / `--j2m` | CSV / JSON | Markdown | Renders CSV or JSON directly as a GitHub Flavored Markdown table. |
| `--m2c` / `--m2j` | Markdown | CSV / JSON | Parses a Markdown table back into a CSV or JSON stream. |
| `--c2p` / `--opprint` | CSV / Any | Pretty Print | Aligned columnar table for terminal inspection. |
| `--ijsonl --ocsv` | JSON Lines | CSV | Streams heterogeneous JSONL to CSV (pair with `unsparsify`). |
| `--nidx` | Headerless | Headerless | Positional 1-based column access (`$1`, `$2`). |
| `--lazy-quotes` | Messy CSV | Clean CSV | Tolerates irregular or unescaped quotes (`--ragged` for uneven rows). |
| `--gzin` / `--zstdin` | Compressed | Any | In-process gzip/zstd decompression (`.gz`/`.bz2`/`.z`/`.zstd` auto-detected on files). |
| `--prepipe CMD` | Any stream | Any | Per-file external filter (`CMD < FILE`), e.g. `--prepipe-gunzip` or `--prepipe 'xz -cd'`. |

## 3. Streaming Verbs & Transformation Matrix

Chain verbs sequentially in one pass: `mlr --csv VERB_A then VERB_B FILE`.

### Record Cleansing, Filtering & Projection

| Verb | Syntax Pattern | Behavioral Rule / Operation |
| :--- | :--- | :--- |
| **`unsparsify`** | `unsparsify`, `unsparsify --fill-with NA` | Unifies heterogeneous JSONL/CSV schemas across stream (defaults to empty string; `-f` streams). |
| **`regularize`** | `regularize` | Aligns key order of records sharing the same key set to first-seen order. |
| **`clean-whitespace`** | `clean-whitespace` | Trims and collapses whitespace in keys and values (`-k` keys only, `-v` values only). |
| **`remove-empty-columns`** | `remove-empty-columns` | Drops columns empty on every row across the stream (buffers input). |
| **`cut`** | `cut -f col1,col2`, `cut -x -f drop1` | Retains (`-f`, `-o` to preserve order) or excludes (`-x`) columns. |
| **`rename`** | `rename old_col,new_col` | Renames headers in-stream (`-r` enables regex capture groups). |
| **`reorder`** | `reorder -f col1,col2`, `reorder -e -f col3` | Moves columns to start (`-f`) or end (`-e`). |
| **`filter`** | `filter '$status >= 400 && ${resp-ms} > 500'` | Row predicate filtering with boolean ops and regex (`=~`). |
| **`put`** | `put '$total = $q * $p; $host = hostname()'` | In-stream column calculation, mutation, and conditionals. |
| **`head` / `tail`** | `head -n 25`, `tail -n 25` | Slices first or last N records (optional `-g GRP` per group). |

### Aggregations, Reshaping & Relational

| Verb | Syntax Pattern | Behavioral Rule / Operation |
| :--- | :--- | :--- |
| **`stats1`** | `stats1 -a count,mean,p50,p95,max -f val -g grp` | Grouped univariate stats; emits `val_count`, `val_p95`, etc. (`-w N` sliding window). |
| **`stats2`** | `stats2 -a corr,linreg-ols -f x,y -g grp` | Bivariate statistics (Pearson correlation, covariance, OLS/PCA regression). |
| **`step`** | `step -a rsum,delta,ratio -f amt -g acct` | Running totals, deltas, ratios, EWMA, and lag/lead shifts across adjacent rows. |
| **`fill-down`** | `fill-down -f status,category` | Fills empty or absent fields from the most recent non-empty preceding row. |
| **`top`** | `top -n 5 -a -f metric -g grp` | Emits top N records per group (`-a` keeps all fields; `--min` for smallest). |
| **`fraction`** | `fraction -f val -g grp` | Computes row share of group total (`-p` for percent, `-c` for cumulative). |
| **`join`** | `join -u -j key -f LEFT_FILE RIGHT_FILE` | Inner (`-j`), Left (`--ul`), Right (`--ur`), Full (`--ul --ur`); `-u` unsorted, `-s` pre-sorted. |
| **`reshape`** | `reshape -i q1,q2 -o quarter,val` | Wide-to-long melt (`-i`/`-o`) or long-to-wide pivot (`reshape -s key,val`). |
| **`flatten` / `unflatten`** | `flatten -s "."`, `unflatten -s "."` | Flattens nested JSON objects to dotted columns or rebuilds nested objects. |
| **`sort`** | `sort -f text_col -nr desc_num` | Multi-key stable sort: lexical (`-f`), numeric (`-n`), numeric desc (`-nr`). |

## 4. High-Leverage Composite Examples

```bash
# Stage 1: Gzipped CSV pipeline with hyphenated fields, stats1, sort, and bounded display
mlr --icsv --opprint --gzin \
  clean-whitespace \
  then filter '${status-code} >= 400 && is_not_null(${latency-ms})' \
  then stats1 -a count,mean,p95,max -f latency-ms -g endpoint,status-code \
  then sort -nr latency-ms_count \
  then head -n 10 \
  access_logs.csv.gz

# Stage 2: Convert heterogeneous JSONL stream to uniform CSV with row-count verification
mlr --ijsonl --ocsv \
  unsparsify \
  then regularize \
  then reorder -f timestamp,event_type,user_id \
  events.jsonl > events_clean.csv
mlr --csv count events_clean.csv

# Stage 3: Unsorted relational join followed by wide-to-long melt and bounded check
mlr --csv \
  join -u -j customer_id -f customers.csv \
  then reshape -i q1_rev,q2_rev,q3_rev,q4_rev -o quarter,revenue \
  then sort -f country -nr revenue \
  sales_wide.csv > sales_long.csv
mlr --csv head -n 10 sales_long.csv
```
