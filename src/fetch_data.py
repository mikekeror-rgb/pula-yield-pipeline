"""Download the raw input files into data/raw/ and verify them.

Usage (from the project root):
    python src/fetch_data.py 

Files are saved byte for byte as delivered; parsing happens later. Each one is
downloaded to <name>.part, checked, and only then renamed, so a file in
data/raw/ is always complete and verified. Standard library only.
"""

import csv
import hashlib
import http.client
import json
import shutil
import sys
import urllib.request
from pathlib import Path

# --- Copy these four values from the guide -----------------------------------
CSV_URL = "https://raw.githubusercontent.com/ritveek19/EDA_CropProduction/main/crop_production.csv"
ADM1_URL = "https://www.geoboundaries.org/data/snapshots/1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/gbOpen/IND/ADM1/geoBoundaries-IND-ADM1_simplified.geojson"
ADM2_URL = "https://www.geoboundaries.org/data/snapshots/1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/gbOpen/IND/ADM2/geoBoundaries-IND-ADM2_simplified.geojson"
CSV_SHA256 = "5b2637058ca4aff2ef7c0e0f2f391bca712300d082693b585f489871fd91d520"
# -----------------------------------------------------------------------------

CSV_ROWS = 246_091  # data rows, not counting the header

RAW_DIR = Path("data/raw")
CSV_PATH = RAW_DIR / "data.csv"
ADM1_PATH = RAW_DIR / "adm1.geojson"
ADM2_PATH = RAW_DIR / "adm2.geojson"

TIMEOUT_SECONDS = 60


class FetchError(Exception):
    """A file could not be downloaded or failed verification."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def count_data_rows(path: Path) -> int:
    """Count CSV records after the header.

    Uses csv.reader, not a line count, because a quoted field may contain a
    newline. Undecodable bytes are replaced: this only counts, it never saves.
    """
    with path.open(encoding="utf-8", errors="replace", newline="") as f:
        records = sum(1 for row in csv.reader(f) if row)
    return max(records - 1, 0)


def verify_csv(path: Path) -> None:
    problems = []

    actual_sha = sha256_of(path)
    if actual_sha != CSV_SHA256.strip().lower():
        problems.append(f"SHA-256 is {actual_sha}, expected {CSV_SHA256}")

    try:
        rows = count_data_rows(path)
        if rows != CSV_ROWS:
            problems.append(f"it has {rows:,} data rows, expected {CSV_ROWS:,}")
    except csv.Error as exc:
        problems.append(f"it is not readable as CSV ({exc})")

    if problems:
        raise FetchError(f"{path} failed verification: " + "; ".join(problems))


def verify_geojson(path: Path) -> None:
    """No checksum to compare, so at least reject an error page or cut-off file."""
    try:
        data = json.loads(path.read_bytes())
    except ValueError as exc:
        raise FetchError(f"{path} is not valid JSON ({exc})") from exc
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        raise FetchError(f"{path} is not a GeoJSON FeatureCollection")
    if not data.get("features"):
        raise FetchError(f"{path} contains no features")


def download(url: str, dest: Path) -> None:
    """Stream the response body to dest without changing it."""
    request = urllib.request.Request(url, headers={"User-Agent": "fetch_data.py"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            with dest.open("wb") as f:
                shutil.copyfileobj(response, f)
            expected = response.headers.get("Content-Length")
        size = dest.stat().st_size
        # urllib does not raise if the connection closes early, so check.
        if expected is not None and size != int(expected):
            raise FetchError(f"{url}: got {size:,} of {int(expected):,} bytes")
    except (OSError, http.client.HTTPException) as exc:
        raise FetchError(f"could not download {url}: {exc}") from exc


def fetch(url: str, path: Path, verify) -> None:
    if path.exists():
        try:
            verify(path)
            print(f"ok       {path} (already downloaded)")
            print(f"         sha256 {sha256_of(path)}")
            return
        except FetchError as exc:
            print(f"refetch  {exc}", file=sys.stderr)

    part = path.with_name(path.name + ".part")
    download(url, part)
    verify(part)
    part.replace(path)
    print(f"fetched  {path} ({path.stat().st_size:,} bytes)")
    print(f"         sha256 {sha256_of(path)}")


def fetch_all() -> None:
    required = {
        "CSV_URL": CSV_URL,
        "ADM1_URL": ADM1_URL,
        "ADM2_URL": ADM2_URL,
        "CSV_SHA256": CSV_SHA256,
    }
    missing = [name for name, value in required.items() if not value.strip()]
    if missing:
        raise FetchError(f"set {', '.join(missing)} at the top of fetch_data.py")

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    fetch(CSV_URL, CSV_PATH, verify_csv)
    fetch(ADM1_URL, ADM1_PATH, verify_geojson)
    fetch(ADM2_URL, ADM2_PATH, verify_geojson)


def main() -> int:
    try:
        fetch_all()
    except (FetchError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
