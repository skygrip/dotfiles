#!/usr/bin/env python3
"""Deterministic auditor for agent SKILL.md files and skill directories.

Checks:
  - Frontmatter presence & XML-safe description (no quotes, <, >, &, or ': ')
  - Line-count budget (default <= 125 lines; soft target 55-100 lines)
  - Markdown table geometry (<= 4 columns, <= 15 data rows, uniform column counts)
  - Zero Mermaid blocks, box-drawing characters, or raw inline TeX arrows/inequalities
  - No bare relative script invocations (scripts/<name>.py without full skill prefix)
  - Zero forbidden cache artifacts (__pycache__, .pytest_cache, *.pyc, node_modules)
  - No hardcoded local user home paths (C:\\Users\\<real>, /Users/<real>, /home/<real>)

Usage:
  uv run .agents/skills/skill-authoring/scripts/audit_skill.py --all
  uv run .agents/skills/skill-authoring/scripts/audit_skill.py pi-agent/Pi_Config/agent/skills/docling
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any


_XML_UNSAFE_RE = re.compile(r'["\'<>&]|:\s')
_BOX_CHAR_RE = re.compile(r"[\u2500-\u257f]")
_MERMAID_RE = re.compile(r"^`{3,}mermaid\b", re.MULTILINE)
_RAW_TEX_RE = re.compile(r"\$\\(?:rightarrow|leftarrow|le|ge|times|cdot)\b[^$]*\$")
_BARE_SCRIPT_RE = re.compile(r"(?<![/\w])scripts/[a-zA-Z0-9_-]+\.(?:py|sh|ps1|mjs|js)\b")
_LOCAL_HOME_RE = re.compile(
    r"(?:(?<![A-Za-z0-9])[A-Za-z]:\\Users\\|(?<![A-Za-z0-9._:/-])(?:/Users/|/home/))([A-Za-z0-9._-]+)"
)
_SAFE_HOME_PLACEHOLDERS = {"user", "username", "you", "yourname", "alice", "bob", "example"}
_FORBIDDEN_DIRS = {"__pycache__", ".pytest_cache", "node_modules"}


def _iter_non_code_lines(lines: list[str]) -> list[tuple[int, str]]:
    """Return (1-based line_no, text) for lines outside fenced code blocks."""
    out: list[tuple[int, str]] = []
    fence: str | None = None
    for idx, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        m = re.match(r"^(`{3,}|~{3,})", stripped)
        if m:
            marker = m.group(1)
            if fence is None:
                fence = marker[0] * len(marker)
            elif stripped.startswith(fence[0] * len(fence)) and stripped.strip(fence[0]).strip() == "":
                fence = None
            continue
        if fence is None:
            out.append((idx, line))
    return out


def _audit_tables(non_code_lines: list[tuple[int, str]], max_cols: int, max_rows: int) -> list[str]:
    issues: list[str] = []
    table_start: int | None = None
    expected_cols: int | None = None
    row_count = 0

    def _flush() -> None:
        nonlocal table_start, expected_cols, row_count
        if table_start is not None:
            data_rows = max(0, row_count - 2)
            if data_rows > max_rows:
                issues.append(f"L{table_start}: table has {data_rows} data rows (max {max_rows})")
        table_start = None
        expected_cols = None
        row_count = 0

    prev_line_no = -1
    for line_no, line in non_code_lines:
        s = line.strip()
        is_row = s.startswith("|") and s.endswith("|") and s.count("|") >= 2
        if is_row and (table_start is None or line_no == prev_line_no + 1):
            # Count unescaped pipes separating cells
            cols = len(re.findall(r"(?<!\\)\|", s)) - 1
            if table_start is None:
                table_start = line_no
                expected_cols = cols
                if cols > max_cols:
                    issues.append(f"L{line_no}: table has {cols} columns (max {max_cols})")
            elif expected_cols is not None and cols != expected_cols:
                issues.append(f"L{line_no}: malformed table row ({cols} cols, expected {expected_cols})")
            row_count += 1
            prev_line_no = line_no
        else:
            _flush()
            if is_row:
                cols = len(re.findall(r"(?<!\\)\|", s)) - 1
                table_start = line_no
                expected_cols = cols
                if cols > max_cols:
                    issues.append(f"L{line_no}: table has {cols} columns (max {max_cols})")
                row_count = 1
                prev_line_no = line_no

    _flush()
    return issues


def audit_skill(skill_md: Path, max_lines: int = 125, max_cols: int = 4, max_rows: int = 15) -> dict[str, Any]:
    skill_dir = skill_md.parent
    txt = skill_md.read_text(encoding="utf-8")
    lines = txt.splitlines()
    errors: list[str] = []
    warnings: list[str] = []

    # 1. Frontmatter
    fm_match = re.match(r"^---\r?\n(.*?)\r?\n---", txt, re.DOTALL)
    if not fm_match:
        errors.append("Missing YAML frontmatter block")
    else:
        fm = fm_match.group(1)
        if not re.search(r"^name:\s*\S+", fm, re.MULTILINE):
            errors.append("Frontmatter missing 'name'")
        desc_m = re.search(r"^description:\s*(.+)$", fm, re.MULTILINE)
        if not desc_m:
            errors.append("Frontmatter missing single-line 'description'")
        else:
            desc = desc_m.group(1).strip()
            bad_xml = _XML_UNSAFE_RE.findall(desc)
            if bad_xml:
                errors.append(f"XML-unsafe tokens in description: {sorted(set(bad_xml))}")

    # 2. Line budget
    if len(lines) > max_lines:
        warnings.append(f"Line count {len(lines)} exceeds target max {max_lines}")

    # 3. Mermaid & box chars (whole file)
    if _MERMAID_RE.search(txt):
        errors.append("Contains forbidden Mermaid block")
    box_hits = _BOX_CHAR_RE.findall(txt)
    if box_hits:
        errors.append(f"Contains {len(box_hits)} box-drawing characters")

    # 4. Tables & inline TeX (outside fenced code blocks)
    non_code = _iter_non_code_lines(lines)
    errors.extend(_audit_tables(non_code, max_cols=max_cols, max_rows=max_rows))
    for line_no, line in non_code:
        if _RAW_TEX_RE.search(line):
            warnings.append(f"L{line_no}: raw LaTeX operator in prose (prefer Unicode)")

    # 5. Bare relative scripts/<file> paths
    for idx, line in enumerate(lines, start=1):
        for m in _BARE_SCRIPT_RE.finditer(line):
            # Allow explicit prose mentioning generic pattern only if wildcard; concrete names must use full skill path
            warnings.append(f"L{idx}: bare relative script path '{m.group(0)}' (use full skill path)")

    # 6. Local user home path leaks
    for idx, line in enumerate(lines, start=1):
        for m in _LOCAL_HOME_RE.finditer(line):
            user = m.group(1).lower()
            if user not in _SAFE_HOME_PLACEHOLDERS and not user.startswith(("<", "$", "%")):
                errors.append(f"L{idx}: hardcoded local home path '{m.group(0)}'")

    # 7. Forbidden cache/artifact directories inside skill folder
    for p in skill_dir.rglob("*"):
        if p.is_dir() and p.name in _FORBIDDEN_DIRS:
            errors.append(f"Forbidden directory inside skill: {p.relative_to(skill_dir)}")
        elif p.is_file() and p.suffix == ".pyc":
            errors.append(f"Compiled bytecode inside skill: {p.relative_to(skill_dir)}")

    return {
        "skill": skill_dir.name,
        "path": str(skill_md),
        "lines": len(lines),
        "errors": errors,
        "warnings": warnings,
        "ok": len(errors) == 0,
    }


def _discover_all(root: Path) -> list[Path]:
    found: list[Path] = []
    for base in (root / ".agents" / "skills", root / "pi-agent" / "Pi_Config" / "agent" / "skills"):
        if base.is_dir():
            found.extend(sorted(base.glob("*/SKILL.md")))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit agent SKILL.md files against skill-authoring standards.")
    parser.add_argument("targets", nargs="*", help="SKILL.md file(s) or skill directory path(s).")
    parser.add_argument("--all", action="store_true", help="Audit all skills in .agents/skills and pi-agent/Pi_Config/agent/skills.")
    parser.add_argument("--max-lines", type=int, default=125, help="Target max lines per SKILL.md (default: 125).")
    parser.add_argument("--max-cols", type=int, default=4, help="Max Markdown table columns (default: 4).")
    parser.add_argument("--max-rows", type=int, default=15, help="Max Markdown table data rows (default: 15).")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as failures (exit code 1).")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON report.")
    args = parser.parse_args()

    skill_files: list[Path] = []
    if args.all:
        # Locate dotfiles repo root relative to this script (.agents/skills/skill-authoring/scripts/audit_skill.py)
        repo_root = Path(__file__).resolve().parents[4]
        skill_files.extend(_discover_all(repo_root))
    for raw in args.targets:
        p = Path(raw)
        if p.is_dir():
            cand = p / "SKILL.md"
            if cand.is_file():
                skill_files.append(cand)
            else:
                sys.stderr.write(f"Error: No SKILL.md inside directory: {p}\n")
                return 1
        elif p.is_file():
            skill_files.append(p)
        else:
            sys.stderr.write(f"Error: Path not found: {p}\n")
            return 1

    if not skill_files:
        parser.print_help(sys.stderr)
        return 1

    reports = [
        audit_skill(sf, max_lines=args.max_lines, max_cols=args.max_cols, max_rows=args.max_rows)
        for sf in skill_files
    ]

    if args.json:
        print(json.dumps(reports, indent=2))
    else:
        for r in reports:
            status = "PASS" if r["ok"] and (not args.strict or not r["warnings"]) else "FAIL"
            print(f"[{status}] {r['skill']} ({r['lines']} lines) — {len(r['errors'])} errors, {len(r['warnings'])} warnings")
            for err in r["errors"]:
                print(f"  ERROR: {err}")
            for warn in r["warnings"]:
                print(f"  WARN:  {warn}")

    has_fail = any(not r["ok"] or (args.strict and bool(r["warnings"])) for r in reports)
    return 1 if has_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
