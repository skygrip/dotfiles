#!/usr/bin/env python3
"""[Stage 0] Collapse high-volume repeated shapes in ledger.sqlite into kept first/last + byte-size outlier representatives.

Marks folded rows is_wrapper=1 (nothing is deleted) and records stats in tables/noise_manifest.json.

Flags:
  --dry-run          : Preview counts without modifying ledger.sqlite.
  --min-group N      : Only fold groups with >= N rows (default: 10).
  --only-tier TIER   : Restrict folding to rows where r['tier'] == TIER.
  --never-fold-regex : Protect matching payloads from folding.

Usage: python3 ./.scratch/ir/helpers/fold_ledger.py [--dry-run] [--min-group N] [--only-tier TIER]
"""
import argparse
import collections
import json
import os
import re
import sqlite3
import sys
import urllib.parse

NORM_SUBS = (
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<IP>"),
    (re.compile(r"\b[0-9a-fA-F]{16,}\b"), "<HEX>"),
    (re.compile(r"(=)([^&\s]{1,120})"), r"\1<VAL>"),
    (re.compile(r"(?<![A-Za-z0-9])\d{2,}(?![A-Za-z0-9])"), "<N>"),
)
PAYLOAD_FIELDS = ("action", "target", "url", "cmd", "detail", "payload", "decoded")


def unq(s: str, rounds: int = 4) -> str:
    for _ in range(rounds):
        t = urllib.parse.unquote(s or "")
        if t == s:
            break
        s = t
    return s


def payload_text(r: dict) -> str:
    parts = [r[k] if isinstance(r[k], str) else json.dumps(r[k], ensure_ascii=False) for k in PAYLOAD_FIELDS if r.get(k)]
    return unq(" ".join(parts))


def template_of(r: dict) -> str:
    s = payload_text(r)[:300]
    for rx, rep in NORM_SUBS:
        s = rx.sub(rep, s)
    return re.sub(r"\s+", " ", s).strip()


def group_key(r: dict, fields: list[str]) -> tuple:
    vals = []
    for f in fields:
        if f == "template":
            vals.append(template_of(r))
        elif f == "ua":
            vals.append(str(r.get("ua") or "")[:32])
        else:
            vals.append(str(r.get(f) or ""))
    return tuple(vals)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", default=os.path.join(".scratch", "ir", "ledger.sqlite"))
    ap.add_argument("--manifest", default=os.path.join(".scratch", "ir", "tables", "noise_manifest.json"))
    ap.add_argument("--key", default="kind,template,status", help="Comma-separated grouping fields (supports 'template' + any ledger field)")
    ap.add_argument("--min-group", type=int, default=10, help="Only fold groups with >= N rows (default: 10)")
    ap.add_argument("--keep", type=int, default=2, help="Representatives kept per group (1=first, 2=first+last; default: 2)")
    ap.add_argument("--only-tier", default=None, help="Restrict folding to rows where r['tier'] == VALUE")
    ap.add_argument("--never-fold-regex", default=None, help="Never fold rows whose payload matches this regex")
    ap.add_argument("--outlier-ratio", type=float, default=3.0, help="Keep rows with bytes > ratio * group median (default: 3.0)")
    ap.add_argument("--min-outlier-bytes", type=int, default=4096, help="Minimum byte size to treat as size outlier (default: 4096)")
    ap.add_argument("--reason", default="folded_representative", help="excl_reason tag written onto folded rows")
    ap.add_argument("--dry-run", action="store_true", help="Report what would be folded without modifying ledger.sqlite")
    a = ap.parse_args()

    if not os.path.exists(a.ledger):
        sys.exit(f"ledger not found: {a.ledger}")
    key_fields = [k.strip() for k in a.key.split(",") if k.strip()]
    keep_rx = re.compile(a.never_fold_regex, re.I) if a.never_fold_regex else None

    conn = sqlite3.connect(a.ledger, timeout=30)
    try:
        rows = conn.execute("SELECT id, raw_json FROM events WHERE is_wrapper = 0 ORDER BY rid_num").fetchall()
        recs = [json.loads(rj) for _, rj in rows]

        groups: dict[tuple, list[dict]] = collections.defaultdict(list)
        for r in recs:
            if a.only_tier and r.get("tier") != a.only_tier:
                continue
            if keep_rx and keep_rx.search(payload_text(r)):
                continue
            groups[group_key(r, key_fields)].append(r)

        updates, groups_folded, rows_folded, outliers_kept = [], 0, 0, 0
        sample_ids = []
        for g in groups.values():
            if len(g) < a.min_group:
                continue
            sizes = sorted(r.get("bytes") or 0 for r in g)
            med = sizes[len(sizes) // 2]
            keep_ids = {g[0]["id"]}
            if a.keep >= 2 and len(g) > 1:
                keep_ids.add(g[-1]["id"])
            outlier_ids = []
            for r in g:
                b = r.get("bytes") or 0
                if b >= a.min_outlier_bytes and b > a.outlier_ratio * max(1, med):
                    keep_ids.add(r["id"])
                    outlier_ids.append(r["id"])
            fold_rows = [r for r in g if r["id"] not in keep_ids]
            if not fold_rows:
                continue
            groups_folded += 1
            rows_folded += len(fold_rows)
            outliers_kept += len(outlier_ids)
            head = g[0]
            head["fold_count"] = len(g)
            head["fold_bytes_total"] = sum(r.get("bytes") or 0 for r in g)
            head["fold_first_id"], head["fold_last_id"] = g[0]["id"], g[-1]["id"]
            if outlier_ids:
                head["fold_size_outlier_ids"] = outlier_ids[:10]
            updates.append((0, json.dumps(head, ensure_ascii=False), head["id"]))
            for fr in fold_rows:
                fr["is_wrapper"] = True
                fr["excl_reason"] = a.reason
                fr["folded_into"] = head["id"]
                updates.append((1, json.dumps(fr, ensure_ascii=False), fr["id"]))
                if len(sample_ids) < 20:
                    sample_ids.append(fr["id"])

        remaining = len(recs) - rows_folded
        print(f"groups_folded={groups_folded} rows_folded={rows_folded} outliers_preserved={outliers_kept} remaining_sliceable={remaining}/{len(recs)}" + (" [DRY-RUN]" if a.dry_run else ""))
        if a.dry_run or not updates:
            return

        conn.executemany("UPDATE events SET is_wrapper = ?, raw_json = ? WHERE id = ?", updates)
        conn.commit()
    finally:
        conn.close()

    os.makedirs(os.path.dirname(os.path.abspath(a.manifest)), exist_ok=True)
    existing = {}
    if os.path.exists(a.manifest):
        with open(a.manifest, encoding="utf-8") as fh:
            existing = json.load(fh)
    existing.setdefault("rules", {})[a.reason] = {
        "key": key_fields, "min_group": a.min_group, "keep": a.keep,
        "only_tier": a.only_tier, "outlier_ratio": a.outlier_ratio,
        "groups_folded": groups_folded, "rows_folded": rows_folded, "sample_ids": sample_ids,
    }
    with open(a.manifest, "w", encoding="utf-8") as fh:
        json.dump(existing, fh, indent=2)
    print(f"updated {a.ledger} and {a.manifest}")


if __name__ == "__main__":
    main()
