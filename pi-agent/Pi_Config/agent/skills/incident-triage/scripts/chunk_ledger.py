#!/usr/bin/env python3
"""Deterministic Stage 0 ledger slicer, RUNxxx sweep detector, and high-signal tagger.

Packs non-wrapper records into session-preserving byte-capped slices (~3 bytes/token,
zero overlap, zero missing), detects consecutive template sweeps + modal outliers,
attributes pre-reassembled artefacts, and supports `--uncited-from` gap slicing.
"""
import argparse
import collections
import json
import os
import re
import statistics
import sys

from _common import DEFAULT_LEDGER, DEFAULT_VAULT, load_ledger, load_vault_meta, record_text, rid_num, unq

BYTES_PER_TOKEN = 3.0  # URL-encoded/dense log text tokenizes ~1 token per 3 bytes
NORM_SUBS = (
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<IP>"),
    (re.compile(r"\b[0-9a-fA-F]{16,}\b"), "<HEX>"),
    (re.compile(r"(=)([^&\s]{1,120})"), r"\1<VAL>"),
    (re.compile(r"(?<![A-Za-z0-9])\d{2,}(?![A-Za-z0-9])"), "<N>"),
)


OMIT_IN_CHUNK = {"log", "ln", "ln_end", "offset", "is_wrapper"}


def compact(r: dict, sigs: list | None = None) -> dict:
    out = {k: v for k, v in r.items() if k not in OMIT_IN_CHUNK and v is not None}
    if r.get("ua") and len(str(r["ua"])) > 256:
        out["ua"] = str(r["ua"])[:253] + "..."
    if sigs:
        out["high_signal"] = sigs
    return out


def template_of(r: dict) -> str:
    s = unq(record_text(r, " "))[:300]
    for rx, rep in NORM_SUBS:
        s = rx.sub(rep, s)
    return re.sub(r"\s+", " ", s).strip()


def detect_runs(recs: list[dict], min_run: int, run_prefix: str = "") -> tuple[list[dict], set[str]]:
    """Collapse consecutive identical templates into RUNxxx sweeps and flag rare (<20%) status/size outliers."""
    runs, outliers_all, i, n = [], set(), 0, len(recs)
    while i < n:
        k, tmpl, j = recs[i].get("kind") or "", template_of(recs[i]), i + 1
        while j < n and (recs[j].get("kind") or "") == k and template_of(recs[j]) == tmpl:
            j += 1
        if (j - i) >= min_run and tmpl:
            seg = recs[i:j]
            st_c = collections.Counter(r.get("status") for r in seg)
            sz_c = collections.Counter(r.get("bytes") for r in seg)
            m_st, m_sz = st_c.most_common(1)[0][0], sz_c.most_common(1)[0][0]
            outs = [r["id"] for r in seg if r.get("status") != m_st or (m_sz is not None and r.get("bytes") != m_sz)]
            outs = outs if len(outs) <= max(3, int((j - i) * 0.20)) else []
            outliers_all.update(outs)
            runs.append({
                "run_id": f"{run_prefix}RUN{len(runs) + 1:03d}", "kind": k, "count": j - i,
                "first_id": seg[0]["id"], "last_id": seg[-1]["id"],
                "first_ts": seg[0].get("ts"), "last_ts": seg[-1].get("ts"),
                "template": tmpl[:200], "status_counts": {str(a): b for a, b in st_c.items()},
                "unique_byte_sizes": len(sz_c), "outlier_ids": outs[:20],
            })
        i = j
    return runs, outliers_all


