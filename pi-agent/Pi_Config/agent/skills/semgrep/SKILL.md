---
name: semgrep
description: Multi-language SAST, custom YAML rule authoring, taint tracking, and OWASP/CWE security auditing (e.g. semgrep scan --config auto --json -q TARGET).
---

# Semgrep SAST, Custom YAML Rules & Taint Tracking

Multi-language AST-based static application security testing (SAST) and taint analyzer across 30+ languages (Python, TypeScript, JavaScript, Go, Java, Rust, C#, C++, Ruby, PHP). Runs natively on Windows, macOS, and Linux without requiring WSL or Docker.

---

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

| Primitive / Redirect / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit: SCA / CVEs** | Semgrep scans source ASTs, not third-party manifest lockfiles | Use `snyk` (`snyk test --json`) for package dependency CVEs, containers, and IaC manifests. |
| **Better-Fit: Live Secrets** | Registry `p/secrets` detects patterns without live key verification | Use `secret-scanning` (`trufflehog filesystem . --results=verified`) for live-verified credentials. |
| **Better-Fit: Bulk Rewrites** | Semgrep rules add overhead for fast syntax-only code transforms | Use `ast-grep` (`ast-grep run -p PATTERN -r REWRITE -U`) for fast structural code rewrites. |
| **Auto vs Registry Config** | `--config auto` sends project URL/stack metadata to log in to Registry and fails when metrics are off | Prefer explicit packs (`--config p/default`) or local YAML (`--config ./rules/ --metrics=off`) for deterministic or air-gapped scans. |
| **Interactive Login & Auth** | Interactive login prompts stdin/browser and hangs subshells; unauthenticated JSON omits `lines` | Run unauthenticated `semgrep scan` for local/public rules, or export `SEMGREP_APP_TOKEN` in CI for private rules. |
| **Findings Exit Code 1** | With `--error`, exit `1` means findings matched while exit `2`+ means fatal error | Handle exit `0`/`1` explicitly: POSIX `\|\| [ $? -eq 1 ]`; PowerShell check `$LASTEXITCODE -in 0,1`. |
| **Windows Native & Quoting** | Native Windows CLI runs without WSL/Docker (parallelism capped to 1 job); PowerShell expands double-quoted metavariables | Run `semgrep` directly in PowerShell; single-quote `--pattern 'db.query($SQL)'` and set `$env:SEMGREP_SEND_METRICS='off'` offline. |
| **Destructive Autofix** | `--autofix` rewrites files in place; `--dryrun` alone without `--autofix` does nothing | Preview patches safely with `semgrep scan --autofix --dryrun` on a clean git tree before applying `--autofix`. |

---

## 2. Ruleset Packs, Custom YAML & Taint Rules

Combine multiple packs or local YAML files by repeating `--config`:

| Ruleset Pack | CLI Target (`--config`) | Target Language / Domain & Capabilities |
| :--- | :--- | :--- |
| **Curated Baseline** | `p/default` | Static, high-signal multi-language baseline (predictable alternative to `--config auto`). |
| **OWASP Top 10** | `p/owasp-top-ten` | Web vulnerabilities (SQLi, SSRF, IDOR, XSS, Broken Auth). |
| **CWE Top 25** | `p/cwe-top-25` | MITRE most dangerous software weakness patterns. |
| **Security Audit** | `p/security-audit` | Deep security and cryptographic audit rules. |
| **Python / Bandit** | `p/bandit` | AST replacement for legacy Python `bandit` checks. |
| **Secrets (Pattern-Only)** | `p/secrets` | Local pattern/entropy scan (use `secret-scanning` for live verification). |
| **TypeScript / Web** | `p/typescript`, `p/react` | DOM XSS, prototype pollution, Node.js, and SSR flaws. |
| **Go** | `p/golang` | Goroutine leaks, context handling, SQLi, and crypto flaws. |
| **IaC / Containers** | `p/dockerfile`, `p/terraform` | Container hardening and cloud infrastructure misconfigurations. |

- **Custom YAML Rules**: Define `rules:` with `id`, `languages`, `severity`, `message`, AST combinators (`pattern`, `patterns`, `pattern-either`, `pattern-not`, `pattern-inside`, `metavariable-regex`, `focus-metavariable`), and optional `fix`. Validate via `semgrep validate rules/` and unit-test via `semgrep test rules/` (`# ruleid:` / `# ok:`).
- **Taint Tracking**: Set `mode: taint` with `pattern-sources`, `pattern-sinks`, `pattern-sanitizers`, and optional `pattern-propagators`; pass `--dataflow-traces` to print source-to-sink paths in text or SARIF output. Full schemas and tested YAML templates: [references/custom_rules.md](references/custom_rules.md).

---

## 3. Scan Execution, Autofix & Output Flags Matrix

| Category | Flag / Parameter | Values / Syntax | Purpose / Behavioral Rule |
| :--- | :--- | :--- | :--- |
| **Rule Source** | `-c`, `--config` | `p/default`, `./rules/` | Registry pack, local YAML file/dir, or URL (repeatable). |
| **Ad-hoc Search** | `-e`, `--pattern`, `-l` | `'db.query($SQL)'`, `--lang ts` | Single-pattern AST search without a YAML rule (`--lang` required). |
| **Quiet Output** | `-q`, `--quiet` | Flag | Suppresses banner, status boxes, and summary; emits findings only. |
| **JSON Output** | `--json` | Stdout stream | Prints structured JSON to stdout for piping to `jq` (pair with `-q`). |
| **JSON File** | `--json-output` | `FILE.json` | Writes full JSON findings to disk while keeping text output on stdout. |
| **SARIF Output** | `--sarif-output` | `FILE.sarif` | Writes SARIF report for GitHub Code Scanning, IDEs, and taint traces. |
| **Taint Traces** | `--dataflow-traces` | Flag | Explains non-local source-to-sink hops for `mode: taint` (text and SARIF only). |
| **Automated Fixes** | `--autofix`, `--dryrun` | In-place / preview | Applies rule `fix:` patches; combine `--autofix --dryrun` to preview diffs safely. |
| **Severity Filter** | `--severity` | `ERROR`, `WARNING`, `INFO` | Restricts reported findings to matching severities (repeatable). |
| **CI Failure Gate** | `--error` | Flag | Exits `1` when blocking findings exist (`0` clean, `2`+ fatal error). |
| **File Filtering** | `--include`, `--exclude` | Glob (`"src/**"`, `"vendor/**"`) | Filters target paths with gitignore-style globs alongside `.semgrepignore`. |
| **Ignore Override** | `--no-git-ignore` | Flag | Disables `.gitignore` filtering so gitignored files and submodules are scanned. |
| **Baseline Diff** | `--baseline-commit` | `COMMIT_SHA` | Reports only findings introduced since the given git commit (requires clean tree). |
| **Privacy / Offline** | `--metrics=off` | Flag (`SEMGREP_SEND_METRICS=off`) | Disables telemetry pingbacks; pair with local `--config ./rules/` offline. |

---

## 4. High-Leverage Composite Examples

```bash
# 1. Multi-pack audit with SARIF output and POSIX CI exit-code 1 handling
semgrep scan --config p/owasp-top-ten --config p/default --severity ERROR --sarif-output=semgrep.sarif --error src/ || [ $? -eq 1 ]

# 2. Validate, unit-test, and execute custom YAML + taint rules offline with dataflow traces
SEMGREP_SEND_METRICS=off semgrep validate rules/ && SEMGREP_SEND_METRICS=off semgrep test rules/
semgrep scan --config rules/ --dataflow-traces --metrics=off src/

# 3. Ad-hoc AST search emitting quiet JSON to stdout and counting hits with jq
semgrep scan --pattern 'db.query($SQL)' --lang ts --json -q --metrics=off src/ | jq '{count: (.results | length), files: ([.results[].path] | unique)}'
```

```powershell
# 4. Windows PowerShell: safe autofix preview + exit-code 1 handling (single-quote $VAR patterns)
semgrep scan --config rules/ --autofix --dryrun --error -q --metrics=off src/
if ($LASTEXITCODE -notin 0, 1) { throw "Semgrep fatal error: exit $LASTEXITCODE" }
```
