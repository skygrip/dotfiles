---
name: snyk
description: Cloud-backed security scanner for Open Source dependencies (SCA), SAST, containers, IaC, SBOM, and AI-BOM (e.g. snyk test --json, snyk code test --sarif, snyk container test IMAGE).
---

# Snyk Security CLI Capabilities Reference

Cloud-backed enterprise scanner for Open Source dependencies (SCA), Static Code Analysis (SAST), Container images, IaC misconfigurations, SBOM, and AI-BOM.

---

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

| Primitive / Redirect / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Offline / Auth Redirect** | Almost all scans require cloud API connectivity and `SNYK_TOKEN`; offline runs exit 2 | If offline or unauthenticated, immediately switch SAST to `semgrep` and live-verified or git-history secret audits to `secret-scanning` (`trufflehog`). |
| **Headless Auth & Telemetry** | Interactive browser login hangs subshells; telemetry pings add loop latency | Set `export SNYK_TOKEN="TOKEN"` and `export SNYK_DISABLE_ANALYTICS=1` (PowerShell: `$env:SNYK_TOKEN="TOKEN"` and `$env:SNYK_DISABLE_ANALYTICS="1"`). |
| **Exit Code 1 Findings Gate** | Exit code 1 means findings were detected; treating exit 1 as a crash breaks scripts | Gate positively in bash (`\|\| [ $? -eq 1 ]`) or PowerShell (`if ($LASTEXITCODE -notin 0, 1) { exit $LASTEXITCODE }`). |
| **Missing Lockfile / Unresolved Deps** | Uninstalled Python envs or drifted lockfiles fail with exit 2 or 3 | Install lockfiles first, pass `--command=python3 --skip-unresolved=true` (Python), `--file=FILE --package-manager=pip` (custom manifest), or `--strict-out-of-sync=false` (npm/Yarn/pnpm). |
| **Actionable CI Noise** | Default `snyk test` exits 1 on unfixable transitive CVEs | Append `--fail-on=upgradable` (or `--fail-on=patchable`, `--fail-on=all`; N/A for Go) to fail only when a Snyk remediation exists. |
| **Monorepo OOM & Depth** | Deeply nested JS/Java trees trigger heap exhaustion or unbounded traversal | Combine `--all-projects --prune-repeated-subdependencies` with `--detection-depth=3` and `--exclude=DIR` (directory name only, no path slashes). |
| **JSON Array vs. Object Shape** | Single-project `--json` emits an object; `--all-projects --json` emits an array | Normalize in `jq` with `(if type == "array" then .[] else . end)` before iterating `.vulnerabilities[]?`. |
| **Context Flooding & Empty Files** | Raw ASCII trees flood context; Code/Secrets omit JSON files when 0 issues exist | Write `--json-file-output=snyk.json` or `--sarif-file-output=out.sarif`, and verify file existence before parsing Code/Secrets JSON. |

---

## 2. Core Scan Engines & Capabilities Matrix

| Security Domain | CLI Command | Verified Key Flags & Parameters | Target Artifacts & Notes |
| :--- | :--- | :--- | :--- |
| **Open Source (SCA)** | `snyk test` | `--all-projects`, `--prune-repeated-subdependencies`, `--dev`, `--fail-on=upgradable`, `--skip-unresolved=true` | Scans manifests/lockfiles for CVEs and org license policies (prod-only by default). |
| **Continuous Monitor** | `snyk monitor` | `--org=ORG_ID`, `--file=MANIFEST`, `--all-projects`, `--fail-fast` | Snapshots dependency graph to Snyk Web UI (exit 0/2/3; unsupported for Snyk Code). |
| **Code SAST** | `snyk code test` | `--severity-threshold=high`, `--sarif-file-output=out.sarif` | Cloud SAST (`low`, `medium`, `high` only; no `critical`); use `semgrep` offline. |
| **Containers** | `snyk container test` | `IMAGE_TAG`, `--file=Dockerfile`, `--exclude-base-image-vulns`, `--fail-on=upgradable` | Scans OS + app deps by default; suggests minimal-CVE base image upgrades. |
| **Infra-as-Code (IaC)** | `snyk iac test` | `terraform/`, `--scan=planned-values`, `--detection-depth=3`, `--var-file=FILE` | Scans Terraform, K8s, CloudFormation, ARM; supports `--rules=bundle.tar.gz`. |
| **SBOM Generate / Test** | `snyk sbom` | `--format=cyclonedx1.6+json`, `--format=spdx2.3+json`, `--all-projects` | Enterprise + internet; test existing SBOMs via `snyk sbom test --file=bom.cdx.json`. |
| **AI-BOM Inventory** | `snyk aibom` | `--org=ORG_ID`, `--json-file-output=aibom.json`, `--enriched`, `--html` | Generates CycloneDX 1.6 JSON of AI models, agents, tools, and MCP chains (exit 0/2/3). |
| **AI-BOM Policy Test** | `snyk aibom test` | `--org=ORG_ID`, `--severity-threshold=high`, `--json-file-output=aibom-test.json` | Evaluates generated AI-BOM against tenant Evo policies (exit 0/1/2/3). |
| **Secrets Scan** | `snyk secrets test` | `--org=ORG_ID`, `--exclude=DIR`, `--sarif-file-output=secrets.sarif` | Static repo scan (org entitlement); use `secret-scanning` for live verification or git history. |
| **Agentic Remediation** | `snyk fix` | `--agentic --experimental --sca`, `--sast`, `--dry-run`, `--auto-approve` | LLM-driven SCA/SAST remediation (legacy deterministic `snyk fix` is deprecated). |
| **Policy Ignore** | `snyk ignore` | `--id=VULN_ID --expiry=2027-01-31 --reason="Risk accepted"` | Updates `.snyk` (ISO 8601 date; defaults 30d; `--file-path` excludes Code/unmanaged files). |

