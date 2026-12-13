#!/usr/bin/env python3
"""Offline, data-only evidence reader, SQLite ledger/vault CLI, and citation verifier.

No network, never executes evidence, read-only on raw logs.
Subcommands: import-ledger | orientation | rec | slice | grep | decode | sql | vault | verify | assemble | stats | digest | leads | audit-disk
"""
import argparse
import ast
import base64
import binascii
import collections
import csv
import glob
import hashlib
import json
import os
import re
import sqlite3
import sys
import zlib

from _common import (
    COMPRESSED_EXTS,
    DEFAULT_LEDGER,
    DEFAULT_VAULT,
    PAYLOAD_FIELDS,
    REC_RE,
    classify_payload,
    expand_ids,
    fetch_ledger_by_ids,
    import_jsonl_to_ledger,
    jloads,
    ledger_existing_ids,
    open_ledger_db,
    open_text_auto,
    printable_ratio,
    record_text,
    resolve_root,
    rid_num,
    unq,
)

DEFAULT_FACTS = os.path.join(".scratch", "ir", "facts.md")
FACT_RE = re.compile(r"\bF(\d{4,})\b")
FACT_LINE_RE = re.compile(r"^\s*[-*]?\s*`?\**(F\d{4,})\**`?\s*[:—–-]?\s*(.+)$")
DANGEROUS_EXTS = {".py", ".sh", ".ps1", ".js", ".mjs", ".bat", ".cmd", ".vbs", ".exe", ".dll", ".so", ".elf", ".php", ".pl", ".rb"}
SAFE_ARTEFACT_NAMES = {"vault.sqlite", "vault.sqlite-wal", "vault.sqlite-shm"}
SAFE_ARTEFACT_SUFFIXES = (
    ".quarantine.txt", ".quarantine.bin",
    ".quarantine.png", ".quarantine.jpg", ".quarantine.jpeg",
    ".quarantine.gif", ".quarantine.webp", ".quarantine.bmp",
)
SECRET_ASSIGN_RE = re.compile(
    r"(\b(?:password|passwd|pwd|bindpw|cpassword|sudopw|pw_b64|secret|api_?key|token)\s*[=:]\s*[\"']?)([^\"'\s|,;)\r\n]{6,})",
    re.I,
)
SECRET_PLACEHOLDER_RE = re.compile(r"^(?:[<\[(`…]|secret-|withheld|redacted|masked|placeholder|dummy|xxx)", re.I)
HEX32_SECRET_RE = re.compile(r"\b[0-9a-fA-F]{32}\b")
B64_CRED_RE = re.compile(r"\b(?:pw_b64|password|passwd|bindpw|sudopw|token)\s*[=:]\s*[\"']?([A-Za-z0-9+/]{16,}={0,2})", re.I)
SECRET_ALLOW = ("secret-withheld", "secret-b64-withheld", "withheld", "sha256", "sha ", "[secret")
VAULT_NAME_RE = re.compile(r"\b(?:c\d{2,3}|gap\d*|w\d+)_(?:[A-Za-z0-9]+[_.]|__)[A-Za-z0-9_](?:[A-Za-z0-9_.]{0,57}[A-Za-z0-9_])?")
VAULT_CORRECTIVE = (
    "invent", "does not exist", "do not cite", "not in the vault", "absent", "no such artefact",
    "not citable", "non-existent", "correct holder", "naming", "collision", "renamed", "fabricated", "→",
)
B64_CAND_RE = re.compile(r"(?<![A-Za-z0-9+/_-])([A-Za-z0-9+/_-]{32,}={0,2})(?![A-Za-z0-9+/_-])")
HEX48_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}){24,}\b")
PURE_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")
ENC_VERB_RE = re.compile(r"\b(?:base64\s+-d|fromhex|encodedcommand|xxd\s+-r|b64decode)\b", re.I)
PATH_SEG_RE = re.compile(r"/[a-z][a-z0-9._-]{2,}/")
STRUCT_RE = re.compile(rb"[\s/:;=.,|&<>(){}\[\]\"'-]")


def has_encoded_blob(text: str) -> bool:
    """High-precision check for un-decoded base64/hex payloads (ignores plain URL paths)."""
    if HEX48_RE.search(text) or ENC_VERB_RE.search(text):
        return True
    for m in B64_CAND_RE.finditer(text):
        tok = m.group(1)
        if PATH_SEG_RE.search(tok) or tok.startswith("/") or "--" in tok:
            continue
        if any(c.isupper() for c in tok) and any(c.islower() for c in tok) and any(c.isdigit() for c in tok):
            return True
    return False


def decode_blobs_in_text(text: str, cap: int = 2_000_000) -> list[tuple[str, bytes]]:
    """Decode standard base64, URL-safe base64, PowerShell UTF-16LE base64, hex, and gzip/zlib blobs."""
    seen, out = set(), []
    for tok in [m.group(1) for m in B64_CAND_RE.finditer(text)] + HEX48_RE.findall(text):
        if tok in seen or PATH_SEG_RE.search(tok) or tok.startswith("/"):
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


def find_secret_leaks(text: str) -> list[tuple[str, str]]:
    """Return deduplicated list of (kind, snippet) for cleartext secrets/hashes/b64 creds in report text."""
    bad = []
    for m in SECRET_ASSIGN_RE.finditer(text):
        val = m.group(2)
        if SECRET_PLACEHOLDER_RE.search(val) or not re.fullmatch(r"[A-Za-z0-9+/=_.,!@#$%^&*?:~-]{6,}", val):
            continue
        ctx = text[max(0, m.start() - 120) : m.end() + 80].lower()
        if any(w in ctx for w in SECRET_ALLOW):
            continue
        bad.append(("credential-assignment", m.group(1).strip() + "<redacted>"))
    for m in HEX32_SECRET_RE.finditer(text):
        tok = m.group(0)
        if len(set(tok.lower())) <= 2:
            continue
        ctx = text[max(0, m.start() - 240) : m.end() + 240].lower()
        if any(w in ctx for w in ("sha", "hash", "ntlm", "withheld", "literal", "hex", "uuid", "guid", "commit")):
            continue
        if '"get ' in ctx or '"post ' in ctx:
            continue
        bad.append(("32-hex-literal", tok))
    for m in B64_CRED_RE.finditer(text):
        val = m.group(1)
        ctx = text[max(0, m.start() - 120) : m.end() + 80].lower()
        if SECRET_PLACEHOLDER_RE.search(val) or any(w in ctx for w in SECRET_ALLOW):
            continue
        bad.append(("base64-credential-token", val[:24] + "..."))
    seen, uniq = set(), []
    for item in bad:
        if item not in seen:
            seen.add(item)
            uniq.append(item)
    return uniq


def find_bad_vault_names(text: str, vault_path: str, ir_dir: str, pattern: str | None = None) -> list[str]:
    """Return sorted list of slice-prefixed vault artefact names cited as real but absent from vault.sqlite."""
    names: set[str] = set()
    if vault_path and os.path.exists(vault_path):
        conn = open_vault(vault_path)
        try:
            names |= {r[0] for r in conn.execute("SELECT name FROM artefacts")}
        finally:
            conn.close()
    vcsv = os.path.join(ir_dir, "tables", "vault_artefacts.csv")
    if os.path.exists(vcsv):
        with open(vcsv, encoding="utf-8", errors="replace") as fh:
            names |= {r["name"] for r in csv.DictReader(fh) if r.get("name")}
    qdir = os.path.join(ir_dir, "queries")
    qfiles = glob.glob(os.path.join(qdir, "*")) if os.path.isdir(qdir) else []
    qstems = {os.path.basename(p).rsplit(".", 1)[0] for p in qfiles}
    qtext = "\n".join(open(p, encoding="utf-8", errors="replace").read() for p in qfiles if os.path.isfile(p))
    rx = re.compile(pattern) if pattern else VAULT_NAME_RE
    bad = set()
    for m in rx.finditer(text):
        tok = m.group(0).rstrip(".,;")
        stem = tok.split(".")[0]
        if tok in names or stem in names or tok in qstems or stem in qstems or tok in qtext or stem in qtext:
            continue
        ctx = text[max(0, m.start() - 200) : min(len(text), m.end() + 200)].lower()
        if any(k in ctx for k in VAULT_CORRECTIVE):
            continue
        bad.add(tok)
    return sorted(bad)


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


def path_of(root: str, r: dict) -> str:
    p = r.get("log") or ""
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(root, p))


