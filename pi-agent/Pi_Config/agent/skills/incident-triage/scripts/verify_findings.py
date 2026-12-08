#!/usr/bin/env python3
"""Deterministic citation verifier (4-way quote classifier) & range-aware coverage auditor.

Labels quotes near R##### IDs as REQUEST_VERIFIED, RAW_VERIFIED, ATTRIB_MISMATCH, or
OUTPUT_SIDE, and writes ./.scratch/ir/verify/verify_summary.json and COVERAGE.md.
"""
import argparse
import bisect
import collections
import json
import os
import re
import sys

from _common import (
    COMPRESSED_EXTS,
    DEFAULT_LEDGER,
    REC_RE,
    expand_ids,
    fetch_ledger_by_ids,
    is_wrapper,
    jloads,
    load_ledger,
    open_ledger_db,
    open_text_auto,
    record_text,
    resolve_root,
    rid_num,
    unq,
)

QUOTED_RE = re.compile(r"[`\"']([^`\"'\n]{10,240})[`\"']")
ISO_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:z|[+-]\d{2}:?\d{2})?$")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", unq(s or "")).strip().lower()


def load_raw_map(root: str, led: dict, needed_ids: set[str] | None = None) -> dict:
    """Load normalized raw text keyed by record ID in O(file_lines) with O(1) per-line lookup."""
    by_file = collections.defaultdict(lambda: collections.defaultdict(list))
    raw = {}
    items = ((rid, led[rid]) for rid in needed_ids if rid in led) if needed_ids is not None else led.items()
    for rid, r in items:
        log = r.get("log")
        if not log:
            continue
        p = log if os.path.isabs(log) else os.path.normpath(os.path.join(root, log))
        if isinstance(r.get("offset"), int) and r["offset"] >= 0 and not p.lower().endswith(COMPRESSED_EXTS):
            try:
                with open(p, "rb") as fh:
                    fh.seek(r["offset"])
                    raw[rid] = norm(fh.readline().decode("utf-8", errors="replace"))
                    continue
            except OSError:
                continue
        ln = r.get("ln")
        if isinstance(ln, int) and ln > 0:
            ln_end = r.get("ln_end") if isinstance(r.get("ln_end"), int) and r["ln_end"] >= ln else ln
            ln_map = by_file[p]
            for line_no in range(ln, min(ln_end, ln + 500) + 1):
                ln_map[line_no].append(rid)
        elif ln is None:
            try:
                with open_text_auto(p) as fh:
                    raw[rid] = norm(fh.read(200_000))
            except OSError:
                pass
    for p, ln_map in by_file.items():
        if not ln_map:
            continue
        mx = max(ln_map)
        buf = collections.defaultdict(list)
        try:
            with open_text_auto(p) as fh:
                for i, line in enumerate(fh, 1):
                    rids = ln_map.get(i)
                    if rids:
                        s = line.rstrip("\r\n")
                        for rid in rids:
                            buf[rid].append(s)
                    if i >= mx:
                        break
            for rid, lines in buf.items():
                raw[rid] = norm(" ".join(lines))
        except OSError:
            pass
    return raw


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", default=DEFAULT_LEDGER)
    ap.add_argument("--manifest", default=os.path.join(".scratch", "ir", "chunks", "manifest.json"))
    ap.add_argument("--findings", default=os.path.join(".scratch", "ir", "findings"))
    ap.add_argument("--out", default=os.path.join(".scratch", "ir", "verify"))
    ap.add_argument("--wrapper-field", default="is_wrapper", help="Boolean dedup/wrapper field name to exclude (default: is_wrapper)")
    a = ap.parse_args()

    if not os.path.isdir(a.findings):
        sys.exit(f"findings dir not found: {a.findings}")

    os.makedirs(a.out, exist_ok=True)
    files = sorted(f for f in os.listdir(a.findings) if f.endswith(".md"))
    file_texts, cited_needed = {}, set()
    for fn in files:
        with open(os.path.join(a.findings, fn), encoding="utf-8", errors="replace") as fh:
            txt = fh.read()
        file_texts[fn] = txt
        cited_needed.update(f"R{m.group(1)}" for m in REC_RE.finditer(txt))

    # Fast path on ledger.sqlite: load only IDs/wrapper metadata + cited records unless global_find needs full blob
    if a.wrapper_field == "is_wrapper":
        conn = open_ledger_db(a.ledger)
        try:
            id_rows = conn.execute("SELECT id, rid_num, is_wrapper FROM events ORDER BY rid_num").fetchall()
        finally:
            conn.close()
        valid = {r[0] for r in id_rows}
        wrappers = {r[0] for r in id_rows if r[2]}
        num_to_id = {r[1]: r[0] for r in id_rows}
        led_cited = fetch_ledger_by_ids(a.ledger, list(cited_needed & valid))
        req_norm = {rid: norm(record_text(r, " \x1f ")) for rid, r in led_cited.items()}
        raw_map = load_raw_map(resolve_root(a.ledger), led_cited, needed_ids=set(led_cited))
        led_full = None
    else:
        recs, _ = load_ledger(a.ledger)
        led_full = {r["id"]: r for r in recs}
        wrappers = {r["id"] for r in recs if is_wrapper(r, a.wrapper_field)}
        valid = set(led_full)
        num_to_id = {rid_num(i): i for i in valid}
        req_norm = {rid: norm(record_text(r, " \x1f ")) for rid, r in led_full.items()}
        raw_map = load_raw_map(resolve_root(a.ledger), led_full, needed_ids=cited_needed & valid)

    # Build one \x1e-delimited corpus blob lazily + memoize global_find for O(log N) attribution checks
    blob_state = {"ready": False, "ids": [], "offsets": [], "blob": "", "memo": {}}

    def global_find(q: str) -> list[str]:
        memo = blob_state["memo"]
        if q in memo:
            return memo[q]
        if not blob_state["ready"]:
            if led_full is None:
                all_recs, _ = load_ledger(a.ledger)
                all_norm = {r["id"]: norm(record_text(r, " \x1f ")) for r in all_recs}
                ids_sorted = [r["id"] for r in all_recs]
            else:
                all_norm = req_norm
                ids_sorted = sorted(led_full, key=rid_num)
            offsets, pos = [], 0
            for i in ids_sorted:
                pos += len(all_norm[i]) + 1
                offsets.append(pos)
            blob_state["ids"] = ids_sorted
            blob_state["offsets"] = offsets
            blob_state["blob"] = "\x1e".join(all_norm[i] for i in ids_sorted)
            blob_state["ready"] = True
        b, offsets, ids_sorted = blob_state["blob"], blob_state["offsets"], blob_state["ids"]
        i, hits = b.find(q), []
        while i >= 0 and len(hits) < 4:
            k = bisect.bisect_right(offsets, i)
            if k < len(ids_sorted):
                hits.append(ids_sorted[k])
            i = b.find(q, i + 1)
        memo[q] = hits
        return hits

    per_file, explicit_by_file, covered_by_file, tally, mismatches, outputs = {}, {}, {}, collections.Counter(), [], []

    for fn in files:
        text = file_texts[fn]
        explicit, covered = expand_ids(text, num_to_id)
        explicit_by_file[fn] = explicit & valid
        covered_by_file[fn] = covered
        rec = {"REQUEST_VERIFIED": 0, "RAW_VERIFIED": 0, "ATTRIB_MISMATCH": 0, "OUTPUT_SIDE": 0}
        for m in QUOTED_RE.finditer(text):
            near = [f"R{x.group(1)}" for x in REC_RE.finditer(text[max(0, m.start() - 200) : m.end() + 200])]
            q = norm(m.group(1))
            if not near or len(q) < 10 or ISO_TS_RE.match(q):
                continue
            if any(q in req_norm.get(rid, "") for rid in near):
                rec["REQUEST_VERIFIED"] += 1
            elif any(q in raw_map.get(rid, "") for rid in near):
                rec["RAW_VERIFIED"] += 1
            else:
                g = global_find(q)
                if g:
                    rec["ATTRIB_MISMATCH"] += 1
                    if len(mismatches) < 40:
                        mismatches.append({"file": fn, "cited": near[:3], "actual": g[:3], "quote": m.group(1)[:110]})
                else:
                    rec["OUTPUT_SIDE"] += 1
                    if len(outputs) < 20:
                        outputs.append({"file": fn, "cited": near[:3], "quote": m.group(1)[:110]})
        rec["explicit_count"] = len(explicit_by_file[fn])
        rec["range_only_count"] = len(covered - explicit_by_file[fn])
        rec["unknown_ids"] = sorted(i for i in explicit if i not in valid)
        per_file[fn] = rec
        tally.update({k: v for k, v in rec.items() if k in ("REQUEST_VERIFIED", "RAW_VERIFIED", "ATTRIB_MISMATCH", "OUTPUT_SIDE")})

    real = valid - wrappers
    all_explicit = (set().union(*explicit_by_file.values()) if explicit_by_file else set()) & real
    all_cov = (set().union(*covered_by_file.values()) if covered_by_file else set()) & real
    range_only = all_cov - all_explicit
    uncovered = sorted(real - all_cov, key=rid_num)
    lines = [
        "# Coverage & Citation Verification\n",
        f"- Ledger: `{len(valid)}` (wrappers excluded: `{len(wrappers)}`, real: `{len(real)}`)",
        f"- Covered: `{len(all_cov)}` (explicit: `{len(all_explicit)}`, range-only: `{len(range_only)}`) | Uncovered: `{len(uncovered)}` | Quotes: `{dict(tally)}`\n",
    ]
    if os.path.exists(a.manifest):
        with open(a.manifest, encoding="utf-8") as fh:
            idx = json.load(fh)
        mdir = os.path.dirname(os.path.abspath(a.manifest))
        real_sorted = sorted(((rid_num(r), r) for r in real))
        real_nums = [x[0] for x in real_sorted]
        real_ids = [x[1] for x in real_sorted]
        lines += ["| Chunk | File | Records | Own Explicit | Own Range-Only | Own Uncovered | Global Uncovered |", "| :--- | :--- | ---: | ---: | ---: | ---: | ---: |"]
        for c in (idx["chunks"] if isinstance(idx, dict) else idx):
            cid = c["id"]
            lane = next((x for x in (f"chunk_{cid}.md", f"{cid}.md", f"map-{cid}.md") if x in covered_by_file), f"chunk_{cid}.md")
            cpath = os.path.join(mdir, c.get("file", "")) if c.get("file") else ""
            if cpath and os.path.exists(cpath):
                with open(cpath, encoding="utf-8", errors="replace") as cfh:
                    sids = {jloads(l)["id"] for l in cfh if l.strip()} & real
            else:
                lo_n, hi_n = rid_num(c["first_id"]), rid_num(c["last_id"])
                i0 = bisect.bisect_left(real_nums, lo_n)
                i1 = bisect.bisect_right(real_nums, hi_n)
                sids = set(real_ids[i0:i1])
            own_exp = explicit_by_file.get(lane, set())
            own_cov = covered_by_file.get(lane, set())
            lines.append(f"| `{cid}` | `{lane}` | {len(sids)} | {len(sids & own_exp)} | {len((sids & own_cov) - own_exp)} | {len(sids - own_cov)} | {len(sids - all_cov)} |")
    if mismatches:
        lines += ["\n## ATTRIB_MISMATCH Examples"] + [f"- `{e['file']}` cited `{e['cited']}` -> `{e['actual']}`: `{e['quote']}`" for e in mismatches[:25]]

    with open(os.path.join(a.out, "verify_summary.json"), "w", encoding="utf-8") as fh:
        json.dump({
            "per_file": per_file, "totals": dict(tally), "real_records": len(real),
            "covered_anywhere": len(all_cov), "explicit_anywhere": len(all_explicit),
            "range_only_anywhere": len(range_only), "uncovered_ids": uncovered,
        }, fh, indent=2)
    with open(os.path.join(a.out, "COVERAGE.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"files={len(files)} real={len(real)} covered={len(all_cov)} (explicit={len(all_explicit)} range_only={len(range_only)}) uncovered={len(uncovered)} quotes={dict(tally)}")


if __name__ == "__main__":
    main()
