#!/usr/bin/env python3
"""[Stage 0/1] Fixed-point BFS pivot expander over ledger.sqlite (and optional vault.sqlite) for dynamic multi-wave hunts.

Starts from one or more seed paths, actors, or sessions, finds matching records in ledger.sqlite,
extracts newly referenced or written script/file paths from their payloads (and vaulted text), and
repeats until no new targets are found. Emits a pivot audit table (pivots.csv) and a JSON ID list
(`{"uncovered_ids": [...]}`) ready for `chunk_ledger.py --uncited-from`.

Flags:
  --seed STR             : Initial path or path-substring seed (repeatable, e.g. /cgi-bin/view.py).
  --seed-actor STR       : Initial actor/IP seed (repeatable).
  --seed-session STR     : Initial session seed (repeatable).
  --exclude-covered FILE : Optional verify_summary.json whose already-covered R##### IDs are omitted.
  --scan-vault           : Also extract script/file paths from text artefacts in vault.sqlite.
  --include-wrappers     : Search all rows in ledger.sqlite instead of only is_wrapper=0.
  --max-hops N           : Maximum BFS expansion hops (default: 5).
  --out-ids FILE         : Output JSON with {"uncovered_ids": [...]} for chunk_ledger.py --uncited-from.
  --out-table FILE       : Output CSV audit trail (hop, kind, value, discovered_from, hit_count).

Usage: python3 ./.scratch/ir/helpers/expand_pivots.py --seed /path/to/shell.py [--exclude-covered ./.scratch/ir/verify/verify_summary.json] [--scan-vault] [--out-ids ./.scratch/ir/tables/wave1_ids.json]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
from urllib.parse import unquote

PAYLOAD_FIELDS = ("action", "target", "url", "cmd", "detail", "payload", "decoded")
SCRIPT_PATH_RE = re.compile(r"(?:/[A-Za-z0-9._-]+)+\.(?:py|cgi|pl|php|sh|jsp|asp|aspx)\b", re.I)
WRITE_PATH_RE = re.compile(
    r"(?:(?:file|path|target|savefile)=([^&\s'\"<>]+)|(?:tee\s+(?:-a\s+)?|>>?\s*)(/[A-Za-z0-9_./-]+))",
    re.I,
)
IGNORE_BASENAMES = {"null", "stderr", "stdout", "stdin"}
IGNORE_EXTS = (
    ".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".woff", ".woff2",
    ".pdf", ".html", ".htm", ".txt", ".log", ".tmp",
)


def unq(s: str, rounds: int = 4) -> str:
    s = s or ""
    for _ in range(rounds):
        t = unquote(s)
        if t == s:
            break
        s = t
    return s


def rid_num(rid: str) -> int:
    if rid and len(rid) >= 2 and rid[0] in ("R", "F") and rid[1:].isdigit():
        return int(rid[1:])
    m = re.search(r"(\d+)$", rid or "")
    return int(m.group(1)) if m else -1


def payload_text(r: dict) -> str:
    parts = [r[k] if isinstance(r[k], str) else json.dumps(r[k], ensure_ascii=False) for k in PAYLOAD_FIELDS if r.get(k)]
    return unq(" ".join(parts))


def extract_paths(text: str, ignore_rx: re.Pattern | None = None) -> set[str]:
    found = set()
    for m in SCRIPT_PATH_RE.finditer(text):
        found.add(m.group(0))
    for m in WRITE_PATH_RE.finditer(text):
        p = (m.group(1) or m.group(2) or "").strip("'\";,)")
        if p.startswith("/") and len(p) > 2:
            found.add(p)
    cleaned = set()
    for p in found:
        low = p.lower()
        base = os.path.basename(low)
        if not base or base in IGNORE_BASENAMES or low.startswith(("/dev/", "/proc/", "/sys/")):
            continue
        if low.endswith(IGNORE_EXTS):
            continue
        if ignore_rx and ignore_rx.search(p):
            continue
        cleaned.add(p)
    return cleaned


def load_covered_ids(verify_summary_path: str | None, all_ids: set[str]) -> set[str]:
    """Compute already-covered R##### IDs from verify_summary.json (if present)."""
    if not verify_summary_path or not os.path.exists(verify_summary_path):
        return set()
    with open(verify_summary_path, encoding="utf-8") as fh:
        vs = json.load(fh)
    uncovered = set(vs.get("uncovered_ids") or [])
    if uncovered or vs.get("covered_anywhere", 0) > 0:
        return all_ids - uncovered
    return set()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", default=os.path.join(".scratch", "ir", "ledger.sqlite"))
    ap.add_argument("--vault", default=os.path.join(".scratch", "ir", "artefacts", "vault.sqlite"))
    ap.add_argument("--seed", action="append", default=[], help="Initial path or path-substring seed (repeatable)")
    ap.add_argument("--seed-actor", action="append", default=[], help="Initial actor/IP seed (repeatable)")
    ap.add_argument("--seed-session", action="append", default=[], help="Initial session seed (repeatable)")
    ap.add_argument("--exclude-covered", default=None, help="verify_summary.json to omit already-covered R##### IDs")
    ap.add_argument("--scan-vault", action="store_true", help="Also mine script/file paths from vault.sqlite text")
    ap.add_argument("--include-wrappers", action="store_true", help="Search all rows instead of only is_wrapper=0")
    ap.add_argument("--ignore-regex", default=None, help="Regex for paths to never pivot onto")
    ap.add_argument("--max-hops", type=int, default=5, help="Maximum BFS hops (default: 5)")
    ap.add_argument("--out-ids", default=os.path.join(".scratch", "ir", "tables", "wave_ids.json"))
    ap.add_argument("--out-table", default=os.path.join(".scratch", "ir", "tables", "pivots.csv"))
    a = ap.parse_args()

    if not (a.seed or a.seed_actor or a.seed_session or a.scan_vault):
        sys.exit("FAIL: provide at least one --seed, --seed-actor, --seed-session, or --scan-vault")
    if not os.path.exists(a.ledger):
        sys.exit(f"FAIL: ledger not found: {a.ledger}")
    ignore_rx = re.compile(a.ignore_regex, re.I) if a.ignore_regex else None

    conn = sqlite3.connect(a.ledger, timeout=30)
    conn.execute("PRAGMA cache_size=-131072")
    try:
        q = "SELECT id, actor, session, raw_json FROM events ORDER BY rid_num" if a.include_wrappers else \
            "SELECT id, actor, session, raw_json FROM events WHERE is_wrapper = 0 ORDER BY rid_num"
        rows = [(rid, actor or "", sess or "", payload_text(json.loads(rj))) for rid, actor, sess, rj in conn.execute(q)]
    finally:
        conn.close()

    all_ids = {r[0] for r in rows}
    already_covered = load_covered_ids(a.exclude_covered, all_ids)

    known_paths: dict[str, tuple[int, str]] = {p: (0, "seed") for p in a.seed}
    known_actors: dict[str, tuple[int, str]] = {x: (0, "seed") for x in a.seed_actor}
    known_sessions: dict[str, tuple[int, str]] = {x: (0, "seed") for x in a.seed_session}

    if a.scan_vault and os.path.exists(a.vault):
        vconn = sqlite3.connect(a.vault, timeout=30)
        try:
            for name, recs_j, content in vconn.execute(
                "SELECT name, records_json, content FROM artefacts WHERE kind = 'text' AND content IS NOT NULL"
            ):
                rids = json.loads(recs_j)
                src = rids[0] if rids else f"vault:{name}"
                for p in extract_paths(unq(content), ignore_rx):
                    known_paths.setdefault(p, (0, f"vault:{src}"))
        finally:
            vconn.close()

    matched_ids: set[str] = set()
    hit_counts: dict[tuple[str, str], int] = {}

    for hop in range(a.max_hops):
        path_list = list(known_paths)
        base_set = {os.path.basename(p) for p in path_list if len(os.path.basename(p)) >= 5}
        new_paths: dict[str, str] = {}
        step_hits: dict[tuple[str, str], int] = {}

        for rid, actor, sess, hay in rows:
            matched_keys = []
            if actor in known_actors:
                matched_keys.append(("actor", actor))
            if sess in known_sessions:
                matched_keys.append(("session", sess))
            for p in path_list:
                if p in hay:
                    matched_keys.append(("path", p))
            if not matched_keys and base_set:
                for b in base_set:
                    if f"/{b}" in hay:
                        matched_keys.append(("basename", b))
            if not matched_keys:
                continue
            matched_ids.add(rid)
            for mk in matched_keys:
                step_hits[mk] = step_hits.get(mk, 0) + 1
            for cand in extract_paths(hay, ignore_rx):
                if cand not in known_paths and cand not in new_paths:
                    new_paths[cand] = rid

        hit_counts = step_hits
        if not new_paths:
            break
        for p, src_rid in new_paths.items():
            known_paths[p] = (hop + 1, src_rid)

    new_uncovered = sorted(matched_ids - already_covered, key=rid_num)

    os.makedirs(os.path.dirname(os.path.abspath(a.out_table)), exist_ok=True)
    with open(a.out_table, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["hop", "kind", "value", "discovered_from", "hit_count"])
        for val, (hop, src) in sorted(known_paths.items(), key=lambda x: (x[1][0], x[0])):
            w.writerow([hop, "path", val, src, hit_counts.get(("path", val), 0)])
        for val, (hop, src) in sorted(known_actors.items(), key=lambda x: (x[1][0], x[0])):
            w.writerow([hop, "actor", val, src, hit_counts.get(("actor", val), 0)])
        for val, (hop, src) in sorted(known_sessions.items(), key=lambda x: (x[1][0], x[0])):
            w.writerow([hop, "session", val, src, hit_counts.get(("session", val), 0)])

    os.makedirs(os.path.dirname(os.path.abspath(a.out_ids)), exist_ok=True)
    with open(a.out_ids, "w", encoding="utf-8") as fh:
        json.dump({
            "pivots": len(known_paths) + len(known_actors) + len(known_sessions),
            "total_matched": len(matched_ids),
            "already_covered_skipped": len(matched_ids & already_covered),
            "uncovered_ids": new_uncovered,
        }, fh, indent=2)

    print(
        f"pivots={len(known_paths)} paths (+{len(known_actors)} actors, +{len(known_sessions)} sessions)  "
        f"matched={len(matched_ids):,}  new_unexamined={len(new_uncovered):,}  "
        f"-> {a.out_ids} & {a.out_table}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
