# Pula take-home: district crop yield pipeline

A small pipeline that turns India's district crop statistics into a trustworthy historical
yield series (production ÷ area) per district, crop and season, for pricing an area-yield
index insurance product.

**Status:** work in progress. Setup, the data fetch, A1 (raw layer) and A2 (clean layer) are done; A3 (lookup and fact tables) is next.

---

## Setup

Requires Python 3.10 or later (developed on Python 3.14.7, macOS).

```bash
git clone <this repository>
cd pula-yield-pipeline
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

From the project root:

```bash
python src/fetch_data.py   # download and verify the raw files into data/raw/
python src/load_raw.py     # load the CSV unchanged into data/pula.duckdb (table raw.crop_production)
python src/build_models.py # build the clean layer and models from sql/*.sql
```

- `fetch_data.py` skips files that are already present and still pass verification, so it is safe to rerun.
- `load_raw.py` replaces the raw table on every run, so rerunning gives the same 246,091 rows, never duplicates.
- `build_models.py` rebuilds every model from the raw table on every run, so it is also safe to rerun.

*(The full pipeline will run with one command once Parts A–C are added.)*

---

## Data sources

The raw files are **not committed** (`data/raw/` is in `.gitignore`). `src/fetch_data.py` fetches them.

| Local file | Contents | Source URL | Size | SHA-256 |
|---|---|---|---|---|
| `data/raw/data.csv` | Crop Production in India: 246,091 rows, 1997–2015. Columns: `State_Name`, `District_Name`, `Crop_Year`, `Season`, `Crop`, `Area`, `Production` | `https://raw.githubusercontent.com/ritveek19/EDA_CropProduction/main/crop_production.csv` | 15,316,741 bytes | `5b2637058ca4aff2ef7c0e0f2f391bca712300d082693b585f489871fd91d520` |
| `data/raw/adm1.geojson` | geoBoundaries India ADM1: state and union territory polygons (simplified) | `https://www.geoboundaries.org/data/snapshots/1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/gbOpen/IND/ADM1/geoBoundaries-IND-ADM1_simplified.geojson` | 5,101,416 bytes | `c9a7c06e804b1c9693953d2be6375f26f452ba5ae799a9d407641bcd71b3f2f5` |
| `data/raw/adm2.geojson` | geoBoundaries India ADM2: district polygons (simplified), 736 districts | `https://www.geoboundaries.org/data/snapshots/1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/gbOpen/IND/ADM2/geoBoundaries-IND-ADM2_simplified.geojson` | 7,690,941 bytes | `1aee76dd861fb9e04102c0a6f05ff221e0aaf141c9a0fc5f0ebed9e9d96c3700` |

Per the brief, the crop data was originally published by India's Ministry of Agriculture on
data.gov.in, with area in hectares and production in tonnes (with exceptions; see Assumptions).

### How the fetch step treats the files
The files are treated as an untrusted partner delivery:
- **Saved byte for byte as delivered.** Nothing is parsed or rewritten at this stage.
- Each file is downloaded to `<name>.part`, checked, and only then renamed, so a file in `data/raw/` is always complete.
- The download is compared against `Content-Length` to catch a connection that closed early.
- **CSV:** its SHA-256 must match, and it must have exactly 246,091 data rows (the count stated in the brief).
- **GeoJSON:** must be valid JSON, a `FeatureCollection`, and contain features.
- Standard library only.

---

## Blockers and how I worked around them

| Blocker | What I did | Why it is safe |
|---|---|---|
| The brief's crop data link is on **Kaggle**, which requires a logged-in account and API credentials to download. | Fetched the same file from a public GitHub mirror (`ritveek19/EDA_CropProduction`). | The mirror has exactly the **246,091 rows** and the columns stated in the brief. The fetch script pins its SHA-256, so any different file is rejected. **Verified:** I downloaded the original from Kaggle while logged in, and its SHA-256 matches the mirror exactly (`5b2637…d520`). |
| The brief's boundary link (HDX: `data.humdata.org/dataset/geoboundaries-admin-boundaries-for-india`) returned **"page not found"**. | Fetched the boundaries directly from the **geoBoundaries API**, the original publisher that HDX mirrors, pinned to snapshot `1c423398…`. | Same dataset, from the original source; the snapshot ID and the SHA-256 values above make it reproducible. |
| Full-resolution boundary files are larger and slower. | Used the **simplified** ADM1 and ADM2 files. | The brief explicitly allows the simplified files. |

---

## File names and locations

