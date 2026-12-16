"""Data quality checks, and the runner that records what they find.

Each check is one SQL query that returns the failing rows, one row per raw row.

- block: the data can't be trusted as a whole, so the pipeline stops. These run
  on the clean layer, before the fact table, whose keys would reject bad rows
  without saying how many there are.
- warn: the rows are flagged or excluded from pricing and the pipeline goes on.

build_models.py runs the checks. Results go to dq.check_results (one row per
check) and dq.row_flags (one row per failing raw row and check).
"""

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone

EXAMPLE_ROWS = 5


@dataclass(frozen=True)
class Check:
    name: str
    category: str  # completeness | uniqueness | valid values | consistency | plausibility
    rule: str  # plain English, e.g. "Production must be present"
    severity: str  # "block" or "warn"
    action: str  # "fix", "flag" or "exclude"
    reason: str  # why that action
    sql: str  # must return source_row_id, state_name, district_name, ...


@dataclass(frozen=True)
class CheckResult:
    check: Check
    row_ids: list[int]
    districts: int  # how many different districts the failing rows are in
    examples: str  # JSON list of up to EXAMPLE_ROWS rows
    run_at: datetime  # UTC

    @property
    def fail_count(self) -> int:
        return len(self.row_ids)


class QualityError(Exception):
    """A block check failed."""


# --- The checks --------------------------------------------------------------

CLEAN_KEY = """c._row_id AS source_row_id, c.state_name, c.district_name,
    c.crop_year, c.season, c.crop"""
FACT_KEY = """f.source_row_id, f.state_name, f.district_name,
    f.crop_year, f.season, f.crop"""

ASK_PARTNER = "Stop and ask the partner for a corrected delivery: "

# A year with fewer rows than this share of the median year is partial.
PARTIAL_YEAR_SHARE = 0.5

# Outliers: further than this many interquartile ranges outside the middle half
# of the crop's yields, on a log scale. Crops with few yields are skipped, as
# their quartiles mean little.
OUTLIER_IQRS = 3
OUTLIER_MIN_YIELDS = 30

AREA_JUMP_FACTOR = 10
SMALL_AREA_HA = 1
MIN_RICE_YEARS = 5


def outlier_sql(condition: str, order: str) -> str:
    """Rows whose log yield is beyond the crop's limits.

    Log scale: yields are skewed, and this stops a few huge values from
    stretching the limits. Per crop: 50 t/ha is normal for sugarcane but
    impossible for rice. A zero has no log; zero_production covers those.
    """
    return f"""
        WITH y AS (
            SELECT *, ln(yield) AS log_yield
            FROM fact_crop_season
            WHERE yield_unit = 't/ha' AND yield > 0
        ),
        bounds AS (
            SELECT crop,
                   quantile_cont(log_yield, 0.25) AS q1,
                   quantile_cont(log_yield, 0.75) AS q3
            FROM y
            GROUP BY crop
            HAVING count(*) >= {OUTLIER_MIN_YIELDS}
        )
        SELECT {FACT_KEY}, f.area_ha, f.production, f.yield
        FROM y AS f
        JOIN bounds AS b ON b.crop = f.crop
        WHERE {condition}
        ORDER BY f.yield {order}, f.source_row_id
    """