---

## 3. Exit Codes & Output Formatting Matrix

| Flag / Exit Code | Value / Type | Purpose & Operational Behavior |
| :--- | :--- | :--- |
| **Exit Code `0`** | Clean | Scan complete: no findings above threshold (or SBOM/AI-BOM created). |
| **Exit Code `1`** | Findings | Scan complete: vulnerabilities or policy issues detected (action needed). |
| **Exit Code `2`** | Fatal Error | Network error, missing/invalid `SNYK_TOKEN`, bad flag, or `--fail-fast` abort. |
| **Exit Code `3`** | No Projects | No supported package managers, lockfiles, or scannable files discovered. |
| `--severity-threshold` | `low`, `medium`, `high`, `critical` | Filters findings to minimum severity (`snyk code test` supports `low`, `medium`, `high` only). |
| `--fail-on` | `all`, `upgradable`, `patchable` | Fails CI only on fixable vulns (`snyk container test` accepts `all`, `upgradable`; N/A for Go). |
| `--json-file-output` | `OUTPUT_JSON` | Writes full JSON to disk while keeping stdout readable (omitted on 0 Code/Secrets findings). |
| `--sarif-file-output` | `OUTPUT_SARIF` | Writes SARIF to disk; use unique filenames across sequential scans to avoid overwrites. |

---

## 4. High-Leverage Composite Examples

```bash
# 1. Monorepo SCA triage (handles --all-projects JSON array vs. single-project object)
SNYK_DISABLE_ANALYTICS=1 snyk test --all-projects --prune-repeated-subdependencies --detection-depth=3 \
  --fail-on=upgradable --severity-threshold=high --json-file-output=snyk-sca.json || [ $? -eq 1 ]
jq -r '(if type == "array" then .[] else . end) | .vulnerabilities[]? |
  "\(.severity | ascii_upcase)\t\(.packageName)@\(.version)\t\(.title)\tFixed:\((.fixedIn // ["None"]) | join(","))"' \
  snyk-sca.json | sort -u | head -n 25

# 2. Cloud SAST scan to SARIF with POSIX exit-code 1 gate and finding-count verification
SNYK_DISABLE_ANALYTICS=1 snyk code test --severity-threshold=medium --sarif-file-output=snyk-sast.sarif || [ $? -eq 1 ]
jq '.runs[0].results | length' snyk-sast.sarif
```

```powershell
# 3. Windows PowerShell: Container scan with Dockerfile base-image advice and exit-code 0/1 gate
$env:SNYK_DISABLE_ANALYTICS = "1"
snyk container test app:latest --file=Dockerfile --severity-threshold=high --exclude-base-image-vulns --json-file-output=snyk-container.json
if ($LASTEXITCODE -notin 0, 1) { exit $LASTEXITCODE }
jq '{image: .projectName, osVulns: (.vulnerabilities | length), appProjects: (.applications // [] | length), baseAdvice: .docker.baseImageRemediation.code}' snyk-container.json
```
