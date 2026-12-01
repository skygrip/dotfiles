# Semgrep Custom YAML Rules & Taint Tracking Reference

Author, validate, and unit-test declarative AST rules and intra-procedural dataflow (`mode: taint`) rules without leaving the local CLI.

---

## 1. Custom YAML Rule Structure & Pattern Operators

Every rule file defines a top-level `rules:` list with required metadata (`id`, `languages`, `severity`, `message`) and one or more AST matchers:

| Key / Operator | Role | Syntax / Behavioral Rule |
| :--- | :--- | :--- |
| `rules:` | Root list | Required top-level YAML sequence containing one or more rule objects. |
| `id`, `languages`, `severity`, `message` | Rule metadata | Required per rule. `severity` accepts `ERROR`, `WARNING`, or `INFO`; `message` interpolates `$VAR`. |
| `pattern` | Single AST match | Matches code syntax using `$UPPERCASE` metavariables and `...` ellipsis wildcards. |
| `patterns` | Logical AND | Requires every nested clause (`pattern`, `pattern-inside`, `pattern-not`, `metavariable-regex`) to match. |
| `pattern-either` | Logical OR | Matches when any nested sub-pattern matches the target AST node. |
| `pattern-not` | Logical NOT | Excludes specific safe AST patterns; must be paired with at least one positive matcher. |
| `pattern-inside` | Enclosing scope | Restricts matches to code inside a surrounding AST block (negate with `pattern-not-inside`). |
| `metavariable-regex` | Value filter | Constrains a captured `$VAR` with a PCRE2 regex (`metavariable:` + `regex:`). |
| `focus-metavariable` | Highlight span | Narrows the reported finding span (and autofix target) to one captured `$VAR`. |
| `fix` | Autofix template | AST-aware replacement string using captured `$VAR`; preview with `--autofix --dryrun`. |

### Tested Pattern, Context & Autofix Rule Example

```yaml
rules:
  - id: unsafe-yaml-load
    languages: [python]
    severity: ERROR
    message: Use yaml.safe_load instead of unsafe yaml.load($DATA).
    patterns:
      - pattern-either:
          - pattern: yaml.load($DATA)
          - pattern: yaml.load($DATA, Loader=$LOADER)
      - pattern-not: yaml.load($DATA, Loader=yaml.SafeLoader)
      - pattern-not: yaml.load($DATA, Loader=yaml.CSafeLoader)
    fix: yaml.safe_load($DATA)

  - id: flask-shell-in-route
    languages: [python]
    severity: WARNING
    message: Avoid subprocess shell=True inside route handler $ROUTE.
    patterns:
      - pattern-inside: |
          @app.route($PATH)
          def $ROUTE(...):
              ...
      - pattern: subprocess.$FUNC($CMD, ..., shell=True, ...)
      - metavariable-regex:
          metavariable: $FUNC
          regex: ^(run|Popen|call)$
      - focus-metavariable: $CMD
```

---

## 2. Taint Tracking (`mode: taint`)

Taint mode tracks untrusted data flowing from sources through intermediate variables into sensitive sinks while respecting sanitizers. The OSS engine performs intra-procedural (within-function) taint tracking; inter-procedural/inter-file taint requires Semgrep Pro (`--pro-intrafile` or `--pro`).

| Taint Key / Flag | Requirement | Purpose / Behavioral Rule |
| :--- | :--- | :--- |
| `mode: taint` | Required | Enables dataflow taint analysis on the rule instead of pure AST search. |
| `pattern-sources` | Required | List of AST matchers marking where untrusted input enters (acts like `pattern-either`). |
| `pattern-sinks` | Required | List of dangerous sinks where tainted data must not arrive; supports `focus-metavariable`. |
| `pattern-sanitizers` | Optional | Functions or casts that clear taint so downstream sinks no longer alert. |
| `pattern-propagators` | Optional | Custom taint transfers (`pattern:`, `from: $SRC`, `to: $DST`) across containers or wrappers. |
| `options: { taint_unify_mvars: true }` | Optional | Forces metavariables with the same name to unify across sources and sinks. |
| `--dataflow-traces` | CLI flag | Prints source → intermediate variable → sink hops in text and SARIF output (not `--json`). |

### Tested Taint Rule Example (`rules/flask_sqli.yaml`)

```yaml
rules:
  - id: flask-sqli-taint
    mode: taint
    languages: [python]
    severity: ERROR
    message: Untrusted HTTP input flows into raw SQL execution.
    pattern-sources:
      - pattern: request.args.get(...)
      - pattern: request.form[...]
    pattern-propagators:
      - pattern: $BUF.append($TAINTED)
        from: $TAINTED
        to: $BUF
    pattern-sanitizers:
      - pattern: int(...)
    pattern-sinks:
      - pattern: cursor.execute($QUERY)
        focus-metavariable: $QUERY
```

---

## 3. Rule Validation & Unit Testing (`# ruleid:` / `# ok:`)

Place a test fixture next to each YAML file using the same basename (e.g., `rules/flask_sqli.yaml` and `rules/flask_sqli.py`, plus optional `rules/flask_sqli.fixed.py` for `fix:` tests). Annotate the line immediately preceding each assertion:

- `# ruleid: <rule-id>` — asserts a finding MUST trigger on the next line (guards against false negatives).
- `# ok: <rule-id>` — asserts NO finding triggers on the next line (guards against false positives).
- `# todoruleid: <rule-id>` / `# todook: <rule-id>` — tracks planned rule improvements without failing tests.

```python
# rules/flask_sqli.py
def handle_user(request, cursor):
    uid = request.args.get("id")
    parts = []
    parts.append(uid)
    sql = "SELECT * FROM users WHERE id = " + "".join(parts)
    # ruleid: flask-sqli-taint
    cursor.execute(sql)

    safe_id = int(request.args.get("id"))
    safe_sql = f"SELECT * FROM users WHERE id = {safe_id}"
    # ok: flask-sqli-taint
    cursor.execute(safe_sql)
```

```bash
# Validate YAML schema/lints, run unit tests, then scan with dataflow traces
SEMGREP_SEND_METRICS=off semgrep validate rules/
SEMGREP_SEND_METRICS=off semgrep test rules/
semgrep scan --config rules/flask_sqli.yaml --dataflow-traces --metrics=off src/
```

```powershell
# PowerShell equivalent (validate/test do not accept --metrics; use env var instead)
$env:SEMGREP_SEND_METRICS = 'off'
semgrep validate rules/
semgrep test rules/
semgrep scan --config rules/flask_sqli.yaml --dataflow-traces --metrics=off src/
```
