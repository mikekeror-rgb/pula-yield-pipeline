"""Build the models and run the quality checks, all in one transaction.

Usage (from the project root, after load_raw.py):
    python src/build_models.py

Order, with the sql/*.sql files taken in name order:
    1. files before 03   reset, clean, lookups
    2. block checks      on the clean layer; a failure stops the build
    3. files 03          the fact table
    4. warn checks       on the fact table; results saved to dq.*
    5. files from 04     the pricing table, which can read dq.row_flags

If anything fails, none of the changes are kept, so the tables from the last good
build stay in place. After a block failure the check results are still saved,
to show what was wrong. The SQL files must not contain their own BEGIN, COMMIT
or ROLLBACK.
"""

import sys
from pathlib import Path

import duckdb

from db import connect
from quality import (
    BLOCK_CHECKS,
    WARN_CHECKS,
    QualityError,
    run_checks,
    save_results,
    stop_if_blocked,
)

SQL_DIR = Path("sql")


class BuildError(Exception):
    """The models could not be built."""


def run_files(conn, paths: list[Path]) -> None:
    for path in paths:
        print(f"running  {path}")
        try:
            conn.execute(path.read_text(encoding="utf-8"))
        except duckdb.Error as exc:
            raise BuildError(f"{path} failed, rolled back: {exc}") from exc


def build_models() -> None:
    # Sorted by name, so 01_... runs before 02_...
    paths = sorted(SQL_DIR.glob("*.sql"))
    if not paths:
        raise BuildError(f"no .sql files in {SQL_DIR}/; run from the project root")

    with connect() as conn:
        results = []
        conn.begin()
        try:
            run_files(conn, [p for p in paths if p.name < "03"])
            results += run_checks(conn, BLOCK_CHECKS)
            stop_if_blocked(results)
            run_files(conn, [p for p in paths if "03" <= p.name < "04"])
            results += run_checks(conn, WARN_CHECKS)
            save_results(conn, results)
            run_files(conn, [p for p in paths if p.name >= "04"])
        except QualityError:
            # Undo the build, then keep the evidence in its own transaction.
            conn.rollback()
            conn.begin()
            save_results(conn, results)
            conn.commit()
            raise
        except BaseException:
            conn.rollback()
            raise
        conn.commit()

    print(f"Built {len(paths)} SQL file(s), ran {len(results)} checks")


def main() -> int:
    try:
        build_models()
    except (BuildError, QualityError, OSError, duckdb.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
