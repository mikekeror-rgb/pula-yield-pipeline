"""Part C1–C3: match crop districts to polygons, compute land areas, and check crop areas against them.

Usage (from the project root, after build_models.py):
    python src/geo.py

Every district in dim_district gets one row in geo.district_match, with the
method that matched it:
    exact           same state and district name once both are normalised
    state_alias     same district name, but the state has another name in the boundary file
    district_alias  a confirmed row in data/district_aliases.csv
    unmatched       no polygon; see reports/unmatched_districts.csv

Similar names are only ever suggested, never applied: a wrong match would attach
one district's yields to another district's polygon without any sign of it.

Requires: pip install geopandas
"""

import csv
import difflib
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import duckdb
import geopandas as gpd

from db import connect
from fetch_data import ADM1_PATH, ADM2_PATH

ALIASES_PATH = Path("data/district_aliases.csv")
UNMATCHED_PATH = Path("reports/unmatched_districts.csv")

# Distances need a projection in metres; this one is made for India.
METRES_CRS = "EPSG:7755"

# A polygon in the boundary file that is not a district.
NOT_A_DISTRICT = {"DATA NOT AVAILABLE"}

# Districts split after 2015: their data covers the old, larger area, so it must
# not be put on any one of the new polygons.
SPLITS = {
    ("Assam", "KARBI ANGLONG"): ("2016", ["Karbi Anglong East", "Karbi Anglong West"]),
    ("West Bengal", "BARDHAMAN"): ("2017", ["Barddhaman", "Paschim Barddhaman"]),
    ("Telangana", "MAHBUBNAGAR"): ("2016", ["Mahabubnagar", "and other new districts"]),
    ("Telangana", "RANGAREDDI"): ("2016", ["Rangareddy", "and other new districts"]),
    ("Telangana", "WARANGAL"): ("2016", ["Warangal (U)", "Warangal (R)", "and other new districts"]),
}

# States whose name differs between the crop data and the boundary file.
STATE_ALIASES = {
    "Andaman and Nicobar Islands": "Andaman & Nicobar",
    "Dadra and Nagar Haveli": "Dadra and Nagar Haveli and Daman and Diu",
}

# Districts whose polygon lies in a different state from the crop data's.
DISTRICT_STATES = {
    ("Jammu and Kashmir", "LEH LADAKH"): "Ladakh",  # separate since 2019
    ("Jammu and Kashmir", "KARGIL"): "Ladakh",
    # Part of Puducherry, but surrounded by Andhra Pradesh, which is where the
    # spatial join puts it.
    ("Puducherry", "YANAM"): "Andhra Pradesh",
}

SUGGESTIONS = 3
SUGGESTION_CUTOFF = 0.6  # 0 to 1; higher means more alike


class GeoError(Exception):
    """The districts could not be matched safely."""


@dataclass(frozen=True)
class Polygon:
    shape_id: str
    name: str
    state: str
    state_method: str  # "within" or "nearest"


@dataclass(frozen=True)
class Match:
    state_name: str
    district_name: str
    polygon: Polygon | None
    method: str


def normalise(name: str) -> str:
    """'Andaman & Nicobar' and 'ANDAMAN AND NICOBAR' give the same key.

    Accents are removed too, because some geoBoundaries releases write Bihār and
    Rājasthān.
    """
    name = unicodedata.normalize("NFKD", name.upper().replace("&", " AND "))
    return re.sub(r"[^A-Z0-9]", "", name)


# --- Polygons ----------------------------------------------------------------


