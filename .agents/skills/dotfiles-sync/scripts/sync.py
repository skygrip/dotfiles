#!/usr/bin/env python3
"""Cross-platform, SHA-256-verified sync between dotfiles and Pi Agent / Antigravity runtimes.

Replaces OS-specific robocopy/rsync commands with a single stdlib Python tool:
  - Mirrors each portable skill under pi-agent/Pi_Config/agent/skills/<NAME> to both
    ~/.pi/agent/skills/<NAME> and ~/.gemini/config/skills/<NAME>
  - Syncs Pi Agent extensions/, prompts/, APPEND_SYSTEM.md, settings.json, and npm/package.json
    while preserving runtime-only state (auth.json, sessions/, bin/, pi-subagents/, node_modules/)
  - Excludes caches and build artifacts (node_modules, __pycache__, .pytest_cache, *.pyc, package-lock.json)
  - Supports --check (dry-run drift check, exits 1 on drift), --skill NAME (repeatable),
    --pull (reverse-sync live runtime edits back into dotfiles), --audit / --no-audit, and --json
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from typing import Any


EXCLUDED_DIRS = {"node_modules", "__pycache__", ".pytest_cache", ".git"}
EXCLUDED_FILES = {"package-lock.json", ".DS_Store", "Thumbs.db"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo"}

PI_MIRROR_DIRS = ("extensions", "prompts")
PI_TOP_FILES = ("APPEND_SYSTEM.md", "settings.json")
PI_NPM_FILES = ("package.json", ".gitignore")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_excluded(rel_path: Path) -> bool:
    for part in rel_path.parts[:-1]:
        if part in EXCLUDED_DIRS:
            return True
    name = rel_path.name
    if name in EXCLUDED_DIRS or name in EXCLUDED_FILES:
        return True
    if rel_path.suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    return False


def collect_files(root: Path) -> dict[str, Path]:
    """Return {posix_rel_path: abs_path} for all non-excluded files under root."""
    if not root.is_dir():
        return {}
    out: dict[str, Path] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if is_excluded(rel):
            continue
        out[rel.as_posix()] = p
    return out


def _prune_empty_dirs(root: Path) -> None:
    if not root.is_dir():
        return
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        if d.name in EXCLUDED_DIRS:
            continue
        try:
            if not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass


def sync_tree(
    src_dir: Path,
    dst_dir: Path,
    *,
    mirror: bool,
    check_only: bool,
    label: str,
) -> dict[str, Any]:
    """Compare src_dir -> dst_dir by SHA-256 and apply adds/updates (and deletes if mirror)."""
    src_files = collect_files(src_dir)
    dst_files = collect_files(dst_dir)

    added: list[str] = []
    updated: list[str] = []
    deleted: list[str] = []
    unchanged = 0

    for rel, src_path in src_files.items():
        dst_path = dst_dir / Path(rel)
        src_hash = sha256_file(src_path)
        if rel not in dst_files:
            added.append(f"{label}/{rel}")
            if not check_only:
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_path, dst_path)
                if sha256_file(dst_path) != src_hash:
                    raise RuntimeError(f"SHA-256 verification failed after copy: {dst_path}")
        else:
            if sha256_file(dst_path) != src_hash:
                updated.append(f"{label}/{rel}")
                if not check_only:
                    dst_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_path, dst_path)
                    if sha256_file(dst_path) != src_hash:
                        raise RuntimeError(f"SHA-256 verification failed after copy: {dst_path}")
            else:
                unchanged += 1

    if mirror:
        for rel, dst_path in dst_files.items():
            if rel not in src_files:
                deleted.append(f"{label}/{rel}")
                if not check_only:
                    dst_path.unlink()
        if not check_only and deleted:
            _prune_empty_dirs(dst_dir)

    return {
        "added": added,
        "updated": updated,
        "deleted": deleted,
        "unchanged": unchanged,
    }


def sync_single_file(
    src_file: Path,
    dst_file: Path,
    *,
    check_only: bool,
    label: str,
) -> dict[str, Any]:
    if not src_file.is_file():
        return {"added": [], "updated": [], "deleted": [], "unchanged": 0}
    src_hash = sha256_file(src_file)
    if not dst_file.is_file():
        if not check_only:
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            if sha256_file(dst_file) != src_hash:
                raise RuntimeError(f"SHA-256 verification failed after copy: {dst_file}")
        return {"added": [label], "updated": [], "deleted": [], "unchanged": 0}
    if sha256_file(dst_file) != src_hash:
        if not check_only:
            shutil.copy2(src_file, dst_file)
            if sha256_file(dst_file) != src_hash:
                raise RuntimeError(f"SHA-256 verification failed after copy: {dst_file}")
        return {"added": [], "updated": [label], "deleted": [], "unchanged": 0}
    return {"added": [], "updated": [], "deleted": [], "unchanged": 1}


def merge_stats(total: dict[str, Any], part: dict[str, Any]) -> None:
    total["added"].extend(part["added"])
    total["updated"].extend(part["updated"])
    total["deleted"].extend(part["deleted"])
    total["unchanged"] += part["unchanged"]


def run_audit(repo_root: Path, skill_dirs: list[Path]) -> tuple[bool, str]:
    audit_script = repo_root / ".agents" / "skills" / "skill-authoring" / "scripts" / "audit_skill.py"
    if not audit_script.is_file() or not skill_dirs:
        return True, ""
    cmd = [
        sys.executable,
        "-B",
        str(audit_script),
        "--max-lines",
        "300",
        *(str(d) for d in skill_dirs),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    output = (proc.stdout + proc.stderr).strip()
    return proc.returncode == 0, output


def run_npm_install(npm_dir: Path) -> tuple[bool, str]:
    npm_bin = shutil.which("npm")
    if not npm_bin:
        return False, "npm not found on PATH"
    cmd = [npm_bin, "--prefix", str(npm_dir), "install", "--no-fund", "--no-audit"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    output = (proc.stdout + proc.stderr).strip()
    return proc.returncode == 0, output


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Cross-platform SHA-256 sync between dotfiles and Pi Agent / Antigravity runtimes."
    )
    parser.add_argument(
        "--skill",
        action="append",
        default=[],
        help="Sync only named portable skill(s) (repeatable, e.g. --skill docling --skill uv).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Dry-run drift check without writing files (exits 1 if any drift is detected).",
    )
    parser.add_argument(
        "--pull",
        action="store_true",
        help="Reverse-sync from live runtime back into dotfiles (additive unless --delete is set).",
    )
    parser.add_argument(
        "--from",
        dest="pull_source",
        choices=("pi", "gemini"),
        default="pi",
        help="Source runtime for --pull (default: pi).",
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="With --pull, also delete repo files absent from the live runtime.",
    )
    parser.add_argument(
        "--no-audit",
        action="store_true",
        help="Skip pre-push audit_skill.py check on skills.",
    )
    parser.add_argument(
        "--skip-npm",
        action="store_true",
        help="Skip npm install even if npm/package.json changed.",
    )
    parser.add_argument(
        "--force-npm",
        action="store_true",
        help="Run npm install in ~/.pi/agent/npm even if package.json did not change.",
    )
    parser.add_argument("--repo", type=Path, default=None, help="Override dotfiles repo root.")
    parser.add_argument("--pi-dir", type=Path, default=None, help="Override Pi Agent dir (default: ~/.pi/agent).")
    parser.add_argument(
        "--gemini-dir",
        type=Path,
        default=None,
        help="Override Antigravity skills dir (default: ~/.gemini/config/skills).",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON summary.")
    args = parser.parse_args()

    repo_root = (args.repo or Path(__file__).resolve().parents[4]).resolve()
    pi_source = repo_root / "pi-agent" / "Pi_Config" / "agent"
    skills_source = pi_source / "skills"
    pi_target = (args.pi_dir or (Path.home() / ".pi" / "agent")).resolve()
    gemini_target = (args.gemini_dir or (Path.home() / ".gemini" / "config" / "skills")).resolve()

    if not skills_source.is_dir():
        sys.stderr.write(f"Error: skills source directory not found: {skills_source}\n")
        return 1

    # Determine target skills
    if args.skill:
        selected_skills = args.skill
    else:
        selected_skills = sorted(p.name for p in skills_source.iterdir() if p.is_dir())

    total: dict[str, Any] = {
        "mode": ("check-" if args.check else "") + ("pull" if args.pull else "push"),
        "repo": str(repo_root),
        "added": [],
        "updated": [],
        "deleted": [],
        "unchanged": 0,
        "warnings": [],
        "npm_ran": False,
    }

    if args.pull:
        src_root = (pi_target / "skills") if args.pull_source == "pi" else gemini_target
        for name in selected_skills:
            src_dir = src_root / name
            if not src_dir.is_dir():
                sys.stderr.write(f"Error: skill not found in {args.pull_source} runtime: {src_dir}\n")
                return 1
            part = sync_tree(
                src_dir,
                skills_source / name,
                mirror=args.delete,
                check_only=args.check,
                label=f"repo:skills/{name}",
            )
            merge_stats(total, part)

        if not args.skill and args.pull_source == "pi":
            for dirname in PI_MIRROR_DIRS:
                if (pi_target / dirname).is_dir():
                    part = sync_tree(
                        pi_target / dirname,
                        pi_source / dirname,
                        mirror=args.delete,
                        check_only=args.check,
                        label=f"repo:{dirname}",
                    )
                    merge_stats(total, part)
            for fname in PI_TOP_FILES:
                part = sync_single_file(
                    pi_target / fname,
                    pi_source / fname,
                    check_only=args.check,
                    label=f"repo:{fname}",
                )
                merge_stats(total, part)
            for fname in PI_NPM_FILES:
                part = sync_single_file(
                    pi_target / "npm" / fname,
                    pi_source / "npm" / fname,
                    check_only=args.check,
                    label=f"repo:npm/{fname}",
                )
                merge_stats(total, part)
    else:
        # Validate requested skills exist
        skill_dirs: list[Path] = []
        for name in selected_skills:
            sdir = skills_source / name
            if not sdir.is_dir():
                sys.stderr.write(f"Error: skill not found in repo: {sdir}\n")
                return 1
            skill_dirs.append(sdir)

        # Pre-push audit gate (only when actually writing, unless --no-audit)
        if not args.check and not args.no_audit:
            ok, audit_out = run_audit(repo_root, skill_dirs)
            if not ok:
                sys.stderr.write(f"Pre-sync audit failed (pass --no-audit to bypass):\n{audit_out}\n")
                return 1

        # Mirror each selected portable skill to both runtimes
        for sdir in skill_dirs:
            name = sdir.name
            merge_stats(
                total,
                sync_tree(
                    sdir,
                    pi_target / "skills" / name,
                    mirror=True,
                    check_only=args.check,
                    label=f"pi:skills/{name}",
                ),
            )
            merge_stats(
                total,
                sync_tree(
                    sdir,
                    gemini_target / name,
                    mirror=True,
                    check_only=args.check,
                    label=f"gemini:skills/{name}",
                ),
            )

        # Full push also syncs Pi extensions, prompts, top-level config, and npm/package.json
        pkg_changed = False
        if not args.skill:
            for dirname in PI_MIRROR_DIRS:
                src_sub = pi_source / dirname
                if src_sub.is_dir():
                    merge_stats(
                        total,
                        sync_tree(
                            src_sub,
                            pi_target / dirname,
                            mirror=True,
                            check_only=args.check,
                            label=f"pi:{dirname}",
                        ),
                    )
            for fname in PI_TOP_FILES:
                merge_stats(
                    total,
                    sync_single_file(
                        pi_source / fname,
                        pi_target / fname,
                        check_only=args.check,
                        label=f"pi:{fname}",
                    ),
                )
            for fname in PI_NPM_FILES:
                part = sync_single_file(
                    pi_source / "npm" / fname,
                    pi_target / "npm" / fname,
                    check_only=args.check,
                    label=f"pi:npm/{fname}",
                )
                if fname == "package.json" and (part["added"] or part["updated"]):
                    pkg_changed = True
                merge_stats(total, part)

            # Warn about extra unknown skill folders in runtimes (do not delete silently)
            known = set(selected_skills)
            for runtime_label, base in (("pi", pi_target / "skills"), ("gemini", gemini_target)):
                if base.is_dir():
                    for child in sorted(base.iterdir()):
                        if child.is_dir() and child.name not in known:
                            total["warnings"].append(
                                f"Extra skill dir in {runtime_label} not in repo: {child}"
                            )

            # Run npm install only when needed
            npm_dir = pi_target / "npm"
            needs_npm = args.force_npm or pkg_changed or (
                (npm_dir / "package.json").is_file() and not (npm_dir / "node_modules").is_dir()
            )
            if needs_npm and not args.skip_npm and not args.check:
                ok, npm_out = run_npm_install(npm_dir)
                total["npm_ran"] = True
                if not ok:
                    sys.stderr.write(f"npm install failed:\n{npm_out}\n")
                    return 1

    changed_count = len(total["added"]) + len(total["updated"]) + len(total["deleted"])
    total["in_sync"] = changed_count == 0

    if args.json:
        print(json.dumps(total, indent=2))
    else:
        prefix = "[DRY-RUN] " if args.check else ""
        for item in total["added"]:
            print(f"{prefix}+ {item}")
        for item in total["updated"]:
            print(f"{prefix}~ {item}")
        for item in total["deleted"]:
            print(f"{prefix}- {item}")
        for warn in total["warnings"]:
            print(f"WARN: {warn}")
        status = "IN SYNC" if changed_count == 0 else ("DRIFT" if args.check else "SYNCED")
        npm_note = " | npm install: ran" if total["npm_ran"] else ""
        print(
            f"[{status}] {total['mode']}: "
            f"+{len(total['added'])} added, ~{len(total['updated'])} updated, "
            f"-{len(total['deleted'])} deleted, {total['unchanged']} unchanged (SHA-256 verified){npm_note}"
        )

    if args.check and changed_count > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
