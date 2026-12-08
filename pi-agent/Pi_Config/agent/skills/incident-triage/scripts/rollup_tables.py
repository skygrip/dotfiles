#!/usr/bin/env python3
"""Generic deterministic evidence tables and rollup.json.

Computes reproducible counts, bulk responses, plaintext + decoded target inventories
(from ledger `decoded` fields and vaulted text artefacts in vault.sqlite), artefact
summaries, and optional case-specific `--pattern NAME=REGEX` CSVs.
"""
import argparse
import collections
import csv
import json
import os
import re

from _common import DEFAULT_LEDGER, DEFAULT_VAULT, PAYLOAD_FIELDS, load_ledger, load_vault_meta, load_vault_texts, unq

PLAIN_FIELDS = tuple(k for k in PAYLOAD_FIELDS if k != "decoded")
IP_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
DEFAULT_FQDN_RE = re.compile(
    r"\b(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:com|net|org|edu|gov|io|ai|co|au|uk|local|internal|corp|lan)(?:\.[a-z]{2})?\b",
    re.I,
)
HOST_PORT_RE = re.compile(r"\b((?:\d{1,3}\.){3}\d{1,3}|[a-z0-9.-]+\.[a-z]{2,})(?::|\s+(?:-p|port)\s+)(\d{1,5})\b", re.I)


def day_of(ts: str) -> str:
    m = re.match(r"(\d{4}-\d{2}-\d{2}|\d{2}/[A-Za-z]{3}/\d{4})", ts or "")
    return m.group(1) if m else (ts[:10] if ts else "unknown")


