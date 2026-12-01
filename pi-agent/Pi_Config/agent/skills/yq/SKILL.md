---
name: yq
description: Default tool to query, mutate in-place, and convert YAML, TOML, XML, and JSON config files while preserving comments (e.g. yq .FIELD FILE.yml, yq -i .FIELD = VAL FILE.yml).
---

# `yq` (Mike Farah Go v4+) Capabilities Reference

High-performance CLI processor for YAML, JSON, TOML, XML, INI, HCL, CSV, TSV, and Properties. Evaluates expressions in-place while strictly preserving comments, formatting, and YAML anchors.

> **Target Dialect:** Mike Farah `yq` (Go v4+), **not** Python `yq` (`jq` wrapper). Expression syntax and operators differ.

---

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

| Primitive / Redirect / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit: Pure JSON** | Pure JSON filtering, reshaping, or streaming pipelines | Route pure JSON workloads to `jq` instead of `yq` |
| **Better-Fit: Large Tables** | Large CSV, TSV, JSONL, or Parquet analytics and joins | Route tabular SQL to `duckdb` or streaming records to `mlr` |
| **Better-Fit: Source Code** | Syntax-aware source search or multi-file code refactoring | Route source code queries and rewrites to `ast-grep` |
| **ANSI Color Pollution** | Terminal escapes in stdout corrupt programmatic parsing | Always pass `-M` (or `--no-colors`) when capturing stdout |
| **Silent Missing Key Null** | Querying a missing key exits 0 and prints null | Pass `-e` (or `--exit-status`) to return exit code 1 on null, false, or missing keys |
| **Destructive In-Place Edit** | Writing `-i` with a failing expression can overwrite or empty the file | Dry-run with `yq -e 'EXPR' FILE` first; if it errors, stop before running `yq -i` |
| **Shell & PowerShell Quoting** | Double quotes expand `$VAR`; PowerShell 5.1 strips inner double quotes inside single quotes | Single-quote expressions; on PowerShell set `$env:VAR = "val"` + `strenv(VAR)`, or pass `--from-file EXPR.yq` |
| **Type Ingestion Drift** | Plain `env(VAR)` applies YAML type coercion to strings | Use `strenv(VAR)` for literal strings and `env(VAR)` only for booleans or numbers |
| **Stdin Format Blindspot** | File extensions auto-detect format, while piped stdin defaults to YAML | Always pass `-p=xml`, `-p=toml`, `-p=ini`, or `-p=hcl` when piping non-YAML via stdin |

---

## 2. CLI Execution Flags & Format Conversion Matrix

| Flag / Subcmd | Short | Purpose | Verified Syntax Pattern |
| :--- | :--- | :--- | :--- |
| `--inplace` | `-i` | Mutate first input file in-place | `yq -i '.a.b = strenv(VAL)' FILE.yml` |
| `--exit-status` | `-e` | Exit code 1 if match is null, false, or missing | `yq -e '.enabled' FILE.yml` |
| `--output-format` | `-o` | Output: `yaml`, `json`, `toml`, `xml`, `props`, `csv`, `tsv`, `ini`, `hcl`, `shell` | `yq -o=json FILE.yml` |
| `--input-format` | `-p` | Input: `yaml`, `json`, `toml`, `xml`, `props`, `csv`, `tsv`, `ini`, `hcl`, `lua` | `yq -p=xml -o=json FILE.xml` |
| `eval-all` (subcmd) | `ea` | Load all docs across files into one stream (`fi` = file index) | `yq ea 'select(fi == 0) * select(fi == 1)' F1.yml F2.yml` |
| `--null-input` | `-n` | Construct document from scratch without reading input | `yq -n '.name = "app" \| .port = 8080'` |
| `--unwrapScalar` | `-r` | Print unquoted raw scalar (default on for YAML; useful with `-o=json`) | `yq -o=json -r '.spec.version' FILE.yml` |
| `--no-doc` | `-N` | Omit `---` YAML document separator headers | `yq -N '.metadata.name' FILE.yml` |
| `--indent` | `-I` | Set output indentation spaces (default 2) | `yq -I=4 FILE.yml` |
| `--no-colors` | `-M` | Disable ANSI color escapes for clean stdout | `yq -M '.spec' FILE.yml` |
| `--from-file` | — | Load expression from file (avoids shell quote escaping) | `yq --from-file EXPR.yq FILE.yml` |

---

## 3. Dialect, XML, Cross-File & Mutation Matrix

| Capability | Syntax Pattern | Behavioral Rule / Purpose |
| :--- | :--- | :--- |
| **Assign / Overwrite** | `.path = "val"` | Sets value and creates intermediate map keys automatically. |
| **Env Injection (Safe)** | `.path = strenv(VAR)` | Injects env var as literal string without quote or type coercion bugs. |
| **Append to Array** | `.items += ["item"]` | Appends elements to an array. |
| **Deep Merge** | `exprA * exprB` | Recursive map merge; right operand values take precedence. |
| **Cross-File Load** | `.db = load("other.yml")`, `.note = load_str("note.txt")` | Loads parsed YAML/JSON (or `load_xml("other.xml")`) or raw text from another file. |
| **XML Attributes & Text** | `.root.item.+@id`, `.root.item.+content` | Accesses XML attributes and element text; quote names with colons as `."+@xml:lang"`. |
| **Delete Key or Item** | `del(.path)`, `del(.items[] \| select(. == "x"))` | Deletes matching keys or filtered array elements. |
| **Pick & Omit** | `pick(["k1", "k2"])`, `omit(["k1"])` | Whitelists or blacklists specified map keys. |
| **Doc & File Filter** | `select(.kind == "Service")`, `select(fi == 1)` | Filters multi-doc streams or selects file index under `yq ea`. |
| **Comments & Timestamps** | `.ver line_comment = "note"`, `.ts = now` | Appends inline comment preserving formatting or sets RFC 3339 timestamp. |

---

## 4. High-Leverage Composite Examples

```powershell
# Stage 1 (Windows PowerShell): In-place config bump with env injection, timestamp, comment, and verification
$env:APP_VERSION = "2.4.0"; $env:NOTE = "CI auto-bump"
yq -i '.version = strenv(APP_VERSION) | .build.timestamp = now | .version line_comment = strenv(NOTE)' config.yml
yq -e -M '.version' config.yml

# Stage 2 (XML): Mutate XML attribute (+@id) and text (+content) in-place, then verify
$env:EP_ID = "v2"; $env:EP_URL = "https://api.example.com"
yq -i '.service.endpoint.+@id = strenv(EP_ID) | .service.endpoint.+content = strenv(EP_URL)' service.xml
yq -e -M -p=xml '.service.endpoint.+@id' service.xml
```

```bash
# Stage 3 (POSIX bash): Deep-merge configs with cross-file load() and multi-doc Kubernetes image update
yq ea 'select(fi == 0) * select(fi == 1) | .db = load("db.yml")' base.yml override.yml | yq -M '.db'
APP_IMAGE="ghcr.io/example/web:v2.5.0" yq -i '
  (select(.kind == "Deployment") | .spec.template.spec.containers[] | select(.name == "web-api")).image = strenv(APP_IMAGE)
' manifests.yml
yq -e -M '(select(.kind == "Deployment") | .spec.template.spec.containers[].image)' manifests.yml
```
