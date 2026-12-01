---
name: ck
description: Semantic, hybrid, and lexical codebase search for discovering code by concept or keyword (e.g. ck --jsonl PATTERN, ck --hybrid --jsonl QUERY, ck --sem --jsonl CONCEPT).
---

# `ck` (Seek) Codebase Search Capabilities Reference

AI-native local search engine providing FastEmbed/ONNX semantic vector search, Tantivy BM25 lexical ranking, Reciprocal Rank Fusion (RRF) hybrid retrieval, and Tree-sitter AST section extraction.

---

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

| Redirect / Primitive / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit Redirects** | Semantic indexing wastes time on exact text, AST refactors, filenames, or configs | Route exact literal/regex to `rg`, syntax-tree search/refactor to `ast-grep`, filename discovery to `fd`, and YAML/JSON queries to `yq` or `jq` |
| **First-Run Index Latency** | First semantic/hybrid/lexical run downloads ONNX weights and indexes files (30–120s on large repos) | Run `ck --status .` (or `ck --status-json .`) first; scope queries to a target subdir (`src/`) or pre-build once with `ck --index PATH` |
| **High `--hybrid` Threshold** | RRF scores range from 0.01 to 0.05; semantic thresholds like 0.60 return zero hits | Use `--threshold 0.60` for `--sem`, and `--threshold 0.02` for `--hybrid` |
| **Unbounded `--full-section`** | Enclosing classes flood context windows; unsupported plain-text formats lack AST parsers | Pair `--full-section` with `--limit 3`, or preview locations via `--jsonl --no-snippet`; if AST fails, switch to `ck --lex QUERY` |
| **Index Directory Isolation** | Default indexing writes an in-tree `.ck/` cache that pollutes git working trees | Set `$env:CK_INDEX_DIR = "$env:LOCALAPPDATA\ck\indexes"` (PowerShell) or `export CK_INDEX_DIR=~/.cache/ck/indexes` (POSIX) |
| **`.ckignore` & Config Blindspot** | Auto-generated `.ckignore` skips media, binaries, and `.json`/`.yaml`/`.yml` alongside `.gitignore` | Keep `.gitignore` + `.ckignore` defaults for code; add `--no-ckignore`, `--no-ignore`, or `--hidden` only when searching excluded files |
| **Stale Offsets & Headless Runs** | Branch switches drift line numbers; interactive TUI/MCP modes hang subshells | Run `ck --clean-orphans .` or `ck --reindex .` on offset drift; run headless queries with `-q` and keep stderr separate from `jq` pipes |

---

## 2. Retrieval Modes & Embedding Models Matrix

