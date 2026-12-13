#!/usr/bin/env python3
"""End-to-end self-test for incident-triage scripts.

Runs chunk_ledger.py, ir.py, rollup_tables.py, and verify_findings.py against a
synthetic fixture in a temp directory and asserts core invariants. Run after
editing local copies under ./.scratch/ir/tools/.
"""
import gzip
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def run_tool(script: str, args: list[str], cwd: str, expect_ok: bool = True, stdin_bytes: bytes | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run([sys.executable, "-B", os.path.join(HERE, script), *args], cwd=cwd, input=stdin_bytes, capture_output=True)
    stdout, stderr = proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")
    if expect_ok and proc.returncode != 0:
        sys.exit(f"FAIL {script} {args}:\n{stdout}\n{stderr}")
    if not expect_ok and proc.returncode == 0:
        sys.exit(f"FAIL expected non-zero from {script} {args}:\n{stdout}")
    return subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        ir_dir = os.path.join(tmp, ".scratch", "ir")
        os.makedirs(os.path.join(ir_dir, "findings"), exist_ok=True)
        raw_path = os.path.join(tmp, "sample.log")

        rows, raw_lines = [], []
        def add(kind, cmd, status=200, nbytes=120, session="S001", actor="192.0.2.5", **extra):
            idx = len(rows) + 1
            rid = f"R{idx:05d}"
            raw_lines.append(f"{rid} {actor} {status} {nbytes} {cmd}")
            rows.append({"id": rid, "ts": f"2026-01-01T00:{idx:02d}:00Z", "kind": kind, "cmd": cmd,
                         "status": status, "bytes": nbytes, "actor": actor, "session": session, "log": "sample.log", "ln": idx, **extra})

        for i in range(8):
            add("web-req", f"GET /probe?id={i}", status=404, nbytes=99)
        add("web-req", "GET /probe?id=8&q=%252Fetc%252Fhosts", status=200, nbytes=45000)  # modal outlier + bulk pull + double-encoded URL
        add("exec-shell", "echo aWQ7IGhvc3RuYW1lOyBjYXQgL2V0Yy9ob3N0cw== | base64 -d", status=200, nbytes=300, session="S002", decoded="curl http://10.9.8.7/p")
        add("file-write", "GET /ub/mike/2fa/www-ttalloc-tools.V2/export-tt-databases write drop.sh", status=200, nbytes=200, session="S002")
        add("exec-shell", "cat /etc/hosts # hit target.internal.local:8443 and benign.local 200", status=200, nbytes=500, session="S002", custom_tag="preserved_field", ua="Mozilla/5.0 (Windows NT 10.0; Win64; x64) CustomMarker/9.9")
        # Multi-line raw log record (ln..ln_end) to test RAW_VERIFIED across spans
        raw_lines.append("R00013 extra_multiline_detail_token_xyz")
        rows[-1]["ln_end"] = len(raw_lines)

        # Test .gz raw log reading via open_text_auto()
        gz_path = os.path.join(tmp, "rotated.log.gz")
        with gzip.open(gz_path, "wt", encoding="utf-8") as fh:
            fh.write("R00013 gz_rotated_log_line_verified\n")
        add("web-req", "GET /rotated", status=200, nbytes=150, session="S002")
        rows[-1]["log"] = "rotated.log.gz"
        rows[-1]["ln"] = 1

        with open(raw_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(raw_lines) + "\n")
        # Import JSONL stream into indexed ledger.sqlite via ir.py import-ledger
        jsonl_bytes = ("\n".join(json.dumps(r) for r in rows) + "\n").encode("utf-8")
        imp_out = run_tool("ir.py", ["import-ledger"], tmp, stdin_bytes=jsonl_bytes).stdout
        assert f"imported {len(rows)} records" in imp_out, imp_out

        # 1. Chunking, sweep/outlier detection, median_record_bytes, custom field preservation, + tiered slicing
        run_tool("chunk_ledger.py", [], tmp)
        with open(os.path.join(ir_dir, "chunks", "manifest.json"), encoding="utf-8") as fh:
            manifest = json.load(fh)
        assert manifest["runs_detected"] == 1 and manifest["total_records"] == len(rows) and manifest["median_record_bytes"] > 0
        c01 = os.path.join(ir_dir, "chunks", manifest["chunks"][0]["file"])
        with open(c01, encoding="utf-8") as fh:
            c01_txt = fh.read()
            assert "preserved_field" in c01_txt, "compact() dropped custom ledger field"
            assert "CustomMarker/9.9" in c01_txt, "compact() silently truncated User-Agent at 32 chars"
        # Verify --tier-field produces unified manifest with prefixed run_ids matching runs.json
        tier_out = os.path.join(tmp, "chunks_tiered")
        run_tool("chunk_ledger.py", ["--tier-field", "session", "--tier-cap", "S001=5", "--out", tier_out], tmp)
        with open(os.path.join(tier_out, "manifest.json"), encoding="utf-8") as fh:
            tman = json.load(fh)
        with open(os.path.join(tier_out, "runs.json"), encoding="utf-8") as fh:
            truns = {rn["run_id"] for rn in json.load(fh)}
        assert tman["total_records"] == len(rows) and tman["chunk_count"] >= 3
        for tc in tman["chunks"]:
            assert all(rid in truns for rid in tc["run_ids"]), f"unmatched run_id in {tc}"

        # 2. Evidence reader (including sibling runs.json in slice, orientation, & .gz raw log), vault sink
        os.makedirs(os.path.join(ir_dir, "helpers"), exist_ok=True)
        with open(os.path.join(ir_dir, "helpers", "demo_decoder.py"), "w", encoding="utf-8") as fh:
            fh.write('"""Decode demo payloads."""\n')
        slice_out = run_tool("ir.py", ["slice", c01], tmp).stdout
        assert "records:" in slice_out and "RUN001" in slice_out, slice_out
        orient_out = run_tool("ir.py", ["orientation"], tmp).stdout
        assert "## Live Workspace Orientation" in orient_out and "`events` columns:" in orient_out and "`raw_json` extra keys" in orient_out and "`demo_decoder.py` — Decode demo payloads." in orient_out, orient_out
        os.remove(os.path.join(ir_dir, "helpers", "demo_decoder.py"))
        assert "GET /probe?id=8" in run_tool("ir.py", ["rec", "R00009"], tmp).stdout
        compact_out = run_tool("ir.py", ["rec", "--compact", "R00009", "R00010"], tmp).stdout
        assert "R00009" in compact_out and "bytes=45000" in compact_out and "/etc/hosts" in compact_out and "R00010" in compact_out, compact_out
        unq_out = run_tool("ir.py", ["rec", "-u", "R00009"], tmp).stdout
        assert "/etc/hosts" in unq_out and "raw[" not in unq_out, unq_out
        assert "gz_rotated_log_line_verified" in run_tool("ir.py", ["rec", "R00013"], tmp).stdout
        assert "R00010" in run_tool("ir.py", ["grep", "10\\.9\\.8\\.7"], tmp).stdout
        assert "R00001" in run_tool("ir.py", ["grep", "192\\.0\\.2\\.5"], tmp).stdout
        assert f"records: {len(rows)}" in run_tool("ir.py", ["stats"], tmp).stdout

        arts_dir = os.path.join(ir_dir, "artefacts")
        q_txt = run_tool("ir.py", ["vault", "put", "--name", "drop.sh", "--rec", "R00011"], tmp, stdin_bytes=b"#!/bin/sh\npassword=SuperSecret99!\npwd = os.getcwd()\npassword = args.password\necho hi dc02.internal.corp:389\n").stdout
        assert "text/txt" in q_txt and "stored" in q_txt
        # Re-inserting same bytes deduplicates and merges record IDs
        q_dup = run_tool("ir.py", ["vault", "put", "--name", "drop.sh", "--rec", "R00012"], tmp, stdin_bytes=b"#!/bin/sh\npassword=SuperSecret99!\npwd = os.getcwd()\npassword = args.password\necho hi dc02.internal.corp:389\n").stdout
        assert "deduped" in q_dup
        # Different payload with colliding name auto-suffixes cleanly
        q_col = run_tool("ir.py", ["vault", "put", "--name", "drop.sh", "--rec", "R00012"], tmp, stdin_bytes=b"#!/bin/sh\necho variant2\n").stdout
        assert "collision" in q_col and "drop__" in q_col, q_col
        # Text artefacts are directly SQL-queryable in vault.sqlite
        import sqlite3
        conn = sqlite3.connect(os.path.join(arts_dir, "vault.sqlite"))
        try:
            hit = conn.execute("SELECT name FROM artefacts WHERE content LIKE '%dc02.internal.corp%'").fetchone()
            assert hit and hit[0] == "drop.sh", "SQL content search on vault.sqlite failed"
        finally:
            conn.close()
        # vault read supports full text, --range, --grep (unmasked so analysts see exact evidence)
        rd_full = run_tool("ir.py", ["vault", "read", "drop.sh"], tmp).stdout
        assert "echo hi" in rd_full and "SuperSecret99!" in rd_full and "os.getcwd()" in rd_full, rd_full
        rd_rg = run_tool("ir.py", ["vault", "read", "drop.sh", "--range", "4:5", "--grep", "dc02"], tmp).stdout
        assert "L0005:" in rd_rg and "dc02.internal.corp" in rd_rg, rd_rg
        # ir.py vault grep searches all vaulted text artefacts
        vgr = run_tool("ir.py", ["vault", "grep", "password|dc02"], tmp).stdout
        assert "drop.sh L0002" in vgr and "SuperSecret99!" in vgr and "dc02.internal.corp" in vgr, vgr
        # ir.py grep searches vault.sqlite text by default and does NOT cry wolf on long plain URL paths
        vgrep = run_tool("ir.py", ["grep", "dc02\\.internal\\.corp"], tmp).stdout
        assert "VAULT " in vgrep and "vault=1" in vgrep and "encoded_blob_events=" not in vgrep, vgrep
        # ir.py decode decodes base64 payloads directly
        dec_out = run_tool("ir.py", ["decode", "R00010"], tmp).stdout
        assert "id; hostname; cat /etc/hosts" in dec_out, dec_out
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
        elf_bytes = b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 24
        assert "image/png" in run_tool("ir.py", ["vault", "put", "--name", "lure", "--rec", "R00011"], tmp, stdin_bytes=png_bytes).stdout
        assert "binary/bin" in run_tool("ir.py", ["vault", "put", "--name", "bin", "--rec", "R00011"], tmp, stdin_bytes=elf_bytes).stdout
        assert not os.path.exists(os.path.join(arts_dir, "exported")), "unasked export on disk"
        exp_out = run_tool("ir.py", ["vault", "export", "lure"], tmp).stdout
        assert ".quarantine.png" in exp_out and any(f.endswith(".quarantine.png") for f in os.listdir(os.path.join(arts_dir, "exported")))
        # export --out creates missing parent directories automatically
        nested_out = os.path.join(tmp, "out_sub", "nested", "lure.quarantine.png")
        run_tool("ir.py", ["vault", "export", "lure", "--out", nested_out], tmp)
        assert os.path.exists(nested_out)
        assert "drop.sh" in run_tool("ir.py", ["vault", "list", "drop"], tmp).stdout
        vlim = run_tool("ir.py", ["vault", "list", "--limit", "1"], tmp).stdout
        assert "showing 1; pass --limit 0" in vlim, vlim
        rlim = run_tool("ir.py", ["rec", "-u", "R00009", "--limit", "12"], tmp).stdout
        assert "[truncated: showed 12/" in rlim, rlim
        # Read-only ir.py sql over events + attached vault.artefacts
        schema_out = run_tool("ir.py", ["sql", "--schema"], tmp).stdout
        assert "[main.events]" in schema_out and "[vault.artefacts]" in schema_out, schema_out
        sql_out = run_tool("ir.py", ["sql", "--json", "SELECT name, bytes FROM vault.artefacts WHERE name='drop.sh'"], tmp).stdout
        assert '"name": "drop.sh"' in sql_out, sql_out
        qfile = os.path.join(tmp, "q.sql")
        with open(qfile, "w", encoding="utf-8") as fh:
            fh.write("-- multi-statement query test\nSELECT COUNT(*) AS n FROM events WHERE status = '200';\nSELECT COUNT(*) AS a FROM vault.artefacts;\n")
        q_out = run_tool("ir.py", ["sql", "--file", qfile], tmp).stdout
        assert "-- statement 1 --" in q_out and "-- statement 2 --" in q_out and "5" in q_out.splitlines(), q_out
        slice_sql = run_tool("ir.py", ["sql", "--chunk", c01, "SELECT COUNT(*) AS n FROM slice"], tmp).stdout
        assert str(len(rows)) in slice_sql.splitlines(), slice_sql
        bad_col = run_tool("ir.py", ["sql", "SELECT url FROM events LIMIT 1"], tmp, expect_ok=False)
        assert "json_extract(raw_json, '$.url')" in bad_col.stderr and "events columns:" in bad_col.stderr and "raw_json extra keys:" in bad_col.stderr, bad_col.stderr
        bad_tbl = run_tool("ir.py", ["sql", "SELECT * FROM records LIMIT 1"], tmp, expect_ok=False)
        assert "events columns:" in bad_tbl.stderr and "vault.artefacts columns:" in bad_tbl.stderr, bad_tbl.stderr
        run_tool("ir.py", ["sql", "DELETE FROM events"], tmp, expect_ok=False)

        # 3. Findings verification, --chunk coverage gate, idempotent --append-evidence, digest/leads/conflicts
        f1 = os.path.join(ir_dir, "findings", "chunk_c01.md")
        f2 = os.path.join(ir_dir, "findings", "chunk_c02.md")
        with open(f1, "w", encoding="utf-8") as fh:
            fh.write(
                "## Findings\nOutlier at R00009 plus decoded pivot at R00010.\n"
                "Collapsed probes R00001..R00008. Outlier at R00009 `GET /probe?id=8`. "
                "Decoded R00010..R00013 `target.internal.local:8443`.\n"
                "## Claims\nC1: R00009 `GET /probe?id=8` returned 45000B.\n"
                "## Checked and absent\n- No `mimikatz` observed.\n"
                "## Leads\n- Trace `10.9.8.7` across firewall logs.\n"
            )
        with open(f2, "w", encoding="utf-8") as fh:
            fh.write(
                "## Findings\n"
                "Multi-line raw check R00012 `extra_multiline_detail_token_xyz`.\n"
                "Misattributed start-of-record quote R00001 `GET /probe?id=8`.\n"
                "## Claims\nC1: R00012\n"
                "## Leads\n- Trace `10.9.8.7` across firewall logs.\n"
            )
        run_tool("ir.py", ["verify", f1, "--chunk", c01, "--min-coverage", "0.9", "--min-explicit", "3"], tmp)
        run_tool("ir.py", ["verify", f1, "--chunk", c01, "--min-coverage", "0.9", "--min-explicit", "0.3"], tmp)
        run_tool("ir.py", ["verify", f1, "--chunk", c01, "--min-coverage", "0.9", "--min-explicit", "0.9"], tmp, expect_ok=False)
        miss_res = run_tool("ir.py", ["verify", f1, "--chunk", os.path.join(tmp, "no_such_chunk.jsonl")], tmp, expect_ok=False)
        assert "FAIL: chunk file not found" in miss_res.stderr and "Traceback" not in miss_res.stderr, miss_res.stderr
        weak = os.path.join(ir_dir, "findings", "weak.md")
        with open(weak, "w", encoding="utf-8") as fh:
            fh.write("Only saw R00001.\n")
        weak_res = run_tool("ir.py", ["verify", weak, "--chunk", c01, "--min-coverage", "0.8"], tmp, expect_ok=False)
        assert "uncovered:" in weak_res.stdout and "R00002..R00013" in weak_res.stdout, weak_res.stdout
        os.remove(weak)

        rep = os.path.join(ir_dir, "IR_REPORT.md")
        facts_file = os.path.join(ir_dir, "facts.md")
        with open(facts_file, "w", encoding="utf-8") as fh:
            fh.write("# Case Facts\n- **F0001** (IT-ops, 2026-01-02): `192.0.2.5` is external.\n")
        assert "CASE FACT" in run_tool("ir.py", ["rec", "F0001"], tmp).stdout
        with open(rep, "w", encoding="utf-8") as fh:
            fh.write("# Report\nConfirmed outlier at R00009 (corroborated by F0001; password=[secret-withheld]).\n")
        run_tool("ir.py", ["verify", rep, "--check-vault", "--check-secrets", "--append-evidence"], tmp)
        run_tool("ir.py", ["verify", rep, "--check-vault", "--check-secrets", "--append-evidence"], tmp)
        with open(rep, encoding="utf-8") as fh:
            rep_txt = fh.read()
            assert rep_txt.count("## Evidence Appendix (Auto-Verified)") == 1, "--append-evidence duplicated"
            assert "Case Facts (Operator-Supplied)" in rep_txt and "F0001" in rep_txt
        # --check-vault catches fabricated slice-prefixed vault name; --check-secrets catches cleartext password
        bad_gate = os.path.join(ir_dir, "bad_gate.md")
        with open(bad_gate, "w", encoding="utf-8") as fh:
            fh.write("Cited R00001 and `c01_fake_blob.sh` with password=SuperSecret99!\n")
        run_tool("ir.py", ["verify", bad_gate, "--check-vault"], tmp, expect_ok=False)
        run_tool("ir.py", ["verify", bad_gate, "--check-secrets"], tmp, expect_ok=False)
        os.remove(bad_gate)
        # ir.py assemble merges sections/NN_*.md deterministically and strips embedded appendix
        sec_dir = os.path.join(ir_dir, "sections")
        os.makedirs(sec_dir, exist_ok=True)
        with open(os.path.join(sec_dir, "01_exec.md"), "w", encoding="utf-8") as fh:
            fh.write("## 1. Executive Summary\nSaw R00009.\n\n---\n\n## Evidence Appendix (Auto-Verified)\n- stale\n")
        asm_out = run_tool("ir.py", ["assemble", "--title", "Selftest Report", "--expect", "1"], tmp).stdout
        assert "assembled" in asm_out and "WARN: stripping embedded Evidence Appendix" in asm_out, asm_out
        assert "Selftest Report" in open(rep, encoding="utf-8").read() and "## Evidence Appendix" not in open(rep, encoding="utf-8").read()
        bad_f = os.path.join(ir_dir, "bad_f.md")
        with open(bad_f, "w", encoding="utf-8") as fh:
            fh.write("Claim R00001 and F9999.\n")
        run_tool("ir.py", ["verify", bad_f], tmp, expect_ok=False)
        # Without facts.md, literal tokens like F9999 in logs must NOT fail verify
        os.remove(facts_file)
        run_tool("ir.py", ["verify", bad_f], tmp)
        os.remove(bad_f)

        assert "total_bytes=" in run_tool("ir.py", ["digest"], tmp).stdout
        assert "unique_leads=1" in run_tool("ir.py", ["leads"], tmp).stdout

        # 4. Rollup tables + encoded_only from decoded field & vault.sqlite + port precision + coverage split
        run_tool("rollup_tables.py", ["--pattern", "drops=drop\\.sh"], tmp)
        with open(os.path.join(ir_dir, "rollup.json"), encoding="utf-8") as fh:
            rollup = json.load(fh)
        assert rollup["counts"]["bulk_pulls"] == 1 and rollup["counts"]["drops"] == 1 and rollup["counts"]["slices"] == 1
        assert rollup["decoded_sources"] == 3
        for reg in ("vault_artefacts.csv", "slice_index.csv", "written_paths.csv", "read_paths.csv", "accounts_touched.csv"):
            assert os.path.exists(os.path.join(ir_dir, "tables", reg)), f"missing register: {reg}"
        assert "10.9.8.7" in rollup["encoded_only_targets"] and "dc02.internal.corp" in rollup["encoded_only_targets"]
        with open(os.path.join(ir_dir, "tables", "targets.csv"), encoding="utf-8") as fh:
            tcsv = fh.read()
        assert "10.9.8.7" in tcsv and "dc02.internal.corp" in tcsv and "389" in tcsv and "8443" in tcsv
        assert "benign.local,1,0,,200," not in tcsv
        # Verify plaintext-only notice when no decoded fields or vault exist
        plain_ledger = os.path.join(tmp, "plain.sqlite")
        plain_bytes = (json.dumps({k: v for k, v in rows[0].items() if k != "decoded"}) + "\n").encode("utf-8")
        run_tool("ir.py", ["--ledger", plain_ledger, "import-ledger"], tmp, stdin_bytes=plain_bytes)
        plain_out = run_tool("rollup_tables.py", ["--ledger", plain_ledger, "--vault", os.path.join(tmp, "none.sqlite"), "--out", os.path.join(tmp, "t2"), "--rollup", os.path.join(tmp, "r2.json")], tmp).stdout
        assert "plaintext-only" in plain_out, f"missing plaintext-only notice:\n{plain_out}"

        run_tool("verify_findings.py", [], tmp)
        with open(os.path.join(ir_dir, "verify", "verify_summary.json"), encoding="utf-8") as fh:
            vs = json.load(fh)
        assert vs["covered_anywhere"] == len(rows) and vs["range_only_anywhere"] > 0 and vs["explicit_anywhere"] > 0
        assert vs["per_file"]["chunk_c02.md"]["RAW_VERIFIED"] == 1, f"multi-line RAW_VERIFIED failed: {vs['per_file']}"
        assert vs["per_file"]["chunk_c02.md"]["ATTRIB_MISMATCH"] == 1, f"ATTRIB_MISMATCH failed: {vs['per_file']}"
        with open(os.path.join(ir_dir, "verify", "COVERAGE.md"), encoding="utf-8") as fh:
            cov_md = fh.read()
        assert "-> `['R00009']`" in cov_md, f"global_find off-by-one regressed:\n{cov_md}"

        # 5. Disk safety audit (exported_on_disk notice, loose artefact fail, vacuous-root fail, nested .scratch fail, rogue .py, baseline, helpers/, --allow-dir)
        ad_ok = run_tool("ir.py", ["audit-disk"], tmp).stdout
        assert "exported_on_disk=1" in ad_ok and "EXPORTED_ON_DISK:" in ad_ok
        # Vacuous root (no ledger.sqlite) must fail loudly
        run_tool("ir.py", ["audit-disk", "--root", os.path.join(tmp, "out_sub")], tmp, expect_ok=False)
        # Loose .quarantine.txt directly in artefacts/ (bypassing vault) must fail
        lurker = os.path.join(arts_dir, "lurker.quarantine.txt")
        with open(lurker, "w", encoding="utf-8") as fh:
            fh.write("x")
        run_tool("ir.py", ["audit-disk"], tmp, expect_ok=False)
        os.remove(lurker)
        # Nested .scratch/ from wrong cwd must fail
        nested_sc = os.path.join(ir_dir, ".scratch")
        os.makedirs(nested_sc, exist_ok=True)
        run_tool("ir.py", ["audit-disk"], tmp, expect_ok=False)
        os.rmdir(nested_sc)
        rogue = os.path.join(ir_dir, "rogue.py")
        with open(rogue, "w", encoding="utf-8") as fh:
            fh.write("print('oops')\n")
        run_tool("ir.py", ["audit-disk"], tmp, expect_ok=False)
        bfile = os.path.join(ir_dir, "audit_baseline.txt")
        run_tool("ir.py", ["audit-disk", "--save-baseline", bfile], tmp)
        assert "baselined=1" in run_tool("ir.py", ["audit-disk", "--baseline", bfile], tmp).stdout
        os.remove(rogue); os.remove(bfile)
        helper_dir = os.path.join(ir_dir, "helpers")
        os.makedirs(helper_dir, exist_ok=True)
        with open(os.path.join(helper_dir, "dec.py"), "w", encoding="utf-8") as fh:
            fh.write("print('ok')\n")
        assert "helpers=1" in run_tool("ir.py", ["audit-disk"], tmp).stdout
        extra_dir = os.path.join(ir_dir, "custom_bin")
        os.makedirs(extra_dir, exist_ok=True)
        with open(os.path.join(extra_dir, "x.py"), "w", encoding="utf-8") as fh:
            fh.write("print('ok')\n")
        run_tool("ir.py", ["audit-disk"], tmp, expect_ok=False)
        run_tool("ir.py", ["audit-disk", "--allow-dir", "custom_bin"], tmp)

    print("SELFTEST PASS (all 5 scripts + invariants verified)")


if __name__ == "__main__":
    main()