def raw_lines_batch(root: str, records: list[dict]) -> dict[str, str]:
    """Fetch exact raw evidence for a batch of records in O(file_lines) with O(1) per-line lookup."""
    res, by_file = {}, collections.defaultdict(lambda: collections.defaultdict(list))
    file_rids = collections.defaultdict(list)
    for r in records:
        rid = r["id"]
        if not r.get("log"):
            res[rid] = "<no source path>"
            continue
        p = path_of(root, r)
        if isinstance(r.get("offset"), int) and r["offset"] >= 0 and not p.lower().endswith(COMPRESSED_EXTS):
            try:
                with open(p, "rb") as fh:
                    fh.seek(r["offset"])
                    res[rid] = fh.readline().decode("utf-8", errors="replace").rstrip("\r\n")
                    continue
            except OSError as e:
                res[rid] = f"<cannot read {p}: {e}>"
                continue
        ln = r.get("ln")
        if ln is None:
            try:
                with open_text_auto(p) as fh:
                    res[rid] = fh.read(4000)
            except OSError as e:
                res[rid] = f"<cannot read {p}: {e}>"
        elif isinstance(ln, int) and ln > 0:
            ln_end = r.get("ln_end") if isinstance(r.get("ln_end"), int) and r["ln_end"] >= ln else ln
            ln_map = by_file[p]
            file_rids[p].append(rid)
            for line_no in range(ln, min(ln_end, ln + 500) + 1):
                ln_map[line_no].append(rid)
        else:
            res[rid] = "<invalid line number>"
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
            for rid in file_rids[p]:
                res[rid] = "\n".join(buf[rid]) if buf[rid] else "<line not found>"
        except OSError as e:
            for rid in file_rids[p]:
                res[rid] = f"<cannot read {p}: {e}>"
    return res


def vault_store(vault_path: str, data: bytes, name: str, recs: list[str], note: str = "") -> tuple[str, int, str, str, bool, str, bool]:
    """Store artefact in vault.sqlite (deduped by sha256; auto-suffixes colliding names for distinct payloads)."""
    sha = hashlib.sha256(data).hexdigest()
    kind, ext = classify_payload(data)
    clean_name = (name or note or "blob").strip().strip("'\"`")
    content = data.decode("utf-8", "replace") if kind == "text" else None
    blob = None if kind == "text" else data
    conn = open_vault(vault_path)
    try:
        cur = conn.execute("SELECT name, records_json FROM artefacts WHERE sha256 = ?", (sha,)).fetchone()
        if cur:
            merged = sorted(set(json.loads(cur[1])) | set(recs), key=rid_num)
            conn.execute("UPDATE artefacts SET records_json = ? WHERE sha256 = ?", (json.dumps(merged), sha))
            conn.commit()
            return sha, len(data), kind, ext, False, cur[0], False
        collided = conn.execute("SELECT 1 FROM artefacts WHERE name = ?", (clean_name,)).fetchone() is not None
        final_name = clean_name
        if collided:
            stem, dot_ext = os.path.splitext(clean_name)
            final_name = f"{stem}__{sha[:8]}{dot_ext}"
        conn.execute(
            "INSERT INTO artefacts (sha256, name, kind, ext, bytes, records_json, note, content, blob) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sha, final_name, kind, ext, len(data), json.dumps(sorted(set(recs), key=rid_num)), note or f"vaulted {final_name}", content, blob),
        )
        conn.commit()
        return sha, len(data), kind, ext, True, final_name, collided
    finally:
        conn.close()


def _trunc(s: str, limit: int, hint: str = "pass --limit 0") -> str:
    if limit and len(s) > limit:
        return s[:limit] + f"\n    [truncated: showed {limit}/{len(s)} chars; {hint}]"
    return s


def show(root: str, r: dict, raw: str | None = None, limit: int = 16000):
    hdr = [r["id"], str(r.get("ts", "")), str(r.get("kind", ""))]
    if r.get("status") is not None or r.get("bytes") is not None:
        hdr.append(f"{r.get('status')}/{r.get('bytes')}B")
    for k in ("actor", "ua", "session"):
        if r.get(k):
            hdr.append(f"{k}={r[k]!r}")
    print("--- " + "  ".join(hdr))
    for k in PAYLOAD_FIELDS:
        v = r.get(k)
        if v:
            s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            print(f"    {k}: {_trunc(s, limit)}")
    if raw is not None:
        loc = f"{r.get('log')}:{r['ln']}-{r['ln_end']}" if r.get("ln_end") else (f"{r.get('log')}:{r['ln']}" if r.get("ln") else str(r.get("log")))
        print(f"    raw[{loc}]: {_trunc(raw, limit)}")
        if r.get("log"):
            fp = path_of(root, r)
            span = f":{r['ln']}-{r['ln_end']}" if (r.get("ln") and r.get("ln_end")) else (f":{r['ln']}" if r.get("ln") else "")
            print(f"    source: {fp}{span}")


def extract_section(text: str, heading: str) -> str:
    m = re.search(rf"^(#{{1,3}})\s+{heading}\b.*$", text, re.I | re.M)
    if not m:
        return ""
    level = len(m.group(1))
    rest = text[m.end() :]
    nxt = re.search(rf"^#{{1,{level}}}\s+\S", rest, re.M)
    return (rest[: nxt.start()] if nxt else rest).strip()


def iter_findings(findings_dir: str) -> list[tuple[str, str]]:
    if not os.path.isdir(findings_dir):
        sys.exit(f"findings dir not found: {findings_dir}")
    out = []
    for fn in sorted(f for f in os.listdir(findings_dir) if f.endswith(".md")):
        with open(os.path.join(findings_dir, fn), encoding="utf-8", errors="replace") as fh:
            out.append((fn, fh.read()))
    return out


def find_vault_row(conn: sqlite3.Connection, key: str):
    k = key.strip().lower()
    rows = conn.execute("SELECT sha256, name, kind, ext, bytes, records_json, note, content, blob FROM artefacts").fetchall()
    exact = [r for r in rows if r[0].lower().startswith(k) or r[1].lower() == k]
    hits = exact or [r for r in rows if k in r[1].lower() or k in r[6].lower()]
    if not hits:
        sys.exit(f"artefact not found in vault: {key}")
    if len(hits) > 1:
        sys.exit("ambiguous artefact match; use sha256 prefix: " + ", ".join(f"{r[0][:12]}({r[1]})" for r in hits[:6]))
    return hits[0]


def _helper_summary(path: str, limit: int = 600) -> str:
    """Safely extract module docstring via AST (capped to keep orientation under 32 KB, never imports/executes)."""
    try:
        if os.path.getsize(path) > 262144:
            return ""
        tree = ast.parse(open(path, encoding="utf-8", errors="replace").read())
        doc = (ast.get_docstring(tree) or "").strip()
        if not doc:
            return ""
        return doc[:limit] + ("..." if len(doc) > limit else "")
    except Exception:
        return ""


def _format_dir_files(subname: str, sfiles: list[str]) -> str:
    """List files cleanly; collapse >20 sequential chunk_* files into a first..last range while keeping non-chunk files."""
    if subname in ("chunks", "findings", "verify") and len(sfiles) > 20:
        chunk_fs = [f for f in sfiles if f.startswith("chunk_")]
        other_fs = [f for f in sfiles if not f.startswith("chunk_")]
        parts = []
        if chunk_fs:
            parts.append(f"`{chunk_fs[0]}` .. `{chunk_fs[-1]}` ({len(chunk_fs)} slices)")
        parts.extend(f"`{f}`" for f in other_fs)
        return ", ".join(parts)
    return ", ".join(f"`{f}`" for f in sfiles)