| Mode / Model | CLI Flag / Value | Engine / Profile | Target Use Case & Trade-offs |
| :--- | :--- | :--- | :--- |
| **Semantic** | `--sem QUERY` | FastEmbed cosine (default top 10, ≥ 0.6) | Conceptual queries, architecture, and intent without exact keywords (auto-indexed). |
| **Hybrid** | `--hybrid QUERY` | RRF combining regex + semantic (0.01–0.05) | Highest precision when blending exact identifiers with conceptual intent (auto-indexed). |
| **Lexical** | `--lex QUERY` | Tantivy BM25 ranked full-text | Multi-term tokenized phrase ranking regardless of word order (auto-indexed). |
| **Regex (Fallback)** | `--regex` or `ck REGEX` | Zero-index grep-compatible matcher | Prefer `rg` for raw regex; supports `-i`, `-w`, `-F`, `-C NUM`, `-l`, `-L`. |
| **AST Section** | `--full-section` | Tree-sitter boundary extraction | Returns enclosing functions/classes (Python, JS/TS, Rust, Go, C/C++, Ruby, Haskell, C#, Zig, Dart, Elixir, Markdown). |
| **`bge-small`** | `--model bge-small` | Default; ~400-token chunks | Fastest local indexing and crisp chunk granularity; best default for most repositories. |
| **`mxbai-xsmall`** | `--model mxbai-xsmall` | 4K context window, 384 dims | Lightweight local Mixedbread embeddings balancing speed and wider context. |
| **`nomic-v1.5`** | `--model nomic-v1.5` | 1024-token chunks, 8K capacity | Better recall across large functions, long files, and documentation. |
| **`jina-code`** | `--model jina-code` | 1024-token chunks, 8K capacity | Specialized for programming-language syntax and code semantics. |

---

## 3. Flags, Output Schemas & Index Maintenance Matrix

| Category | Flag / Option | Parameters / Syntax | Behavioral Rule & Output Schema |
| :--- | :--- | :--- | :--- |
| **Agent JSONL** | `--jsonl` | Line-delimited JSON | Primary agent format. Fields: `path`, `span` (`byte_start`, `byte_end`, `line_start`, `line_end`), `language`, `snippet`, `score`. |
| **Metadata Only** | `--jsonl --no-snippet` | Omits `snippet` key | Suppresses code bodies only in `--jsonl` mode (no effect on plain text or `--json`). |
| **Rich NDJSON** | `--json` / `--json-v1` | Line-delimited JSON | Emits NDJSON objects (not an array) with `file`, `span`, `lang`, `symbol`, `score`, `signals` (`lex_rank`, `vec_rank`, `rrf_score`), `preview`, `model`. |
| **Display & Quiet** | `--scores` / `-q` | Score prefix / quiet mode | Prints `[0.950]` scores in text mode; `-q` suppresses indexing progress on stderr. |
| **Filtering** | `--threshold` / `--limit` | Float / integer (`--topk` alias) | Caps hits (default `10` for `--sem`) and filters scores (`0.60` sem, `0.02` hybrid). |
| **Scope & Exclude** | `PATH` / `--exclude` | Dir, glob (`'src/**/*.rs'`), or pattern | Positional path or glob scopes search; repeatable `--exclude DIR` uses `.gitignore` syntax. |
| **Reranking** | `--rerank` | `--rerank-model jina` (or `bge`, `mxbai`) | Cross-encoder re-scoring for top candidates (default model: `jina`). |
| **Status & Build** | `--status` / `--index` | Dir (`.`) + optional `--model NAME` | `--status` / `--status-json` inspect cache safely; `--index` pre-builds embeddings. |
| **Model & Cleanup** | `--switch-model` / `--clean` | Model name (+ `--force`) / `--clean-orphans` | Rebuilds index for a new model, removes `.ck/` (`--clean`), prunes deleted files (`--clean-orphans`), or refreshes before search (`--reindex`). |

> **Windows & Cache Notes:** `--jsonl` `path` and `--json` `file` emit `\\?\`-prefixed paths on Windows, and npm-wrapped `ck` may print Node warnings to stderr (never merge stderr into `jq`). ONNX weights cache in `%LOCALAPPDATA%\ck\cache\models\` (`~/.cache/ck/models/` on POSIX).

---

## 4. High-Leverage Composite Examples

```bash
# Stage 1: Check index status safely, then run bounded semantic AST search with count verification
ck --status-json . | jq '{index_exists, total_files, embedded_chunks}'
ck -q --sem --full-section --limit 3 --threshold 0.65 --jsonl "token bucket rate limiter middleware" src/ | jq -s 'length'

# Stage 2: Token-conserving hybrid search returning only coordinates and scores (no code bodies)
ck -q --hybrid --threshold 0.02 --limit 5 --jsonl --no-snippet "authMiddleware jwt validation" src/ | jq -c '{path, lines: [.span.line_start, .span.line_end], score}'

# Stage 3: Scoped semantic search with cross-encoder reranking and directory exclusions
ck -q --sem --rerank --rerank-model jina --exclude tests --limit 10 --scores "connection pool timeout backoff" crates/ | head -n 25
```