def load_polygons() -> list[Polygon]:
    """Read the district polygons and work out which state each one is in."""
    states = gpd.read_file(ADM1_PATH)[["shapeName", "geometry"]]
    states = states.rename(columns={"shapeName": "state"})
    districts = gpd.read_file(ADM2_PATH)[["shapeID", "shapeName", "geometry"]]
    districts = districts[~districts["shapeName"].isin(NOT_A_DISTRICT)]

    # One point that is certain to be inside each district. Comparing whole
    # polygons would fail wherever the two files' borders differ slightly.
    points = districts.set_geometry(districts.representative_point())

    within = gpd.sjoin(points, states, predicate="within")
    within["state_method"] = "within"

    # Small islands can miss their simplified state outline.
    rest = points[~points["shapeID"].isin(within["shapeID"])]
    nearest = gpd.sjoin_nearest(rest.to_crs(METRES_CRS), states.to_crs(METRES_CRS))
    nearest["state_method"] = "nearest"

    polygons = [
        Polygon(row.shapeID, row.shapeName, row.state, row.state_method)
        for found in (within, nearest)
        for row in found.itertuples()
    ]
    counts = Counter(polygon.shape_id for polygon in polygons)
    if len(polygons) != len(districts) or len(counts) != len(districts):
        raise GeoError("some district polygons have no state, or more than one")
    return polygons


def index_polygons(polygons: list[Polygon]) -> dict[str, dict[str, Polygon]]:
    """Look polygons up by normalised state, then normalised district name."""
    index: dict[str, dict[str, Polygon]] = {}
    for polygon in polygons:
        in_state = index.setdefault(normalise(polygon.state), {})
        key = normalise(polygon.name)
        if key in in_state:
            raise GeoError(f"two polygons are called {polygon.name} in {polygon.state}")
        in_state[key] = polygon
    return index


# --- Matching ----------------------------------------------------------------


def load_aliases() -> dict[tuple[str, str], str]:
    """Return only the aliases a person has marked confirmed = yes."""
    aliases = {}
    with ALIASES_PATH.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if row["confirmed"].strip().lower() != "yes":
                continue
            key = (row["state_name"], row["district_name"])
            if key in aliases:
                raise GeoError(f"{ALIASES_PATH} lists {key} twice")
            aliases[key] = row["polygon_name"]
    return aliases


def polygon_state(state: str, district: str) -> str:
    """The state to look in: the crop data's own, unless an alias says otherwise."""
    return DISTRICT_STATES.get((state, district)) or STATE_ALIASES.get(state, state)


def match_districts(districts, index, aliases) -> list[Match]:
    unknown = set(aliases) - set(districts)
    if unknown:
        raise GeoError(f"aliases for districts not in the crop data: {sorted(unknown)}")

    matches = []
    for state, district in districts:
        target_state = polygon_state(state, district)
        in_state = index.get(normalise(target_state), {})

        if polygon := in_state.get(normalise(district)):
            method = "exact" if target_state == state else "state_alias"
        elif alias := aliases.get((state, district)):
            polygon = in_state.get(normalise(alias))
            method = "district_alias"
            if polygon is None:
                raise GeoError(f"alias {district} -> {alias}: no such polygon in {target_state}")
        else:
            method = "unmatched"
        matches.append(Match(state, district, polygon, method))

    used = Counter(m.polygon for m in matches if m.polygon)
    shared = [f"{p.name} ({p.state})" for p, count in used.items() if count > 1]
    if shared:
        raise GeoError(f"more than one district matched to: {', '.join(shared)}")
    return matches


def suggest(match: Match, index, used: set[Polygon]) -> list[str]:
    """Similar names among the polygons in the same state that are still free."""
    in_state = index.get(normalise(polygon_state(match.state_name, match.district_name)), {})
    free = {key: polygon for key, polygon in in_state.items() if polygon not in used}
    close = difflib.get_close_matches(
        normalise(match.district_name), free, SUGGESTIONS, SUGGESTION_CUTOFF
    )
    return [free[key].name for key in close]


# --- Output ------------------------------------------------------------------