def plain_text(r: dict) -> str:
    parts = []
    for k in PLAIN_FIELDS:
        v = r.get(k)
        if v:
            parts.append(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
    return " ".join(parts)


def touch(tgt: dict, kind: str, val: str, ts: str, rid: str, decoded: bool):
    e = tgt.setdefault((kind, val), {"n": 0, "dec": 0, "first": ts, "last": ts, "ports": set(), "rids": []})
    e["dec" if decoded else "n"] += 1
    if ts:
        e["first"] = min(e["first"], ts) if e["first"] else ts
        e["last"] = max(e["last"], ts) if e["last"] else ts
    if rid and len(e["rids"]) < 8 and rid not in e["rids"]:
        e["rids"].append(rid)


def attach_ports(tgt: dict, text: str):
    for m in HOST_PORT_RE.finditer(text):
        host, port = m.group(1).lower(), m.group(2)
        if 1 <= int(port) <= 65535:
            for tk in ("ip", "host"):
                if (tk, host) in tgt:
                    tgt[(tk, host)]["ports"].add(port)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", default=DEFAULT_LEDGER)
    ap.add_argument("--vault", default=DEFAULT_VAULT)
    ap.add_argument("--out", default=os.path.join(".scratch", "ir", "tables"))
    ap.add_argument("--rollup", default=os.path.join(".scratch", "ir", "rollup.json"))
    ap.add_argument("--domain-regex", default=None)
    ap.add_argument("--bulk-threshold", type=int, default=20000)
    ap.add_argument("--pattern", action="append", default=[], help="Case-specific table: NAME=REGEX (repeatable)")
    ap.add_argument("--wrapper-field", default="is_wrapper", help="Boolean dedup/wrapper field name to exclude (default: is_wrapper)")
    a = ap.parse_args()

    recs, wrappers = load_ledger(a.ledger, exclude_wrappers=True, wrapper_field=a.wrapper_field)
    by_id = {r["id"]: r for r in recs}
    fqdn_re = re.compile(a.domain_regex, re.I) if a.domain_regex else DEFAULT_FQDN_RE
    patterns = [(p.split("=", 1)[0], re.compile(p.split("=", 1)[1], re.I)) for p in a.pattern if "=" in p]
    os.makedirs(a.out, exist_ok=True)

    by_kind, bytes_kind, by_actor = collections.Counter(), collections.Counter(), collections.Counter()
    by_day = collections.defaultdict(collections.Counter)
    tgt, pat_hits, decoded_sources = {}, {name: [] for name, _ in patterns}, 0

    for r in recs:
        k, b, ts, rid = r.get("kind") or "unknown", r.get("bytes") or 0, r.get("ts", ""), r["id"]
        by_kind[k] += 1; bytes_kind[k] += b; by_day[day_of(ts)][k] += 1
        if r.get("actor"):
            by_actor[r["actor"]] += 1
        hay = unq(plain_text(r))
        for ip in IP_RE.findall(hay):
            touch(tgt, "ip", ip, ts, rid, False)
        for h in fqdn_re.findall(hay):
            touch(tgt, "host", h.lower(), ts, rid, False)
        dec = r.get("decoded")
        dec_s = unq(dec if isinstance(dec, str) else json.dumps(dec, ensure_ascii=False)) if dec else ""
        if dec_s:
            decoded_sources += 1
            for ip in IP_RE.findall(dec_s):
                touch(tgt, "ip", ip, ts, rid, True)
            for h in fqdn_re.findall(dec_s):
                touch(tgt, "host", h.lower(), ts, rid, True)
        full = hay + ("\n" + dec_s if dec_s else "")
        attach_ports(tgt, full)
        for name, rx in patterns:
            hm = rx.search(full)
            if hm:
                src = dec_s if (dec_s and hm.start() > len(hay)) else hay
                pat_hits[name].append([rid, ts, k, b, hm.group(0), src.replace("\n", " ")[:180]])

    # Also extract decoded IOCs from vaulted text artefacts (vault.sqlite)
    vault_texts = load_vault_texts(a.vault)
    for vt in vault_texts:
        decoded_sources += 1
        rids = vt["records"] or [f"vault:{vt['sha256'][:12]}"]
        first_rec = by_id.get(rids[0], {})
        ts = first_rec.get("ts", "")
        txt = unq(vt["text"])
        for ip in IP_RE.findall(txt):
            touch(tgt, "ip", ip, ts, rids[0], True)
        for h in fqdn_re.findall(txt):
            touch(tgt, "host", h.lower(), ts, rids[0], True)
        attach_ports(tgt, txt)

    big = sorted((r for r in recs if (r.get("bytes") or 0) >= a.bulk_threshold), key=lambda x: -(x.get("bytes") or 0))
    with open(os.path.join(a.out, "bulk_pulls.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["rid", "ts", "kind", "status", "bytes", "preview"])
        w.writerows([r["id"], r.get("ts"), r.get("kind"), r.get("status"), r.get("bytes"), unq(plain_text(r))[:160]] for r in big)

    with open(os.path.join(a.out, "targets.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["type", "target", "plaintext", "decoded", "encoded_only", "ports", "first", "last", "rids"])
        for (tk, v), e in sorted(tgt.items(), key=lambda x: (-x[1]["dec"], -x[1]["n"])):
            w.writerow([tk, v, e["n"], e["dec"], "YES" if (e["n"] == 0 and e["dec"]) else "", "|".join(sorted(e["ports"])[:12]), e["first"], e["last"], ",".join(e["rids"])])

    for name, rows in pat_hits.items():
        with open(os.path.join(a.out, f"{name}.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh); w.writerow(["rid", "ts", "kind", "bytes", "match", "preview"])
            w.writerows(sorted(rows, key=lambda x: -x[3]))

    artefacts = load_vault_meta(a.vault)
    encoded_only = sorted(v for (_, v), e in tgt.items() if e["n"] == 0 and e["dec"])
    rollup = {
        "records_analysed": len(recs), "wrappers_excluded": wrappers,
        "time_bounds": [recs[0].get("ts") if recs else None, recs[-1].get("ts") if recs else None],
        "sessions_count": len({r["session"] for r in recs if r.get("session")}),
        "by_kind": dict(by_kind), "bytes_by_kind": dict(bytes_kind),
        "by_day": {d: dict(c) for d, c in sorted(by_day.items())},
        "top_actors": by_actor.most_common(25),
        "distinct_ips": sum(1 for tk, _ in tgt if tk == "ip"),
        "distinct_hosts": sum(1 for tk, _ in tgt if tk == "host"),
        "decoded_sources": decoded_sources,
        "encoded_only_targets": encoded_only,
        "counts": {"bulk_pulls": len(big), "artefacts": len(artefacts), **{k: len(v) for k, v in pat_hits.items()}},
    }
    with open(a.rollup, "w", encoding="utf-8") as fh:
        json.dump(rollup, fh, indent=2)
    print(f"analysed={len(recs)} wrappers={wrappers} ips={rollup['distinct_ips']} hosts={rollup['distinct_hosts']} decoded_sources={decoded_sources} encoded_only={len(encoded_only)} bulk={len(big)} artefacts={len(artefacts)}")
    if decoded_sources == 0:
        print("note: 0 decoded fields or vaulted text artefacts scanned — targets.csv is plaintext-only")


if __name__ == "__main__":
    main()