BLOCK_CHECKS = [
    Check(
        name="key_fields_missing",
        category="completeness",
        rule="State, district, year, season, crop and area must be present",
        severity="block",
        action="fix",
        reason=ASK_PARTNER + "a row without its key fields can't be placed in any series.",
        sql=f"""
            SELECT {CLEAN_KEY}, c.area_ha
            FROM clean.crop_production AS c
            WHERE nullif(c.state_name, '') IS NULL
               OR nullif(c.district_name, '') IS NULL
               OR c.crop_year IS NULL
               OR nullif(c.season, '') IS NULL
               OR nullif(c.crop, '') IS NULL
               OR c.area_ha IS NULL
            ORDER BY c._row_id
        """,
    ),
    Check(
        name="duplicate_key",
        category="uniqueness",
        rule="One row per district, year, season and crop",
        severity="block",
        action="fix",
        reason=ASK_PARTNER + "we can't know which of the duplicate rows is right.",
        sql=f"""
            SELECT {CLEAN_KEY}, c.area_ha, c.production
            FROM clean.crop_production AS c
            QUALIFY count(*) OVER (
                PARTITION BY c.state_name, c.district_name, c.crop_year, c.season, c.crop
            ) > 1
            ORDER BY c.state_name, c.district_name, c.crop_year, c.season, c.crop, c._row_id
        """,
    ),
    Check(
        name="unknown_season",
        category="valid values",
        rule="Season must be one of the six in dim_season",
        severity="block",
        action="fix",
        reason=ASK_PARTNER + "an unknown season can't be matched to a cover period.",
        sql=f"""
            SELECT {CLEAN_KEY}
            FROM clean.crop_production AS c
            WHERE c.season NOT IN (SELECT season FROM dim_season)
            ORDER BY c._row_id
        """,
    ),
    Check(
        name="failed_number_conversion",
        category="valid values",
        rule="Year, area and production must be numbers when they are not blank",
        severity="block",
        action="fix",
        reason=ASK_PARTNER + "text became NULL, so a real value would be lost.",
        sql=f"""
            SELECT {CLEAN_KEY},
                   r.Crop_Year AS raw_year, r.Area AS raw_area,
                   r.Production AS raw_production
            FROM clean.crop_production AS c
            JOIN raw.crop_production AS r ON r._row_id = c._row_id
            WHERE (c.crop_year IS NULL AND trim(r.Crop_Year) <> '')
               OR (c.area_ha IS NULL AND trim(r.Area) <> '')
               OR (c.production IS NULL AND trim(r.Production) <> '')
            ORDER BY c._row_id
        """,
    ),
    Check(
        name="impossible_number",
        category="valid values",
        rule="Area and production must not be NaN, infinite or negative",
        severity="block",
        action="fix",
        reason=ASK_PARTNER + "one NaN or infinity spreads to every average it touches.",
        sql=f"""
            SELECT {CLEAN_KEY}, c.area_ha, c.production
            FROM clean.crop_production AS c
            WHERE NOT isfinite(c.area_ha) OR c.area_ha < 0
               OR NOT isfinite(c.production) OR c.production < 0
            ORDER BY c._row_id
        """,
    ),
]

