---
name: secret-scanning
description: Detect and live-verify leaked API keys, tokens, and credentials with TruffleHog across filesystems, git history, and SARIF CI gates (e.g. trufflehog filesystem . --results=verified --json).
---

# Secret & Credential Scanning Reference

High-accuracy credential discovery engine for detecting and live-verifying 800+ API keys, tokens, database credentials, and certificates across filesystems, git history, stdin, GitHub, S3, and Docker images using **TruffleHog** (v3).

---

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

| Primitive / Redirect / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit: PII Audits** | TruffleHog scans credentials only, not names, emails, SSNs, or addresses | Route PII audits to `pii-detection` (`uv run ~/.pi/agent/skills/pii-detection/scripts/pii_scan.py TARGET`). |
| **Better-Fit: Offline AST Checks** | TruffleHog matches byte streams without AST code context | Use `semgrep` (`semgrep scan --config p/secrets --metrics=off TARGET`) for offline AST-aware secret checks. |
| **Interactive TUI Hangs** | Bare invocation or the key-analysis TUI prompts stdin and hangs subshells | Always pass a headless scan subcommand (`filesystem`, `git`, `stdin`); run `trufflehog analyze` only in an interactive TTY (accepts no token flag). |
| **Unverified String Flood** | Default scans emit unverified test fixtures and mock strings | Pass `--results=verified` (replaces legacy hidden only-verified flag) to return only live API-confirmed secrets. |
| **Air-Gapped & Quiet Runs** | Live checks and update pings hit external APIs; default logs pollute stderr | Add `--no-verification` offline; pair `--no-update --log-level=-1` with `--json` for silent, clean automation. |
| **Regex-Not-Glob Exclusions** | Gitignore glob wildcards in `--exclude-paths` crash RE2 with exit 1 | Put newline-separated Go RE2 regexes (e.g. `^vendor/`, `\.min\.js$`) in `.trufflehogignore`, or use `git` `--exclude-globs`. |
| **Exit Code 183 CI Gate** | Without `--fail`, hits exit 0; with `--fail`, hits exit 183 (exit 1 is fatal) | Handle 0 and 183 explicitly: POSIX `\|\| [ $? -eq 183 ]`; PowerShell check `$LASTEXITCODE -in 0, 183`. |
| **Windows Git URI Quirk** | Three-slash drive URIs double the drive letter and backslashes fail clone | On Windows, scan from repo root with `file://.` or two forward slashes (`file://C:/work/app`); use `$env:GITHUB_TOKEN` in PowerShell. |
| **Revocation Protocol** | Rewriting git history does not invalidate already-harvested keys | Rotate and revoke exposed credentials in the provider console before scrubbing git history. |

---

## 2. Scan Targets & Subcommand Matrix

| Target Scope | CLI Subcommand | Key Target Flags | Capabilities & Scan Depth |
| :--- | :--- | :--- | :--- |
| **Local Filesystem** | `trufflehog filesystem TARGET` | `-x .trufflehogignore`, `-i INCLUDE`, `--directory=DIR` | Scans working tree, configs, logs, and archives for active secrets. |
| **Git Repository** | `trufflehog git file://.` | `--since-commit REF`, `--branch=NAME`, `--max-depth=N`, `--exclude-globs="GLOBS"` | Full commit history forensics; `--exclude-globs` filters at `git log` level. |
| **Piped Stream** | `trufflehog stdin` | `--no-verification --json` | Scans piped text or log snippets without writing temp files to disk. |
| **GitHub Org/Repo** | `trufflehog github --org=ORG` | `--repo=URL`, `--token=TOKEN`, `--exclude-archived` | Scans org/repo history (auto-reads `GITHUB_TOKEN` env var). |
| **S3 Buckets** | `trufflehog s3 --bucket=NAME` | `--role-arn=ARN`, `--cloud-environment`, `--max-object-size=250MB` | Audits AWS S3 or S3-compatible (`--endpoint`) bucket objects. |
| **Docker Images** | `trufflehog docker --image=IMG` | `--exclude-paths=PATHS`, `--token=TOKEN` | Scans registry, local `docker://`, or tarball `file://` image layers. |
| **Key Permissions** | `trufflehog analyze` | Interactive TTY only (no CLI token flag) | Prompts for provider and key to interrogate API permissions interactively. |

