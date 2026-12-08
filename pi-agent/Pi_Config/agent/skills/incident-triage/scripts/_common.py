"""Shared data-only helpers for incident-triage scripts."""
import bz2
import contextlib
import gzip
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.parse

try:
    import orjson as _orjson
except ImportError:
    _orjson = None

try:
    import zstandard as _zstd
except ImportError:
    _zstd = None

DEFAULT_LEDGER = os.path.join(".scratch", "ir", "ledger.sqlite")
DEFAULT_VAULT = os.path.join(".scratch", "ir", "artefacts", "vault.sqlite")
PAYLOAD_FIELDS = ("action", "target", "url", "cmd", "detail", "payload", "decoded")
COMPRESSED_EXTS = (".gz", ".bz2", ".zst", ".zstd")

REC_RE = re.compile(r"\bR(\d{4,})\b")
RANGE_RE = re.compile(r"\bR(\d{4,})\s*(?:\.\.|–|—|-)\s*R(\d{4,})\b")


def jloads(s: str | bytes) -> dict:
    return _orjson.loads(s) if _orjson is not None else json.loads(s)


@contextlib.contextmanager
def open_text_auto(path: str):
    """Open plain, .gz, .bz2, or .zst text files for line-by-line reading."""
    low = path.lower()
    if low.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
            yield fh
        return
    if low.endswith(".bz2"):
        with bz2.open(path, "rt", encoding="utf-8", errors="replace") as fh:
            yield fh
        return
    if low.endswith((".zst", ".zstd")):
        if _zstd is not None:
            with open(path, "rb") as raw_fh:
                with _zstd.ZstdDecompressor().stream_reader(raw_fh) as reader:
                    yield io.TextIOWrapper(reader, encoding="utf-8", errors="replace")
            return
        cmd = ["unzstd", "-qc"] if shutil.which("unzstd") else (["zstd", "-dcq"] if shutil.which("zstd") else None)
        if not cmd:
            raise OSError(f"cannot read .zst ({path}); install 'zstandard' or unzstd/zstd, or decompress to ./.scratch/ir/raw/")
        proc = subprocess.Popen([*cmd, path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            assert proc.stdout is not None
            yield io.TextIOWrapper(proc.stdout, encoding="utf-8", errors="replace")
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait()
        return
    with open(path, encoding="utf-8", errors="replace") as fh:
        yield fh


def resolve_root(ledger_path: str) -> str:
    parts = os.path.abspath(ledger_path).split(os.sep)
    return (os.sep.join(parts[: parts.index(".scratch")]) or os.sep) if ".scratch" in parts else os.getcwd()


def unq(s: str, rounds: int = 4) -> str:
    s = s or ""
    for _ in range(rounds):
        t = urllib.parse.unquote(s)
        if t == s:
            break
        s = t
    return s


def record_text(r: dict, sep: str = "\n") -> str:
    parts = []
    for k in PAYLOAD_FIELDS:
        v = r.get(k)
        if v:
            parts.append(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
    return sep.join(parts)


def rid_num(rid: str) -> int:
    """Numeric sort/comparison key for R##### / F#### IDs (fast-path without regex, safe past 99,999)."""
    if rid and len(rid) >= 2 and rid[0] in ("R", "F") and rid[1:].isdigit():
        return int(rid[1:])
    m = re.search(r"(\d+)$", rid or "")
    return int(m.group(1)) if m else -1


def expand_ids(text: str, num_to_id: dict[int, str]) -> tuple[set[str], set[str]]:
    """Return (explicit_ids, all_covered_ids) expanding declared R#####..R##### ranges."""
    explicit = {f"R{m.group(1)}" for m in REC_RE.finditer(text)}
    covered = set(explicit)
    for m in RANGE_RE.finditer(text):
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo <= hi and (hi - lo) <= 50000:
            covered.update(num_to_id[n] for n in range(lo, hi + 1) if n in num_to_id)
    return explicit, covered


def is_wrapper(r: dict, field: str = "is_wrapper") -> bool:
    return bool(r.get(field))


def _create_ledger_indexes(conn: sqlite3.Connection):
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_rid_num ON events(rid_num)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_session ON events(session)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_wrapper ON events(is_wrapper)")


def open_ledger_db(path: str, create: bool = False, create_indexes: bool = True) -> sqlite3.Connection:
    if not create and not os.path.exists(path):
        sys.exit(f"ledger not found: {path}")
    if create:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.execute("PRAGMA cache_size=-131072")
    conn.execute("PRAGMA temp_store=MEMORY")
    if create:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            "id TEXT PRIMARY KEY, rid_num INTEGER NOT NULL, ts TEXT, kind TEXT, "
            "actor TEXT, session TEXT, status TEXT, bytes INTEGER, "
            "is_wrapper INTEGER NOT NULL DEFAULT 0, log TEXT, ln INTEGER, ln_end INTEGER, "
            "offset INTEGER, raw_json TEXT NOT NULL)"
        )
        if create_indexes:
            _create_ledger_indexes(conn)
    return conn


def import_jsonl_to_ledger(lines, db_path: str, wrapper_field: str = "is_wrapper", append: bool = False) -> int:
    """Bulk-load JSONL lines into indexed ledger.sqlite (fresh builds stage in /tmp, index at end, copy once)."""
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    tmp_path = None
    if append and os.path.exists(db_path):
        work_path = db_path
        conn = open_ledger_db(work_path, create=True, create_indexes=True)
        conn.execute("PRAGMA synchronous=NORMAL")
    else:
        fd, tmp_path = tempfile.mkstemp(prefix="ir_ledger_", suffix=".sqlite")
        os.close(fd)
        os.remove(tmp_path)
        work_path = tmp_path
        conn = sqlite3.connect(work_path, timeout=30)
        conn.execute("PRAGMA page_size=16384")
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA cache_size=-131072")
        conn.execute("PRAGMA locking_mode=EXCLUSIVE")
        conn.execute(
            "CREATE TABLE events ("
            "id TEXT PRIMARY KEY, rid_num INTEGER NOT NULL, ts TEXT, kind TEXT, "
            "actor TEXT, session TEXT, status TEXT, bytes INTEGER, "
            "is_wrapper INTEGER NOT NULL DEFAULT 0, log TEXT, ln INTEGER, ln_end INTEGER, "
            "offset INTEGER, raw_json TEXT NOT NULL)"
        )

    sql = (
        "INSERT OR REPLACE INTO events "
        "(id, rid_num, ts, kind, actor, session, status, bytes, is_wrapper, log, ln, ln_end, offset, raw_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    batch, total = [], 0
    try:
        for line in lines:
            if not line:
                continue
            raw_s = line.strip() if isinstance(line, str) else line.decode("utf-8", "replace").strip()
            if not raw_s:
                continue
            try:
                r = jloads(line if isinstance(line, bytes) else raw_s)
            except Exception:
                continue
            rid = r.get("id")
            if not rid:
                continue
            st = r.get("status")
            bt = r.get("bytes")
            batch.append((
                rid, rid_num(rid), r.get("ts"), r.get("kind"), r.get("actor"), r.get("session"),
                str(st) if st is not None else None, bt if isinstance(bt, int) else None,
                1 if r.get(wrapper_field) else 0, r.get("log"),
                r.get("ln") if isinstance(r.get("ln"), int) else None,
                r.get("ln_end") if isinstance(r.get("ln_end"), int) else None,
                r.get("offset") if isinstance(r.get("offset"), int) else None,
                raw_s,
            ))
            if len(batch) >= 50000:
                conn.executemany(sql, batch)
                total += len(batch)
                batch.clear()
        if batch:
            conn.executemany(sql, batch)
            total += len(batch)
        if tmp_path is not None:
            _create_ledger_indexes(conn)
            conn.execute("ANALYZE")
            conn.commit()
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.execute("PRAGMA locking_mode=NORMAL")
        else:
            conn.execute("ANALYZE")
            conn.commit()
    except Exception:
        conn.close()
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise
    conn.close()
    if tmp_path is not None:
        for suf in ("", "-wal", "-shm"):
            old_p = db_path + suf
            if os.path.exists(old_p):
                os.remove(old_p)
        shutil.copyfile(tmp_path, db_path)
        os.remove(tmp_path)
    return total


def load_ledger(path: str, exclude_wrappers: bool = False, wrapper_field: str = "is_wrapper") -> tuple[list[dict], int]:
    """Load records from indexed ledger.sqlite."""
    conn = open_ledger_db(path)
    try:
        if exclude_wrappers and wrapper_field == "is_wrapper":
            wrappers = conn.execute("SELECT COUNT(*) FROM events WHERE is_wrapper != 0").fetchone()[0]
            rows = conn.execute("SELECT raw_json FROM events WHERE is_wrapper = 0 ORDER BY rid_num").fetchall()
            return [jloads(r[0]) for r in rows], wrappers
        rows = conn.execute("SELECT raw_json FROM events ORDER BY rid_num").fetchall()
    finally:
        conn.close()
    recs, wrappers = [], 0
    for (rj,) in rows:
        r = jloads(rj)
        if exclude_wrappers and is_wrapper(r, wrapper_field):
            wrappers += 1
            continue
        recs.append(r)
    return recs, wrappers


def fetch_ledger_by_ids(path: str, ids: list[str]) -> dict[str, dict]:
    """O(log N) lookup by record IDs on ledger.sqlite."""
    uniq = list(dict.fromkeys(ids))
    if not uniq:
        return {}
    out = {}
    conn = open_ledger_db(path)
    try:
        for i in range(0, len(uniq), 900):
            chunk = uniq[i : i + 900]
            ph = ",".join("?" * len(chunk))
            for rid, rj in conn.execute(f"SELECT id, raw_json FROM events WHERE id IN ({ph})", chunk):
                out[rid] = jloads(rj)
    finally:
        conn.close()
    return out


def ledger_existing_ids(path: str, ids: list[str]) -> set[str]:
    """Check which IDs exist in ledger.sqlite in O(log N) without loading all rows."""
    uniq = list(dict.fromkeys(ids))
    if not uniq:
        return set()
    found = set()
    conn = open_ledger_db(path)
    try:
        for i in range(0, len(uniq), 900):
            chunk = uniq[i : i + 900]
            ph = ",".join("?" * len(chunk))
            found.update(r[0] for r in conn.execute(f"SELECT id FROM events WHERE id IN ({ph})", chunk))
    finally:
        conn.close()
    return found


def printable_ratio(b: bytes) -> float:
    return (sum(32 <= c < 127 or c in (9, 10, 13) for c in b) / len(b)) if b else 0.0


def classify_payload(data: bytes) -> tuple[str, str]:
    """Return (kind, ext) based on magic bytes or printability."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("image", "png")
    if len(data) >= 4 and data[:3] == b"\xff\xd8\xff" and (data[3] in (0xDB, 0xEE) or 0xE0 <= data[3] <= 0xEF):
        return ("image", "jpg")
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ("image", "gif")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("image", "webp")
    if data.startswith(b"BM") and len(data) >= 14 and data[6:10] == b"\x00\x00\x00\x00":
        return ("image", "bmp")
    if data.startswith((b"\x7fELF", b"PK\x03\x04", b"%PDF-", b"\x1f\x8b")) or (data.startswith(b"MZ") and b"PE\x00\x00" in data[:512]) or printable_ratio(data[:4096]) < 0.80:
        return ("binary", "bin")
    return ("text", "txt")


def load_vault_meta(vault_path: str = DEFAULT_VAULT) -> list[dict]:
    """Read artefact metadata rows (without payloads) from vault.sqlite if present."""
    if not os.path.exists(vault_path):
        return []
    conn = sqlite3.connect(vault_path, timeout=30)
    try:
        rows = conn.execute("SELECT sha256, name, kind, ext, bytes, records_json, note FROM artefacts ORDER BY bytes DESC").fetchall()
    finally:
        conn.close()
    return [
        {"sha256": r[0], "name": r[1], "kind": r[2], "ext": r[3], "bytes": r[4], "records": json.loads(r[5]), "note": r[6]}
        for r in rows
    ]


def load_vault_texts(vault_path: str = DEFAULT_VAULT) -> list[dict]:
    """Read text artefacts (kind='text') directly from vault.sqlite."""
    if not os.path.exists(vault_path):
        return []
    conn = sqlite3.connect(vault_path, timeout=30)
    try:
        rows = conn.execute("SELECT sha256, name, records_json, content FROM artefacts WHERE kind = 'text' AND content IS NOT NULL").fetchall()
    finally:
        conn.close()
    return [
        {"sha256": r[0], "name": r[1], "records": json.loads(r[2]), "text": r[3]}
        for r in rows
    ]
