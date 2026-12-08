-- Starter DuckDB prelude — copy to ./.scratch/ir/queries/_setup.sql.
-- Run from repo root: duckdb -init ./.scratch/ir/queries/_setup.sql < ./.scratch/ir/queries/<query>.sql
-- (For standard SQLite queries without DuckDB, run `ir.py sql --file <query.sql>` directly — it auto-attaches `events` + `vault.artefacts`.)

ATTACH './.scratch/ir/ledger.sqlite' AS ledger_db (TYPE sqlite, READ_ONLY);
CREATE OR REPLACE VIEW events AS SELECT * FROM ledger_db.events;

-- Optional (uncomment once ./.scratch/ir/artefacts/vault.sqlite exists):
-- ATTACH './.scratch/ir/artefacts/vault.sqlite' AS vault (TYPE sqlite, READ_ONLY);
