CREATE SCHEMA IF NOT EXISTS mart;

CREATE OR REPLACE TABLE mart.yield_series AS
WITH flags AS (
    SELECT
        source_row_id,
        bool_or(action = 'exclude')                                   AS excluded,
        list(check_name ORDER BY check_name) FILTER (WHERE action = 'flag') AS dq_flags
    FROM dq.row_flags
    GROUP BY source_row_id
)
SELECT
    f.*,
    coalesce(fl.dq_flags, []) AS dq_flags     -- e.g. ['area_jump', 'ambiguous_unit']
FROM fact_crop_season AS f
LEFT JOIN flags AS fl USING (source_row_id)
WHERE NOT coalesce(fl.excluded, false);