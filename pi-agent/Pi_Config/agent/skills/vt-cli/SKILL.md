---
name: vt-cli
description: Query VirusTotal for file hash reputation, URL/domain/IP lookups, sandbox reports, and Enterprise threat hunting (e.g. vt file HASH --format json, vt url URL, vt search QUERY).
---

# VirusTotal CLI (`vt-cli`) Capabilities Reference

Automated threat intelligence, file/URL/domain/IP reputation, C2 infrastructure pivoting, Livehunt YARA monitoring, and Retrohunt corpus mining using the official VirusTotal CLI (`vt`).

---

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

| Primitive / Redirect / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit Redirects** | Uploading local samples leaks proprietary code and skips offline triage | Route local PE/ELF binaries to `pe-malware-triage` and Office/PDF/HTML files to `doc-malware-triage` before querying VT. |
| **Fast-Path Script** | Manual `vt` parsing floods context; accepts 1 file hash only (SHA-256/SHA-1/MD5 — not domain/IP/URL) | Run `uv run ~/.pi/agent/skills/vt-cli/scripts/vt_summary.py HASH` first for compact triage JSON. |
| **Default YAML Output** | `vt` emits YAML by default, breaking `jq` pipes | Pass `--format json` for `jq`, `-I` for IDs only, `-i FIELDS` to include globs, and `-x FIELDS` to strip noise. |
| **Public vs. Enterprise API** | Free keys allow basic lookups (4/min, 500/day); search, download, hunting, retrohunt, and deep graphs return 403 | On 403 ForbiddenError, fall back to `vt file HASH --format json` or local `pe-malware-triage` / `doc-malware-triage`. |
| **Headless Auth** | Interactive initialization prompts stdin and hangs subshells | Export `VTCLI_APIKEY` (`export VTCLI_APIKEY="KEY"` or PowerShell `$env:VTCLI_APIKEY="KEY"`), or pass `-k KEY`. |
| **OpSec Upload Leak** | Submitting confidential binaries uploads them publicly to VirusTotal | Hash locally first (`sha256sum FILE` or `Get-FileHash -Algorithm SHA256 FILE`) and query `vt file HASH --format json`. |
| **UK Spelling & Quotas** | Behavior endpoints require UK spelling; rapid queries hit 429 limits | Use `vt file behaviours HASH`; on quota errors, inspect limits via `vt user USERNAME -i _id,quotas --format json`. |

> **`vt_summary.py` contract (file hashes only)**: exits `0` clean, `2` malicious, `3` not found, `1` usage error; emits `status`, `hash`, `name`, `type`, `score`, `threat_label`, `imphash`, `first_seen`, `contacted_ips`, `contacted_domains`.

---

## 2. Core Objects & API Tier Matrix

| Entity / Action | CLI Command | API Tier | Key Flags & Output Behavior |
| :--- | :--- | :--- | :--- |
| **File Hash** | `vt file HASH` | Public | Accepts SHA-256, SHA-1, or MD5; use `-i _id,meaningful_name,type_description,last_analysis_stats --format json`. |
| **Domain** | `vt domain DOMAIN` | Public | Domain reputation, categories, registrar; use `-i registrar,categories,last_analysis_stats --format json`. |
| **IP Address** | `vt ip IP_ADDR` | Public | ASN, country, verdict counts; use `-i as_owner,country,last_analysis_stats --format json`. |
| **URL Lookup** | `vt url "URL"` | Public | Automatically hashes/encodes raw URLs (also accepts URL ID hashes); append `--format json -x last_analysis_results`. |
| **URL Scan** | `vt scan url "URL" --wait` | Public | Submits URL for live crawl; `--wait` (`-w`) blocks until analysis verdict completes. |
| **User Quotas** | `vt user USERNAME` | Public / Ent | Check account quotas (`-i _id,quotas --format json`) or permissions (`vt user privileges USERNAME`). |
| **File Download** | `vt download HASH -o DIR` | Enterprise | Downloads sample to quarantine dir (`-z` zips; `-` reads hashes from stdin); returns 403 on Public keys. |
| **VTI Search** | `vt search "QUERY" -I --limit 25` | Enterprise | VirusTotal Intelligence query; `-I` prints IDs only, `--limit` (`-n`, default 10) bounds output. |

