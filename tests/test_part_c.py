"""Part C tests: name matching, land areas, plausibility and the rice layer.

geo.py writes report and output files. The fixture points them at a temporary
folder first, so a test run never overwrites the real deliverables.
"""

import csv

import geopandas as gpd
import pytest
from shapely.geometry import box


@pytest.fixture(scope="session")
def geo(db_path):
    """geo.py imports db.py, which fixes the database path when first imported. So
    import it only after conftest.py has pointed PULA_DB at the test database."""
    import geo as module

    return module


@pytest.fixture(scope="session")
def geo_built(geo, tmp_path_factory):
    """Run all of Part C once against the test database, writing to a temporary folder."""
    out = tmp_path_factory.mktemp("geo")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(geo, "UNMATCHED_PATH", out / "unmatched_districts.csv")
        mp.setattr(geo, "LAYER_PATH", out / "rice.gpkg")
        mp.setattr(geo, "MAP_PATH", out / "rice_map.png")
        geo.match_all()
        geo.check_areas()
        geo.export_rice()
        yield out


def test_normalise_ignores_ampersands_case_and_accents(geo):
    assert geo.normalise("Andaman & Nicobar") == geo.normalise("ANDAMAN AND NICOBAR")
    assert geo.normalise("Bihār") == geo.normalise("BIHAR")
    assert geo.normalise("S.A.S Nagar") == "SASNAGAR"


def test_area_is_in_hectares(geo):
    """A 1 km x 1 km square in the equal-area projection is 100 ha."""
    square = gpd.GeoSeries([box(0, 0, 1_000, 1_000)], crs=geo.EQUAL_AREA_CRS)
    assert square.area.iloc[0] / geo.SQ_M_PER_HA == pytest.approx(100)


def test_match_rate(geo_built, con):
    matched, unmatched = con.execute(
        "SELECT count(shape_id), count(*) - count(shape_id) FROM geo.district_match"
    ).fetchall()[0]
    assert matched == 647
    assert unmatched == 5


def test_no_polygon_is_matched_twice(geo_built, con):
    shared = con.execute(
        """
        SELECT count(*) FROM (
            SELECT shape_id FROM geo.district_match
            WHERE shape_id IS NOT NULL
            GROUP BY shape_id HAVING count(*) > 1
        )
        """
    ).fetchall()[0][0]
    assert shared == 0


def test_unconfirmed_aliases_are_not_applied(geo_built, con):
    """Split districts have alias rows without confirmed = yes, so they stay unmatched."""
    methods = dict(
        con.execute(
            """
            SELECT district_name, method FROM geo.district_match
            WHERE district_name IN ('MAHBUBNAGAR', 'RANGAREDDI', 'BARDHAMAN')
            """
        ).fetchall()
    )
    assert methods == {"MAHBUBNAGAR": "unmatched", "RANGAREDDI": "unmatched", "BARDHAMAN": "unmatched"}


def test_two_districts_claiming_one_polygon_stops_the_run(geo):
    """A wrong alias that reuses a polygon must stop the run, not merge two districts."""
    polygon = geo.Polygon("ID1", "Raigarh", "Maharashtra", "within")
    index = {geo.normalise("Maharashtra"): {geo.normalise("Raigarh"): polygon}}
    districts = [("Maharashtra", "RAIGARH"), ("Maharashtra", "RAIGAD")]
    aliases = {("Maharashtra", "RAIGAD"): "Raigarh"}
    with pytest.raises(geo.GeoError):
        geo.match_districts(districts, index, aliases)


def test_unmatched_report_explains_each_district(geo_built):
    with (geo_built / "unmatched_districts.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 5
    assert all(row["reason"] and row["proposed_fix"] for row in rows)


def test_land_areas_are_positive_and_plausible(geo_built, con):
    count, smallest, total_mha = con.execute(
        "SELECT count(*), min(land_ha), sum(land_ha) / 1e6 FROM geo.district_area"
    ).fetchall()[0]
    assert count == 734
    assert smallest > 0
    assert total_mha == pytest.approx(318.8, abs=0.5)  # India is about 328.7 million ha


def test_plausibility_leaves_out_subtotal_crops(geo_built, con):
    """With the subtotal rows left out, Nadia 1997 is no longer 22 times its land area."""
    ratio = con.execute(
        """
        SELECT seasonal_ratio FROM geo.area_plausibility
        WHERE district_name = 'NADIA' AND crop_year = 1997
        """
    ).fetchall()[0][0]
    assert ratio < 2


def test_rice_layer(geo, geo_built):
    layer = gpd.read_file(geo_built / "rice.gpkg", layer=geo.LAYER_NAME)
    with_data = layer[layer["rice_yield_t_ha"].notna()]
    assert len(layer) == 734                       # every polygon, data or not
    assert len(with_data) == 570
    assert with_data["rice_yield_t_ha"].between(0, 15).all()   # t/ha, nothing absurd
    assert with_data["years_with_data"].between(1, 5).all()
    assert (geo_built / "rice_map.png").stat().st_size > 0


def test_rice_layer_uses_only_kept_rows(geo, geo_built, con):
    """No rice row excluded by Part B reaches the layer: rows_used matches the pricing table."""
    expected = con.execute(
        """
        SELECT count(*) FROM mart.yield_series AS y
        JOIN geo.district_match AS m USING (state_name, district_name)
        WHERE y.crop = 'Rice' AND y.crop_year BETWEEN 2010 AND 2014 AND m.shape_id IS NOT NULL
        """
    ).fetchall()[0][0]
    layer = gpd.read_file(geo_built / "rice.gpkg", layer=geo.LAYER_NAME)
    assert int(layer["rows_used"].sum()) == expected