def pack(recs: list[dict], sig_map: dict, limit: int, max_recs: int):
    """Greedy byte packer that cuts at the latest session boundary once >=65% full."""
    chunks, cur, cursz, bidx = [], [], 0, None
    min_cut = int(0.65 * limit)
    for r in recs:
        line = json.dumps(compact(r, sig_map.get(r["id"])), ensure_ascii=False)
        lsz = len(line.encode("utf-8")) + 1
        if cur and cur[-1][0].get("session") != r.get("session") and cursz >= min_cut:
            bidx = len(cur)
        if cur and (cursz + lsz > limit or len(cur) >= max_recs):
            if bidx is not None:
                chunks.append(cur[:bidx])
                cur = cur[bidx:]
                cursz = sum(len(x[1].encode("utf-8")) + 1 for x in cur)
            if cur and (cursz + lsz > limit or len(cur) >= max_recs):
                chunks.append(cur); cur, cursz = [], 0
            bidx = None
        cur.append((r, line)); cursz += lsz
    if cur:
        chunks.append(cur)
    return chunks


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", default=DEFAULT_LEDGER)
    ap.add_argument("--vault", default=DEFAULT_VAULT)
    ap.add_argument("--out", default=os.path.join(".scratch", "ir", "chunks"))
    ap.add_argument("--target-tokens", type=int, default=25000)
    ap.add_argument("--max-records", type=int, default=400)
    ap.add_argument("--min-run", type=int, default=5)
    ap.add_argument("--bulk-threshold", type=int, default=20000)
    ap.add_argument("--signal-regex", action="append", default=[], help="Extra case-specific high-signal regex (NAME=REGEX)")
    ap.add_argument("--uncited-from", default=None, help="verify_summary.json for follow-up gap slicing")
    ap.add_argument("--wrapper-field", default="is_wrapper", help="Boolean dedup/wrapper field name to exclude (default: is_wrapper)")
    ap.add_argument("--tier-field", default=None, help="Optional record field (e.g. 'tier') to slice into separate prefixed tiers in one unified manifest")
    ap.add_argument("--tier-cap", action="append", default=[], help="Per-tier --max-records override: TIER=N (repeatable)")
    ap.add_argument("--prefix", default="c")
    a = ap.parse_args()

    recs, wrappers = load_ledger(a.ledger, exclude_wrappers=True, wrapper_field=a.wrapper_field)
    if a.uncited_from:
        with open(a.uncited_from, encoding="utf-8") as fh:
            vs = json.load(fh)
        want = set(vs.get("uncovered_ids") or vs.get("uncovered_sample") or [])
        recs = [r for r in recs if r["id"] in want]
    if not recs:
        sys.exit("no sliceable records")

    extra_sigs = [(s.split("=", 1)[0], re.compile(s.split("=", 1)[1], re.I)) for s in a.signal_regex if "=" in s]
    tier_caps = {s.split("=", 1)[0]: int(s.split("=", 1)[1]) for s in a.tier_cap if "=" in s}
    artefacts = load_vault_meta(a.vault)
    limit = int(a.target_tokens * BYTES_PER_TOKEN * 0.95)
    os.makedirs(a.out, exist_ok=True)

    # Partition into one or more tiers while keeping a single unified manifest.json + runs.json
    if a.tier_field:
        by_t: dict[str, list[dict]] = collections.defaultdict(list)
        for r in recs:
            by_t[str(r.get(a.tier_field) or "default")].append(r)
        prio = {"critical": 0, "high": 1, "attacker": 1, "anomaly": 2, "medium": 2, "ordinary": 3, "low": 3, "default": 4}
        tier_groups = [(t, by_t[t]) for t in sorted(by_t, key=lambda x: (prio.get(x.lower(), 2), x))]
    else:
        tier_groups = [(None, recs)]

    all_runs, meta, all_rec_sizes, total_high_sig = [], [], [], 0
    for tname, trecs in tier_groups:
        slug = re.sub(r"[^A-Za-z0-9]+", "", tname or "").lower()[:8]
        r_pref = f"{slug.upper()}-" if tname else ""
        runs, outliers = detect_runs(trecs, a.min_run, run_prefix=r_pref)
        sig_map = {}
        for r in trecs:
            tags = []
            if r["id"] in outliers:
                tags.append("run_outlier")
            if (r.get("bytes") or 0) >= a.bulk_threshold:
                tags.append(f"bulk_bytes:{r['bytes']}")
            hay = unq(record_text(r, " "))
            for name, rx in extra_sigs:
                if rx.search(hay):
                    tags.append(name)
            if tags:
                sig_map[r["id"]] = tags
        total_high_sig += len(sig_map)
        cap = tier_caps.get(tname, a.max_records) if tname else a.max_records
        packed = pack(trecs, sig_map, limit, cap)
        assert sum(len(s) for s in packed) == len(trecs), "chunk invariant violated"
        all_rec_sizes.extend(len(line.encode("utf-8")) for seg in packed for _, line in seg)
        width = max(2, len(str(len(packed))))
        c_pref = f"{a.prefix}_{slug}" if tname else a.prefix
        for idx, seg in enumerate(packed, 1):
            cid = f"{c_pref}{idx:0{width}d}"
            fname = f"chunk_{cid}.jsonl"
            text = "\n".join(line for _, line in seg) + "\n"
            with open(os.path.join(a.out, fname), "w", encoding="utf-8") as fh:
                fh.write(text)
            srecs = [r for r, _ in seg]
            lo, hi = srecs[0]["id"], srecs[-1]["id"]
            lo_n, hi_n = rid_num(lo), rid_num(hi)
            sids = {r["id"] for r in srecs}
            arts = sorted(
                [{"name": m["name"], "sha256": m["sha256"], "kind": m["kind"], "bytes": m["bytes"]}
                 for m in artefacts if any(rid in sids for rid in (m.get("records") or []))],
                key=lambda x: -x["bytes"],
            )[:12]
            entry = {
                "id": cid, "file": fname, "first_id": lo, "last_id": hi,
                "first_ts": srecs[0].get("ts"), "last_ts": srecs[-1].get("ts"),
                "record_count": len(srecs), "bytes": len(text.encode("utf-8")),
                "est_tokens": int(len(text.encode("utf-8")) / BYTES_PER_TOKEN),
                "sessions": sorted({str(r["session"]) for r in srecs if r.get("session")}),
                "high_signal_ids": [r["id"] for r in srecs if r["id"] in sig_map],
                "run_ids": [rn["run_id"] for rn in runs if not (rid_num(rn["last_id"]) < lo_n or rid_num(rn["first_id"]) > hi_n)],
                "top_artefacts": arts,
            }
            if tname:
                entry["tier"] = tname
            meta.append(entry)
        for rn in runs:
            if tname:
                rn["tier"] = tname
            all_runs.append(rn)

    assert sum(c["record_count"] for c in meta) == len(recs), "global chunk invariant violated"
    median_rec_bytes = int(statistics.median(all_rec_sizes)) if all_rec_sizes else 0

    with open(os.path.join(a.out, "runs.json"), "w", encoding="utf-8") as fh:
        json.dump(all_runs, fh, indent=2)
    with open(os.path.join(a.out, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump({
            "ledger": a.ledger, "total_records": len(recs), "wrappers_excluded": wrappers,
            "chunk_count": len(meta), "byte_limit": limit, "runs_detected": len(all_runs),
            "single_session_chunks": sum(1 for c in meta if len(c["sessions"]) == 1),
            "median_record_bytes": median_rec_bytes,
            "high_signal_total": total_high_sig, "chunks": meta,
        }, fh, indent=2)
    print(f"chunked {len(recs)} records (wrappers={wrappers}) -> {len(meta)} slices (limit={limit}B, median_rec={median_rec_bytes}B, runs={len(all_runs)}, high_signal={total_high_sig})")


if __name__ == "__main__":
    main()
