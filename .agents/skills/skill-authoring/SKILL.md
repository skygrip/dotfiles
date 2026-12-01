---
name: skill-authoring
description: Create, audit, and refactor agent SKILL.md files, references/, and scripts/ for 12B SLMs and frontier models using Primacy-Matrix-Recency layout, XML-safe frontmatter, and deterministic auditing.
---

# Agent Skill Authoring & Architecture Blueprint

Standardized architecture for authoring, auditing, and refactoring `SKILL.md` files that execute reliably across small local models (e.g. Gemma 4 12B, Qwen) and frontier models on Windows (PowerShell 5.1) and Linux/macOS.

## 1. Scope Gate & Primacy Guardrails

Before creating a skill, verify it passes the **Skill Scope Gate**:
- **Do NOT create skills for:** harness self-documentation (already in built-in docs), generic planning/workflow ceremony, or bulk LLM loops better handled by `ast-grep`, `pi-subagents`, or a 30-line `uv run` script.
- **DO create skills for:** specialized CLIs with non-obvious flags (`ck --threshold 0.02`, `docling --no-ocr`), domain forensics/triage pipelines (`pe-malware-triage`, `log-analysis`), or strict DSLs (`openscad`, `image-prompt-builder`).

Structure every `SKILL.md` using the **Primacy–Matrix–Recency** layout (Guards & Better-Fit Redirects → Compact Flag/Capability Matrices → Executable Composite Examples):

| Dimension | Operational Trap & Why It Fails | Required Affirmative Rule & Syntax |
| :--- | :--- | :--- |
| **Empirical Flag Verification** | Hallucinated CLI flags or subcommands get copied verbatim and fail at runtime | Run `<tool> --help` (or inspect backend source) to verify every flag before adding it to `SKILL.md` or `scripts/`. |
| **Better-Fit Redirects & Blindspots** | Models blindly feed unsupported formats or ignore missing local binaries (e.g. soffice) | Put **Better-Fit Redirects** (e.g. `.xlsx` → `duckdb`, `.rtf` → `pandoc`) and local pipeline blindspots at the top of Section 1. |
| **Induction-Head Safety** | Broken snippets or anti-patterns in backticks get copied into tool calls by 12B models | Describe traps in plain English prose; ensure **100% of backticked spans are valid, executable syntax**. |
| **Full Skill Script Paths** | Bare relative script paths fail because subshells execute in the current working directory | Use `~/.pi/agent/skills/<skill-name>/scripts/<tool>.py` (or `.agents/skills/<name>/scripts/<tool>.py` for workspace skills). |
| **Zero Mermaid / TeX / Fake Reports** | Mermaid blocks, raw LaTeX math operators, and fake report templates burn tokens in 12B models | Use compact Markdown tables and plain Unicode (`→`, `≤ 4`, `≤ 15`); never embed Mermaid or box-drawing chars. |
| **Frontmatter XML Hygiene** | Quotes, angle brackets, ampersands, or colon-space in descriptions trigger XML/YAML parse errors | Write clean unquoted single-line `description` strings with action verbs, extensions, and literal CLI examples. |
| **Split Placeholders & PII Hygiene** | Dummy words (foo, bar) cause echoing; real local paths or emails leak PII into public repos | Use uppercase tokens (`FILE`, `DIR`) in tables and RFC 2606/5737 fixtures (`alice@example.com`, `203.0.113.42`) in examples. |
| **Table Geometry** | Wide 5+ column tables or 20+ row tables cause horizontal token-alignment drift in 12B models | Cap Markdown tables at **≤ 4 columns**, **≤ 15 data rows**, and uniform column counts on every row (escape inner pipes as `\|`). |
| **Positive Circuit Breakers** | Implicit error recovery causes models to loop on failing commands | Frame recovery positively: *"If command X exits with an error, immediately switch to command Y."* |
| **Headless & Output Bounds** | Interactive TUIs/pagers hang subshells; unbounded output or base64 floods context | Enforce headless/bounded flags (`-bail`, `-q`, `--no-color`, `--image-export-mode placeholder`, `LIMIT 25`, `head -n 25`). |
| **Modern CLI Hygiene** | Legacy grep or find examples contradict global agent rules | Default to `rg`, `fd`, `jq`, `yq`, `mlr`, `duckdb`, and `uv run` in all skill examples. |
| **PowerShell vs. POSIX** | POSIX inline env prefixes, shell `>` redirection (UTF-16LE in PS 5.1), and double-quoted dollar vars break on Windows | Prefer native output flags (`-o FILE`, `--output DIR`); document PowerShell equivalents for env vars (`$env:VAR="val"`), exit checks (`$LASTEXITCODE`), and single-quoted literals (`'$VAR'`). |

## 2. Directory Layout, Python Runtime & Archetype Matrices

### Progressive Disclosure & Runtime Matrix

