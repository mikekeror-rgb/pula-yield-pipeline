-- Build clean.crop_production: one row per raw row, text tidied, numbers typed.
-- No rows are dropped here. _row_id links each row back to raw.crop_production.

CREATE SCHEMA IF NOT EXISTS clean;

CREATE OR REPLACE TABLE clean.crop_production AS
SELECT
    _row_id,
    -- text: trim the ends and collapse repeated inner spaces
    regexp_replace(trim(State_Name),    '\s+', ' ', 'g')        AS state_name,
    upper(regexp_replace(trim(District_Name), '\s+', ' ', 'g')) AS district_name,
    trim(Season)                                                AS season,
    regexp_replace(trim(Crop),          '\s+', ' ', 'g')        AS crop,
    -- numbers: TRY_CAST gives NULL instead of crashing; blank '' becomes NULL first
    TRY_CAST(nullif(trim(Crop_Year), '')  AS INTEGER)           AS crop_year,
    TRY_CAST(nullif(trim(Area), '')       AS DOUBLE)            AS area_ha,
    TRY_CAST(nullif(trim(Production), '') AS DOUBLE)            AS production
FROM raw.crop_production;
