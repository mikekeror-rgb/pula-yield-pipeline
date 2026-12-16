"""Part C1: match each crop district to a district polygon.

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


def main() -> int:
    try:
        match_all()
    except (GeoError, OSError, duckdb.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