def print_workspace_env(ir_dir: str, ledger_path: str, vault_path: str, facts_path: str = DEFAULT_FACTS, max_bytes: int = 28000):
    """Print live workspace schemas, vault summary, helpers/files, facts, and CLI reference within one global byte budget."""
    header: list[str] = ["## Live Workspace Orientation"]
    if os.path.exists(ledger_path):
        conn = open_ledger_db(ledger_path)
        try:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(events)").fetchall()]
            ecnt, active_cnt, min_ts, max_ts, min_id, max_id = conn.execute(
                "SELECT COUNT(*), SUM(CASE WHEN is_wrapper = 0 THEN 1 ELSE 0 END), "
                "MIN(ts), MAX(ts), MIN(id), MAX(id) FROM events"
            ).fetchone()
            kinds = dict(conn.execute("SELECT kind, COUNT(*) FROM events GROUP BY kind ORDER BY COUNT(*) DESC").fetchall())
            sample_rows = conn.execute(
                "SELECT raw_json FROM events WHERE is_wrapper = 0 ORDER BY rid_num LIMIT 5"
            ).fetchall() or conn.execute("SELECT raw_json FROM events ORDER BY rid_num LIMIT 5").fetchall()
            json_keys = sorted({k for (rj,) in sample_rows for k in jloads(rj).keys()})
        finally:
            conn.close()
        header.append(f"\n### Ledger (`{ledger_path}`)")
        header.append(f"- rows: {ecnt} total ({active_cnt or 0} non-wrapper, {ecnt - (active_cnt or 0)} wrapper)")
        if ecnt:
            header.append(f"- range: {min_id}..{max_id}  ({min_ts} .. {max_ts})")
            header.append(f"- kinds: {kinds}")
        if cols:
            header.append(f"- `events` columns: {', '.join(cols)}")
        if json_keys:
            extra_keys = [k for k in json_keys if k not in set(cols)]
            if extra_keys:
                ex = next((k for k in ("url", "cmd", "action", "decoded", "ua", "method") if k in extra_keys), extra_keys[0])
                header.append(f"- `raw_json` extra keys (NOT SQL columns — query via `json_extract(raw_json, '$.{ex}')`): {', '.join(extra_keys)}")

    if vault_path and os.path.exists(vault_path):
        conn = open_vault(vault_path)
        try:
            vcols = [r[1] for r in conn.execute("PRAGMA table_info(artefacts)").fetchall()]
            vcnt, vbytes = conn.execute("SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM artefacts").fetchone()
            vkinds = dict(conn.execute("SELECT kind, COUNT(*) FROM artefacts GROUP BY kind ORDER BY COUNT(*) DESC").fetchall())
            sample = [r[0] for r in conn.execute("SELECT name FROM artefacts ORDER BY bytes DESC LIMIT 20").fetchall()]
        finally:
            conn.close()
        header.append(f"\n### Artefact Vault (`{vault_path}`, auto-attached as `vault` in `ir.py sql`)")
        header.append(f"- stored: {vcnt} artefacts ({vbytes} bytes), kinds={vkinds}")
        if sample:
            more = f" (+{vcnt - len(sample)} more; run `ir.py vault list`)" if vcnt > len(sample) else ""
            header.append(f"- names: {', '.join(sample)}{more}")
        header.append(f"- `vault.artefacts` columns: {', '.join(vcols)}")
    else:
        header.append(f"\n### Artefact Vault (`{vault_path}`)")
        header.append("- empty / not yet created (use `... | ir.py vault put --name LABEL --rec R#####` to store decoded payloads)")

    cli_ref = [
        "\n### Quick CLI Reference (`./.scratch/ir/tools/ir.py`)",
        "- `ir.py slice ./.scratch/ir/chunks/chunk_c01.jsonl` # chunk summary + runs + top artefacts",
        "- `ir.py rec --compact R00001 R00002 ...`            # fast 1-line unquoted metadata + preview (no disk I/O)",
        "- `ir.py rec -u R00001 R00002 ...`                   # fast SQLite-only full URL-unquoted payloads (no .zst read)",
        "- `ir.py rec R00001 R00002 ...`                      # full record + exact raw log line(s)",
        "- `ir.py sql \"<SELECT ...>\" [--chunk <chunk.jsonl>] [--json]` # read-only SQL over `events`, `vault.artefacts` (+ `slice` view with `--chunk`)",
        "- `ir.py sql --file ./.scratch/ir/queries/q.sql`     # run multi-line SQL from file (avoids shell quoting)",
        "- `ir.py grep '<regex>' [--kind K] [--no-vault]`     # search events + vault text (warns on un-decoded blobs)",
        "- `ir.py decode [R00001 ... | --all] [--to-vault]`   # decode b64/UTF-16LE/hex/gzip payloads",
        "- `... | ir.py vault put --name LABEL --rec R00001`  # store decoded payload in vault.sqlite (auto-suffixes name collisions)",
        "- `ir.py vault list [filter]` / `vault read <key> [--range A:B] [--grep PAT]` / `vault grep <pat>`",
        "- `ir.py vault export <key> [--out FILE]`            # export defanged `.quarantine.<ext>` file if needed",
        "- `ir.py verify <file.md> [--chunk ...] [--check-vault] [--check-secrets]`  # citations, coverage, vault names, secret-leak gate",
        "- `ir.py assemble [--title STR] [--expect N]`        # deterministically assemble sections/NN_*.md -> IR_REPORT.md",
    ]

    # Reserve exact byte budget for always-present header + CLI reference; fill middle dynamically up to max_bytes
    used = len("\n".join(header).encode("utf-8")) + len("\n".join(cli_ref).encode("utf-8")) + 128
    rem = max(2048, max_bytes - used)

    mid: list[str] = [f"\n### Workspace Files (`{ir_dir}`)"]
    rem -= len(mid[-1].encode("utf-8")) + 1

    # Always emit compact directory lines first (tables, chunks, findings, verify, sections, queries)
    dir_lines: list[str] = []
    for subname in ("queries", "tables", "chunks", "findings", "verify", "sections"):
        sdir = os.path.join(ir_dir, subname)
        if os.path.isdir(sdir):
            sfiles = sorted(fn for fn in os.listdir(sdir) if os.path.isfile(os.path.join(sdir, fn)))
            if sfiles:
                formatted = _format_dir_files(subname, sfiles)
                if len(formatted) > 2000:
                    shown = [f for f in sfiles[:10]]
                    formatted = ", ".join(f"`{f}`" for f in shown) + f", ... (+{len(sfiles) - 10} more; list `./.scratch/ir/{subname}/`)"
                dir_lines.append(f"- `{subname}/` ({len(sfiles)}): {formatted}")
    dir_bytes = sum(len(l.encode("utf-8")) + 1 for l in dir_lines)
    rem -= dir_bytes

    # Split remaining budget cleanly between helpers/ and facts.md (only caps if total actually exceeds budget)
    hdir = os.path.join(ir_dir, "helpers")
    hfiles = sorted(fn for fn in os.listdir(hdir) if not fn.startswith("_") and os.path.isfile(os.path.join(hdir, fn))) if os.path.isdir(hdir) else []
    facts = load_facts(facts_path)
    helper_blocks: list[str] = []
    for fn in hfiles:
        doc = _helper_summary(os.path.join(hdir, fn)) if fn.endswith(".py") else ""
        if not doc:
            helper_blocks.append(f"  - `{fn}`")
        elif "\n" not in doc:
            helper_blocks.append(f"  - `{fn}` — {doc}")
        else:
            lines = doc.splitlines()
            helper_blocks.append("\n".join([f"  - `{fn}` — {lines[0]}"] + [f"    {dl}" for dl in lines[1:] if dl.strip()]))
    fact_lines = [f"- `{fid}`: {facts[fid]}" for fid in sorted(facts, key=rid_num)]

    h_need = sum(len(b.encode("utf-8")) + 1 for b in helper_blocks)
    f_need = sum(len(l.encode("utf-8")) + 1 for l in fact_lines)
    if h_need + f_need <= rem:
        h_cap, f_cap = h_need, f_need
    else:
        # Give each half the remaining budget, letting whichever needs less donate its unused share
        half = rem // 2
        if h_need < half:
            h_cap, f_cap = h_need, rem - h_need
        elif f_need < half:
            f_cap, h_cap = f_need, rem - f_need
        else:
            h_cap, f_cap = half, rem - half

    if helper_blocks:
        mid.append(f"- `helpers/` ({len(helper_blocks)}; check before writing custom decoders/parsers):")
        used_h, shown_h = 0, 0
        for blk in helper_blocks:
            blen = len(blk.encode("utf-8")) + 1
            if shown_h > 0 and used_h + blen > h_cap:
                mid.append(f"  - ... (+{len(helper_blocks) - shown_h} more helpers; list `./.scratch/ir/helpers/`)")
                break
            mid.append(blk)
            used_h += blen
            shown_h += 1

    mid.extend(dir_lines)

    if fact_lines:
        mid.append(f"\n### Case Facts (`{facts_path}`, {len(fact_lines)} total, cite as `F####`)")
        used_f, shown_f = 0, 0
        for fl in fact_lines:
            flen = len(fl.encode("utf-8")) + 1
            if shown_f > 0 and used_f + flen > f_cap:
                mid.append(f"- ... (+{len(fact_lines) - shown_f} more facts; `read {facts_path}`)")
                break
            mid.append(fl)
            used_f += flen
            shown_f += 1

    text = "\n".join(header + mid + cli_ref)
    print(text)
    print(f"[orientation: {len(text.encode('utf-8'))}B]")


