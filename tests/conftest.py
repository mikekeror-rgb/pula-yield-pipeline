"""Build the whole pipeline once, into a temporary database, for all tests."""

import os
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def db_path(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "test.duckdb"

    # db.py reads PULA_DB when it is imported, so set it first. That is also why
    # these imports are in here and not at the top of the file.
    os.environ["PULA_DB"] = str(path)
    import build_models
    import load_raw

    # Stop before touching anything if the loader would write to the real database.
    assert Path(load_raw.DB_PATH) == path, (
        f"load_raw.py would write to {load_raw.DB_PATH}, not the test database; "
        "it must take DB_PATH from db.py, which must read PULA_DB"
    )

    load_raw.load_raw()
    build_models.build_models()
    return path


@pytest.fixture
def con(db_path):
    import duckdb

    c = duckdb.connect(str(db_path))
    yield c
    c.close()
