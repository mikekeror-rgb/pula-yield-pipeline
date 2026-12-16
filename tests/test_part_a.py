"""Part A: one test per claim in the README, run on the real delivery."""

import duckdb
import pytest


def one_row(con, query):
    # fetchall, not fetchone: DuckDB 2.0 refuses to run the next statement on a
    # connection while a result is only partly read.
    return con.execute(query).fetchall()[0]


def count(con, query):
    return one_row(con, query)[0]


# --- raw ---------------------------------------------------------------------


def test_raw_row_count(con):
    assert count(con, "SELECT count(*) FROM raw.crop_production") == 246_091


def test_raw_is_unchanged(con):
    padded = count(
        con, "SELECT count(*) FROM raw.crop_production WHERE Season <> trim(Season)"
    )
    assert padded > 0


# --- clean -------------------------------------------------------------------


@pytest.mark.parametrize("column", ["state_name", "district_name", "season", "crop"])
def test_clean_has_no_padding(con, column):
    untidy = count(
        con,
        f"""
        SELECT count(*) FROM clean.crop_production
        WHERE {column} <> trim({column}) OR {column} LIKE '%  %'
        """,
    )
    assert untidy == 0


def test_blank_production_becomes_null(con):
    nulls, failed_conversions = one_row(
        con,
        """
        SELECT
            count(*) FILTER (WHERE c.production IS NULL),
            count(*) FILTER (WHERE c.production IS NULL AND trim(r.Production) <> '')
        FROM raw.crop_production AS r
        JOIN clean.crop_production AS c USING (_row_id)
        """,
    )
    assert nulls == 3_730
    assert failed_conversions == 0


def test_no_nan_or_infinity(con):
    bad = count(
        con,
        """
        SELECT count(*) FROM fact_crop_season
        WHERE isnan(area_ha) OR isinf(area_ha)
           OR isnan(production) OR isinf(production)
           OR isnan(yield) OR isinf(yield)
        """,
    )
    assert bad == 0


# --- lookups -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("table", "expected"),
    [("dim_season", 6), ("dim_crop", 124), ("dim_district", 652)],
)
def test_lookup_counts(con, table, expected):
    assert count(con, f"SELECT count(*) FROM {table}") == expected


# --- fact --------------------------------------------------------------------


def test_primary_key_is_enforced(con):
    with pytest.raises(duckdb.ConstraintException, match="primary key"):
        con.execute("INSERT INTO fact_crop_season SELECT * FROM fact_crop_season LIMIT 1")


def test_foreign_key_is_enforced(con):
    # The unused year keeps the primary key unique, so only the season is wrong.
    with pytest.raises(duckdb.ConstraintException, match="foreign key"):
        con.execute(
            """
            INSERT INTO fact_crop_season
            SELECT * REPLACE ('Monsoon' AS season, 9999 AS crop_year)
            FROM fact_crop_season LIMIT 1
            """
        )


def test_yield_rules(con):
    unexpected, missing, wrong = one_row(
        con,
        """
        SELECT
            count(*) FILTER (WHERE production IS NULL AND yield IS NOT NULL),
            count(*) FILTER (WHERE production IS NOT NULL AND area_ha > 0
                               AND yield IS NULL),
            count(*) FILTER (WHERE abs(yield - production / area_ha) > 1e-9)
        FROM fact_crop_season
        """,
    )
    assert unexpected == 0
    # Without this, a yield column that was entirely NULL would pass.
    assert missing == 0
    assert wrong == 0


def test_yield_units(con):
    units = con.execute(
        """
        SELECT DISTINCT crop, yield_unit FROM fact_crop_season
        WHERE crop IN ('Rice', 'Jute', 'Coconut')
        """
    ).fetchall()
    assert set(units) == {
        ("Rice", "t/ha"),
        ("Jute", "bales/ha"),
        ("Coconut", "nuts/ha"),
    }


def test_build_is_idempotent(db_path):
    import build_models  # not at the top: see conftest.py

    def fingerprint():
        # Row count plus a hash of every column, independent of row order.
        # Closed each time so the rebuild is free to drop the tables.
        with duckdb.connect(str(db_path)) as con:
            return one_row(con, "SELECT count(*), sum(hash(f)) FROM fact_crop_season AS f")

    before = fingerprint()
    build_models.build_models()
    assert fingerprint() == before
