#!/usr/bin/env python3
"""[Stage 2] Heuristic cross-lane conflict check across findings/*.md.

Flags quoted terms in one lane's `Checked and absent` section that another lane positively cites with an R##### ID.

Flags:
  --findings DIR     : Findings directory (default: ./.scratch/ir/findings).
  --min-term-len N   : Minimum quoted term length to check (default: 5).

Usage: python3 ./.scratch/ir/helpers/check_conflicts.py [--findings DIR] [--min-term-len N]
"""
import argparse
import os
import re
import sys

REC_RE = re.compile(r"\bR\d{4,}\b")
TERM_RE = re.compile(r"[`\"']([^`\"'\n]{4,80})[`\"']")
SKIP_PREFIXES = ("python", "ir.py", "duckdb", "rg ", "jq ", "mlr ")


def extract_section(text: str, heading: str) -> str:
    m = re.search(rf"^(#{{1,3}})\s+{heading}\b.*$", text, re.I | re.M)
    if not m:
        return ""
    level = len(m.group(1))
    rest = text[m.end() :]
    nxt = re.search(rf"^#{{1,{level}}}\s+\S", rest, re.M)
    return (rest[: nxt.start()] if nxt else rest).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--findings", default=os.path.join(".scratch", "ir", "findings"))
    ap.add_argument("--min-term-len", type=int, default=5, help="Minimum quoted term length (default: 5)")
    a = ap.parse_args()

    if not os.path.isdir(a.findings):
        sys.exit(f"findings dir not found: {a.findings}")
    docs = []
    for fn in sorted(f for f in os.listdir(a.findings) if f.endswith(".md")):
        with open(os.path.join(a.findings, fn), encoding="utf-8", errors="replace") as fh:
            docs.append((fn, fh.read()))

    pos_by_file = {fn: (extract_section(t, "Findings") + "\n" + extract_section(t, "Claims")) for fn, t in docs}
    hits = 0
    for fn, text in docs:
        absent = extract_section(text, r"Checked\s+and\s+absent")
        for term in sorted({m.group(1).strip() for m in TERM_RE.finditer(absent)}):
            if len(term) < a.min_term_len or term.startswith(SKIP_PREFIXES) or (" " in term and len(term) > 40):
                continue
            low = term.lower()
            matches = []
            for other, body in pos_by_file.items():
                if other == fn or low not in body.lower() or not REC_RE.search(body):
                    continue
                line = next((l.strip() for l in body.splitlines() if low in l.lower()), "")
                matches.append(f"{other}: {line[:100]}")
            if matches:
                hits += 1
                print(f"CONFLICT term={term!r}  absent_in={fn}  counter={matches[:4]}")
    print(f"[candidate_conflicts={hits}]")


if __name__ == "__main__":
    main()
