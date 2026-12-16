from pathlib import Path
import duckdb

DB_PATH = Path("data/pula.duckdb")

def connect(path: Path = DB_PATH) -> duckdb.DuckDBPyConnection:
    path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(path))
