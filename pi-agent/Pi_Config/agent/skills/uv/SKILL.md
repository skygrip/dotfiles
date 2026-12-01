---
name: uv
description: Default execution engine for all Python tasks, scripts, pytest runs, project lockfiles, CLI tools, and PEP 723 dependencies (e.g. uv run SCRIPT, uv run --with PKG, uvx --from PKG CMD, uv tool install).
---

# `uv` Default Python Execution, Packaging & Tooling Reference

Default execution engine, package resolver, runtime manager, and CLI tool runner for **all Python tasks**. Prefer `uv run`, `uvx`, `uv add`, and `uv tool` over bare Python, pip, venv, or poetry to guarantee deterministic lockfiles, auto-activated virtualenvs, and zero global site-packages pollution.

---

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

| Primitive / Redirect / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit Redirect** | Ad-hoc Python scripts add overhead for tabular queries or config edits | Route CSV/Parquet/JSONL analytics to `duckdb` or `mlr`, and YAML/TOML/JSON edits to `yq` or `jq`. |
| **Default Python Execution** | Bare Python hits wrong system interpreters or unactivated virtualenvs | Run all tasks via `uv run SCRIPT`, `uv run python -c "CODE"`, or `uv run pytest -q`. |
| **Missing Import Recovery** | Installing missing imports globally mutates system site-packages | If execution fails with ModuleNotFoundError, immediately re-run with `uv run --with PKG SCRIPT`. |
| **Bytecode-Clean Tests** | Running tests writes bytecode and pytest cache folders into tracked repos | Run `uv run python -B -m pytest -q -p no:cacheprovider`, or set `$env:PYTHONDONTWRITEBYTECODE="1"` in PowerShell (`PYTHONDONTWRITEBYTECODE=1` in bash). |
| **PEP 668 & Venv Hygiene** | Bare pip fails on externally-managed OSes; activate scripts break in PowerShell | Use `uv add PKG` in projects, `uv run --with PKG` for scripts, or `uvx CMD` for CLIs; `uv run` auto-activates `.venv`. |
| **Output Signal Hygiene** | Dependency resolution spinners and progress bars pollute stdout pipes | Pass `uv run -q` (or `--no-progress`) when piping stdout into `jq` or downstream parsers. |
| **Corrupted Cache Recovery** | Stale or broken wheel caches trigger hash or extraction failures | If resolution or install fails on cache state, bypass with `uv run --no-cache SCRIPT` or clear via `uv cache clean` (`uv cache clean PKG`). |
| **GPU PyTorch Tool Trap** | Running uv tool upgrade does not accept a torch-backend option and overwrites GPU wheels with CPU PyPI builds | Upgrade GPU-backed CLI tools exclusively with `uv tool install --upgrade --torch-backend=auto PKG`. |
| **GPU PyTorch PEP 723 Trap** | Running PEP 723 scripts via uv run lacks a torch-backend option and installs CPU-only torch on Windows | Install GPU stacks into managed system Python via `uv pip install --python 3.13 --system --break-system-packages --torch-backend=auto torch`, or execute inside the GPU tool venv under `uv tool dir`. |

---

## 2. Project, Script & Tooling Matrices

For standalone lightweight Python scripts (never GPU PyTorch workloads), embed PEP 723 inline metadata so `uv run SCRIPT` resolves dependencies without a requirements file:

```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx>=0.27", "pydantic>=2.0"]
# ///
```

### Project, Lockfile & Runtime Matrix

| Task | Command Syntax | Behavioral Rule |
| :--- | :--- | :--- |
| **Init Project** | `uv init DIR` | Scaffolds `pyproject.toml` and `.python-version` (add `--lib` for library layout). |
| **Add Dependencies** | `uv add PKG` / `uv add --dev pytest` | Updates `pyproject.toml`, resolves `uv.lock`, and syncs `.venv`. |
| **Remove Dependency** | `uv remove PKG` | Removes package from `pyproject.toml` and re-locks (add `--dev` for dev group). |
| **Sync Environment** | `uv sync` / `uv sync --frozen` | Matches `.venv` to `uv.lock` (`--frozen` skips re-locking; `--locked` asserts lock matches). |
| **Dependency Tree** | `uv tree -d 2` | Inspects graph to depth 2 (add `--invert --package PKG` for reverse deps, `--format json` for JSON). |
| **Selective Upgrade** | `uv lock --upgrade-package PKG` | Upgrades one package in `uv.lock` without disturbing the rest of the graph. |
| **Find Managed Python** | `uv python find --managed-python` | Prints path to the uv-managed interpreter (add `--show-version` to print version only). |

### Script, `uvx` & `uv tool` Matrix

| Task | Command Syntax | Behavioral Rule |
| :--- | :--- | :--- |
| **Ephemeral Deps** | `uv run --with PKG1,PKG2 SCRIPT` | Runs in a cached temporary venv with zero project or global pollution. |
| **Isolated Run** | `uv run -q --no-project --with PKG SCRIPT` | Ignores local `pyproject.toml` and suppresses resolution noise (`-q`). |
| **Stamp PEP 723** | `uv add --script SCRIPT "httpx>=0.27"` | Inserts or updates the inline `# /// script` block inside a `.py` file. |
| **Pin Python Version** | `uv run --python 3.12 SCRIPT` | Auto-fetches and executes under the requested Python interpreter. |
| **Offline / Locked Run** | `uv run --frozen --offline SCRIPT` | Disables network access; runs strictly from local cache and `uv.lock`. |
| **Mismatched CLI (`uvx`)** | `uvx --from PKG --with EXTRA CMD` | Runs binary `CMD` from differently named PyPI package `PKG` with optional `EXTRA` deps. |
| **Install / Upgrade Tool** | `uv tool install PKG` | Installs persistent isolated CLI onto PATH (use `uv tool install --upgrade --torch-backend=auto PKG` for GPU tools). |
| **Inspect Installed Tools** | `uv tool list --show-paths` | Lists installed tools and venv paths; use `uv tool dir` (`--bin` for executable shims). |

---

## 3. High-Leverage Composite Examples

```bash
# 1. Isolated quiet one-liner piped to jq verification (portable across bash and PowerShell)
uv run -q --no-project --with pydantic python -c "import json, pydantic; print(json.dumps({'ok': True, 'v': pydantic.__version__}))" | jq -e '.ok == true'

# 2. Bytecode-clean test run (avoids __pycache__ and .pytest_cache; works in PowerShell 5.1 and bash)
uv sync --frozen
uv run python -B -m pytest -q -p no:cacheprovider

# 3. Mismatched PyPI package/CLI via uvx and GPU-safe uv tool lifecycle + verification
uvx --from httpie --with certifi http --version
uv tool install --upgrade --torch-backend=auto docling
uv tool list --show-paths | rg -i docling

# 4. GPU ML stack in managed system Python (never PEP 723 torch on Windows) + CUDA verification
uv pip install --python 3.13 --system --break-system-packages --torch-backend=auto torch
"$(uv python find --managed-python 3.13)" -c "import torch; print(torch.__version__, torch.cuda.is_available())"
# PowerShell 5.1 equivalent for invoking the resolved path: & (uv python find --managed-python 3.13) -c "import torch; print(torch.__version__, torch.cuda.is_available())"
```
