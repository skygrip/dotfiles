#!/usr/bin/env python3
"""Decode base64, URL-safe base64, PowerShell UTF-16LE base64, hex, and gzip/zlib payloads from R##### records.

Flags:
  R##### ...  : Record IDs to decode (or pass --all).
  --all       : Sweep all non-wrapper records in ledger.sqlite.
  --to-vault  : Store decoded text blobs directly in vault.sqlite.

Usage: python3 ./.scratch/ir/helpers/decode_blobs.py [R##### ... | --all] [--to-vault]
"""
import argparse
import base64
import binascii
import hashlib
import json
import os
import re
import sqlite3
import sys
import urllib.parse
import zlib

B64_RE = re.compile(r"[A-Za-z0-9+/_-]{24,}={0,2}")
HEX_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}){24,}\b")
PURE_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")
STRUCT_RE = re.compile(rb"[\s/:;=.,|&<>(){}\[\]\"'-]")


def printable_ratio(b: bytes) -> float:
    return (sum(32 <= c < 127 or c in (9, 10, 13) for c in b) / len(b)) if b else 0.0


def unq(s: str, rounds: int = 4) -> str:
    for _ in range(rounds):
        t = urllib.parse.unquote(s)
        if t == s:
            break
        s = t
    return s


def rid_num(rid: str) -> int:
    m = re.search(r"(\d+)$", rid or "")
    return int(m.group(1)) if m else -1


def decode_text(text: str, cap: int = 2_000_000) -> list[tuple[str, bytes]]:
    seen, out = set(), []
    for tok in B64_RE.findall(text) + HEX_RE.findall(text):
        if tok in seen:
            continue
        seen.add(tok)
        for label, fn in (
            ("b64", lambda t: base64.b64decode(t.replace("-", "+").replace("_", "/") + "=" * (-len(t) % 4), validate=False)),
            ("hex", binascii.unhexlify),
        ):
            if label == "b64" and PURE_HEX_RE.match(tok):
                continue
            try:
                raw = fn(tok)
            except Exception:
                continue
            if not raw:
                continue
            try:
                inner = zlib.decompressobj(47).decompress(raw)[:cap]
                if inner and printable_ratio(inner) > 0.80:
                    out.append((f"{label}+zlib", inner))
                    break
            except Exception:
                pass
            # PowerShell -EncodedCommand (UTF-16LE)
            if label == "b64" and len(raw) >= 16 and len(raw) % 2 == 0 and raw[1::2].count(0) > len(raw) * 0.35:
                try:
                    u16 = raw.decode("utf-16le").encode("utf-8")
                    if printable_ratio(u16) > 0.85:
                        out.append(("b64+utf16le", u16))
                        break
                except Exception:
                    pass
            if label == "b64" and len(tok) < 48:
                if printable_ratio(raw) >= 0.92 and STRUCT_RE.search(raw):
                    out.append((label, raw))
                    break
            elif printable_ratio(raw) > 0.85:
                out.append((label, raw))
                break
    return out


def open_vault(vault_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(vault_path)), exist_ok=True)
    conn = sqlite3.connect(vault_path, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS artefacts ("
        "sha256 TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, ext TEXT NOT NULL, "
        "bytes INTEGER NOT NULL, records_json TEXT NOT NULL, note TEXT NOT NULL, content TEXT, blob BLOB)"
    )
    return conn


def vault_put(conn: sqlite3.Connection, data: bytes, name: str, rid: str, note: str) -> bool:
    sha = hashlib.sha256(data).hexdigest()
    cur = conn.execute("SELECT records_json FROM artefacts WHERE sha256 = ?", (sha,)).fetchone()
    if cur:
        merged = sorted(set(json.loads(cur[0])) | {rid}, key=rid_num)
        conn.execute("UPDATE artefacts SET records_json = ? WHERE sha256 = ?", (json.dumps(merged), sha))
        return False
    conn.execute(
        "INSERT INTO artefacts (sha256, name, kind, ext, bytes, records_json, note, content, blob) VALUES (?, ?, 'text', 'txt', ?, ?, ?, ?, NULL)",
        (sha, name, len(data), json.dumps([rid]), note, data.decode("utf-8", "replace")),
    )
    return True


def iter_records(ledger: str, want_ids: list[str] | None, wrapper_field: str):
    conn = sqlite3.connect(ledger, timeout=30)
    try:
        if want_ids:
            recs = {}
            for i in range(0, len(want_ids), 900):
                chunk = want_ids[i : i + 900]
                ph = ",".join("?" * len(chunk))
                for rid, rj in conn.execute(f"SELECT id, raw_json FROM events WHERE id IN ({ph})", chunk):
                    recs[rid] = json.loads(rj)
            for rid in want_ids:
                yield rid, recs.get(rid)
        else:
            q = "SELECT raw_json FROM events WHERE is_wrapper = 0 ORDER BY rid_num" if wrapper_field == "is_wrapper" else "SELECT raw_json FROM events ORDER BY rid_num"
            for (rj,) in conn.execute(q):
                r = json.loads(rj)
                if not r.get(wrapper_field):
                    yield r["id"], r
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("ids", nargs="*", help="R##### record IDs to decode (or pass --all)")
    ap.add_argument("--all", action="store_true", help="Sweep all non-wrapper records in the ledger")
    ap.add_argument("--ledger", default=os.path.join(".scratch", "ir", "ledger.sqlite"))
    ap.add_argument("--vault", default=os.path.join(".scratch", "ir", "artefacts", "vault.sqlite"))
    ap.add_argument("--wrapper-field", default="is_wrapper")
    ap.add_argument("--to-vault", action="store_true", help="Store decoded text blobs directly in vault.sqlite")
    a = ap.parse_args()
    if not a.all and not a.ids:
        sys.exit("provide R##### record IDs or --all")

    vconn = open_vault(a.vault) if a.to_vault else None
    decoded_n, stored_n, recs_hit = 0, 0, 0
    try:
        for rid, r in iter_records(a.ledger, None if a.all else a.ids, a.wrapper_field):
            if r is None:
                print(f"{rid}: not in ledger"); continue
            hay = unq(" ".join(str(r.get(k) or "") for k in ("url", "cmd", "action", "target", "detail", "payload")))
            blobs = decode_text(hay)
            if not blobs:
                continue
            recs_hit += 1
            if not a.all:
                print(f"=== {rid} ===")
            for idx, (label, data) in enumerate(blobs, 1):
                decoded_n += 1
                if vconn is not None:
                    if vault_put(vconn, data, f"{rid}_{label}_{idx}", rid, f"decoded:{label} from {rid}"):
                        stored_n += 1
                if not a.all:
                    print(f"[{label}] {len(data)}B")
                    print(data.decode("utf-8", "replace")[:2000])
        if vconn is not None:
            vconn.commit()
    finally:
        if vconn is not None:
            vconn.close()
    if a.all or a.to_vault:
        print(f"decoded={decoded_n} across {recs_hit} records" + (f" (new_in_vault={stored_n} -> {a.vault})" if a.to_vault else ""))


if __name__ == "__main__":
    main()