---

## 3. Enterprise Relationships, Hunting & Search Modifiers

| Domain | Subcommand (Enterprise) | Bounded Flags | Capabilities & Behavior |
| :--- | :--- | :--- | :--- |
| **File Graph** | `vt file contacted_ips HASH` | `-I --limit 25` | Contacted C2 IPs (`contacted_domains`, `dropped_files` follow identical syntax). |
| **Sandbox** | `vt file behaviours HASH` | `--format json` | Dynamic execution telemetry reports (UK spelling required). |
| **Network Pivot** | `vt ip communicating_files IP_ADDR` | `-I --limit 25` | Malware samples communicating with target IP address. |
| **Passive DNS** | `vt domain resolutions DOMAIN` | `--format json --limit 25` | Historical A/AAAA IP resolution records for target domain. |
| **Threat Profile** | `vt threatprofile PROFILE_ID` | `--format json` | Threat actor/campaign profiles; subcommands: `list`, `delete`, `relationships`. |
| **IoC Stream** | `vt iocstream list` | `-f "origin:hunting" --limit 50` | Unified Livehunt/TI notification feed (`-I` IDs only; `vt iocstream delete` clears matches). |
| **Livehunt** | `vt hunting ruleset list` | `--format json` | Lists YARA rulesets; deploy new ruleset via `vt hunting ruleset add NAME rules.yar`. |
| **Retrohunt** | `vt retrohunt start rules.yar` | `--after 2026-01-01 --format json` | Historical YARA scan (`--before`, `--corpus main`); stream hits via `vt retrohunt matches JOB_ID -I --limit 50`. |

### Common `vt search` Modifiers (Enterprise)

| Modifier | Example | Filter Behavior |
| :--- | :--- | :--- |
| **Detections** | `positives:5+` | AV engine hits: `5+` (≥ 5), `10-` (≤ 10), or range `positives:5+ positives:30-`. |
| **File Type** | `type:peexe` | Binary or document type (`peexe`, `pedll`, `pdf`, `doc`, `apk`, `elf`). |
| **First Seen** | `fs:2026-01-01+` | First submission date (`YYYY-MM-DD+`) or relative window (`fs:10d+`). |
| **Import Hash** | `imphash:HASH` | Clusters PE variants sharing identical import tables. |
| **Behavior** | `behaviour:"powershell"` | Sandbox text match; also `behaviour_network:`, `behaviour_files:`, `behaviour_tags:`. |
| **Contacted IP** | `contacted_ip:198.51.100.23` | Files communicating with target IP or CIDR (`contacted_ip:198.51.100.0/24`). |
| **Tags** | `tag:signed` | VT attribute tags with wildcard support (`tag:macros`, `tag:cve-2025-*`). |

---

## 4. High-Leverage Composite Examples

```bash
# Stage 1: Fast-path file hash triage via bundled helper (SHA-256/SHA-1/MD5 only)
uv run ~/.pi/agent/skills/vt-cli/scripts/vt_summary.py e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 | jq '{status, score, threat_label, contacted_ips}'

# Stage 2: Public API URL lookup (auto-hashes URL, forces JSON, strips verbose engine map)
vt url "https://example.com/login" --format json -x last_analysis_results | jq '.[0] | {_id, last_analysis_stats}'

# Stage 3: Enterprise VTI search + C2 domain pivot (single-quoted query works in Bash and PowerShell)
for hash in $(vt search 'type:peexe positives:5+ fs:2026-01-01+ contacted_ip:198.51.100.23' -I --limit 5); do
  vt file contacted_domains "$hash" -I --limit 10
done

# Stage 4: Enterprise Retrohunt job with date bounds and bounded match stream
JOB_ID=$(vt retrohunt start apt_backdoor.yar --after 2026-01-01 --before 2026-08-01 --format json | jq -r '._id // .[0]._id // .id')
vt retrohunt matches "$JOB_ID" -I --limit 50 | head -n 25
```
