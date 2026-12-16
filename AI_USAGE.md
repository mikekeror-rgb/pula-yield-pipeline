# AI usage
## Tools
- **Claude (claude.ai chat and Claude Code in the terminal):** planning, explaining concepts, reviewing my code and queries, profiling the data, and writing most of the code and documentation (details below).
- No other AI tools.

## How I worked with it
Claude wrote most of the code from my prompts, part by part. My role was to set the direction, run every step myself, question the results, check the numbers against the raw data and published sources, and make the decisions (what to exclude or flag, which aliases to confirm, the design in DESIGN.md). I only committed what I could explain.

## Part by part

### Setup and data fetch (`src/fetch_data.py`)
| | |
|---|---|
| **Tool and use** | Claude: found a public mirror of the Kaggle file and the geoBoundaries API download links; reviewed my fetch script |
| **What I asked** | "How can the pipeline download the data without Kaggle credentials?"; "Review my fetch script" |
| **Kept, changed, rejected** | Rejected my first version, which parsed and re-saved the CSV with pandas and so changed the raw file; Claude wrote the final byte-for-byte version |
| **How I checked it** | Downloaded the original from Kaggle while logged in and confirmed its SHA-256 matches the mirror; reran `shasum -a 256` on my files; ran the script twice to confirm it skips verified files |

### Part A: ingest and model (`src/load_raw.py`, `src/build_models.py`, `sql/`, `tests/test_part_a.py`)
| | |
|---|---|
| **Tool and use** | Claude: suggested DuckDB and the layer design (raw as text → clean → lookups → fact), gave SQL outlines for each file, profiled the data (padding, missing and zero production, district names shared by two states, units), and found that DuckDB will not drop a table that another references (hence `00_reset.sql`) |
| **What I asked** | "What's next for A2?"; "Check my load_raw.py"; "Do the same check for Area and Crop_Year" |
| **Kept, changed, rejected** | Kept the layer design and the SQL outlines; my idea to separate blank cells from failed conversions and to check for NaN (which `TRY_CAST` produces from `'nan'`) was added to the checks; Claude wrote `load_raw.py`, `build_models.py` and the tests |
| **How I checked it** | Row counts at every layer (246,091), seasons and crop counts before and after cleaning, the crop-unit check against typical yields, a duplicate insert to prove the primary key is enforced, and 16 tests including an idempotency test |

### Part B: data quality (`src/quality.py`, `src/dq_report.py`, `sql/04_mart.sql`, `tests/test_part_b.py`)
| | |
|---|---|
| **Tool and use** | Claude: proposed the list of checks with expected counts, the block/warn design and the pricing table; wrote the final version of `dq_report.py` and the Part B tests; later fixed my incomplete aggregate-crop check |
| **What I asked** | "What's next for Part B?"; "There is an error in dq_reports"; "What does the 211 represent?" |
| **Kept, changed, rejected** | Claude wrote `quality.py`; the three top issues in the report are my wording, with the "why" sentences added after Claude's feedback |
| **How I checked it** | Compared every check's count with the earlier profiling; tests that plant a NaN and a duplicate row to prove the checks catch them; looked at real example rows (e.g. maize in Nashik 1997 at 1,494 t/ha on 1 ha) before deciding to exclude or flag |

### Part C: geospatial (`src/geo.py`, `data/district_aliases.csv`, `tests/test_part_c.py`)
| | |
|---|---|
| **Tool and use** | Claude: profiled the boundary files, looked up exact polygon names and drafted the alias table, wrote the C3 (land area, plausibility) and C4 (rice layer, map) code and the Part C tests; found the subtotal crop rows through the area check |
| **What I asked** | "What's next for C3?"; "Do the merge"; "Part C tests" |
| **Kept, changed, rejected** | Claude wrote the C1 matching code; merged Claude's alias table with my own (which had better notes, including the boundary changes); kept fuzzy matches as suggestions only, after seeing that the first suggestion for EAST SINGHBUM was the wrong district |
| **How I checked it** | Reviewed every alias row; compared computed areas with published areas for Pune, Nashik, Thiruvananthapuram and Kachchh; checked the map against known rice regions; looked into the high area ratios (Firozepur, Mahe); 11 tests, including one that proves a bad alias stops the run |

### Part D: production design (`DESIGN.md`)
| | |
|---|---|
| **Tool and use** | Claude: section template with prompts, a summary of what the brief expects, and formatting and typo fixes afterwards |
| **What I asked** | "Write me a template… I will fill the DESIGN.md in my own words" |
| **Kept, changed, rejected** | The content and decisions are mine (Dagster, partitions by delivery, the AWS layout, the costs, the trade-offs) |
| **How I checked it** | Checked the Fargate cost estimate; read it back against the pipeline and the brief |

### README, Dockerfile and other documentation
| | |
|---|---|
| **Tool and use** | Claude drafted most of the README sections from my repository and results, and wrote the `Dockerfile` |
| **Kept, changed, rejected** | Edited the time-spent figures to my real times |
| **How I checked it** | Read every section against the code and the database; Docker is not installed on my machine, so the Dockerfile is tested in GitHub Actions, which builds the image and runs the pipeline and all 34 tests inside it on every push. Claude also wrote the CI workflow and the fix when Docker Hub rate-limited the first run |

## What I would check more carefully next time
Save files before running them: two scripts were run while still empty, and one ran an old version before my changes were saved. Keep each script's usage line in sync with how it is actually run.