| Skill Path | Status | Token Budget & Packaging Rule |
| :--- | :--- | :--- |
| `SKILL.md` | **Required** | Target **55–100 lines** (up to **125 lines** for genuinely context-rich skills rather than cramming multi-sentence cells). Co-locate redirects, matrices, examples, and optional GPU appendix. |
| `scripts/` (Lightweight) | Optional | **Zero context cost until executed.** Use PEP 723 `# /// script` headers (`uv run`) for small pure-Python helpers. |
| `scripts/` (GPU / Heavy ML) | Optional | **Never put torch in PEP 723** (`uv run` fetches CPU-only wheels). Bootstrap into the `uv` tool venv or system UV Python (`--torch-backend=auto`) and add a GPU appendix. |
| `scripts/test_*.py` | Optional | Zero-network unit tests allowed; set `sys.dont_write_bytecode = True` and run `pytest -p no:cacheprovider` so `__pycache__` / `.pytest_cache` never persist. |
| `references/<topic>.md` | Optional | **Loaded on demand.** Offload deep schemas, YAML templates, or long playbooks whenever `SKILL.md` would exceed ~125 lines; link via relative paths with zero policy contradictions. |

**Automated Audit (`audit_skill.py`):**
- Checks `SKILL.md`: YAML frontmatter & XML-safe `description`, line budget (default ≤ 125), table geometry (≤ 4 cols, ≤ 15 rows), zero Mermaid/box-drawing chars, raw TeX warnings, bare relative script paths, and local home-path leaks.
- Checks skill directory: zero `__pycache__`, `.pytest_cache`, `node_modules`, or `*.pyc`.
- Verify manually: relative `references/` links, executable CLI flags, and consistency between `SKILL.md` and `references/`.

### 4 Skill Archetype Blueprints

| Archetype | Target Skills | Required Section Progression | Recency Zone Deliverable |
| :--- | :--- | :--- | :--- |
| **1. CLI Tools & Engines** | `uv`, `duckdb`, `yq`, `mlr`, `ast-grep`, `gh`, `snyk`, `semgrep`, `secret-scanning`, `vt-cli`, `docling`, `ck` | `1. Execution Primitives & Redirects` → `2. Capabilities / Flags Matrix` → `3. Composite Examples` → `(Opt) 4. GPU Appendix` | 2–3 bounded headless pipelines + 1-line check (`jq`, `head -n 25`). |
| **2. Forensics & Triage** | `pe-malware-triage`, `doc-malware-triage`, `pii-detection`, `log-analysis` | `1. Toolchain, Quarantine & Breakers` → `2. Investigation Funnel` → `3. Tool / Taxonomy Matrix` → `4. Triage Examples` | Example 1 = `~/.pi/agent/skills/<name>/scripts/...` fast-path; Examples 2–3 = staged triage. |
| **3. Declarative DSLs** | `openscad` | `1. Compiler & Guardrails` → `2. Core DSL & Attachments` → `3. Parametric Recipes & Verification` | Idiomatic parametric code block + headless render & verification. |
| **4. Prompt Staging** | `image-prompt-builder` | `1. Guardrails & Modifiers` → `2. Optical Staging` → `3. FACS / Subject Matrix` → `4. Exemplar Prompts` | 3–4 production-grade prompts across target model architectures. |

## 3. Canonical `SKILL.md` Skeleton & Verification Checkpoint

````markdown
---
name: tool-name
description: Action-oriented summary with file extensions and literal flags (e.g. tool-cli --json --bail FILE).
---

# Tool Name & 1-Sentence Operational Scope

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

| Primitive / Redirect / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit Redirect** | Tabular .xlsx or unsupported formats degrade output | Route `.xlsx` to `duckdb` before invoking `tool-cli` |
| **Fast-Path Script** | Manual multi-step parsing floods context | Primary fast-path: `uv run ~/.pi/agent/skills/tool-name/scripts/fast_summary.py FILE` |
| **Interactive Shell Hang** | Bare tool invocations open an interactive TUI | Always execute headlessly with `tool-cli --json --bail FILE` |

## 2. Capability & Flag Matrix

| Flag / Subcommand | Parameters / Syntax | Behavioral Rule / Purpose |
| :--- | :--- | :--- |
| `--json` | NDJSON stream | Emits line-delimited JSON for `jq` or `duckdb` ingestion. |
| `--limit` | Integer (e.g. `25`) | Bounds returned rows to prevent context flooding. |

## 3. High-Leverage Composite Examples

```bash
uv run ~/.pi/agent/skills/tool-name/scripts/fast_summary.py logs/auth_2026.jsonl | jq '{status, count}'
tool-cli --json --bail -p 'status >= 500' --limit 25 -o errors.jsonl logs/auth_2026.jsonl
jq -s 'length' errors.jsonl
```
````

**Auditor CLI Flags** (`targets...`, `--all`, `--strict`, `--json`, `--max-lines 125`, `--max-cols 4`, `--max-rows 15`):
```bash
# Audit one skill (strict) or all repo skills (--all spans .agents/skills and pi-agent/Pi_Config/agent/skills), then sync via dotfiles-sync
uv run .agents/skills/skill-authoring/scripts/audit_skill.py --strict pi-agent/Pi_Config/agent/skills/docling
uv run .agents/skills/skill-authoring/scripts/audit_skill.py --all --strict --json
```