| Path | What it is |
|---|---|
| `src/fetch_data.py` | Downloads and verifies the raw files |
| `src/db.py` | The database location (`data/pula.duckdb`) and a `connect()` helper, shared by every step |
| `src/load_raw.py` | Part A1: loads the CSV unchanged into `raw.crop_production` |
| `src/build_models.py` | Runs every `sql/*.sql` file in name order, in one transaction |
| `sql/01_clean.sql` | Part A2: builds the clean layer, `clean.crop_production` |
| `data/raw/` | Raw files, exactly as downloaded (not committed) |
| `data/pula.duckdb` | The DuckDB database file (not committed; rebuilt by the pipeline) |
| `requirements.txt` | Pinned Python dependencies |
| `.gitignore` | Excludes `.venv/`, `data/raw/`, `*.duckdb`, `__pycache__/`, `.DS_Store` |

**File names:** I saved the files under short local names (`data.csv`, `adm1.geojson`, `adm2.geojson`)
rather than the original names (`crop_production.csv`, `geoBoundaries-IND-ADM1_simplified.geojson`,
`geoBoundaries-IND-ADM2_simplified.geojson`). The table above maps each local file to its source URL and checksum.

**Planned layout** (following the brief):

| Path | Contents |
|---|---|
| `src/` | pipeline code |
| `sql/` | SQL models (clean layer, lookups, fact table) |
| `tests/` | tests for the transforms and checks |
| `reports/` | `dq_report.md`, `unmatched_districts.csv`, `rice_yield_map.png` |
| `outputs/` | district layer (GeoPackage) |
| `DESIGN.md` | Part D |
| `AI_USAGE.md` | how I used AI |

---

## Part A: ingest and model

### A1: raw layer (`src/load_raw.py`) ✅
**Database: DuckDB.** One file (`data/pula.duckdb`), no server to install or run, fast on a laptop, full SQL,
and it enforces primary keys (needed in A3). That fits the brief's "runs on a laptop with one documented command".

**Table `raw.crop_production`:** the CSV exactly as delivered, plus four provenance columns.

| Column | Meaning |
|---|---|
| `State_Name` … `Production` | The 7 original columns, **all stored as text**, unchanged |
| `_row_id` | The row's position in the file (1 = first data row), used to point at example rows in the data quality report |
| `_source_file` | The file the row came from (`data.csv`) |
| `_sha256` | The SHA-256 of that file, so every row can be traced to an exact file version |
| `_loaded_at` | When the load ran (UTC) |

**Key decisions:**
- **Everything is text, nothing is guessed** (`auto_detect = false`, every column declared `VARCHAR`). The raw layer is a faithful copy: `'Kharif     '` keeps its padding, and `'1254.00'` is not turned into a number. All cleaning happens in the next layer, in code.
- **Blank cells stay blank** (`force_not_null`): a missing production value is stored as `''`, exactly as in the file. The clean layer turns it into NULL.
- **Rows are read in file order** (`parallel = false`), so `_row_id` is the true line position.
- **Malformed rows stop the load** (`strict_mode = true`) instead of being silently patched.
- **The header is checked first:** a hidden byte-order mark is removed (`utf-8-sig`), and blank, duplicate or clashing column names stop the load.
- **One transaction:** the schema, table, insert and row-count check run together. If any step fails, including a row count other than 246,091, everything is rolled back and the database is left as it was.
- **Idempotent:** the table is rebuilt with `CREATE OR REPLACE TABLE` on every run. Running it twice gives 246,091 rows both times, not 492,182.
- **Values are passed as query parameters** (`?`), not pasted into the SQL text.
- The database file is not called `raw.duckdb`, because DuckDB names a database after its file, and "raw" would then be both a database and a schema.

**Verified:** 246,091 rows; `_row_id` runs from 1 to 246,091 with no gaps or repeats; `Season` keeps its padding (`'Kharif     '`, 11 characters); blank production cells are `''`; the stored `_sha256` matches the expected checksum.

### A2: clean layer (`sql/01_clean.sql`, run by `src/build_models.py`) ✅
**Table `clean.crop_production`:** one row for every raw row, with tidy text and proper types. Every rule
is written in SQL, so nothing is edited by hand.

**No rows are dropped or reinterpreted here.** The clean layer fixes *format* only. Deciding which rows to
fix, flag or exclude is a data quality decision, made with a stated reason in Part B. `_row_id` links
each clean row back to its raw row.

| Column | Type | Rule | Example |
|---|---|---|---|
| `_row_id` | BIGINT | carried over from raw | `1` |
| `state_name` | VARCHAR | trim the ends; collapse repeated inner spaces | `'Telangana '` → `'Telangana'` |
| `district_name` | VARCHAR | trim; collapse inner spaces; upper case, for consistent joining in Part C | `'NICOBARS'` |
| `season` | VARCHAR | trim | `'Kharif     '` → `'Kharif'` |
| `crop` | VARCHAR | trim; collapse inner spaces | `'Coconut '` → `'Coconut'`; `'Other  Rabi pulses'` → `'Other Rabi pulses'` |
| `crop_year` | INTEGER | blank → NULL, then `TRY_CAST` | `'2000'` → `2000` |
| `area_ha` | DOUBLE | blank → NULL, then `TRY_CAST`; unit is hectares (per data.gov.in) | `'1254.00'` → `1254.0` |
| `production` | DOUBLE | blank → NULL, then `TRY_CAST`; unit depends on the crop (see Assumptions) | `''` → `NULL` |

