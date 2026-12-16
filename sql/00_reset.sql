-- Drop in dependency order: the fact table points at the lookups, so it goes first.
-- DuckDB won't drop a table that another table references.
DROP TABLE IF EXISTS fact_crop_season;
DROP TABLE IF EXISTS dim_district;
DROP TABLE IF EXISTS dim_crop;
DROP TABLE IF EXISTS dim_season;
DROP TABLE IF EXISTS mart.yield_series;