"""Run every sql/*.sql file in name order, all in one transaction.

Usage (from the project root, after load_raw.py):
    python src/build_models.py

If any file fails, none of the changes are kept. The SQL files must not
contain their own BEGIN, COMMIT or ROLLBACK.
"""

import sys
from pathlib import Path

import duckdb

from db import connect

SQL_DIR = Path("sql")


class BuildError(Exception):
    """The models could not be built."""


def build_models() -> None:
    # Sorted by name, so 01_... runs before 02_...
    paths = sorted(SQL_DIR.glob("*.sql"))
    if not paths:
        raise BuildError(f"no .sql files in {SQL_DIR}/; run from the project root")

    with connect() as conn:
        conn.begin()
        try:
            for path in paths:
                print(f"running  {path}")
                try:
                    conn.execute(path.read_text(encoding="utf-8"))
                except duckdb.Error as exc:
                    raise BuildError(f"{path} failed, rolled back: {exc}") from exc
        except BaseException:
            conn.rollback()
            raise
        conn.commit()

    print(f"Built {len(paths)} SQL file(s)")


def main() -> int:
    try:
        build_models()
    except (BuildError, OSError, duckdb.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