def save_matches(conn, matches: list[Match]) -> None:
    conn.execute("CREATE SCHEMA IF NOT EXISTS geo")
    conn.execute(
        """
        CREATE OR REPLACE TABLE geo.district_match (
            state_name            VARCHAR NOT NULL,
            district_name         VARCHAR NOT NULL,
            shape_id              VARCHAR UNIQUE,   -- shapeID in adm2.geojson
            polygon_name          VARCHAR,
            polygon_state         VARCHAR,
            polygon_state_method  VARCHAR,          -- 'within' or 'nearest'
            method                VARCHAR NOT NULL,
            PRIMARY KEY (state_name, district_name)
        )
        """
    )
    rows = []
    for m in matches:
        p = m.polygon
        details = [p.shape_id, p.name, p.state, p.state_method] if p else [None] * 4
        rows.append([m.state_name, m.district_name, *details, m.method])
    conn.executemany("INSERT INTO geo.district_match VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


def write_unmatched(matches: list[Match], index, fact_rows: dict) -> None:
    used = {m.polygon for m in matches if m.polygon}
    UNMATCHED_PATH.parent.mkdir(parents=True, exist_ok=True)
    with UNMATCHED_PATH.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["state_name", "district_name", "fact_rows", "reason", "proposed_fix", "suggestions"])
        for m in matches:
            if m.polygon is None:
                key = (m.state_name, m.district_name)
                if key in SPLITS:
                    year, parts = SPLITS[key]
                    reason = f"split into several districts in {year}"
                    fix = ("map the old district to the union of its successor polygons ("
                           + ", ".join(parts) + "), or use boundaries from before the split")
                else:
                    reason = "no polygon with this or a confirmed alternative name"
                    fix = "check the suggestions; if one is right, add it to data/district_aliases.csv with confirmed = yes"
                writer.writerow([*key, fact_rows.get(key, 0), reason, fix, "; ".join(suggest(m, index, used))])


def match_all() -> None:
    index = index_polygons(load_polygons())
    aliases = load_aliases()

    with connect() as conn:
        districts = conn.execute(
            "SELECT state_name, district_name FROM dim_district ORDER BY ALL"
        ).fetchall()
        fact_rows = {
            (state, district): count
            for state, district, count in conn.execute(
                """
                SELECT state_name, district_name, count(*)
                FROM fact_crop_season
                GROUP BY state_name, district_name
                """
            ).fetchall()
        }
        matches = match_districts(districts, index, aliases)

        conn.begin()
        try:
            save_matches(conn, matches)
        except BaseException:
            conn.rollback()
            raise
        conn.commit()

    write_unmatched(matches, index, fact_rows)

    total_rows = sum(fact_rows.values())
    for method in ("exact", "state_alias", "district_alias", "unmatched"):
        keys = [(m.state_name, m.district_name) for m in matches if m.method == method]
        rows = sum(fact_rows.get(key, 0) for key in keys)
        print(f"{method:<15} {len(keys):>4} districts {rows:>8,} rows ({rows / total_rows:.1%})")
    print(f"Saved geo.district_match ({len(matches)} districts) and {UNMATCHED_PATH}")

# --- Part C3: land area and crop-area plausibility --------------------------

# Equal-area projection made for South Asia: every square metre counts the same,
# which degrees (the files' own units) do not.
EQUAL_AREA_CRS = "ESRI:102028"
SQ_M_PER_HA = 10_000

# Crop area / land area above this is implausible. Above 1 can be real, because
# the same field is often cropped in two seasons (India's cropping intensity is
# about 1.4).
PLAUSIBLE_RATIO = 2.0

# Published district areas in km2, to check the computed areas against.
SPOT_CHECKS = {"Pune": 15_643, "Nashik": 15_530, "Thiruvananthapuram": 2_192, "Kachchh": 45_674}

PLAUSIBILITY_SQL = """
    CREATE OR REPLACE TABLE geo.area_plausibility AS
    WITH yearly AS (
        SELECT f.state_name, f.district_name, f.crop_year,
               sum(f.area_ha) FILTER (WHERE NOT s.is_whole_year) AS seasonal_crop_ha,
               sum(f.area_ha) FILTER (WHERE s.is_whole_year)     AS whole_year_crop_ha,
               max(f.area_ha)                                    AS largest_row_ha
        FROM fact_crop_season AS f
        JOIN dim_season AS s ON s.season = f.season
        JOIN dim_crop   AS c ON c.crop = f.crop
        WHERE NOT c.is_aggregate          -- subtotals would count the same land twice
        GROUP BY ALL
    )
    SELECT y.*, a.land_ha,
           y.seasonal_crop_ha / a.land_ha  AS seasonal_ratio,
           y.largest_row_ha / a.land_ha    AS largest_row_ratio
    FROM yearly AS y
    JOIN geo.district_match AS m USING (state_name, district_name)
    JOIN geo.district_area  AS a ON a.shape_id = m.shape_id
"""