**Key decisions:**
- **Missing production becomes NULL, never 0.** A blank cell means "not reported", and a 0 means "nothing was harvested". For insurance pricing these are very different, so the two must not be mixed.
- **`TRY_CAST` instead of `CAST`:** a value that can't be converted becomes NULL instead of crashing the whole run. Part B counts those NULLs, so nothing is lost silently.
- **One transaction for all models:** `build_models.py` runs every `sql/*.sql` file in name order (`01_…` before `02_…`) inside one transaction. If any file fails, none of the changes are kept. Adding the next model is just a new SQL file.
- **Idempotent:** the table is rebuilt from the raw table with `CREATE OR REPLACE TABLE` on every run.

**Verified:**
- **246,091 rows**, the same as the raw layer: nothing dropped.
- **6 seasons**, with no padding: Kharif 95,951; Rabi 66,987; Whole Year 57,305; Summer 14,841; Winter 6,058; Autumn 4,949.
- **3,730 rows with missing production** (NULL), and **all of them come from blank cells** in the raw file. A NULL in the clean layer could mean "blank" or "failed to convert", so I compared each clean row with its raw row (joined on `_row_id`): **0 values failed conversion** in Production, Area or Crop_Year. No area or year values are missing.
- **No NaN, infinity or negative values** in `area_ha` or `production`. This needed its own check, because `TRY_CAST` turns the text `'nan'` into NaN and `'inf'` into infinity rather than NULL, so a NULL count alone would miss them.
- **Zero production is written as `.00`** in all 3,523 zero rows (some numbers have no leading zero, e.g. Area `.05`; they convert correctly). With two decimal places, `.00` can mean a true zero or a small amount rounded down, which is one more reason to flag zero production rather than trust it (Part B).
- **0 values** still padded or double-spaced.
- Cleaning **did not merge any names:** 33 states and 124 crops both before and after, so no categories were hidden by spacing differences. 652 state–district pairs; years 1997–2015.

## Initial profiling: issues the pipeline must handle

Found while exploring the raw CSV, before building Part A:

- **Text padding:** `Season` values are padded with spaces (`'Kharif     '`); some state names have trailing spaces (`'Telangana '`, `'Jammu and Kashmir '`); some crop names have stray spaces (`'Coconut '`, `'Other  Rabi pulses'`).
- **Missing and zero production:** 3,730 rows have no production value; 3,523 rows report production = 0 with area > 0.
- **Partial year:** 2015 has only 562 rows, against roughly 10,000–17,000 in other years.
- **District names are not unique across states:** 6 names appear in two states (e.g. AURANGABAD in Bihar and Maharashtra; BILASPUR in Chhattisgarh and Himachal Pradesh), so the state must be part of any key.
- **Units:** some crops are not reported in tonnes (see Assumptions), and there are implausible yields (e.g. rice above 200 t/ha).
- **Boundary mismatch:** 652 state–district pairs in the crop data against 736 districts in the 2021 boundaries, because districts were split and renamed after 2015.

## Assumptions (so far)
- **Production units:** coconut is assumed to be reported in number of nuts, and cotton, kapas, jute, mesta and sannhamp in bales; all other crops in tonnes. Yield for these crops will be labelled with its own unit, not mixed into t/ha. *(To be checked against the data during Part A.)*

---

## Progress

| Step | Status |
|---|---|
| Repository, virtual environment, pinned requirements | ✅ done |
| `src/fetch_data.py`: download and verify raw files | ✅ done (committed `dd4e098`) |
| Part A1: raw layer in DuckDB (`src/load_raw.py`) | ✅ done |
| Part A2: clean layer (`sql/01_clean.sql`, `src/build_models.py`) | ✅ done |
| Part A3–A5: lookups, fact table, yield, idempotency tests | ⏳ next |
| Part B: data quality | not started |
| Part C: geospatial | not started |
| Part D: production design | not started |

### Time spent
| Part | Time |
|---|---|
| Setup and data fetch | 40 mins |
| PartA1: raw layer | 32 mins|

## What I would do next
- Part A3–A5: lookup tables, a fact table with an enforced primary key and a yield column, and tests proving the pipeline is idempotent.
- Pin the GeoJSON SHA-256 values in `fetch_data.py` so a changed boundary file is detected automatically.
