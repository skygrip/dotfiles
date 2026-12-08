-- Starter query: hourly timeline rollup by kind, actor, and status/outcome.
-- Run with: python3 ./.scratch/ir/tools/ir.py sql --file ./.scratch/ir/queries/timeline_overview.sql
-- (Also works with DuckDB: duckdb -init ./.scratch/ir/queries/_setup.sql < ./.scratch/ir/queries/timeline_overview.sql)

SELECT
    substr(ts, 1, 13) AS hour_utc,
    kind,
    actor,
    status,
    count(*) AS events,
    min(id) AS first_id,
    max(id) AS last_id
FROM events
GROUP BY 1, 2, 3, 4
ORDER BY 1, events DESC
LIMIT 100;