def land_areas():
    """Area of every district polygon in hectares, in an equal-area projection."""
    districts = gpd.read_file(ADM2_PATH)[["shapeID", "shapeName", "geometry"]]
    districts = districts[~districts["shapeName"].isin(NOT_A_DISTRICT)].to_crs(EQUAL_AREA_CRS)
    districts["land_ha"] = districts.area / SQ_M_PER_HA
    return districts[["shapeID", "shapeName", "land_ha"]].rename(
        columns={"shapeID": "shape_id", "shapeName": "polygon_name"}
    )


def check_areas() -> None:
    areas = land_areas()
    with connect() as conn:
        conn.begin()
        try:
            conn.execute("CREATE SCHEMA IF NOT EXISTS geo")
            conn.execute(
                """
                CREATE OR REPLACE TABLE geo.district_area (
                    shape_id      VARCHAR PRIMARY KEY,
                    polygon_name  VARCHAR NOT NULL,
                    land_ha       DOUBLE NOT NULL CHECK (land_ha > 0)
                )
                """
            )
            conn.register("computed_areas", areas)
            conn.execute("INSERT INTO geo.district_area SELECT * FROM computed_areas")
            conn.unregister("computed_areas")
            conn.execute(PLAUSIBILITY_SQL)
        except BaseException:
            conn.rollback()
            raise
        conn.commit()

        total_mha = conn.execute("SELECT sum(land_ha) / 1e6 FROM geo.district_area").fetchall()[0][0]
        summary = conn.execute(
            f"""
            SELECT count(*), median(seasonal_ratio),
                   count(*) FILTER (WHERE seasonal_ratio > 1),
                   count(*) FILTER (WHERE seasonal_ratio > {PLAUSIBLE_RATIO}),
                   count(*) FILTER (WHERE largest_row_ratio > 1)
            FROM geo.area_plausibility
            """
        ).fetchall()[0]
        worst = conn.execute(
            """
            SELECT state_name, district_name, crop_year, land_ha, seasonal_crop_ha, seasonal_ratio
            FROM geo.area_plausibility
            ORDER BY seasonal_ratio DESC
            LIMIT 5
            """
        ).fetchall()

    print(f"Land area: {len(areas)} polygons, {total_mha:,.1f} million ha in total")
    print("Spot checks (computed vs published, km2):")
    for name, published in SPOT_CHECKS.items():
        computed = areas.loc[areas["polygon_name"] == name, "land_ha"].sum() / 100
        print(f"  {name:<20} {computed:>9,.0f} {published:>9,} ({computed / published - 1:+.1%})")
    years, median, above_1, above_limit, row_above = summary
    print(f"Plausibility: {years:,} district-years, median crop area / land area {median:.2f}")
    print(f"  ratio > 1: {above_1:,} (can be real: two seasons on the same land)")
    print(f"  ratio > {PLAUSIBLE_RATIO:g}: {above_limit:,} (implausible)")
    print(f"  one row larger than the whole district: {row_above:,} (impossible as reported)")
    print("Highest ratios:")
    for state, district, year, land, crop, ratio in worst:
        print(f"  {district}, {state}, {year}: {crop:,.0f} ha cropped on {land:,.0f} ha of land ({ratio:.1f}x)")

# --- Part C4: rice yield layer and map ----------------------------------------

RICE_FIRST_YEAR, RICE_LAST_YEAR = 2010, 2014
LAYER_PATH = Path("outputs/district_rice_yield_2010_2014.gpkg")
LAYER_NAME = "district_rice_yield_2010_2014"
MAP_PATH = Path("reports/rice_yield_map.png")

