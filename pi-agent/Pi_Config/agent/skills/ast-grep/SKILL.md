---
name: ast-grep
description: Default structural AST search, YAML rule scanning, code outlining, and syntax-aware refactoring across languages (e.g. ast-grep run -p PATTERN -l LANG, ast-grep scan -r rule.yml).
---

# `ast-grep` Structural AST Search, Scan & Refactoring

Syntax-aware AST search (`run`), YAML rule scanning (`scan`), symbol outlining (`outline`), and batch refactoring across TypeScript, Python, Rust, Go, C/C++, Java, and more. Matches syntax trees regardless of formatting or comments.

---

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

| Primitive / Redirect / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit Redirects** | AST parsing fails on plain text, logs, comments, or config schemas | Route plain text/comments/non-code → `rg`; semantic search → `ck`; filenames → `fd`; security SAST/taint → `semgrep`; YAML/TOML/XML/INI/HCL → `yq`. |
| **Dry-Run Diff Preview** | Blind `-U` rewrites can corrupt unintended call sites | Always run `-r REWRITE` or `scan -r rule.yml` without `-U` first to inspect the unified diff preview, then re-run with `-U` to apply headlessly. |
| **PowerShell `$VAR` Quoting** | Double quotes in bash or PowerShell expand `$VAR` and `$$$ARGS` to empty strings | Always single-quote patterns and rewrites (`-p 'fn($A, $$$ARGS)'`); in PowerShell 5.1 prefer `scan -r rule.yml` when rules contain quotes. |
| **`run` vs `scan` Split** | Inline/file YAML rules only work in `scan`; `-r` changes meaning per subcommand | Use `ast-grep scan --inline-rules` or `ast-grep scan -r rule.yml` (put `id:` and `language:` in YAML); reserve `-r REWRITE` and `-l LANG` for `run`. |
| **Interactive Hang & Exit 1** | Interactive confirmation mode hangs non-TTY subshells; `run` exits 1 on 0 matches | Apply batch edits headlessly with `-U` (`--update-all`); treat `run` exit code 1 with empty stdout as zero matches. |
| **Silent Mismatch & `stopBy`** | Grammar quirks return 0 matches; relational `stopBy` defaults to `neighbor` (depth 1) | Inspect parsed patterns via `--debug-query=pattern -l LANG` (or `ast`/`cst`); set `stopBy: end` inside `inside`/`has` YAML rules for arbitrary depth. |
| **Variadic & Scope Safety** | Single `$VAR` matches 1 node only; unscoped rewrites hit tests or vendor dirs | Capture 0+ variadic items with `$$$ARGS`; bound targets via explicit dirs or `--globs '!tests/**'` (there is no short glob flag). |

---

## 2. Subcommands, Flags, Metavariables & JSONL Schema

| Subcommand / Flag | Syntax / Values | Behavioral Rule / Purpose |
| :--- | :--- | :--- |
| `ast-grep run` | `ast-grep run -p 'PAT' -l LANG PATH` | One-off AST search; add `-r 'FIX'` for diff preview, `-U` to write in-place. |
| `ast-grep scan` | `ast-grep scan -r rule.yml PATH` | Execute single YAML rule file (`id`, `language`, `rule`, optional `constraints`, `fix`); `-c sgconfig.yml` for multi-rule projects. |
| `ast-grep scan --inline-rules` | `ast-grep scan --inline-rules 'YAML' PATH` | Run inline YAML rule without a file; separate multiple rules with `---`. |
| `ast-grep outline` | `ast-grep outline PATH` | Inspect symbols, imports, exports, and members (`--items`, `--view`, `--type`, `--json=stream`). |
| `--globs GLOB` | `--globs 'src/**' --globs '!tests/**'` | Include/exclude paths using `.gitignore` globs (works on `run`, `scan`, `outline`). |
| `-k` / `--selector` | `-k call_expression` / `--selector KIND` | Match by Tree-sitter/ESQuery kind or extract a sub-node kind from `-p`. |
| `--strictness` | `smart`, `cst`, `ast`, `relaxed`, `signature`, `template` | Controls AST/trivia matching strictness (`smart` is default). |
| `--debug-query=FMT` | `pattern`, `ast`, `cst`, `sexp` | Prints Tree-sitter parse of `-p` to debug mismatches; requires `-l LANG`. |
| `--json=stream` | `stream`, `pretty`, `compact` (must use `=`) | Emits JSONL (1 object/line) for `jq` pipelines; add `--max-results 25` on `scan` to bound output. |

| Token / Output Key | Scope | Exact Behavior / Schema |
| :--- | :--- | :--- |
| `$VAR` / `$_` | Single named AST node | Captures one node (`$A == $A` enforces subtree equality); `$_` is non-capturing. |
| `$$$ARGS` | Multi-node variadic | Matches zero or more comma-delimited arguments, parameters, or statements. |
| `inside` / `has` / `precedes` / `follows` | YAML relational rules | Combine with `not`, `all`, `any`; always set `stopBy: end` (or a stop rule) for deep nesting. |
| `run --json=stream` keys | Top-level JSONL object | `.file`, `.range.start.line` (0-indexed), `.range.start.column`, `.text`, `.lines`, `.language`, `.metaVariables.single.VAR.text`, `.metaVariables.multi.ARGS[].text`, `.replacement` (with `-r`). |
| `scan --json=stream` extra keys | Added on `scan` | `.ruleId`, `.severity`, `.message`, `.note`, `.labels` (add `--include-metadata` for rule metadata). |

See [references/yaml-rules.md](references/yaml-rules.md) for full `constraints`/`fix` YAML templates, `sgconfig.yml`, strictness/outline tables, and PowerShell 5.1 quoting recipes.

---

## 3. High-Leverage Composite Examples

```bash
# 1. Dry-run diff preview, then headless in-place refactor and verification
ast-grep run -p 'oldFetch($URL, $CB, $OPTS)' -r 'newFetch($URL, { callback: $CB, options: $OPTS })' -l ts --globs '!tests/**' src/
ast-grep run -p 'oldFetch($URL, $CB, $OPTS)' -r 'newFetch($URL, { callback: $CB, options: $OPTS })' -l ts --globs '!tests/**' -U src/
ast-grep run -p 'oldFetch($$$ARGS)' -l ts src/ --json=stream | wc -l

# 2. Relational YAML scan (inline or -r rule.yml) piped to jq with verified --json=stream keys
ast-grep scan --inline-rules '
id: unauth-sql
language: TypeScript
rule:
  pattern: db.query($SQL)
  inside:
    pattern: function $HANDLER($REQ, $RES) { $$$ }
    stopBy: end
    not:
      has:
        pattern: authMiddleware($$$)
        stopBy: end
' --max-results 25 --json=stream src/ | jq -c '{file, line: (.range.start.line + 1), ruleId, text, sql: .metaVariables.single.SQL.text}'

# 3. Structural symbol outline (digest view or JSONL) + file-based rule scan
ast-grep outline --items structure --view digest src/services/AuthService.ts | head -n 40
ast-grep scan -r rules/no-insecure-fetch.yml --json=stream src/ | jq -c '{file, line: (.range.start.line + 1), replacement}'
```
