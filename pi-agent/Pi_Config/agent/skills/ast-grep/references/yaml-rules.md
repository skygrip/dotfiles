# `ast-grep` YAML Rules, `--json=stream` Schemas & `outline` Reference

Detailed rule templates, verified JSONL output schemas, strictness modes, and PowerShell 5.1 notes.

---

## 1. YAML Rule Files (`ast-grep scan -r rule.yml` & Multi-Rule Projects)

Every YAML rule requires `id`, `language`, and `rule`. Optional keys include `constraints`, `fix`, `severity` (`error`, `warning`, `info`, `hint`, `off`), `message`, and `note`.

```yaml
# rules/no-insecure-fetch.yml — run with: ast-grep scan -r rules/no-insecure-fetch.yml src/
id: replace-http-fetch
language: TypeScript
severity: warning
message: Use secureFetch for plaintext HTTP URLs
rule:
  pattern: fetch($URL)
constraints:
  URL:
    regex: http://
fix: secureFetch($URL)
```

- **Dry-run diff preview:** `ast-grep scan -r rules/no-insecure-fetch.yml src/` prints unified diffs for `fix:` without editing files.
- **Apply in-place:** `ast-grep scan -r rules/no-insecure-fetch.yml -U src/` applies all fixes headlessly.
- **Multiple inline rules:** Separate YAML documents with `---` inside `ast-grep scan --inline-rules`.
- **Multi-rule project config (`sgconfig.yml`):** Point `ruleDirs: [rules]` in `sgconfig.yml`, then run `ast-grep scan -c sgconfig.yml src/` (filter rules via `--filter REGEX` or `--min-severity warning`, or emit CI reports via `--format sarif` / `--format github`).

### Relational `stopBy` Semantics

| `stopBy` Value | Traversal Scope | When to Use |
| :--- | :--- | :--- |
| `neighbor` *(default)* | Immediate parent (`inside`) or direct child (`has`) only | Fast local structural checks where nesting depth is fixed at 1 |
| `end` | Traverses all the way to root (`inside`) or leaves (`has`) | Arbitrary nesting depth (functions, nested blocks, expressions) |
| `{ kind: function_definition }` | Stops traversal once a node matching the sub-rule is reached | Bound search within the enclosing function or class scope |

---

## 2. Verified `--json=stream` Output Schemas

Each line is one standalone JSON object. **Line and column numbers under `.range` are 0-indexed** (add `+ 1` in `jq` for 1-based editor line numbers).

### `ast-grep run --json=stream` (with optional `-r`)

```json
{
  "text": "old_call(x, y)",
  "range": {
    "byteOffset": { "start": 0, "end": 14 },
    "start": { "line": 0, "column": 0 },
    "end": { "line": 0, "column": 14 }
  },
  "file": "src/app.py",
  "lines": "old_call(x, y)",
  "language": "Python",
  "replacement": "new_call(y, x)",
  "metaVariables": {
    "single": { "A": { "text": "x" }, "B": { "text": "y" } },
    "multi": { "ARGS": [{ "text": "x" }, { "text": "," }, { "text": "y" }] },
    "transformed": {}
  }
}
```

### `ast-grep scan --json=stream` Additional Fields

Includes all `run` fields above plus:
- `.ruleId` (string rule `id`)
- `.severity` (`hint`, `info`, `warning`, `error`)
- `.message` and `.note` (string or `null`)
- `.labels` (array of `{ text, range, style }` where `style` is `primary` or `secondary`)
- Pass `--include-metadata` with `--json=stream` to include custom YAML `metadata:` keys.

### `ast-grep outline --json=stream` Fields

Emits one object per file: `.path`, `.language`, and `.items[]` where each item has `.role`, `.symbolType` (`function`, `class`, `constant`, etc.), `.name`, `.range`, `.signature`, `.astKind`, `.isImport`, and `.isExported`.

---

## 3. Strictness Modes & `outline` Options

| Strictness Mode | Match Behavior | Typical Use Case |
| :--- | :--- | :--- |
| `smart` *(default)* | Matches all pattern nodes; skips unnamed source trivia | General structural search and refactoring |
| `cst` | Exact match of every Concrete Syntax Tree node | Formatting- and punctuation-sensitive matches |
| `ast` | Matches named AST nodes only | Ignores unnamed punctuation tokens |
| `relaxed` | Matches named AST nodes while ignoring comments | Matching across inline comments |
| `signature` | Matches named AST nodes without comparing text | Matching shapes/signatures regardless of identifiers |
| `template` | Matches text tokens while ignoring node kinds | Cross-construct text-template matching |

| `outline` Flag | Values / Syntax | Purpose |
| :--- | :--- | :--- |
| `--items` | `auto`, `structure`, `exports`, `imports`, `all` | Control top-level items (`structure` for files, `exports` for dirs in `auto`) |
| `--view` | `auto`, `names`, `signatures`, `digest`, `expanded` | Control detail level (`digest` for files, `names` for dirs in `auto`) |
| `--type` | `class,enum` (comma-separated) | Keep only matching symbol types |
| `--match` | `REGEX` | Filter top-level items by name or signature regex |
| `--pub-members` | boolean flag | Display only public members in member views |

---

## 4. PowerShell 5.1 Quoting Notes

- Always single-quote patterns (`-p 'fn($A, $$$ARGS)'`) so PowerShell does not expand `$A` or `$$$ARGS` to empty strings.
- PowerShell 5.1 strips unescaped inner double quotes when passing multi-line strings to native executables. For YAML rules containing regexes with double quotes, save the rule to a file and run `ast-grep scan -r rule.yml src/` (or use a single-quoted here-string `@' ... '@` without inner double quotes).