WARN_CHECKS = [
    Check(
        name="production_missing",
        category="completeness",
        rule="Production must be present",
        severity="warn",
        action="exclude",
        reason="No yield can be computed.",
        sql=f"""
            SELECT {FACT_KEY}, f.area_ha, f.production
            FROM fact_crop_season AS f
            WHERE f.production IS NULL
            ORDER BY f.source_row_id
        """,
    ),
    Check(
        name="production_zero",
        category="plausibility",
        rule="Production should not be 0 where a crop was planted",
        severity="warn",
        action="exclude",
        reason=(
            "It could be a total crop failure, missing data coded as 0, or a small "
            "value rounded down. Ask the partner which: dropping real failures "
            "makes losses look rarer than they are."
        ),
        sql=f"""
            SELECT {FACT_KEY}, f.area_ha, f.production
            FROM fact_crop_season AS f
            WHERE f.production = 0 AND f.area_ha > 0
            ORDER BY f.area_ha DESC, f.source_row_id
        """,
    ),
    Check(
        name="partial_year",
        category="completeness",
        rule=f"A year should have at least {PARTIAL_YEAR_SHARE:.0%} of the median rows per year",
        severity="warn",
        action="exclude",
        reason="The districts and crops that did report may not represent the whole year.",
        sql=f"""
            WITH years AS (
                SELECT crop_year, count(*) AS rows_in_year
                FROM fact_crop_season
                GROUP BY crop_year
            )
            SELECT {FACT_KEY}, y.rows_in_year
            FROM fact_crop_season AS f
            JOIN years AS y ON y.crop_year = f.crop_year
            WHERE y.rows_in_year
                  < {PARTIAL_YEAR_SHARE} * (SELECT median(rows_in_year) FROM years)
            ORDER BY f.source_row_id
        """,
    ),
    Check(
        name="coconut_mixed_units",
        category="consistency",
        rule="A crop must be measured in the same unit in every state",
        severity="warn",
        action="exclude",
        reason="States appear to report coconut in different units, so no single unit is right.",
        sql=f"""
            SELECT {FACT_KEY}, f.area_ha, f.production, f.yield
            FROM fact_crop_season AS f
            WHERE f.crop = 'Coconut'
            ORDER BY f.source_row_id
        """,
    ),
    Check(
        name="ambiguous_unit",
        category="consistency",
        rule="A crop's production unit should be certain",
        severity="warn",
        action="flag",
        reason="Sannhamp and kapas could be in bales or tonnes. Kept, but marked uncertain.",
        sql=f"""
            SELECT {FACT_KEY}, f.area_ha, f.production, f.yield
            FROM fact_crop_season AS f
            WHERE f.crop IN ('Sannhamp', 'Kapas')
            ORDER BY f.source_row_id
        """,
    ),
    Check(
        name="yield_outlier_high",
        category="plausibility",
        rule=f"Yield should be within {OUTLIER_IQRS} interquartile ranges of the crop's usual range",
        severity="warn",
        action="exclude",
        reason="Far above what the crop normally yields, so most likely a typing or unit error.",
        sql=outlier_sql(f"f.log_yield > b.q3 + {OUTLIER_IQRS} * (b.q3 - b.q1)", "DESC"),
    ),
    Check(
        name="yield_outlier_low",
        category="plausibility",
        rule=f"Yield should be within {OUTLIER_IQRS} interquartile ranges of the crop's usual range",
        severity="warn",
        action="flag",
        reason="It could be a real crop failure, which is what the insurance covers.",
        sql=outlier_sql(f"f.log_yield < b.q1 - {OUTLIER_IQRS} * (b.q3 - b.q1)", "ASC"),
    ),
    Check(
        name="area_jump",
        category="consistency",
        rule=f"Area should not change {AREA_JUMP_FACTOR}-fold or more from one year to the next",
        severity="warn",
        action="flag",
        reason="Often a typing or unit slip, but there are too many to exclude without the partner.",
        # Compares with the calendar year before, so a gap in the data isn't a jump.
        sql=f"""
            SELECT {FACT_KEY}, p.area_ha AS area_year_before, f.area_ha
            FROM fact_crop_season AS f
            JOIN fact_crop_season AS p
              ON p.state_name = f.state_name
             AND p.district_name = f.district_name
             AND p.season = f.season
             AND p.crop = f.crop
             AND p.crop_year = f.crop_year - 1
            WHERE f.area_ha > 0 AND p.area_ha > 0
              AND (f.area_ha >= {AREA_JUMP_FACTOR} * p.area_ha
                   OR p.area_ha >= {AREA_JUMP_FACTOR} * f.area_ha)
            ORDER BY greatest(f.area_ha / p.area_ha, p.area_ha / f.area_ha) DESC,
                     f.source_row_id
        """,
    ),
    Check(
        name="whole_year_overlap",
        category="consistency",
        rule="A crop should not have both Whole Year and seasonal rows in one district and year",
        severity="warn",
        action="flag",
        reason="Adding up the seasons could count the same land twice.",
        sql=f"""
            SELECT {FACT_KEY}, f.area_ha
            FROM fact_crop_season AS f
            JOIN dim_season AS s ON s.season = f.season
            WINDOW same_crop AS (
                PARTITION BY f.state_name, f.district_name, f.crop_year, f.crop
            )
            QUALIFY bool_or(s.is_whole_year) OVER same_crop
                AND bool_or(NOT s.is_whole_year) OVER same_crop
            ORDER BY f.state_name, f.district_name, f.crop_year, f.crop, f.source_row_id
        """,
    ),
    Check(
        name="very_small_area",
        category="plausibility",
        rule=f"Area should be at least {SMALL_AREA_HA} ha",
        severity="warn",
        action="flag",
        reason="One tonne more or less swings the yield wildly.",
        sql=f"""
            SELECT {FACT_KEY}, f.area_ha, f.production, f.yield
            FROM fact_crop_season AS f
            WHERE f.area_ha < {SMALL_AREA_HA}
            ORDER BY f.area_ha, f.source_row_id
        """,
    ),
    Check(
        name="short_rice_history",
        category="completeness",
        rule=f"A district that grows rice should have at least {MIN_RICE_YEARS} years of it",
        severity="warn",
        action="flag",
        reason="Too few years to price an area-yield product reliably.",
        sql=f"""
            WITH history AS (
                SELECT state_name, district_name, count(DISTINCT crop_year) AS rice_years
                FROM fact_crop_season
                WHERE crop = 'Rice'
                GROUP BY state_name, district_name
            )
            SELECT {FACT_KEY}, h.rice_years
            FROM fact_crop_season AS f
            JOIN history AS h
              ON h.state_name = f.state_name AND h.district_name = f.district_name
            WHERE f.crop = 'Rice' AND h.rice_years < {MIN_RICE_YEARS}
            ORDER BY h.rice_years, f.state_name, f.district_name, f.source_row_id
        """,
    ),

    Check(
        name="aggregate_crop_row",
        category="consistency",
        rule="Each row must be a single crop, not a subtotal of other crops",
        severity="warn",
        action="exclude",
        reason="A subtotal of other crops, so it would count the same land and harvest twice.",
        sql=f"""
            SELECT {FACT_KEY}, f.area_ha, f.production
            FROM fact_crop_season AS f
            JOIN dim_crop AS d ON d.crop = f.crop
            WHERE d.is_aggregate
            ORDER BY f.area_ha DESC, f.source_row_id
        """,
    ),
]


