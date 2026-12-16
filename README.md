# Pula take-home: district crop yield pipeline

[![CI](https://github.com/mikekeror-rgb/pula-yield-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/mikekeror-rgb/pula-yield-pipeline/actions/workflows/ci.yml)

A small pipeline that turns India's district crop statistics into a trustworthy historical
yield series (production ÷ area) per district, crop and season, for pricing an area-yield
index insurance product.

**Status:** All parts are complete: A, B and C (34 tests passing), Part D (`DESIGN.md`) and `AI_USAGE.md`.
The Docker build, the full pipeline and the tests run on every push in GitHub Actions (`.github/workflows/ci.yml`).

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

From the project root, **one command runs the whole pipeline**:

```bash
python src/pipeline.py     # fetch -> load raw -> build models and run the quality checks -> write the report -> geospatial
pytest -v                  # run the tests (builds a temporary database; never touches data/pula.duckdb)
```

`src/pipeline.py` runs these steps in order and stops at the first failure (exit code 1). Each can also be run on its own:

```bash
python src/fetch_data.py   # download and verify the raw files into data/raw/
python src/load_raw.py     # load the CSV unchanged into data/pula.duckdb (table raw.crop_production)
python src/build_models.py # build the models from sql/*.sql and run the 17 data quality checks
python src/dq_report.py    # write reports/dq_report.md from the latest check results
python src/geo.py          # match districts to polygons, compute land areas, check crop areas
```

- `fetch_data.py` skips files that are already present and still pass verification, so it is safe to rerun.
- `load_raw.py` replaces the raw table on every run, so rerunning gives the same 246,091 rows, never duplicates.
- `build_models.py` rebuilds every model and reruns every check on every run, so it is also safe to rerun.

### Or with Docker

```bash
docker build -t pula-yield-pipeline .
docker run --rm -v "$PWD/data:/app/data" -v "$PWD/reports:/app/reports" \
    -v "$PWD/outputs:/app/outputs" pula-yield-pipeline
```

The `Dockerfile` runs the same one command (`python src/pipeline.py`) on Python 3.14 with the pinned
requirements, as a non-root user. The volumes keep the downloads, database and outputs on the host.
**Tested in CI:** Docker is not installed on the machine this was built on, so GitHub Actions
(`.github/workflows/ci.yml`) builds the image on every push, then runs the whole pipeline and all 34 tests
inside the container, from a fresh checkout. CI pulls the same official `python:3.14-slim` image from the AWS
mirror (`--build-arg BASE_IMAGE=public.ecr.aws/docker/library/python:3.14-slim`), because Docker Hub
rate-limits GitHub's shared runners; a normal `docker build` uses Docker Hub as usual.

---

## Data sources

The raw files are **not committed** (`data/raw/` is in `.gitignore`). `src/fetch_data.py` fetches them.

| Local file | Contents | Source URL | Size | SHA-256 |
|---|---|---|---|---|
| `data/raw/data.csv` | Crop Production in India: 246,091 rows, 1997–2015. Columns: `State_Name`, `District_Name`, `Crop_Year`, `Season`, `Crop`, `Area`, `Production` | `https://raw.githubusercontent.com/ritveek19/EDA_CropProduction/main/crop_production.csv` | 15,316,741 bytes | `5b2637058ca4aff2ef7c0e0f2f391bca712300d082693b585f489871fd91d520` |
| `data/raw/adm1.geojson` | geoBoundaries India ADM1: state and union territory polygons (simplified) | `https://www.geoboundaries.org/data/snapshots/1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/gbOpen/IND/ADM1/geoBoundaries-IND-ADM1_simplified.geojson` | 5,101,416 bytes | `c9a7c06e804b1c9693953d2be6375f26f452ba5ae799a9d407641bcd71b3f2f5` |
| `data/raw/adm2.geojson` | geoBoundaries India ADM2: district polygons (simplified): 735 polygons (the API lists 736), one of them "DATA NOT AVAILABLE" | `https://www.geoboundaries.org/data/snapshots/1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/gbOpen/IND/ADM2/geoBoundaries-IND-ADM2_simplified.geojson` | 7,690,941 bytes | `1aee76dd861fb9e04102c0a6f05ff221e0aaf141c9a0fc5f0ebed9e9d96c3700` |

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
| `src/db.py` | The database location (`data/pula.duckdb`, or the `PULA_DB` environment variable if set) and a `connect()` helper, shared by every step |
| `src/load_raw.py` | Part A1: loads the CSV unchanged into `raw.crop_production` |
| `src/pipeline.py` | **The one command:** runs fetch, load, build, report and geospatial steps in order |
| `src/build_models.py` | Runs the `sql/*.sql` files in name order and the quality checks between them, all in one transaction |
| `src/quality.py` | Part B: the 17 data quality checks and the runner that records their results |
| `src/dq_report.py` | Part B: writes `reports/dq_report.md` from the check results |
| `src/geo.py` | Part C: matches districts to polygons, computes land areas and checks crop areas against them |
| `data/district_aliases.csv` | Part C: reviewed district name aliases (committed: these are decisions, not raw data) |
| `reports/unmatched_districts.csv` | Part C: districts without a polygon, with the reason and proposed fix |
| `sql/00_reset.sql` | Drops the models child-first (pricing table, fact table, lookups) so every build starts clean |
| `sql/01_clean.sql` | Part A2: builds the clean layer, `clean.crop_production` |
| `sql/02_dims.sql` | Part A3: lookup tables `dim_season`, `dim_crop`, `dim_district` |
| `sql/03_facts.sql` | Part A3/A4: fact table `fact_crop_season` with enforced keys and yield |
| `sql/04_mart.sql` | Part B: the pricing table `mart.yield_series` (fact table minus excluded rows, with flags) |
| `tests/conftest.py` | Builds the whole pipeline once into a temporary database for the tests |
| `tests/test_part_a.py` | Part A5: tests for the raw and clean layers, lookups, keys, yield and idempotency |
| `tests/test_part_b.py` | Part B: tests that the checks catch planted problems, block failures stop the build, and the pricing table excludes the right rows |
| `tests/test_part_c.py` | Part C: tests for name matching, land areas, the plausibility check and the rice layer |
| `outputs/district_rice_yield_2010_2014.gpkg` | Part C4: district layer with the average 2010–2014 rice yield |
| `reports/rice_yield_map.png` | Part C4: map of that layer |
| `reports/dq_report.md` | Part B: the data quality report (generated) |
| `pytest.ini` | Tells pytest where the code (`src/`) and tests (`tests/`) are |
| `Dockerfile`, `.dockerignore` | Runs the pipeline in a container (optional extra from the brief) |
| `.github/workflows/ci.yml` | CI: builds the Docker image and runs the pipeline and tests in it on every push |
| `DESIGN.md` | Part D: production design |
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

### A3: lookup tables (`sql/02_dims.sql`) ✅
Facts about each season, crop and district are stored **once**, in a lookup table, instead of being repeated
on 246,091 rows. The fact table joins to them. Each table is created **with a primary key first and then
filled**, so DuckDB rejects a duplicate season, crop or district.

| Table | Rows | Primary key | Holds |
|---|---|---|---|
| `dim_season` | 6 | `season` | the valid seasons, their order, and `is_whole_year` |
| `dim_crop` | 124 | `crop` | each crop's `production_unit` (tonnes, bales, nuts), `yield_unit` (t/ha, bales/ha, nuts/ha) and `is_aggregate` (true for the 3 subtotal rows: Total foodgrain, Pulses total, Oilseeds total) |
| `dim_district` | 652 | `(state_name, district_name)` | each district, with a unique `district_key` (`'state_name|district_name'`); Part C adds the matching polygon |

**Key decisions:**
- **Seasons are a fixed list, not `SELECT DISTINCT` from the data.** The table defines what is valid: Kharif, Rabi, Autumn, Summer, Winter, Whole Year. Built from the data, a bad value would quietly become "valid". All 246,091 clean rows have a season in this list.
- **`is_whole_year`:** "Whole Year" crops hold the land across every season, so adding their area to the other seasons' can count the same land twice. This matters for the area plausibility check in Part C.
- **Crops come from the data; their units are a documented decision.** The source file has no unit column, so each crop's unit is written in code and checked against typical yields (see below and Assumptions). Production is never added up across crops with different units.
- **Districts are keyed by state and district.** Six district names exist in two states (e.g. AURANGABAD in Bihar and Maharashtra; BILASPUR in Chhattisgarh and Himachal Pradesh). Keyed on the name alone, two different places would merge into one.

**Verified:** 6 seasons, 124 crops (117 in tonnes, 6 in bales, 1 in nuts) and 652 districts; no duplicates (enforced by the keys); every clean row's season is in `dim_season`.

#### Checking the unit assumption against the data
Median and 90th-percentile yields (production ÷ area, rows with area and production above 0):

| Crop | Unit used | Median | 90th pct. | Verdict |
|---|---|---|---|---|
| Rice / Wheat / Maize | tonnes | 1.94 / 1.89 / 1.80 | 3.2 / 3.6 / 3.7 | ✅ realistic t/ha |
| Sugarcane | tonnes | 53.3 | 95.0 | ✅ sugarcane really yields 50–90 t/ha |
| Cotton(lint) | bales | 1.38 | 3.2 | ✅ lint is about 0.2–0.5 t/ha in India, so 1.38 only fits bales |
| Jute / Mesta | bales | 9.33 / 5.0 | 15.6 / 9.8 | ✅ 9 t/ha of jute fibre is impossible; 9 bales (about 1.7 t) is realistic |
| Jute & mesta | bales | 8.02 | 8.7 | ✅ consistent with jute and mesta (20 rows) |
| Sannhamp | bales | 0.50 | 3.3 | ⚠️ ambiguous: 0.5 is realistic in tonnes, low in bales |
| Kapas | bales | 0.91 | 1.1 | ⚠️ ambiguous, only 12 rows: plausible in tonnes |
| Coconut | nuts | 43.1 | 11,291.6 | ❌ **mixed units** (see below) |

**Coconut is reported in different units in different states:**

| States | Median yield per hectare | Looks like |
|---|---|---|
| Puducherry, Telangana, Andhra Pradesh | about 10,300–11,300 | nuts |
| Kerala, Assam, Goa, Andaman and Nicobar Islands | about 3,700–6,300 | nuts |
| Karnataka, Tamil Nadu, West Bengal | about 5–14 | a different unit (possibly tonnes or thousands of nuts) |

Even within a state the range jumps (West Bengal: 2 to 38,800). There is no unit column to tell these apart,
so no single unit is correct for coconut. **Decision: coconut is flagged and excluded from the yield series**
(Part B) until the partner confirms each state's unit. Guessing would produce yields wrong by a factor of up to about 1,000.

### A3 + A4: fact table with yield (`sql/03_facts.sql`) ✅
**Table `fact_crop_season`:** one row per **district, year, season and crop**, holding area, production and
yield. This is the table the pricing team reads.

| Column | Type | Meaning |
|---|---|---|
| `state_name`, `district_name` | VARCHAR | the district (keyed with its state) |
| `crop_year` | INTEGER | the crop year |
| `season` | VARCHAR | one of the 6 seasons in `dim_season` |
| `crop` | VARCHAR | one of the 124 crops in `dim_crop` |
| `area_ha` | DOUBLE | area in hectares |
| `production` | DOUBLE | production, in the crop's unit (`dim_crop.production_unit`) |
| `yield` | DOUBLE | **production ÷ area_ha** |
| `yield_unit` | VARCHAR | **`t/ha`**, `bales/ha` or `nuts/ha`, from `dim_crop` |
| `source_row_id` | BIGINT | links back to `raw.crop_production._row_id` |

**Primary key:** `(state_name, district_name, crop_year, season, crop)`, the grain the brief asks for.

**Foreign keys:** `season` → `dim_season`; `crop` → `dim_crop`; `(state_name, district_name)` → `dim_district`.

**Key decisions:**
- **The keys are enforced by the database, not just documented.** DuckDB rejects a duplicate row and any row whose season, crop or district is not in the lookup tables.
- **Yield is only calculated when it can be:** `yield = production / area_ha` when area is above 0 and production is present. There is never a division by zero, and **missing production gives a missing yield, not 0**.
- **Every yield carries its unit.** 233,921 rows are in t/ha, 10,185 in bales/ha and 1,985 in nuts/ha, so units are never mixed.
- **Every number can be traced** to its exact line in the raw file through `source_row_id`.
- **Nothing is filtered out here.** Coconut, zero production and outlier yields are kept: the fact table records what the partner delivered, with correct types and units. Part B adds the flags that decide which rows go into the pricing series, each with a stated reason.
- **Rebuild order (`sql/00_reset.sql`):** the fact table references the lookups, and DuckDB will not drop a table that another table references. So each build first drops the tables child-first (fact, then lookups), then rebuilds them in order: clean → lookups → fact. Without this, the second run would fail when it tried to replace a lookup table (I confirmed this behaviour in a small test).

**Verified:**
- **246,091 rows**: every clean row fits the key, so there are no duplicate district–year–season–crop combinations.
- **3,730 rows have no yield** (missing production) and **3,523 have a yield of 0** (production `.00`).
- **The primary key is enforced:** inserting a copy of an existing row is rejected:
  `Constraint Error: Duplicate key "state_name: Madhya Pradesh, district_name: SIDH…"`.
- **The foreign keys are enforced** (tested on a copy of the database): rows with an unknown season (`'Monsoon'`), crop (`'Unicorn grass'`) or district (`'NOWHERE'`) are all rejected with a `ConstraintException`.
- **Idempotent:** building twice in a row gives the same 246,091 rows and the same checksum of every value in the fact table (`sum(hash(...))` over all columns).

### A5: tests (`tests/`) ✅
Every claim made above about Part A is checked automatically. Run from the project root:

```bash
pytest -v
```

**How the tests run safely:** `tests/conftest.py` builds the whole pipeline once (load raw, then build all
models) into a **temporary database**, never `data/pula.duckdb`. `src/db.py` reads the database location from
the `PULA_DB` environment variable when it is set (and uses `data/pula.duckdb` otherwise). The test setup sets
it to a temporary file before importing the pipeline, then **checks that the loader really points at the test
database and stops if it doesn't**, so a test run can never overwrite real data.

| Test | What it proves |
|---|---|
| `test_raw_row_count` | the raw layer has all 246,091 rows |
| `test_raw_is_unchanged` | the raw layer keeps the original padding (e.g. `'Kharif     '`), so it really is unchanged |
| `test_clean_has_no_padding` (×4: state, district, season, crop) | no clean text value has stray spaces at the ends or doubled inside |
| `test_blank_production_becomes_null` | blank production cells become NULL, and no non-blank value failed to convert |
| `test_no_nan_or_infinity` | no NaN or infinity values in area or production |
| `test_lookup_counts` (×3) | 6 seasons, 124 crops and 652 districts |
| `test_primary_key_is_enforced` | inserting a duplicate row into the fact table is rejected with a primary key error |
| `test_foreign_key_is_enforced` | a row with an unknown season (`'Monsoon'`) is rejected with a foreign key error |
| `test_yield_rules` | yield is NULL when production is missing, and equals production ÷ area otherwise |
| `test_yield_units` | yields carry the right unit (e.g. rice in t/ha, jute in bales/ha) |
| `test_build_is_idempotent` | building twice gives the same row count and the same checksum (`sum(hash(...))`) of every fact table row |

**Result:** 16 passed.

**Test design notes:**
- The key tests check the **kind** of error, not just that something failed: the duplicate test expects a "primary key" error and the season test a "foreign key" error. The season test also uses a new year (9999), so the row is new to the primary key and only the foreign key can reject it.
- The pipeline is built **once per test session** (`scope="session"`), so the tests take seconds, not minutes.

## Part B: data quality ✅

**Full report:** [`reports/dq_report.md`](reports/dq_report.md), generated on every run, with every check's
rule, severity, failing rows, districts affected, action, reason and example rows.

### How the checks work
- **17 automated checks** (`src/quality.py`). Each is one SQL query that returns the failing rows, plus its category, a plain-English rule, a severity, an action (fix, flag or exclude) and the reason for that action.
- **They run inside the build**, in the same transaction as the models (`src/build_models.py`):

  ```
  00_reset, 01_clean, 02_dims  ->  5 block checks  ->  stop if any fail
  03_facts                     ->  12 warn checks  ->  save results
  04_mart                      ->  the pricing table
  ```

- **block:** the delivery can't be trusted as a whole. The build stops with exit code 1 and everything is rolled back, so **nothing is published and the last good pricing table stays in place**. Block checks run on the clean layer, *before* the fact table, because the fact table's keys would reject bad rows without saying how many there are.
- **warn:** the rows are flagged or excluded and the run continues.
- **Results are stored:** `dq.check_results` (one row per check: counts, districts affected, up to 5 example rows) and `dq.row_flags` (one row per failing row and check, linked to the raw file by `source_row_id`).

### Results on this delivery
**Block checks: all 5 passed (0 failing rows).**

| Check | Category | Rule |
|---|---|---|
| `key_fields_missing` | completeness | state, district, year, season, crop and area present |
| `duplicate_key` | uniqueness | one row per district, year, season and crop |
| `unknown_season` | valid values | season is one of the six in `dim_season` |
| `failed_number_conversion` | valid values | year, area and production are numbers when not blank |
| `impossible_number` | valid values | no NaN, infinite or negative area or production |

**Warn checks: 12, with these decisions:**

| Check | Category | Failing rows | Districts | Action | Why |
|---|---|---|---|---|---|
| `production_missing` | completeness | 3,730 | 412 | **exclude** | no yield can be computed |
| `production_zero` | plausibility | 3,523 | 278 | **exclude** | a real total failure, missing data coded as 0, or a small value rounded down (it is written `.00`); ask the partner which |
| `coconut_mixed_units` | consistency | 1,985 | 157 | **exclude** | states report coconut in different units, so no single unit is right |
| `partial_year` | completeness | 562 | 34 | **exclude** | 2015 has 562 rows against a median of about 13,800 a year |
| `yield_outlier_high` | plausibility | 211 | 125 | **exclude** | far above the crop's usual range; most likely a typing or unit error |
| `area_jump` | consistency between rows | 5,719 | 583 | flag | area changes 10-fold or more year to year; too many to exclude without the partner |
| `ambiguous_unit` | consistency | 2,407 | 318 | flag | sannhamp and kapas could be in bales or tonnes |
| `yield_outlier_low` | plausibility | 1,236 | 324 | flag | could be a real crop failure, which is exactly what the insurance covers |
| `whole_year_overlap` | consistency between rows | 792 | 162 | flag | adding up seasons could count the same land twice |
| `short_rice_history` | completeness | 128 | 44 | flag | fewer than 5 years of rice: too little history to price |
| `very_small_area` | plausibility | 26 | 13 | flag | under 1 ha, a small change swings the yield |
| `aggregate_crop_row` | consistency | 880 | 210 | **exclude** | "Total foodgrain", "Pulses total" and "Oilseeds total" are subtotals of other crops, so they would count the same land and harvest twice (found by the Part C land-area check; see below) |

**Outliers** are judged per crop (50 t/ha is normal for sugarcane but impossible for rice) and on a log scale
(yields are skewed, so a few huge values would otherwise stretch the limits): a yield is an outlier when it is more
than 3 interquartile ranges outside the crop's middle half. **High** outliers are excluded; **low** ones are only
flagged, because a very low yield may be a real failure. Example of a high outlier: maize in Nashik, Maharashtra,
1997: 1,494 t against an area of **1 ha**, so 1,494 t/ha against a usual 1.8 t/ha. Several Maharashtra districts show
the same pattern that year, which points to the area being entered in the wrong unit.

### The pricing table: `mart.yield_series` (`sql/04_mart.sql`)
The table the pricing team reads: **the fact table minus every row any check excludes**, with a `dq_flags` list on
each remaining row naming the checks that flagged it. The fact table itself stays complete.

| | Rows |
|---|---|
| Fact table `fact_crop_season` | 246,091 |
| Excluded (a row can fail more than one check) | 10,849 |
| **Pricing table `mart.yield_series`** | **235,242** |
| … of which kept but flagged | 9,477 |

About 4.4% of rows are removed from pricing and about 3.9% are kept but marked.

**How the subtotal rows were found:** they were not caught by the first 16 checks. Comparing each district's
total crop area with its real land area (Part C) showed, for example, Nadia (West Bengal) in 1997 with 8,580,100 ha
of "Oilseeds total" in a district of about 382,000 ha. Three of the 124 "crops" turned out to be subtotals of other
crops (880 rows across 210 districts; 867 of them had passed every other check and were in the pricing table).
They are now marked `is_aggregate` in `dim_crop` and excluded by the `aggregate_crop_row` check.

### The three issues that would most distort the pricing series
In short (full text at the end of the report):
1. **Production missing or zero** (3,730 blank and 3,523 zero rows): treating missing as zero would look like total crop failure and overprice the cover; dropping real failures would underprice it.
2. **Mixed units and impossible yields** (1,985 coconut rows and 211 extreme yields): one bad value moves a district's average and trend, which sets the insured yield.
3. **The partial year** (2015: 562 rows): only some districts and crops reported, so it would bend the multi-year trend.

### Tests (`tests/test_part_b.py`)
On this delivery every block check passes, so these tests **plant problems** in a throwaway copy of the test database to prove the checks catch them.

| Test | What it proves |
|---|---|
| `test_block_checks_pass_on_delivery` | every block check finds 0 rows in this delivery |
| `test_check_catches_planted_nan` | a planted NaN area is caught by `impossible_number` |
| `test_check_catches_planted_duplicate` | a planted duplicate row is caught by `duplicate_key` |
| `test_block_failure_stops_the_build` | a failing block check raises `QualityError`, so nothing is published |
| `test_pricing_table_excludes_rows` | no 2015, coconut or missing-production rows in the pricing table, and pricing rows = fact rows − excluded rows |
| `test_flags_trace_to_raw_rows` | every flagged row points at a real line in the raw file |
| `test_report_is_written` | the report is written and names every check (written to a temporary file, not the real report) |

**Result:** 7 passed (34 in total across Parts A–C; see the Part C tests).

## Part C: geospatial ✅

All of Part C is in `src/geo.py` (`python src/geo.py`, also run by `src/pipeline.py`).

### What the boundary files contain
| Finding | Consequence |
|---|---|
| 735 district polygons, 36 states, in EPSG:4326 (degrees) | areas must be computed after reprojecting |
| The district file has **no state column** | each district's state is found by a spatial join (below) |
| 7 district names occur twice (Aurangabad, Bilaspur, Bijapur, Hamirpur, Balrampur, Pratapgarh, Raigarh) | match on state **and** district, as in Part A |
| One polygon is called "DATA NOT AVAILABLE" (about 8.6 million ha) | not a district, so it is skipped |
| No invalid geometries; 41 multi-part districts (islands and enclaves) | usable as they are |

### C1: matching crop districts to polygons
1. **Each polygon gets a state:** a point guaranteed to be inside each district (`representative_point()`) is joined to the state polygons (`within`). Comparing whole polygons would fail where the two files' borders differ slightly. A fallback (`sjoin_nearest`, in a metric projection) handles any point that misses its simplified state outline; on this delivery all 647 matched polygons were placed by `within`.
2. **Names are normalised** on both sides: upper case, `&` → `AND`, accents and anything that is not a letter or digit removed. So `Andaman & Nicobar` and `ANDAMAN AND NICOBAR` give the same key.
3. **Matching runs in stages,** and each district records the method that matched it (`geo.district_match`):

| Method | Meaning | Districts | Fact rows |
|---|---|---|---|
| `exact` | same state and district once normalised | 564 | 213,834 (86.9%) |
| `state_alias` | same district, but its state has another name or the district has moved state | 6 | 626 (0.3%) |
| `district_alias` | a confirmed row in `data/district_aliases.csv` | 77 | 28,508 (11.6%) |
| `unmatched` | no polygon (see C2) | 5 | 3,123 (1.3%) |

**Match rate: 647 of 652 districts (99.2%), covering 98.7% of the crop rows.**

**State aliases** (in code): Andaman and Nicobar Islands → `Andaman & Nicobar`; Dadra and Nagar Haveli → `Dadra and Nagar Haveli and Daman and Diu` (merged in 2020); Leh and Kargil → `Ladakh` (a separate territory since 2019); Yanam, part of Puducherry but surrounded by Andhra Pradesh, which is where the spatial join places it.

**District aliases** (`data/district_aliases.csv`, committed because it holds decisions, not raw data): 80 rows, each with a note. 77 are marked `confirmed = yes` and applied: spellings (VISAKHAPATANAM → Visakhapatnam, BEED → Bid), renames (NAWANSHAHR → Shahid Bhagat Singh Nagar, SONEPUR → Subarnapur, TUTICORIN → Thoothukkudi), abbreviations (S.A.S NAGAR → Sahibzada Ajit Singh Nagar) and fuller official names (DANTEWADA → Dakshin Bastar Dantewada). 3 rows (Mahbubnagar, Rangareddi, Bardhaman) are documented but deliberately **not** applied, because those districts were split (C2).

**Similar names are only suggested, never applied automatically.** A wrong match would attach one district's yields to another district's polygon with no sign of the error. The fuzzy suggestions proved the point: the **first** suggestion for EAST SINGHBUM was *Pashchimi* (West) Singhbhum, and the suggestions for NABARANGPUR and SANT RAVIDAS NAGAR included different districts. Every alias was reviewed by hand.

**Safety checks in the code:** an alias must point at a polygon that exists in the right state; an alias for a district not in the crop data stops the run; and if two crop districts ever claim the same polygon, the run stops rather than silently merging them.

### C2: unmatched districts (`reports/unmatched_districts.csv`)
The 5 unmatched districts were all **split into several new districts after 2015**, so their data covers an old, larger area that no single new polygon represents:

| District | Split | Rows |
|---|---|---|
| KARBI ANGLONG (Assam) | 2016, into Karbi Anglong East and West | 588 |
| MAHBUBNAGAR, RANGAREDDI, WARANGAL (Telangana) | 2016, Telangana redrew its districts | 666, 693, 573 |
| BARDHAMAN (West Bengal) | 2017, into Purba and Paschim Barddhaman | 603 |

**How each type of failure is resolved:**

| Type of failure | Found | Resolution |
|---|---|---|
| Spelling, rename or abbreviation | 77 | reviewed alias table, each row confirmed by a person |
| State renamed, merged or district moved state | 6 | state aliases in code |
| **District split after the data period** | 5 | map the old district to the **union** of its successor polygons, or use boundaries from the same period as the data |
| Not in the boundaries at all | 0 | ask the partner, or use an older boundary set (e.g. the 2011 census districts) |

**Limitation: a name match is not always an area match.** A district can keep its name after losing territory, so even an exact match can attach old, larger-area data to a newer, smaller polygon. Known cases are noted in the alias table (Kanchipuram lost Chengalpattu in 2019, Villupuram lost Kallakurichi in 2019, Darjeeling lost Kalimpong in 2017, Paschim Medinipur lost Jhargram in 2017), and the C3 check finds others (Firozepur lost Fazilka in 2011). The fix is to use boundaries from the same period as the data (1997–2015).

### C3: land area and crop-area plausibility
**Land area** (`geo.district_area`): each polygon is reprojected to **ESRI:102028 (Asia South Albers Equal Area Conic)**, then `area / 10,000` gives hectares. The files are in degrees, which are not a fixed size, so area must be computed in an **equal-area** projection, where every square metre counts the same; this Albers projection is designed for South Asia.

Total for the 734 district polygons: **318.8 million ha** (India's official area is about 328.7 million ha; the difference is mainly the "DATA NOT AVAILABLE" polygon, which is excluded).

**Checked against published district areas:**

| District | Computed (km²) | Published (km²) | Difference |
|---|---|---|---|
| Pune | 15,651 | 15,643 | +0.1% |
| Nashik | 15,551 | 15,530 | +0.1% |
| Thiruvananthapuram | 2,223 | 2,192 | +1.4% |
| Kachchh | 42,638 | 45,674 | −6.6% (salt-marsh coastline drawn differently, and simplified boundaries) |

**Plausibility** (`geo.area_plausibility`): for each matched district and year, the total crop area is compared with the land area.
- **Subtotal rows are left out** (`dim_crop.is_aggregate`), and **"Whole Year" crops are kept in a separate column**, so the same land is not counted twice.
- **The cut-off is 2, not 1.** The same field is often cropped in Kharif *and* Rabi (India's cropping intensity is about 1.4), so total crop area can genuinely exceed land area. A ratio above 2 is implausible, and **a single row larger than the whole district** is impossible as reported.

| Measure (9,752 district-years) | Result |
|---|---|
| Median crop area ÷ land area | **0.59** (crops cover about 59% of the land, which is realistic) |
| Ratio above 1 | 1,936 (can be real: two seasons on the same land) |
| **Ratio above 2** | **106** (implausible) |
| **One row larger than the whole district** | **132** (impossible as reported) |

**What the highest ratios show:**
- **Firozepur, Punjab: about 4× in every year.** Fazilka was carved out of Firozpur in 2011, so the 2021 polygon is smaller than the district the data describes, even though the name matched exactly. This is a **boundary-period problem, not bad data**.
- **Mahe, Puducherry, 2000: 15.8×.** A tiny enclave of about 900 ha reporting 14,242 ha of crops (8,795 ha of rice alone), which is a **data error**.
- **The check also found a flaw in Part B:** before the subtotal rows were excluded, Nadia (West Bengal) showed 8,580,100 ha of "Oilseeds total" in 1997, in a district of about 382,000 ha. This led to the `aggregate_crop_row` check (see Part B).

### C4: rice yield layer and map
**Outputs:**
- [`outputs/district_rice_yield_2010_2014.gpkg`](outputs/district_rice_yield_2010_2014.gpkg): GeoPackage, layer `district_rice_yield_2010_2014`, EPSG:4326
- [`reports/rice_yield_map.png`](reports/rice_yield_map.png): the map

![Average rice yield by district, 2010–2014](reports/rice_yield_map.png)

**The layer:** all 734 district polygons, each with:

| Column | Meaning |
|---|---|
| `shape_id`, `polygon_name` | the polygon (from the boundary file) |
| `state_name`, `district_name` | the matched crop-data district (empty if none) |
| `rice_yield_t_ha` | **average rice yield, 2010–2014, in t/ha** |
| `rice_area_ha`, `rice_production_t` | the totals it is computed from |
| `years_with_data` | how many of the 5 years have data |
| `rows_used` | how many crop rows went into the average |

**Decisions:**
- **Area-weighted average:** total production ÷ total area across the five years and all rice seasons. This is the yield of the district's whole rice area, which is what an area-yield product insures. A plain mean of yearly yields would let a small, unusual season count as much as the main one.
- **Read from the pricing table** (`mart.yield_series`), so Part B's exclusions apply: missing or zero production, extreme yields and subtotal rows never reach the average.
- **`years_with_data` is kept** so a short history is visible: Chandigarh's 5.15 t/ha, the highest value, comes from a single year. 67 districts have fewer than 3 of the 5 years.
- **Every polygon stays in the layer**, so the map shows where data is missing instead of hiding it.
- **Map:** drawn in an India projection (EPSG:7755) so the country is not stretched as it would be in plain degrees; colour scale from the 2nd to the 98th percentile so a few extreme districts do not wash out the rest; **grey = no data or excluded**; state outlines for orientation. The GeoPackage stays in EPSG:4326, the standard for exchanging files.

**Results:** **570 of 734 polygons have a yield.** Median **2.14 t/ha**, range 0.12–5.15 t/ha. The pattern matches known geography: the highest yields are in Punjab, Haryana, Tamil Nadu and coastal Andhra Pradesh, the lowest in central India (e.g. Solapur 0.27 t/ha and Osmanabad 0.32 t/ha in dry Maharashtra).

**Why some areas are grey:**
- **Jharkhand:** the delivery has **no rice rows at all for 2008–2014**, a gap in the data rather than in the pipeline.
- **Telangana:** the data has only its 10 older districts; the 2021 boundaries split them into many new ones, most of which have no data (and four older districts are the unmatched splits from C2).
- **87 of the 734 polygons have no matching crop district**, mostly districts created after 2015.
- Regions that grow little or no rice (e.g. western Rajasthan, Kachchh, Ladakh).

### Tests (`tests/test_part_c.py`)
`geo.py` writes real report and output files, so the test fixture redirects them to a temporary folder: a test run never overwrites the deliverables. `geo` is imported inside a fixture, after the test database is set up, because `db.py` fixes the database path when it is first imported.

| Test | What it proves |
|---|---|
| `test_normalise_ignores_ampersands_case_and_accents` | `Andaman & Nicobar` = `ANDAMAN AND NICOBAR`, and `Bihār` = `BIHAR` |
| `test_area_is_in_hectares` | a 1 km × 1 km square in the equal-area projection is 100 ha |
| `test_match_rate` | 647 districts matched, 5 unmatched |
| `test_no_polygon_is_matched_twice` | no polygon is attached to two crop districts |
| `test_unconfirmed_aliases_are_not_applied` | alias rows not marked `confirmed = yes` (the split districts) are ignored |
| `test_two_districts_claiming_one_polygon_stops_the_run` | a bad alias that reuses a polygon stops the run instead of merging two districts |
| `test_unmatched_report_explains_each_district` | every unmatched district has a reason and a proposed fix |
| `test_land_areas_are_positive_and_plausible` | 734 polygons, all with a positive area, about 318.8 million ha in total |
| `test_plausibility_leaves_out_subtotal_crops` | Nadia 1997 is no longer 22 times its land area once subtotal rows are left out |
| `test_rice_layer` | 734 polygons, 570 with a yield, all yields between 0 and 15 t/ha, 1–5 years each, and the map is written |
| `test_rice_layer_uses_only_kept_rows` | the layer is built from exactly the pricing-table rows, so nothing excluded in Part B gets in |

**Result: 34 passed** in total (16 for Part A, 7 for Part B, 11 for Part C).

## Initial profiling: issues the pipeline must handle

Found while exploring the raw CSV, before building Part A:

- **Text padding:** `Season` values are padded with spaces (`'Kharif     '`); some state names have trailing spaces (`'Telangana '`, `'Jammu and Kashmir '`); some crop names have stray spaces (`'Coconut '`, `'Other  Rabi pulses'`).
- **Missing and zero production:** 3,730 rows have no production value; 3,523 rows report production = 0 with area > 0.
- **Partial year:** 2015 has only 562 rows, against roughly 10,000–17,000 in other years.
- **District names are not unique across states:** 6 names appear in two states (e.g. AURANGABAD in Bihar and Maharashtra; BILASPUR in Chhattisgarh and Himachal Pradesh), so the state must be part of any key.
- **Units:** some crops are not reported in tonnes (see Assumptions), and there are implausible yields (e.g. rice above 200 t/ha).
- **Boundary mismatch:** 652 state–district pairs in the crop data against 736 districts in the 2021 boundaries, because districts were split and renamed after 2015.

## Assumptions (so far)
- **Production units:** the file has no unit column, so units were inferred and checked against typical yields (see A3). Cereals, sugarcane and the other 117 crops fit **tonnes**. Cotton(lint), jute, mesta and jute & mesta fit **bales**. Sannhamp and kapas are **ambiguous** (their medians fit tonnes better); they are kept as bales, as fibres usually are, and flagged as uncertain. Each yield carries its own unit (t/ha, bales/ha, nuts/ha) and units are never mixed.
- **Coconut:** reported in inconsistent units across states (median about 10,000 per hectare in Andhra Pradesh and Puducherry, against 5–14 in Karnataka, Tamil Nadu and West Bengal). It is labelled "nuts" in `dim_crop` but flagged and excluded from the yield series until the partner confirms the units.

---

## Progress

| Step | Status |
|---|---|
| Repository, virtual environment, pinned requirements | ✅ done |
| `src/fetch_data.py`: download and verify raw files | ✅ done (committed `dd4e098`) |
| Part A1: raw layer in DuckDB (`src/load_raw.py`) | ✅ done |
| Part A2: clean layer (`sql/01_clean.sql`, `src/build_models.py`) | ✅ done |
| Part A3: lookup tables (`sql/02_dims.sql`) | ✅ done |
| Part A3/A4: fact table with enforced keys and yield (`sql/03_facts.sql`) | ✅ done |
| Part A5: tests (`tests/test_part_a.py`, 16 passing) | ✅ done |
| Part B: data quality (17 checks, report, pricing table, 7 tests) | ✅ done |
| Part C1–C2: district matching, unmatched report (`src/geo.py`) | ✅ done |
| Part C3: land areas and plausibility check | ✅ done |
| Part C4: rice yield layer and map | ✅ done |
| Part C tests (`tests/test_part_c.py`, 11 passing; 34 in total) | ✅ done |
| Part D: `DESIGN.md` | ✅ done |
| `AI_USAGE.md` | ✅ done |
| Dockerfile, tested in CI (GitHub Actions) | ✅ done |

### Time spent
| Part | Time |
|---|---|
| Setup and data fetch | 40 mins |
| Part A1: raw layer | 32 mins |
| Part A2: clean layer | about 25 mins |
| Part A3: lookup tables | about 25 mins |
| Part A3/A4: fact table and yield | about 10 mins |
| Part A5: tests | about 20 mins |
| **Part A total (A1–A5)** | **about 1 h 50 mins** |
| Part B: data quality (checks, pricing table, report, tests) | about 55 mins (17:48–18:42) |
| Part C1–C3: matching, aliases, land areas, plausibility (plus the subtotal fix in Part B) | about 1 h 50 mins (18:45–20:34) |
| Part C4 and Part C tests: rice layer, map, tests | about 25 mins (20:36–21:00) |
| Part D: `DESIGN.md` | about 55 mins (22:32–23:25) |
| `AI_USAGE.md`, Docker tested in CI | about 25 mins (23:25–23:50) |

Times for A2–A5, and the end of Part D, are estimated from the commit history and file timestamps (the gap between finishing one
step and the next), so they include writing the README for each step. The brief suggests about 75 minutes for Part A; the extra
time went into checking the data: confirming the mirror against the Kaggle original, separating blank cells
from failed conversions, and testing the crop units against typical yields.

## What I would do next
- Use district boundaries from the same period as the data (1997–2015), so that a district's area matches the area its data describes (see the Part C limitation).
- Pin the GeoJSON SHA-256 values in `fetch_data.py` so a changed boundary file is detected automatically.
