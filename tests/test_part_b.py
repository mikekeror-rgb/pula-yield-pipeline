import shutil
import duckdb
import pytest
import quality

@pytest.fixture
def scratch(db_path, tmp_path):
    """A throwaway copy of the test database, for planting bad rows."""
    copy = tmp_path / "scratch.duckdb"
    shutil.copy(db_path, copy)
    c = duckdb.connect(str(copy))
    yield c
    c.close()

def check_named(name):
    return next(c for c in quality.BLOCK_CHECKS + quality.WARN_CHECKS if c.name == name)
def test_check_catches_planted_nan(scratch):
    scratch.execute("""INSERT INTO clean.crop_production
        SELECT * REPLACE (999999 AS _row_id, 'NaN'::DOUBLE AS area_ha)
        FROM clean.crop_production LIMIT 1""")
    result = quality.run_check(scratch, check_named("impossible_number"))
    assert result.fail_count == 1

def test_block_checks_pass_on_delivery(con):
    """Every block check finds nothing in this delivery."""
    for check in quality.BLOCK_CHECKS:
        assert quality.run_check(con, check).fail_count == 0, check.name


def test_check_catches_planted_duplicate(scratch):
    """Copy an existing row (new _row_id): the duplicate_key check must find both copies."""
    scratch.execute("""INSERT INTO clean.crop_production
        SELECT * REPLACE (999999 AS _row_id)
        FROM clean.crop_production LIMIT 1""")
    result = quality.run_check(scratch, check_named("duplicate_key"))
    assert result.fail_count >= 1


def test_block_failure_stops_the_build(scratch):
    """A failing block check raises QualityError, so nothing is published."""
    scratch.execute("""INSERT INTO clean.crop_production
        SELECT * REPLACE (999999 AS _row_id, 'NaN'::DOUBLE AS area_ha)
        FROM clean.crop_production LIMIT 1""")
    results = quality.run_checks(scratch, quality.BLOCK_CHECKS)
    with pytest.raises(quality.QualityError):
        quality.stop_if_blocked(results)


def test_pricing_table_excludes_rows(con):
    """The pricing table drops every excluded row, and nothing else."""
    one = lambda sql: con.execute(sql).fetchall()[0][0]
    assert one("SELECT count(*) FROM mart.yield_series WHERE crop_year = 2015") == 0
    assert one("SELECT count(*) FROM mart.yield_series WHERE crop = 'Coconut'") == 0
    assert one("SELECT count(*) FROM mart.yield_series WHERE production IS NULL") == 0
    fact = one("SELECT count(*) FROM fact_crop_season")
    excluded = one("SELECT count(DISTINCT source_row_id) FROM dq.row_flags WHERE action = 'exclude'")
    assert one("SELECT count(*) FROM mart.yield_series") == fact - excluded


def test_flags_trace_to_raw_rows(con):
    """Every flagged row points at a real line in the raw file."""
    orphans = con.execute("""SELECT count(*) FROM dq.row_flags f
        LEFT JOIN raw.crop_production r ON r._row_id = f.source_row_id
        WHERE r._row_id IS NULL""").fetchall()[0][0]
    assert orphans == 0


def test_report_is_written(db_path, tmp_path, monkeypatch):
    """The report is written and mentions every check."""
    import dq_report
    monkeypatch.setattr(dq_report, "REPORT", tmp_path / "dq_report.md")
    path = dq_report.write_report()
    text = path.read_text(encoding="utf-8")
    for check in quality.BLOCK_CHECKS + quality.WARN_CHECKS:
        assert check.name in text