# Area-weighted: total production / total area over the years and seasons. That
# is the yield of the district's whole rice area, which is what an area-yield
# product insures. A plain mean of yearly yields would let a small, odd season
# count as much as the main one. Read from the pricing table, so Part B's
# exclusions (missing or zero production, outliers, partial year) apply.
RICE_SQL = f"""
    SELECT m.shape_id,
           y.state_name,
           y.district_name,
           sum(y.production) / sum(y.area_ha)   AS rice_yield_t_ha,
           sum(y.area_ha)                       AS rice_area_ha,
           sum(y.production)                    AS rice_production_t,
           count(DISTINCT y.crop_year)          AS years_with_data,
           count(*)                             AS rows_used
    FROM mart.yield_series AS y
    JOIN geo.district_match AS m USING (state_name, district_name)
    WHERE y.crop = 'Rice'
      AND y.crop_year BETWEEN {RICE_FIRST_YEAR} AND {RICE_LAST_YEAR}
      AND m.shape_id IS NOT NULL
    GROUP BY ALL
"""


def rice_layer():
    """Every district polygon, with its 2010–2014 rice yield where there is one."""
    with connect() as conn:
        rice = conn.execute(RICE_SQL).df()
    districts = gpd.read_file(ADM2_PATH)[["shapeID", "shapeName", "geometry"]]
    districts = districts[~districts["shapeName"].isin(NOT_A_DISTRICT)]
    layer = districts.rename(columns={"shapeID": "shape_id", "shapeName": "polygon_name"})
    # Keep every polygon: those without rice data stay in the layer as no data.
    return layer.merge(rice, on="shape_id", how="left")


def draw_map(layer) -> None:
    import matplotlib

    matplotlib.use("Agg")  # write a file; no window needed
    import matplotlib.pyplot as plt

    layer = layer.to_crs(METRES_CRS)
    states = gpd.read_file(ADM1_PATH).to_crs(METRES_CRS)
    has_data = layer["rice_yield_t_ha"].notna()
    # Colour scale from the 2nd to the 98th percentile, so a few extreme districts
    # don't wash out the rest.
    low, high = layer.loc[has_data, "rice_yield_t_ha"].quantile([0.02, 0.98])

    fig, ax = plt.subplots(figsize=(9, 10))
    layer[~has_data].plot(ax=ax, color="#d9d9d9", linewidth=0)
    layer[has_data].plot(
        ax=ax, column="rice_yield_t_ha", cmap="YlGn", vmin=low, vmax=high, linewidth=0,
        legend=True, legend_kwds={"label": "Average rice yield (t/ha)", "shrink": 0.6},
    )
    states.boundary.plot(ax=ax, color="#555555", linewidth=0.4)
    ax.set_title(
        f"Average rice yield by district, {RICE_FIRST_YEAR}–{RICE_LAST_YEAR}\n"
        "Area-weighted (total production ÷ total area); grey = no data or excluded",
        fontsize=11,
    )
    ax.set_axis_off()
    MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(MAP_PATH, dpi=150, bbox_inches="tight")
    plt.close(fig)


def export_rice() -> None:
    layer = rice_layer()
    LAYER_PATH.parent.mkdir(parents=True, exist_ok=True)
    layer.to_file(LAYER_PATH, layer=LAYER_NAME, driver="GPKG")
    draw_map(layer)

    with_data = layer[layer["rice_yield_t_ha"].notna()]
    print(f"Rice {RICE_FIRST_YEAR}–{RICE_LAST_YEAR}: {len(with_data)} of {len(layer)} polygons have a yield; "
          f"median {with_data['rice_yield_t_ha'].median():.2f} t/ha, "
          f"range {with_data['rice_yield_t_ha'].min():.2f}–{with_data['rice_yield_t_ha'].max():.2f} t/ha")
    print(f"  districts with fewer than 3 of the 5 years: {(with_data['years_with_data'] < 3).sum()}")
    print(f"Saved {LAYER_PATH} (layer {LAYER_NAME}) and {MAP_PATH}")

def main() -> int:
    try:
        match_all()
        check_areas()
        export_rice()

    except (GeoError, OSError, duckdb.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
