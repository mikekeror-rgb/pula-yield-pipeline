-- Lookup tables: one row per season, crop and district.
-- Runs after 01_clean.sql and before the fact table, which joins to these.
-- Each primary key makes DuckDB reject a duplicate season, crop or district.


-- 1. Seasons ------------------------------------------------------------------
-- A fixed list, not SELECT DISTINCT: this defines which seasons are valid. Built
-- from the data, a bad value would quietly become "valid".
-- is_whole_year: these crops hold the land all year, so adding their area to the
-- other seasons can count the same land twice.

CREATE OR REPLACE TABLE dim_season (
    season         VARCHAR PRIMARY KEY,
    season_order   INTEGER NOT NULL,
    is_whole_year  BOOLEAN NOT NULL
);

INSERT INTO dim_season VALUES
    ('Kharif',     1, false),
    ('Rabi',       2, false),
    ('Autumn',     3, false),
    ('Summer',     4, false),
    ('Winter',     5, false),
    ('Whole Year', 6, true);


-- 2. Crops --------------------------------------------------------------------
-- The list of crops comes from the data. The units do not: the source file has
-- no unit column, so they are our assumption (see Assumptions in the README).
-- Never add up production across crops with different units.

CREATE OR REPLACE TABLE dim_crop (
    crop             VARCHAR PRIMARY KEY,
    production_unit  VARCHAR NOT NULL,   -- 'tonnes', 'bales', 'nuts'
    yield_unit       VARCHAR NOT NULL,   -- 't/ha', 'bales/ha', 'nuts/ha'
    is_aggregate     BOOLEAN NOT NULL    -- a subtotal of other crops, not a crop
);

-- Three "crops" are subtotals of other crops. Adding them to the individual crops
-- would count the same land and harvest twice.
INSERT INTO dim_crop
SELECT
    crop,
    unit,
    CASE unit WHEN 'tonnes' THEN 't/ha' ELSE unit || '/ha' END,
    crop IN ('Total foodgrain', 'Pulses total', 'Oilseeds total')
FROM (
    SELECT DISTINCT
        crop,
        CASE
            WHEN crop = 'Coconut' THEN 'nuts'
            WHEN crop IN ('Cotton(lint)', 'Kapas', 'Jute', 'Mesta',
                          'Jute & mesta', 'Sannhamp') THEN 'bales'
            ELSE 'tonnes'
        END AS unit
    FROM clean.crop_production
) AS crops;


-- 3. Districts ----------------------------------------------------------------
-- Keyed by state and district: some district names exist in more than one state
-- (Aurangabad is in both Bihar and Maharashtra), and the name alone would merge
-- two different places.

CREATE OR REPLACE TABLE dim_district (
    state_name     VARCHAR NOT NULL,
    district_name  VARCHAR NOT NULL,
    district_key   VARCHAR NOT NULL UNIQUE,   -- 'state_name|district_name'
    PRIMARY KEY (state_name, district_name)
);

INSERT INTO dim_district
SELECT DISTINCT
    state_name,
    district_name,
    state_name || '|' || district_name
FROM clean.crop_production;
