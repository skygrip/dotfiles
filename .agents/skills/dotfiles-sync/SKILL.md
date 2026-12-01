---
name: dotfiles-sync
description: Synchronize skills, extensions, and agent configs between this dotfiles repo and global Pi Agent / Antigravity runtimes using sync.py with SHA-256 verification and drift detection.
---

# Dotfiles Agent Sync Reference

Cross-platform, SHA-256-verified synchronization between this `dotfiles` repository and global Pi Agent (`~/.pi/agent`) and Antigravity (`~/.gemini/config/skills`) runtimes via `.agents/skills/dotfiles-sync/scripts/sync.py` (stdlib Python, runs identically on Windows, macOS, Linux, and WSL).

---

## 1. Sync Primitives & Circuit Breakers

| Primitive / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Single Cross-Platform Entrypoint** | Manual `robocopy`, `Copy-Item`, or `rsync` commands drift across OSes and mishandle exclusions | Always sync through `uv run .agents/skills/dotfiles-sync/scripts/sync.py` (auto-resolves repo root from any directory). |
| **Live Runtime Edits (`--pull`)** | Editing `~/.pi/agent/` directly creates drift overwritten on the next push | Always edit under `pi-agent/Pi_Config/agent/` (or `.agents/skills/`); if live runtime edits occurred, preview via `--pull --check --skill NAME` then pull back with `--pull --skill NAME`. |
| **Workspace-Only Skills** | Syncing repo-management skills globally leaks dotfiles workflows into other repos | `.agents/skills/` (`dotfiles-sync`, `skill-authoring`) stay repo-local and are never copied globally. |
| **Runtime State Protection** | Blindly mirroring `~/.pi/agent/` wipes live credentials, sessions, and `node_modules/` | `sync.py` mirrors only versioned subdirs (`skills/<NAME>/`, `extensions/`, `prompts/`) and updates `APPEND_SYSTEM.md`, `settings.json`, and `npm/package.json` selectively, preserving `auth.json`, `trust.json`, `models-store.json`, `sessions/`, `bin/`, `install/`, `pi-subagents/`, and `npm/node_modules/`. |
| **Pre-Sync Audit Gate** | Pushing malformed `SKILL.md` files breaks skill loaders | `sync.py` runs `audit_skill.py --strict` on target skills before writing (bypass only if intentional via `--no-audit`). |
| **Cache & Artifact Exclusion** | Copying Python bytecode or host `node_modules/` poisons target runtimes | `sync.py` always excludes `node_modules`, `__pycache__`, `.pytest_cache`, `package-lock.json`, `*.pyc`, and verifies SHA-256 on every written file. |

---

## 2. Source, Target & CLI Flag Matrix

| Scope / Runtime | Repo Source | Global Target | Sync Policy |
| :--- | :--- | :--- | :--- |
| **Portable Skills** | `pi-agent/Pi_Config/agent/skills/<NAME>/` | `~/.pi/agent/skills/<NAME>/` and `~/.gemini/config/skills/<NAME>/` | Per-skill mirror (adds/updates changed files, deletes stale files inside each skill dir). |
| **Pi Extensions & Prompts** | `pi-agent/Pi_Config/agent/{extensions,prompts}/` | `~/.pi/agent/{extensions,prompts}/` | Full sync mirrors both dirs while leaving sibling runtime files untouched. |
| **Pi Config & NPM** | `APPEND_SYSTEM.md`, `settings.json`, `npm/package.json` | `~/.pi/agent/` and `~/.pi/agent/npm/` | SHA-256 copy; runs `npm install --no-fund --no-audit` automatically only when `package.json` changes or `node_modules/` is missing. |
| **Workspace-Only** | `.agents/skills/` | None (repo-local) | Never synced globally. |

| Flag | Behavior |
| :--- | :--- |
| *(default, no flags)* | Audits all portable skills, mirrors all skills + Pi extensions/prompts/config, runs `npm install` if needed, verifies SHA-256. |
| `--skill NAME` | Syncs only the named portable skill(s) to both runtimes (repeatable: `--skill docling --skill uv`; skips `npm`). |
| `--check` | Read-only dry-run drift check across both runtimes; exits `0` if 100% in sync, `1` if any drift exists. |
| `--pull` | Reverse-syncs edits from `~/.pi/agent` (or `--from gemini`) back into `dotfiles` (additive by default; add `--delete` to mirror). |
| `--no-audit` / `--skip-npm` / `--force-npm` / `--json` | Skip strict pre-push skill audit / skip or force `npm install` / emit structured JSON report. |

---

## 3. High-Leverage Sync Commands

```bash
# 1. Dry-run drift check across both runtimes (exits 0 if in sync, 1 on drift)
uv run .agents/skills/dotfiles-sync/scripts/sync.py --check

# 2. Day-to-day single-skill publish (strict audit + mirror to Pi & Antigravity + SHA-256 verify)
uv run .agents/skills/dotfiles-sync/scripts/sync.py --skill docling

# 3. Full sync (all skills, Pi extensions/prompts/settings, auto npm install when package.json changes)
uv run .agents/skills/dotfiles-sync/scripts/sync.py

# 4. Preview and pull live Pi runtime edits back into dotfiles
uv run .agents/skills/dotfiles-sync/scripts/sync.py --pull --check --skill docling
uv run .agents/skills/dotfiles-sync/scripts/sync.py --pull --skill docling
```
