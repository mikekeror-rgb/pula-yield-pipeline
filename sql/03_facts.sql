-- One row per district, year, season and crop. The pricing team reads this table.
-- Units differ by crop: never add up production or compare yield across yield_unit.
CREATE TABLE fact_crop_season (
    state_name       VARCHAR NOT NULL,
    district_name    VARCHAR NOT NULL,
    crop_year        INTEGER NOT NULL,
    season           VARCHAR NOT NULL REFERENCES dim_season (season),
    crop             VARCHAR NOT NULL REFERENCES dim_crop (crop),
    area_ha          DOUBLE,
    production       DOUBLE,                -- unit: dim_crop.production_unit
    yield            DOUBLE,                -- production / area_ha
    yield_unit       VARCHAR NOT NULL,      -- 't/ha', 'bales/ha' or 'nuts/ha'
    source_row_id    BIGINT NOT NULL,       -- links back to raw.crop_production._row_id
    PRIMARY KEY (state_name, district_name, crop_year, season, crop),
    FOREIGN KEY (state_name, district_name) REFERENCES dim_district (state_name, district_name)
);

INSERT INTO fact_crop_season
SELECT
    c.state_name,
    c.district_name,
    c.crop_year,
    c.season,
    c.crop,
    c.area_ha,
    c.production,
    -- NULL when production is missing or area is zero or missing
    CASE WHEN c.area_ha > 0 AND c.production IS NOT NULL
         THEN c.production / c.area_ha
    END AS yield,
    d.yield_unit,
    c._row_id
FROM clean.crop_production AS c
JOIN dim_crop AS d USING (crop);
