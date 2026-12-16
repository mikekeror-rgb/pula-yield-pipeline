"""Load data/raw/data.csv into the DuckDB table raw.crop_production, every column as text.

Usage (from the project root, after src/fetch_data.py):
    python src/load_raw.py

Everything runs in one transaction: if any step fails, including the row count
check, the database is left as it was. Rerunning replaces the table.

Requires: pip install duckdb
"""

import csv
import sys
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from db import DB_PATH
from fetch_data import CSV_PATH, CSV_ROWS, sha256_of

# Don't name this file raw.duckdb: DuckDB names the database after the file,
# and "raw" would then be both a database and a schema.


SCHEMA = "raw"
TABLE = "crop_production"

EXTRA_COLUMNS = {
    "_row_id": "BIGINT NOT NULL",  # 1 = first data row after the header
    "_source_file": "VARCHAR NOT NULL",
    "_sha256": "VARCHAR NOT NULL",
    "_loaded_at": "TIMESTAMP NOT NULL",  # UTC
}


class LoadError(Exception):
    """The raw load cannot continue."""


def ident(name: str) -> str:
    """Quote a table or column name for SQL."""
    return '"' + name.replace('"', '""') + '"'


def literal(text: str) -> str:
    """Quote a string value for SQL."""
    return "'" + text.replace("'", "''") + "'"


def read_header(path: Path) -> list[str]:
    # utf-8-sig drops a byte order mark, which would otherwise end up in the
    # first column name.
    with path.open(encoding="utf-8-sig", newline="") as f:
        header = next(csv.reader(f), [])

    if not header or any(not name.strip() for name in header):
        raise LoadError(f"{path} has a missing or blank column name: {header}")

    # DuckDB column names are case-insensitive.
    lowered = [name.lower() for name in header]
    if len(set(lowered)) != len(lowered):
        raise LoadError(f"{path} has duplicate column names: {header}")
    clashes = set(lowered) & set(EXTRA_COLUMNS)
    if clashes:
        raise LoadError(f"{path} already has columns named {sorted(clashes)}")
    return header


def create_table_sql(header: list[str]) -> str:
    columns = [f"{ident(name)} VARCHAR" for name in header]
    columns += [f"{ident(name)} {kind}" for name, kind in EXTRA_COLUMNS.items()]
    return (
        f"CREATE OR REPLACE TABLE {ident(SCHEMA)}.{ident(TABLE)} "
        f"({', '.join(columns)})"
    )


def insert_sql(header: list[str]) -> str:
    """Build the load statement; its parameters are file name, sha256, time.

    - columns + auto_detect=false: every column is text and nothing is guessed.
    - force_not_null: a blank cell stays '' instead of becoming NULL.
    - parallel=false: rows are read in file order, so _row_id is the position.
    - strict_mode: a malformed row stops the load instead of being patched up.
    """
    selected = ", ".join(ident(name) for name in header)
    types = ", ".join(f"{literal(name)}: 'VARCHAR'" for name in header)
    names = ", ".join(literal(name) for name in header)
    return f"""
        INSERT INTO {ident(SCHEMA)}.{ident(TABLE)}
        SELECT {selected}, row_number() OVER (), ?, ?, ?
        FROM read_csv(
            {literal(CSV_PATH.as_posix())},
            auto_detect = false,
            header = true,
            delim = ',',
            quote = '"',
            escape = '"',
            columns = {{{types}}},
            force_not_null = [{names}],
            parallel = false,
            strict_mode = true
        )
    """


def load_raw() -> None:
    if not CSV_PATH.exists():
        raise LoadError(f"{CSV_PATH} not found; run src/fetch_data.py first")

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(DB_PATH)) as conn:
        header = read_header(CSV_PATH)
        sha256 = sha256_of(CSV_PATH)
        loaded_at = datetime.now(timezone.utc).replace(tzinfo=None)

        conn.begin()
        try:
            conn.execute(f"CREATE SCHEMA IF NOT EXISTS {ident(SCHEMA)}")
            conn.execute(create_table_sql(header))
            conn.execute(insert_sql(header), [CSV_PATH.name, sha256, loaded_at])

            # fetchall, not fetchone: DuckDB 2.0 refuses to run the next
            # statement while a result is only partly read.
            rows = conn.execute(
                f"SELECT count(*) FROM {ident(SCHEMA)}.{ident(TABLE)}"
            ).fetchall()[0][0]
            if rows != CSV_ROWS:
                raise LoadError(
                    f"{SCHEMA}.{TABLE} has {rows:,} rows, expected {CSV_ROWS:,}; "
                    "load rolled back"
                )
        except BaseException:
            conn.rollback()
            raise
        conn.commit()

    print(f"Loaded {CSV_PATH} into {SCHEMA}.{TABLE} ({DB_PATH})")
    print(f"  rows:      {rows:,}")
    print(f"  columns:   {len(header)} from the CSV + {len(EXTRA_COLUMNS)} added")
    print(f"  sha256:    {sha256}")
    print(f"  loaded at: {loaded_at:%Y-%m-%d %H:%M:%S} UTC")


def main() -> int:
    try:
        load_raw()
    except UnicodeDecodeError as exc:
        print(f"ERROR: {CSV_PATH} is not valid UTF-8: {exc}", file=sys.stderr)
        return 1
    except (LoadError, OSError, csv.Error, duckdb.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
