import os
from pathlib import Path
import duckdb

DB_PATH = Path(os.environ.get("PULA_DB", "data/pula.duckdb"))

def connect(path: Path = DB_PATH) -> duckdb.DuckDBPyConnection:
    path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(path))