---

## 3. Verification, Filtering & Automation Flags Matrix

| Category | Flag / Parameter | Values / Syntax | Purpose / Behavioral Rule |
| :--- | :--- | :--- | :--- |
| **Result Filter** | `--results` | `verified`, `unverified`, `unknown`, `filtered_unverified` | Comma-separated result classes (default: `verified,unverified,unknown`). |
| **Offline Mode** | `--no-verification` | Boolean flag | Disables outbound vendor API verification for air-gapped or fast scans. |
| **Quiet Automation** | `--no-update`, `--log-level=-1` | Global flags | Skips update checks and suppresses logs (`0` info to `5` trace, `-1` off). |
| **JSON Output** | `--json` (`-j`) | NDJSON stdout | Line-delimited JSON for `jq`; suppresses banner when paired with `--log-level=-1`. |
| **SARIF / CI** | `--sarif`, `--github-actions` | Format flags | Emits GitHub Code Scanning SARIF or inline PR workflow annotations. |
| **CI Failure Gate** | `--fail`, `--fail-on-scan-errors` | Exit 183 / non-zero | `--fail` exits 183 on findings; `--fail-on-scan-errors` fails on scan errors. |
| **Path Regexes** | `-x`, `--exclude-paths` | File path (RE2 regexes) | Newline-separated Go regexes (NOT globs); pair with `-i`, `--include-paths`. |
| **Entropy Filter** | `--filter-entropy` | Float (e.g. `3.0`) | Filters unverified hits by minimum Shannon entropy (start at `3.0`). |
| **Decode Depth** | `--max-decode-depth` | Integer (default `5`) | Iterative decoding passes (`1` = single pass; `2+` = chained base64/utf16). |
| **Detectors** | `--include-detectors`, `--exclude-detectors` | Comma list (names/IDs/ranges) | Restricts active detectors (default `all`; exclude overrides include). |
| **Custom Config** | `--config` | `FILE.yaml` | Loads custom regex `detectors:`, verify endpoints, or `multi-scan` `sources:`. |
| **Binary/Archive** | `--force-skip-binaries`, `--force-skip-archives` | Boolean flags | Skips binary blobs or archives to accelerate large workspace scans. |

---

## 4. High-Leverage Composite Examples

```bash
# 1. Workspace scan for verified secrets with bounded TSV summary (avoids dumping raw secrets) and count
trufflehog filesystem . --results=verified --no-update --log-level=-1 --json \
  | jq -r '[.DetectorName, .Verified, (.SourceMetadata.Data.Filesystem.file // .SourceMetadata.Data.Git.file), (.SourceMetadata.Data.Filesystem.line // .SourceMetadata.Data.Git.line)] | @tsv' \
  | head -n 25
trufflehog filesystem . --results=verified --no-update --log-level=-1 --json | jq -s 'length'

# 2. POSIX CI pull-request gate: SARIF export + fast git-level glob exclusion + exit 183 handling
trufflehog git file://. --since-commit main --branch HEAD --results=verified --exclude-globs="*.lock,vendor/**" --no-update --log-level=-1 --sarif --fail > trufflehog.sarif || [ $? -eq 183 ]

# 3. Fast offline audit using Go RE2 regex exclusion file and entropy threshold
printf '^vendor/\n\\.min\\.js$\n' > .trufflehogignore
trufflehog filesystem ./src --no-verification --filter-entropy=3.5 -x .trufflehogignore --no-update --log-level=-1 --json | jq -s 'length'
```

```powershell
# 4. Windows PowerShell: git history scan (two-slash URI or file://.) with exit-code 183 capture
$findings = trufflehog git file://C:/work/app --since-commit main --results=verified --no-update --log-level=-1 --json --fail
if ($LASTEXITCODE -notin 0, 183) { throw "TruffleHog fatal error: exit $LASTEXITCODE" }
$findings | jq -s 'length'
```
