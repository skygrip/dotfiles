-- Starter query: search text artefacts inside ./.scratch/ir/artefacts/vault.sqlite.
-- Edit the LIKE pattern and run: python3 ./.scratch/ir/tools/ir.py sql --file ./.scratch/ir/queries/search_vault.sql
-- (Also works with DuckDB: duckdb -init ./.scratch/ir/queries/_setup.sql < ./.scratch/ir/queries/search_vault.sql)

SELECT
    substr(sha256, 1, 12) AS sha12,
    name,
    bytes,
    records_json
FROM vault.artefacts
WHERE kind = 'text'
  AND content LIKE '%PATTERN%'
ORDER BY bytes DESC;
