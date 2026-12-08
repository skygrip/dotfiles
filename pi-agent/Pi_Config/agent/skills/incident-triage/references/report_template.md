# Incident Report — `<Incident Title>` (`./.scratch/ir/IR_REPORT.md`)

> Template — adapt sections to the incident and audience. Keep proven facts (`CONFIRMED`),
> reasonable inferences (`PLAUSIBLE`), and unverified leads (`UNVERIFIED`) visibly distinct, cite
> log telemetry with `R#####` and operator-supplied facts with `F####`, then finish with
> `python3 ./.scratch/ir/tools/ir.py verify ./.scratch/ir/IR_REPORT.md --append-evidence`.

## 1. Executive Summary

`<One concise paragraph answering: what happened, when, who/what was impacted, current status, and top immediate action.>`

## 2. Scope, Corpus & Ingest Bounds

* **Time window (UTC):** `<start_utc>` to `<end_utc>`
* **Log sources analysed:** `<list sources and record counts from rollup.json>`
* **Ingest filters / exclusions:** `<copy bounds from IR_CONTRACT.md — defines what negatives are valid>`
* **Case facts (`F####`):** `<list out-of-band confirmations from facts.md, or "none">`

## 3. Impact & Blast Radius

* **Affected systems / accounts / data:** `<concrete hosts, principals, paths, and what telemetry proves vs. infers>`
* **Unconfirmed / ruled-out exposure:** `<negative checks verified across the ledger>`

## 4. Timeline & Activity Chain

| Time (UTC) | Source / Host / Account | Record(s) | Status | Event |
| :--- | :--- | :--- | :--- | :--- |
| `<YYYY-MM-DDTHH:MM:SSZ>` | `<source / host / account>` | `R00001` | `CONFIRMED` | `<factual event summary>` |

## 5. Verified IOCs & Artefacts

* **Network / identity indicators:** `<IPs, domains, ports, accounts, UAs from tables/targets.csv + R#####>`
* **Vaulted artefacts (`vault.sqlite`):** `<name, sha256, bytes, capability, source R#####>`

## 6. Evidence Gaps & Retention Risks

What this corpus **cannot** prove, and what external evidence is needed before it expires:

| Open Question | Evidence Needed | Source System | Retention / Urgency |
| :--- | :--- | :--- | :--- |
| `<e.g. Did lateral move succeed?>` | `<e.g. DC Security EVTX / IdP sign-in logs>` | `<AD / Entra / Proxy>` | `<e.g. 7-day rollover — collect now>` |

## 7. Prioritized Remediation

1. **Immediate (containment / active exposure):** `<highest-exploitability action first>`
2. **Short-term (eradication / credential hygiene):** `<rotations, revocations, patching>`
3. **Follow-up (detection / hardening):** `<durable queries from ./.scratch/ir/queries/, logging gaps>`

## 8. Method, Coverage & Verification Summary

* **Slices & coverage:** `<chunks analysed, explicit vs. range-only coverage from verify/COVERAGE.md>`
* **Verification:** `<claims CONFIRMED / PLAUSIBLE / UNSUPPORTED from verify/*.json, or parent-verified>`
