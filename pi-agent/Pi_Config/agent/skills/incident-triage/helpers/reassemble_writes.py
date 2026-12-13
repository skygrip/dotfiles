#!/usr/bin/env python3
"""Reassemble split/chunked base64 or hex writes referencing <target_path> in numeric R##### order.

Handles encode-then-split (+ optional gzip/zlib) and split-then-encode patterns.

Flags:
  <target_path> : Filename or path substring referenced by the chunked writes.
  --to-vault    : Store reassembled raw bytes in vault.sqlite via ir.py vault put.
  --name LABEL  : Vault artefact label (default: basename of target_path).

Usage: python3 ./.scratch/ir/helpers/reassemble_writes.py <target_path> [--to-vault --name LABEL]
"""
import argparse
import base64
import binascii
import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.parse
import zlib

B64_CHUNK_RE = re.compile(r"['\"]([A-Za-z0-9+/=_-]{16,})['\"]")
B64_TOK_RE = re.compile(r"[A-Za-z0-9+/_-]{24,}={0,2}")
HEX_TOK_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}){24,}\b")


def unq(s: str, rounds: int = 4) -> str:
    for _ in range(rounds):
        t = urllib.parse.unquote(s or "")
        if t == s:
            break
        s = t
    return s


def decode_chunks_in_line(text: str) -> list[bytes]:
    out = []
    for tok in B64_TOK_RE.findall(text) + HEX_TOK_RE.findall(text):
        for fn in (lambda t: base64.b64decode(t.replace("-", "+").replace("_", "/") + "=" * (-len(t) % 4), validate=False), binascii.unhexlify):
            try:
                raw = fn(tok)
                if raw:
                    try:
                        raw = zlib.decompress(raw, 47)
                    except zlib.error:
                        pass
                    if sum(32 <= c < 127 or c in (9, 10, 13) for c in raw) / len(raw) > 0.80:
                        out.append(raw)
                        break
            except Exception:
                continue
    return out


def rid_num(rid: str) -> int:
    m = re.search(r"(\d+)$", rid or "")
    return int(m.group(1)) if m else -1


def iter_rows(ledger: str):
    conn = sqlite3.connect(ledger, timeout=30)
    try:
        for (rj,) in conn.execute("SELECT raw_json FROM events ORDER BY rid_num"):
            yield json.loads(rj)
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("target_path", help="Filename or path substring referenced by chunked write records")
    ap.add_argument("--ledger", default=os.path.join(".scratch", "ir", "ledger.sqlite"))
    ap.add_argument("--vault", default=os.path.join(".scratch", "ir", "artefacts", "vault.sqlite"))
    ap.add_argument("--name", default=None, help="Vault artefact label (default: basename of target_path)")
    ap.add_argument("--to-vault", action="store_true", help="Store reassembled raw bytes in vault.sqlite via ir.py vault put")
    a = ap.parse_args()

    raw_b64_parts, decoded_parts = [], []
    for r in iter_rows(a.ledger):
        hay = unq(" ".join(str(r.get(k) or "") for k in ("url", "cmd", "action", "target", "detail", "payload")))
        if a.target_path not in hay:
            continue
        for tok in B64_CHUNK_RE.findall(hay):
            raw_b64_parts.append((r["id"], tok))
        for data in decode_chunks_in_line(hay):
            decoded_parts.append((r["id"], data))

    joined, rids = b"", []
    # 1. Try encode-then-split (join raw base64 chunks first, then decode + optional gzip/zlib)
    if raw_b64_parts:
        raw_b64_parts.sort(key=lambda p: rid_num(p[0]))
        b64_joined = "".join(p[1] for p in raw_b64_parts).strip()
        try:
            raw = base64.b64decode(b64_joined + "=" * (-len(b64_joined) % 4))
            try:
                raw = zlib.decompress(raw, 47)
            except zlib.error:
                pass
            if raw:
                joined = raw
                rids = sorted({p[0] for p in raw_b64_parts}, key=rid_num)
        except Exception:
            pass
    # 2. Fallback: split-then-encode (each chunk decoded individually)
    if not joined and decoded_parts:
        decoded_parts.sort(key=lambda p: rid_num(p[0]))
        joined = b"".join(p[1] for p in decoded_parts)
        rids = sorted({p[0] for p in decoded_parts}, key=rid_num)

    if not joined:
        sys.exit(f"no decodable chunks mentioning {a.target_path!r}")
    label = a.name or os.path.basename(a.target_path.rstrip("/\\")) or "reassembled"
    print(f"reassembled {label}: {len(rids)} records, {len(joined)}B, records={rids[:6]}")

    ir_py = os.path.join(".scratch", "ir", "tools", "ir.py")
    if a.to_vault and os.path.exists(ir_py):
        subprocess.run([sys.executable, ir_py, "--vault", a.vault, "vault", "put", "--name", label, "--rec", *rids], input=joined, check=True)
    else:
        print(joined.decode("utf-8", "replace")[:8000])


if __name__ == "__main__":
    main()