# --- The runner --------------------------------------------------------------


def json_safe(value):
    """JSON has no NaN or infinity, so write those as text."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def run_check(conn, check: Check) -> CheckResult:
    result = conn.execute(check.sql)
    columns = [column[0] for column in result.description]
    rows = [dict(zip(columns, row)) for row in result.fetchall()]

    examples = [
        {name: json_safe(value) for name, value in row.items()}
        for row in rows[:EXAMPLE_ROWS]
    ]
    return CheckResult(
        check=check,
        row_ids=[row["source_row_id"] for row in rows],
        districts=len({(row["state_name"], row["district_name"]) for row in rows}),
        examples=json.dumps(examples, ensure_ascii=False),
        run_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )


def run_checks(conn, checks: list[Check]) -> list[CheckResult]:
    results = []
    for check in checks:
        result = run_check(conn, check)
        status = "ok" if result.fail_count == 0 else check.severity.upper()
        print(f"{status:<6} {check.name:<26} {result.fail_count:>8,} rows")
        results.append(result)
    return results


def stop_if_blocked(results: list[CheckResult]) -> None:
    failed = [r for r in results if r.check.severity == "block" and r.fail_count > 0]
    if failed:
        details = ", ".join(f"{r.check.name} ({r.fail_count:,} rows)" for r in failed)
        raise QualityError(f"block checks failed: {details}")


def save_results(conn, results: list[CheckResult]) -> None:
    """Replace both dq tables with this run's results."""
    conn.execute("CREATE SCHEMA IF NOT EXISTS dq")
    conn.execute(
        """
        CREATE OR REPLACE TABLE dq.check_results (
            check_name  VARCHAR PRIMARY KEY,
            category    VARCHAR NOT NULL,
            rule        VARCHAR NOT NULL,
            severity    VARCHAR NOT NULL,
            action      VARCHAR NOT NULL,
            reason      VARCHAR NOT NULL,
            fail_count  BIGINT NOT NULL,
            districts   BIGINT NOT NULL,
            examples    JSON NOT NULL,
            run_at      TIMESTAMP NOT NULL   -- UTC
        )
        """
    )
    conn.execute(
        """
        CREATE OR REPLACE TABLE dq.row_flags (
            source_row_id  BIGINT NOT NULL,   -- raw.crop_production._row_id
            check_name     VARCHAR NOT NULL,
            action         VARCHAR NOT NULL,
            PRIMARY KEY (source_row_id, check_name)
        )
        """
    )
    for result in results:
        check = result.check
        conn.execute(
            "INSERT INTO dq.check_results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                check.name,
                check.category,
                check.rule,
                check.severity,
                check.action,
                check.reason,
                result.fail_count,
                result.districts,
                result.examples,
                result.run_at,
            ],
        )
        if result.row_ids:
            conn.execute(
                "INSERT INTO dq.row_flags SELECT unnest(?::BIGINT[]), ?, ?",
                [result.row_ids, check.name, check.action],
            )