def load_facts(path: str) -> dict[str, str]:
    """Parse optional plain-text/Markdown facts.md lines starting with F####."""
    if not path or not os.path.exists(path):
        return {}
    out = {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = FACT_LINE_RE.match(line.strip())
            if m:
                out[m.group(1)] = m.group(2).strip()
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", default=DEFAULT_LEDGER)
    ap.add_argument("--vault", default=DEFAULT_VAULT)
    ap.add_argument("--facts", default=DEFAULT_FACTS)
    sub = ap.add_subparsers(dest="mode", required=True)
    imp = sub.add_parser("import-ledger")
    imp.add_argument("jsonl_file", nargs="?", default=None, help="JSONL file to import (default: stdin)")
    imp.add_argument("--wrapper-field", default="is_wrapper", help="Boolean wrapper/dedup field name (default: is_wrapper)")
    imp.add_argument("--append", action="store_true", help="Upsert into existing ledger.sqlite instead of replacing")
    or_p = sub.add_parser("orientation")
    or_p.add_argument("--root", default=os.path.join(".scratch", "ir"), help="IR workspace directory (default: ./.scratch/ir)")
    rec_p = sub.add_parser("rec")
    rec_p.add_argument("ids", nargs="+")
    rec_p.add_argument("-c", "--compact", action="store_true", help="One-line unquoted metadata + preview per record (fast, skips raw file reads)")
    rec_p.add_argument("-u", "--unquote", action="store_true", help="Print full URL-unquoted payload fields directly from SQLite (fast, skips raw file reads)")
    rec_p.add_argument("--limit", type=int, default=16000, help="Max chars per printed payload/raw field (default: 16000; 0 = unlimited)")
    sub.add_parser("slice").add_argument("chunk_file")
    vp = sub.add_parser("vault")
    vsub = vp.add_subparsers(dest="vault_cmd", required=True)
    vput = vsub.add_parser("put")
    vput.add_argument("--name", required=True, help="Logical filename or label for the vaulted artefact")
    vput.add_argument("--rec", nargs="*", default=[], help="Source R##### record ID(s)")
    vput.add_argument("--note", default="", help="Optional provenance note")
    vput.add_argument("--in", dest="in_file", default=None, help="Read bytes from file instead of stdin")
    vls = vsub.add_parser("list")
    vls.add_argument("filter", nargs="?", default="")
    vls.add_argument("--limit", type=int, default=200, help="Max artefacts printed (default: 200; 0 = unlimited)")
    vrd = vsub.add_parser("read")
    vrd.add_argument("key", help="sha256 prefix or artefact name")
    vrd.add_argument("--range", dest="line_range", default=None, help="1-based line slice A:B (e.g. 1:120, 50:, :80)")
    vrd.add_argument("--grep", dest="grep_pat", default=None, help="Case-insensitive regex line filter (prints L####: prefixes)")
    vrd.add_argument("--limit", type=int, default=32000, help="Max chars printed (default: 32000)")
    vgr = vsub.add_parser("grep")
    vgr.add_argument("pattern", help="Case-insensitive regex to search across all vaulted text artefacts")
    vgr.add_argument("--limit", type=int, default=60, help="Max matching lines printed (default: 60)")
    vex = vsub.add_parser("export")
    vex.add_argument("key", help="sha256 prefix or artefact name")
    vex.add_argument("--out", default=None, help="Output file path (default: artefacts/exported/<stem>__<sha12>.quarantine.<ext>)")
    g = sub.add_parser("grep")
    g.add_argument("pattern")
    g.add_argument("--kind", default=None)
    g.add_argument("--no-vault", action="store_true", help="Skip searching text artefacts in vault.sqlite")
    g.add_argument("--limit", type=int, default=40)
    dec = sub.add_parser("decode")
    dec.add_argument("ids", nargs="*", help="R##### record IDs to decode (or pass --all)")
    dec.add_argument("--all", action="store_true", help="Sweep all active (is_wrapper=0) records in ledger.sqlite")
    dec.add_argument("--to-vault", action="store_true", help="Store decoded raw bytes directly in vault.sqlite")
    dec.add_argument("--limit", type=int, default=16000, help="Max chars printed per decoded preview (default: 16000; 0 = unlimited)")
    sq = sub.add_parser("sql")
    sq.add_argument("query", nargs="?", default=None, help="Read-only SQL against ledger.sqlite (events) + attached vault.sqlite (vault.artefacts); reads stdin if omitted")
    sq.add_argument("--chunk", default=None, help="Chunk JSONL file to expose as a read-only `slice` view scoped to that chunk's exact record IDs")
    sq.add_argument("--file", dest="sql_file", default=None, help="Read SQL from file (avoids shell quoting issues)")
    sq.add_argument("--schema", action="store_true", help="Print table schemas for ledger.sqlite and vault.sqlite")
    sq.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON lines instead of TSV")
    sq.add_argument("--limit", type=int, default=500, help="Max rows printed per statement (default: 500; 0 = unlimited)")
    v = sub.add_parser("verify")
    v.add_argument("file")
    v.add_argument("--min-cited", type=int, default=1, help="Minimum valid R##### citations required (default: 1)")
    v.add_argument("--chunk", default=None, help="Optional chunk JSONL to enforce slice coverage")
    v.add_argument("--min-coverage", type=float, default=0.8, help="Minimum slice coverage fraction when --chunk is set (default: 0.8)")
    v.add_argument("--min-explicit", type=float, default=0, help="Minimum explicit (non-range) IDs in --chunk: 0<val<=1.0 as fraction, >1 as integer count (default: 0)")
    v.add_argument("--show-missing", type=int, default=0, metavar="N", help="Print up to N uncovered slice ranges (auto-enabled on coverage failure)")
    v.add_argument("--check-vault", action="store_true", help="Flag slice-prefixed vault artefact names absent from vault.sqlite")
    v.add_argument("--vault-pattern", default=None, help="Custom regex for --check-vault (default matches slice-prefixed names)")
    v.add_argument("--check-secrets", action="store_true", help="Fail if cleartext credentials, bare 32-hex hashes, or credential base64 appear")
    v.add_argument("--append-evidence", action="store_true")
    asm = sub.add_parser("assemble")
    asm.add_argument("--sections", default=os.path.join(".scratch", "ir", "sections"))
    asm.add_argument("--out", default=os.path.join(".scratch", "ir", "IR_REPORT.md"))
    asm.add_argument("--verify-dir", default=os.path.join(".scratch", "ir", "verify"))
    asm.add_argument("--title", default="Incident Response Report")
    asm.add_argument("--expect", type=int, default=0, help="Require contiguous sections 01..N (default: 0 = all present)")
    asm.add_argument("--allow-missing", action="store_true")
    sub.add_parser("stats")
    d = sub.add_parser("digest")
    d.add_argument("--findings", default=os.path.join(".scratch", "ir", "findings"))
    ld = sub.add_parser("leads")
    ld.add_argument("--findings", default=os.path.join(".scratch", "ir", "findings"))
    ld.add_argument("--filter", default="")
    ld.add_argument("--json", action="store_true", dest="as_json")
    ad = sub.add_parser("audit-disk")
    ad.add_argument("--root", default=os.path.join(".scratch", "ir"))
    ad.add_argument("--allow-dir", action="append", default=[], help="Extra script-allowed subdir under root (repeatable)")
    ad.add_argument("--baseline", default=None, help="Ignore pre-existing violations listed in this file")
    ad.add_argument("--save-baseline", default=None, help="Write current violations to this file and exit 0")
    a = ap.parse_args()

    if a.mode == "import-ledger":
        if a.jsonl_file:
            with open(a.jsonl_file, encoding="utf-8", errors="replace") as fh:
                n = import_jsonl_to_ledger(fh, a.ledger, wrapper_field=a.wrapper_field, append=a.append)
        else:
            n = import_jsonl_to_ledger(sys.stdin, a.ledger, wrapper_field=a.wrapper_field, append=a.append)
        print(f"imported {n} records -> {a.ledger}")
        return

    if a.mode == "orientation":
        def_root = os.path.normpath(os.path.join(".scratch", "ir"))
        rdir = os.path.normpath(a.root)
        led_p = os.path.join(rdir, "ledger.sqlite") if (rdir != def_root and a.ledger == DEFAULT_LEDGER) else a.ledger
        vlt_p = os.path.join(rdir, "artefacts", "vault.sqlite") if (rdir != def_root and a.vault == DEFAULT_VAULT) else a.vault
        fct_p = os.path.join(rdir, "facts.md") if (rdir != def_root and a.facts == DEFAULT_FACTS) else a.facts
        print_workspace_env(rdir, led_p, vlt_p, fct_p)
        return

    if a.mode == "vault":
        if a.vault_cmd == "put":
            if a.in_file:
                with open(a.in_file, "rb") as fh:
                    data = fh.read()
            else:
                data = sys.stdin.buffer.read()
            if not data:
                sys.exit("FAIL: no input bytes to store in vault (pipe stdin or pass --in FILE)")
            sha, n, kind, ext, created, final_name, collided = vault_store(a.vault, data, a.name, a.rec, a.note)
            status = "stored" if created else "deduped (records merged)"
            print(f"sha256={sha}  type={kind}/{ext}  bytes={n}  name={final_name!r}  ({status} in {a.vault})")
            if collided:
                print(f"NOTE: name collision on {a.name!r} — stored as {final_name!r} (canonical identity is sha256={sha[:12]})")
            return
        if not os.path.exists(a.vault):
            return print(f"no artefact vault at {a.vault}")
        conn = open_vault(a.vault)
        try:
            if a.vault_cmd == "read":
                sha, name, kind, ext, n, recs_j, note, content, blob = find_vault_row(conn, a.key)
                print(f"=== {name} ({kind}/{ext}, {n}B, sha256={sha}, recs={json.loads(recs_j)}) ===")
                if kind == "text" and content is not None:
                    lines = content.splitlines()
                    lo, hi = 1, len(lines)
                    if a.line_range:
                        parts = a.line_range.split(":", 1)
                        lo = max(1, int(parts[0])) if parts[0].strip() else 1
                        hi = min(len(lines), int(parts[1])) if len(parts) > 1 and parts[1].strip() else len(lines)
                    sliced = [(i, lines[i - 1]) for i in range(lo, hi + 1)]
                    if a.grep_pat:
                        grx = re.compile(a.grep_pat, re.I)
                        sliced = [(i, l) for i, l in sliced if grx.search(l)]
                        body = "\n".join(f"L{i:04d}: {l}" for i, l in sliced)
                    elif a.line_range:
                        body = "\n".join(f"L{i:04d}: {l}" for i, l in sliced)
                    else:
                        body = content
                    out_txt = body[: a.limit]
                    print(out_txt)
                    if len(body) > a.limit or a.line_range or a.grep_pat:
                        print(f"[printed={len(out_txt.encode('utf-8'))}B of {n}B ({len(sliced)}/{len(lines)} lines)]")
                else:
                    print(f"[{kind}/{ext} payload — use `ir.py vault export {sha[:12]}` to write to disk if needed]")
                return
            if a.vault_cmd == "grep":
                rx = re.compile(a.pattern, re.I)
                rows = conn.execute(
                    "SELECT sha256, name, records_json, content FROM artefacts WHERE kind = 'text' AND content IS NOT NULL ORDER BY name"
                ).fetchall()
                hits, arts_hit = 0, 0
                for sha, vname, recs_j, content in rows:
                    matched_here = False
                    for lno, line in enumerate(content.splitlines(), 1):
                        if rx.search(line):
                            if not matched_here:
                                arts_hit += 1
                                matched_here = True
                            hits += 1
                            if hits <= a.limit:
                                print(f"{sha[:12]} {vname} L{lno:04d} recs={json.loads(recs_j)[:3]} :: {line[:300]}")
                print(f"[vault grep: {hits} line(s) across {arts_hit}/{len(rows)} text artefacts]")
                return
            if a.vault_cmd == "export":
                sha, name, kind, ext, n, recs_j, note, content, blob = find_vault_row(conn, a.key)
                stem = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(name.replace("\\", "/"))).strip("._")[:60] or "blob"
                exp_dir = os.path.join(os.path.dirname(os.path.abspath(a.vault)), "exported")
                out_p = a.out or os.path.join(exp_dir, f"{stem}__{sha[:12]}.quarantine.{ext}")
                abs_out = os.path.abspath(out_p)
                os.makedirs(os.path.dirname(abs_out), exist_ok=True)
                raw = content.encode("utf-8") if (kind == "text" and content is not None) else (blob or b"")
                with open(abs_out, "wb") as fh:
                    fh.write(raw)
                print(f"exported {name} ({kind}/{ext}, {n}B, sha256={sha}) -> {out_p}")
                if not (abs_out == exp_dir or abs_out.startswith(exp_dir + os.sep)):
                    print("NOTE: exported outside artefacts/exported/ — audit-disk will not track it; remove manually when done")
                return
            flt = a.filter.lower()
            rows = conn.execute("SELECT sha256, name, kind, ext, bytes, records_json, note FROM artefacts ORDER BY bytes DESC").fetchall()
            matched, shown = 0, 0
            for sha, name, kind, ext, n, recs_j, note in rows:
                if flt and flt not in f"{sha} {name} {kind} {ext} {note}".lower():
                    continue
                matched += 1
                if not a.limit or shown < a.limit:
                    shown += 1
                    print(f"{sha[:12]}  {kind}/{ext}  {n}B  name={name!r}  recs={json.loads(recs_j)[:4]}")
            if matched > shown:
                print(f"[artefacts matched: {matched} (showing {shown}; pass --limit 0 or a filter)]")
            else:
                print(f"[artefacts matched: {matched}]")
        finally:
            conn.close()
        return

    if a.mode == "slice":
        if not os.path.exists(a.chunk_file):
            sys.exit(f"FAIL: chunk file not found: {a.chunk_file}")
        with open(a.chunk_file, encoding="utf-8", errors="replace") as fh:
            rows = [jloads(l) for l in fh if l.strip()]
        if not rows:
            return print("empty slice")
        print(f"slice: {a.chunk_file}  records: {len(rows)}  range: {rows[0]['id']}..{rows[-1]['id']}")
        print("kinds:", dict(collections.Counter(r.get("kind") for r in rows).most_common()))
        print("statuses:", dict(collections.Counter(r.get("status") for r in rows).most_common()))
        print("sessions:", dict(collections.Counter(r.get("session") for r in rows if r.get("session")).most_common(12)))
        print("\n-- top 12 by bytes --")
        for r in sorted(rows, key=lambda x: -(x.get("bytes") or 0))[:12]:
            print(f"  {r['id']}  {r.get('status')}/{r.get('bytes')}B  {r.get('kind')}  {record_text(r, ' ')[:140]}")
        sigs = [r for r in rows if r.get("high_signal")]
        print(f"\n-- high_signal ({len(sigs)}) --")
        for r in sigs[:40]:
            print(f"  {r['id']}  {r.get('high_signal')}  {r.get('status')}/{r.get('bytes')}B  {record_text(r, ' ')[:140]}")
        cdir = os.path.dirname(os.path.abspath(a.chunk_file))
        mpath, rpath = os.path.join(cdir, "manifest.json"), os.path.join(cdir, "runs.json")
        if os.path.exists(mpath):
            with open(mpath, encoding="utf-8", errors="replace") as fh:
                man = json.load(fh)
            chunks_list = man.get("chunks", []) if isinstance(man, dict) else man
            entry = next((c for c in chunks_list if c.get("file") == os.path.basename(a.chunk_file)), None)
            if entry:
                rids = entry.get("run_ids") or []
                if rids and os.path.exists(rpath):
                    with open(rpath, encoding="utf-8", errors="replace") as fh:
                        runs_by_id = {rn["run_id"]: rn for rn in json.load(fh)}
                    print(f"\n-- runs ({len(rids)}) --")
                    for rid in rids[:20]:
                        rn = runs_by_id.get(rid)
                        if rn:
                            print(f"  {rid}  n={rn['count']}  {rn['first_id']}..{rn['last_id']}  outliers={rn.get('outlier_ids', [])[:5]}  tmpl={rn.get('template', '')[:100]}")
                        else:
                            print(f"  {rid}")
                arts = entry.get("top_artefacts") or []
                if arts:
                    print(f"\n-- top_artefacts ({len(arts)}) --")
                    for art in arts[:12]:
                        print(f"  {str(art.get('sha256', ''))[:12]}  {art.get('kind', '')}  {art.get('bytes', 0)}B  name={art.get('name') or art.get('file')!r}")
        return

    if a.mode == "digest":
        total_b = 0
        for fn, text in iter_findings(a.findings):
            b = len(text.encode("utf-8")); total_b += b
            cited = len({f"R{m.group(1)}" for m in REC_RE.finditer(text)})
            claims = len(re.findall(r"\bC\d+\b", extract_section(text, "Claims")))
            leads_n = len([l for l in extract_section(text, "Leads").splitlines() if l.strip().startswith(("-", "*"))])
            f_lines = [l.strip() for l in extract_section(text, "Findings").splitlines() if l.strip()][:2]
            preview = " | ".join(f_lines)[:180]
            print(f"{fn}  {b}B  cited={cited}  claims={claims}  leads={leads_n}  :: {preview}")
        return print(f"[total_bytes={total_b}]")

    if a.mode == "leads":
        seen, rows = set(), []
        rx = re.compile(a.filter, re.I) if a.filter else None
        for fn, text in iter_findings(a.findings):
            for line in extract_section(text, "Leads").splitlines():
                item = re.sub(r"^\s*[-*]\s*|\s*^\d+\.\s*", "", line).strip()
                if not item or (rx and not rx.search(item)):
                    continue
                key = re.sub(r"\s+", " ", item.lower())
                if key not in seen:
                    seen.add(key)
                    rows.append({"source": fn, "lead": item})
        if a.as_json:
            return print(json.dumps(rows, indent=2))
        for r in rows:
            print(f"- [{r['source']}] {r['lead']}")
        return print(f"[unique_leads={len(rows)}]")

    if a.mode == "audit-disk":
        nroot = os.path.normpath(a.root)
        if not os.path.isdir(nroot):
            sys.exit(f"FAIL: workspace dir not found: {nroot}")
        if not os.path.exists(os.path.join(nroot, "ledger.sqlite")):
            sys.exit(f"FAIL: ledger.sqlite not found under {nroot} (wrong cwd or --root? audit would be vacuous)")
        checked, violations, helper_files, exported_files = 0, [], [], []
        allowed_dirs = [os.path.normpath(os.path.join(nroot, d)) for d in ("tools", "helpers", *a.allow_dir)]
        helpers_dir = os.path.normpath(os.path.join(nroot, "helpers"))
        arts_dir = os.path.normpath(os.path.join(nroot, "artefacts"))
        exported_dir = os.path.normpath(os.path.join(arts_dir, "exported"))
        baseline_set = set()
        if a.baseline and os.path.exists(a.baseline):
            with open(a.baseline, encoding="utf-8", errors="replace") as fh:
                baseline_set = {l.strip() for l in fh if l.strip()}
        for cur, dirs, files in os.walk(nroot):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            ncur = os.path.normpath(cur)
            if ".scratch" in dirs:
                violations.append(f"NESTED_SCRATCH_DIR: {os.path.join(ncur, '.scratch')}")
            parts = set(os.path.relpath(ncur, nroot).split(os.sep))
            in_allowed = ("tools" in parts) or any(ncur == d or ncur.startswith(d + os.sep) for d in allowed_dirs)
            in_helpers = ncur == helpers_dir or ncur.startswith(helpers_dir + os.sep)
            in_exported = ncur == exported_dir or ncur.startswith(exported_dir + os.sep)
            in_arts = (ncur == arts_dir or ncur.startswith(arts_dir + os.sep)) and not in_exported
            for fn in files:
                checked += 1
                fp = os.path.join(ncur, fn)
                ext = os.path.splitext(fn)[1].lower()
                if in_helpers:
                    helper_files.append(fp)
                if in_exported:
                    if not fn.lower().endswith(SAFE_ARTEFACT_SUFFIXES):
                        violations.append(f"UNSAFE_EXPORT_NAME: {fp}")
                    else:
                        exported_files.append(fp)
                elif in_arts and fn not in SAFE_ARTEFACT_NAMES:
                    violations.append(f"LOOSE_ARTEFACT_OUTSIDE_VAULT: {fp}")
                elif not in_allowed and ext in DANGEROUS_EXTS:
                    violations.append(f"ROGUE_SCRIPT_OR_BIN: {fp}")
        if a.save_baseline:
            with open(a.save_baseline, "w", encoding="utf-8") as fh:
                fh.write("\n".join(sorted(violations)) + ("\n" if violations else ""))
            print(f"[audit-disk saved_baseline={len(violations)} -> {a.save_baseline}]")
            return
        new_violations = [v for v in violations if v not in baseline_set]
        for vmsg in new_violations:
            print(vmsg)
        for ef in exported_files:
            print(f"EXPORTED_ON_DISK: {ef}")
        print(f"[audit-disk checked={checked} helpers={len(helper_files)} exported_on_disk={len(exported_files)} baselined={len(violations) - len(new_violations)} violations={len(new_violations)}]")
        if new_violations:
            sys.exit(1)
        return

    root = resolve_root(a.ledger)
    F = load_facts(a.facts)

    if a.mode == "rec":
        r_ids = [i for i in a.ids if i not in F]
        L = fetch_ledger_by_ids(a.ledger, r_ids)
        raws = {} if (a.compact or a.unquote) else raw_lines_batch(root, [L[i] for i in a.ids if i in L])
        for rid in a.ids:
            if rid in L:
                r = L[rid]
                if a.compact:
                    print(
                        f"{rid}  {r.get('ts')}  actor={r.get('actor')}  session={r.get('session')}  "
                        f"kind={r.get('kind')}  status={r.get('status')}  bytes={r.get('bytes')}  "
                        f":: {unq(record_text(r, ' '))[:400]}"
                    )
                elif a.unquote:
                    hdr = [rid, str(r.get("ts", "")), str(r.get("kind", ""))]
                    if r.get("status") is not None or r.get("bytes") is not None:
                        hdr.append(f"{r.get('status')}/{r.get('bytes')}B")
                    for k in ("actor", "ua", "session"):
                        if r.get(k):
                            hdr.append(f"{k}={r[k]!r}")
                    print("--- " + "  ".join(hdr))
                    for k in PAYLOAD_FIELDS:
                        v = r.get(k)
                        if v:
                            s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                            print(f"    {k}: {_trunc(unq(s), a.limit)}")
                else:
                    show(root, r, raws.get(rid), limit=a.limit)
            elif rid in F:
                if a.compact:
                    print(f"{rid}  CASE_FACT  :: {F[rid][:240]}")
                else:
                    print(f"--- {rid}  CASE FACT ({a.facts})")
                    print(f"    fact: {F[rid]}")
            else:
                print(f"{rid}: not in ledger or facts.md")
        return

    if a.mode == "sql":
        if not os.path.exists(a.ledger):
            sys.exit(f"FAIL: sqlite ledger not found: {a.ledger}")
        l_uri = "file:" + os.path.abspath(a.ledger).replace("\\", "/") + "?mode=ro"
        conn = sqlite3.connect(l_uri, uri=True, timeout=30)
        try:
            conn.execute("PRAGMA cache_size=-131072")
            conn.execute("PRAGMA temp_store=MEMORY")
            if a.chunk:
                if not os.path.exists(a.chunk):
                    sys.exit(f"FAIL: chunk file not found: {a.chunk}")
                with open(a.chunk, encoding="utf-8", errors="replace") as cfh:
                    c_ids = [(r["id"],) for l in cfh if l.strip() for r in (jloads(l),) if r.get("id")]
                conn.execute("CREATE TEMP TABLE _slice_ids (id TEXT PRIMARY KEY)")
                conn.executemany("INSERT OR IGNORE INTO _slice_ids (id) VALUES (?)", c_ids)
                conn.execute("CREATE TEMP VIEW slice AS SELECT e.* FROM events e JOIN _slice_ids s ON e.id = s.id")
            conn.execute("PRAGMA query_only = ON")
            if a.vault and os.path.exists(a.vault):
                v_uri = "file:" + os.path.abspath(a.vault).replace("\\", "/") + "?mode=ro"
                conn.execute("ATTACH DATABASE ? AS vault", (v_uri,))
            if a.schema:
                for db_name in ("main", "vault"):
                    try:
                        tbls = conn.execute(f"SELECT name, sql FROM {db_name}.sqlite_master WHERE type='table'").fetchall()
                    except sqlite3.OperationalError:
                        continue
                    for tname, tsql in tbls:
                        print(f"[{db_name}.{tname}] {tsql}")
                return
            if a.sql_file:
                if not os.path.exists(a.sql_file):
                    sys.exit(f"FAIL: SQL file not found: {a.sql_file}")
                with open(a.sql_file, encoding="utf-8", errors="replace") as fh:
                    qtext = fh.read()
            elif a.query is not None:
                qtext = a.query
            else:
                qtext = sys.stdin.read()
            qtext = qtext.strip()
            if not qtext:
                sys.exit("FAIL: empty SQL query (pass QUERY, --file, stdin, or --schema)")
            # Split multi-statement SQL scripts cleanly (handles comments & semicolons inside strings)
            stmts, buf = [], ""
            for line in qtext.splitlines(keepends=True):
                buf += line
                if sqlite3.complete_statement(buf):
                    cleaned = "\n".join(l for l in buf.splitlines() if l.strip() and not l.lstrip().startswith("--")).strip()
                    if cleaned:
                        stmts.append(buf.strip())
                    buf = ""
            if buf.strip():
                cleaned = "\n".join(l for l in buf.splitlines() if l.strip() and not l.lstrip().startswith("--")).strip()
                if cleaned:
                    stmts.append(buf.strip())
            if not stmts:
                sys.exit("FAIL: no executable SQL statements found")
            for idx, stmt in enumerate(stmts, 1):
                if len(stmts) > 1 and not a.as_json:
                    print(f"-- statement {idx} --")
                cur = conn.execute(stmt)
                cols = [d[0] for d in (cur.description or [])]
                shown, total = 0, 0
                if cols and not a.as_json:
                    print("\t".join(cols))
                for row in cur:
                    total += 1
                    if a.limit and shown >= a.limit:
                        continue
                    shown += 1
                    if a.as_json:
                        print(json.dumps(dict(zip(cols, row)), ensure_ascii=False, default=str))
                    else:
                        print("\t".join("" if v is None else str(v).replace("\t", " ").replace("\r", " ").replace("\n", "\\n") for v in row))
                if a.limit and total > shown:
                    print(f"[truncated: showed {shown}/{total} rows; pass --limit 0 for all]")
        except sqlite3.Error as e:
            msg = str(e)
            hint = ""
            if "no such column" in msg.lower() or "no such table" in msg.lower():
                h_lines = []
                m = re.search(r"no such column:\s*([A-Za-z_][A-Za-z0-9_]*)", msg)
                if m:
                    h_lines.append(f"  hint: '{m.group(1)}' is not a top-level SQL column; query extra JSON keys via json_extract(raw_json, '$.{m.group(1)}')")
                try:
                    ecols = [r[1] for r in conn.execute("PRAGMA table_info(events)").fetchall()]
                    if ecols:
                        h_lines.append(f"  events columns: {', '.join(ecols)}")
                    srows = conn.execute("SELECT raw_json FROM events WHERE is_wrapper=0 LIMIT 3").fetchall() or conn.execute("SELECT raw_json FROM events LIMIT 3").fetchall()
                    ekeys = sorted({k for (rj,) in srows for k in jloads(rj).keys()} - set(ecols))
                    if ekeys:
                        h_lines.append(f"  raw_json extra keys: {', '.join(ekeys)}")
                    vcols = [r[1] for r in conn.execute("PRAGMA vault.table_info(artefacts)").fetchall()]
                    if vcols:
                        h_lines.append(f"  vault.artefacts columns: {', '.join(vcols)}")
                except sqlite3.Error:
                    pass
                if h_lines:
                    hint = "\n" + "\n".join(h_lines)
            sys.exit(f"FAIL: SQL error: {msg}{hint}")
        finally:
            conn.close()
        return

    if a.mode == "stats":
        conn = open_ledger_db(a.ledger)
        try:
            total = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            sessions = conn.execute("SELECT COUNT(DISTINCT session) FROM events WHERE session IS NOT NULL AND session != ''").fetchone()[0]
            actors = conn.execute("SELECT COUNT(DISTINCT actor) FROM events WHERE actor IS NOT NULL AND actor != ''").fetchone()[0]
            kinds = conn.execute("SELECT kind, COUNT(*) AS c FROM events GROUP BY kind ORDER BY c DESC").fetchall()
        finally:
            conn.close()
        print(f"records: {total}  sessions: {sessions}  actors: {actors}")
        for k, c in kinds:
            print(f"  {k}: {c}")
        return

    if a.mode == "grep":
        rx, n_ev, n_v, scanned_ev, encoded_ev, scanned_v = re.compile(a.pattern, re.I), 0, 0, 0, 0, 0
        def _grep_hay(r: dict) -> str:
            meta = " ".join(str(r.get(k)) for k in ("actor", "ua", "method", "status") if r.get(k) is not None)
            return f"{meta} {record_text(r, ' ')}".strip()
        conn = open_ledger_db(a.ledger)
        try:
            cur = conn.execute("SELECT raw_json FROM events WHERE kind = ? ORDER BY rid_num", (a.kind,)) if a.kind else conn.execute("SELECT raw_json FROM events ORDER BY rid_num")
            for (rj,) in cur:
                scanned_ev += 1
                r = jloads(rj)
                hay = _grep_hay(r)
                uhay = unq(hay)
                if not r.get("decoded") and has_encoded_blob(uhay):
                    encoded_ev += 1
                if rx.search(uhay):
                    n_ev += 1
                    if n_ev <= a.limit:
                        print(f"{r['id']} {r.get('ts')} {r.get('kind')} {r.get('status')}/{r.get('bytes')}B :: {uhay[:300]}")
        finally:
            conn.close()
        if not a.no_vault and a.vault and os.path.exists(a.vault):
            vconn = open_vault(a.vault)
            try:
                for sha, vname, recs_j, content in vconn.execute(
                    "SELECT sha256, name, records_json, content FROM artefacts WHERE kind = 'text' AND content IS NOT NULL"
                ):
                    scanned_v += 1
                    if rx.search(content):
                        n_v += 1
                        if (n_ev + n_v) <= a.limit + 20:
                            hit_line = next((l.strip() for l in content.splitlines() if rx.search(l)), "")
                            print(f"VAULT {sha[:12]} name={vname!r} recs={json.loads(recs_j)[:4]} :: {hit_line[:240]}")
            finally:
                vconn.close()
        enc_note = f" | encoded_blob_events={encoded_ev} (0 matches does not prove absence inside un-decoded blobs)" if encoded_ev else ""
        print(f"[matches: {n_ev + n_v} (events={n_ev}, vault={n_v}) | scanned: {scanned_ev} events, {scanned_v} vault texts{enc_note}]")
        return

    if a.mode == "decode":
        if not a.all and not a.ids:
            sys.exit("FAIL: provide R##### record IDs or --all")
        if a.all:
            conn = open_ledger_db(a.ledger)
            try:
                recs_iter = [(rid, jloads(rj)) for rid, rj in conn.execute("SELECT id, raw_json FROM events WHERE is_wrapper=0 ORDER BY rid_num")]
            finally:
                conn.close()
        else:
            found_map = fetch_ledger_by_ids(a.ledger, a.ids)
            recs_iter = [(rid, found_map.get(rid)) for rid in a.ids]
        decoded_n, stored_n, recs_hit = 0, 0, 0
        for rid, r in recs_iter:
            if r is None:
                print(f"{rid}: not in ledger")
                continue
            blobs = decode_blobs_in_text(unq(record_text(r, " ")))
            if not blobs:
                continue
            recs_hit += 1
            if not a.all:
                print(f"=== {rid} ===")
            for idx, (label, data) in enumerate(blobs, 1):
                decoded_n += 1
                v_note = ""
                if a.to_vault:
                    sha, n, _, _, created, fname, _ = vault_store(a.vault, data, f"{rid}_{label}_{idx}", [rid], f"decoded:{label} from {rid}")
                    if created:
                        stored_n += 1
                    v_note = f"  -> vault:{fname} (sha256={sha[:12]})"
                if not a.all:
                    txt = data.decode("utf-8", "replace")
                    print(f"[{label}] {len(data)}B{v_note}")
                    print(_trunc(txt, a.limit, "pass --to-vault or --limit 0"))
        if a.all or a.to_vault:
            print(f"[decoded={decoded_n} across {recs_hit} records" + (f" | new_in_vault={stored_n} -> {a.vault}" if a.to_vault else "") + "]")
        return

    if a.mode == "verify":
        if not os.path.exists(a.file):
            sys.exit(f"FAIL: file not found: {a.file}")
        with open(a.file, encoding="utf-8", errors="replace") as fh:
            raw_text = fh.read()
        marker = "\n\n---\n\n## Evidence Appendix (Auto-Verified)"
        text = raw_text.split(marker, 1)[0]
        if not text.strip():
            sys.exit(f"FAIL: empty file: {a.file}")
        cited = sorted({f"R{m.group(1)}" for m in REC_RE.finditer(text)}, key=rid_num)
        existing = ledger_existing_ids(a.ledger, cited)
        invalid, valid = [i for i in cited if i not in existing], [i for i in cited if i in existing]
        f_cited = sorted({f"F{m.group(1)}" for m in FACT_RE.finditer(text)}, key=rid_num) if F else []
        f_invalid, f_valid = [i for i in f_cited if i not in F], [i for i in f_cited if i in F]
        fact_note = f"  facts: {len(f_valid)}/{len(f_cited)}" if f_cited else ""
        print(f"file: {a.file}  cited: {len(cited)}  valid: {len(valid)}  invalid: {len(invalid)}{fact_note}")
        if invalid:
            print("INVALID IDs: " + ", ".join(invalid)); sys.exit(1)
        if f_invalid:
            print("INVALID F-IDs: " + ", ".join(f_invalid)); sys.exit(1)
        if len(valid) < a.min_cited:
            sys.exit(f"FAIL: {len(valid)} valid citations < --min-cited {a.min_cited}")
        if a.chunk:
            if not os.path.exists(a.chunk):
                sys.exit(f"FAIL: chunk file not found: {a.chunk}")
            with open(a.chunk, encoding="utf-8", errors="replace") as fh:
                c_rows = [jloads(l) for l in fh if l.strip()]
            c_ids = {r["id"] for r in c_rows if r.get("id")}
            if c_ids:
                num_to_id = {rid_num(i): i for i in c_ids}
                exp_ids, cov_ids = expand_ids(text, num_to_id)
                exp_c, cov_c = exp_ids & c_ids, cov_ids & c_ids
                frac = len(cov_c) / len(c_ids)
                ro_n = len(cov_c - exp_c)
                print(f"chunk_coverage: {len(cov_c)}/{len(c_ids)} ({frac:.1%}, explicit={len(exp_c)}, range_only={ro_n})")
                if cov_c and (ro_n / len(cov_c)) >= 0.90:
                    print("WARN: >=90% of chunk coverage is range-only; verify collapsed ranges are truly repetitive noise")
                show_n = a.show_missing or (20 if frac < a.min_coverage else 0)
                if show_n and len(cov_c) < len(c_ids):
                    missing = sorted(rid_num(i) for i in (c_ids - cov_c))
                    spans, lo, prev = [], missing[0], missing[0]
                    for n in missing[1:]:
                        if n == prev + 1:
                            prev = n
                        else:
                            spans.append((lo, prev)); lo = prev = n
                    spans.append((lo, prev))
                    fmt = [f"{num_to_id[x]}..{num_to_id[y]} ({y - x + 1})" if y > x else num_to_id[x] for x, y in spans[:show_n]]
                    extra = f" (+{len(spans) - show_n} more ranges)" if len(spans) > show_n else ""
                    print(f"uncovered: {len(missing)} ids -> " + ", ".join(fmt) + extra)
                if frac < a.min_coverage:
                    sys.exit(f"FAIL: slice coverage {frac:.1%} < --min-coverage {a.min_coverage:.0%}")
                if a.min_explicit > 0:
                    if a.min_explicit <= 1.0:
                        exp_frac = len(exp_c) / len(c_ids)
                        if exp_frac < a.min_explicit:
                            sys.exit(f"FAIL: explicit chunk citations {len(exp_c)}/{len(c_ids)} ({exp_frac:.1%}) < --min-explicit {a.min_explicit:.0%}")
                    elif len(exp_c) < int(a.min_explicit):
                        sys.exit(f"FAIL: explicit chunk citations {len(exp_c)} < --min-explicit {int(a.min_explicit)}")
        if a.check_vault:
            ir_dir = os.path.dirname(os.path.abspath(a.ledger))
            bad_v = find_bad_vault_names(text, a.vault, ir_dir, a.vault_pattern)
            if bad_v:
                print("INVALID VAULT NAMES: " + ", ".join(bad_v))
                sys.exit(1)
            print("vault_names: clean")
        final_text = text
        if a.append_evidence and (valid or f_valid):
            L_sub = fetch_ledger_by_ids(a.ledger, valid)
            raws = raw_lines_batch(root, [L_sub[i] for i in valid if i in L_sub])
            lines = [marker + "\n"]
            for i in valid:
                r = L_sub[i]
                lines.append(f"- **`{i}`** (`{r.get('ts')}`, `{r.get('log')}:{r.get('ln')}`): `{raws.get(i,'').replace(chr(96), chr(39))[:1000]}`")
            if f_valid:
                lines.append("\n### Case Facts (Operator-Supplied)\n")
                for i in f_valid:
                    lines.append(f"- **`{i}`**: {F[i][:600]}")
            final_text = text.rstrip() + "\n".join(lines) + "\n"
            with open(a.file, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(final_text)
            print(f"appended Evidence Appendix ({len(valid)} records, {len(f_valid)} facts)")
        if a.check_secrets:
            leaks = find_secret_leaks(final_text if a.append_evidence else raw_text)
            if leaks:
                extra = " (note: Evidence Appendix echoes raw log lines verbatim)" if a.append_evidence else ""
                print(f"SECRET LEAKS{extra}:")
                for kind, tok in leaks:
                    print(f"  {kind}: {tok}")
                sys.exit(1)
            print("secret_gate: clean")
        return

    if a.mode == "assemble":
        files = sorted(glob.glob(os.path.join(a.sections, "*.md")), key=lambda p: os.path.basename(p))
        present = {}
        for p in files:
            m = re.match(r"^(\d{2})_", os.path.basename(p))
            if not m:
                print(f"WARN: skipping non-numbered section file {p}")
                continue
            present[m.group(1)] = p
        if not present:
            sys.exit(f"FAIL: no NN_*.md section files found in {a.sections}")
        if a.expect > 0:
            missing = [f"{i:02d}" for i in range(1, a.expect + 1) if f"{i:02d}" not in present]
            if missing:
                print("MISSING SECTIONS: " + ", ".join(missing))
                if not a.allow_missing:
                    sys.exit(1)
        stats_lines = []
        if os.path.exists(a.ledger):
            conn = open_ledger_db(a.ledger)
            try:
                total, active, t0, t1, lo, hi = conn.execute(
                    "SELECT COUNT(*), SUM(CASE WHEN is_wrapper=0 THEN 1 ELSE 0 END), "
                    "MIN(ts), MAX(ts), MIN(id), MAX(id) FROM events"
                ).fetchone()
            finally:
                conn.close()
            stats_lines.append(
                f"**Ledger:** `{a.ledger}` — {total:,} rows (`{lo}`..`{hi}`), "
                f"{active or 0:,} active / {total - (active or 0):,} wrapper, window `{t0}` .. `{t1}`."
            )
        if a.vault and os.path.exists(a.vault):
            vconn = open_vault(a.vault)
            try:
                vcnt = vconn.execute("SELECT COUNT(*) FROM artefacts").fetchone()[0]
            finally:
                vconn.close()
            stats_lines.append(f"**Artefacts:** {vcnt:,} entries in `{a.vault}` (read via `ir.py vault read <key>`; never executed).")
        vfiles = sorted(glob.glob(os.path.join(a.verify_dir, "chunk_*.json")))
        if vfiles:
            vtally = collections.Counter()
            for vf in vfiles:
                try:
                    for v_ in json.load(open(vf, encoding="utf-8")).get("verdicts", []):
                        vtally[v_.get("status", "UNKNOWN")] += 1
                except Exception:
                    pass
            if vtally:
                stats_lines.append(
                    f"**Adjudication:** {len(vfiles)} verdict files, {sum(vtally.values())} claims ("
                    + " / ".join(f"{vtally[k]} {k}" for k in sorted(vtally)) + ")."
                )
        rows_tbl = [f"| {k} | `{present[k].replace(os.sep, '/')}` | {os.path.getsize(present[k]):,} B |" for k in sorted(present)]
        marker = "\n\n---\n\n## Evidence Appendix (Auto-Verified)"
        body = []
        for k in sorted(present):
            txt = open(present[k], encoding="utf-8", errors="replace").read()
            if marker in txt:
                print(f"WARN: stripping embedded Evidence Appendix from {present[k]}")
                txt = txt.split(marker, 1)[0]
            body.append(txt.rstrip() + "\n")
        head = (
            f"# {a.title}\n\n"
            + ("\n".join(stats_lines) + "\n\n" if stats_lines else "")
            + "Assembled deterministically by `ir.py assemble`. "
            + "Validate with `ir.py verify ./.scratch/ir/IR_REPORT.md --check-vault --check-secrets --append-evidence` and `ir.py audit-disk`.\n\n"
            + "| § | File | Size |\n| :-- | :--- | ---: |\n"
            + "\n".join(rows_tbl)
            + "\n\n---\n"
        )
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(head + "\n" + "\n".join(body))
        print(f"assembled {a.out}: {os.path.getsize(a.out):,} B from {len(present)} sections")
        return


if __name__ == "__main__":
    main()
