import json
import os

import pytest
from astropy.table import Table

from asimov_gaia import fetch
from asimov_gaia.archive import ArchiveError, TooManySources, read_table
from asimov_gaia.settings import GaiaSettings

from .conftest import SOURCE_IDS


def test_source_ids(tmp_path, archive):
    settings = GaiaSettings(
        source_ids=SOURCE_IDS + [42],  # 42 is not in the archive
        download=["epoch astrometry"],
        tables=["nss_two_body_orbit"],
        batch_size=2,
    )
    manifest = fetch.run(settings, tmp_path, archive=archive)

    assert manifest["source ids"] == [str(i) for i in SOURCE_IDS + [42]]
    # The sources were uploaded, not listed in the query
    upload = archive.queries[0]
    assert "TAP_UPLOAD.ids" in upload["adql"]
    assert list(upload["uploads"]["ids"]["source_id"]) == SOURCE_IDS + [42]

    tables = {entry["name"]: entry for entry in manifest["tables"]}
    assert tables["source"]["rows"] == 3
    assert tables["nss_two_body_orbit"]["rows"] == 3
    assert len(read_table(str(tmp_path / "tables" / "nss_two_body_orbit.ecsv"))) == 3

    product = manifest["products"]["epoch astrometry"]
    assert product["retrieval type"] == "EPOCH_ASTROMETRY"
    assert sorted(product["files"]) == sorted(str(i) for i in SOURCE_IDS[:2])
    assert product["missing"] == [str(SOURCE_IDS[2]), "42"]
    # In batches of two
    assert [len(ids) for _, ids in archive.product_requests] == [2, 2]


def test_files_are_kept_as_sent(tmp_path, archive, epoch_bytes):
    settings = GaiaSettings(source_ids=SOURCE_IDS[:1], download=["epoch astrometry"])
    manifest = fetch.run(settings, tmp_path, archive=archive)
    entry = manifest["products"]["epoch astrometry"]["files"][str(SOURCE_IDS[0])]
    with open(tmp_path / entry["file"], "rb") as handle:
        assert handle.read() == epoch_bytes
    assert entry["sha256"] == fetch._sha256(tmp_path / entry["file"])


def test_cone(tmp_path, archive):
    settings = GaiaSettings(cone={"ra": 10, "dec": 20, "radius": 5})
    manifest = fetch.run(settings, tmp_path, archive=archive)
    assert "CONTAINS" in archive.queries[0]["adql"]
    assert archive.queries[0]["maxrec"] == settings.maximum_sources + 1
    assert len(manifest["source ids"]) == 3


def test_cone_too_large(tmp_path, archive):
    settings = GaiaSettings(cone={"ra": 10, "dec": 20, "radius": 5}, maximum_sources=2)
    with pytest.raises(TooManySources, match="more than 2"):
        fetch.run(settings, tmp_path, archive=archive)
    assert fetch.read_manifest(tmp_path) is None


def test_adql(tmp_path, archive):
    query = "SELECT source_id FROM gaiadr4.bh_two_body_orbit"
    archive.answers[query] = Table({"source_id": [SOURCE_IDS[1], SOURCE_IDS[1], SOURCE_IDS[0]]})
    manifest = fetch.run(GaiaSettings(adql=query), tmp_path, archive=archive)
    # Without repeats, in the order the query gave them
    assert manifest["source ids"] == [str(SOURCE_IDS[1]), str(SOURCE_IDS[0])]
    names = [entry["name"] for entry in manifest["tables"]]
    assert names == ["selection", "source"]


def test_adql_needs_source_id(tmp_path, archive):
    query = "SELECT ra FROM gaiadr4.gaia_source"
    archive.answers[query] = Table({"ra": [1.0]})
    with pytest.raises(ArchiveError, match="source_id"):
        fetch.run(GaiaSettings(adql=query), tmp_path, archive=archive)


def test_adql_matching_nothing(tmp_path, archive):
    query = "SELECT source_id FROM gaiadr4.gaia_source WHERE 1 = 0"
    archive.answers[query] = Table({"source_id": Table.Column([], dtype="int64")})
    settings = GaiaSettings(
        adql=query, download=["epoch astrometry"], tables=["nss_two_body_orbit"]
    )
    manifest = fetch.run(settings, tmp_path, archive=archive)
    assert manifest["source ids"] == []
    assert manifest["products"]["epoch astrometry"]["files"] == {}


def test_queries_are_run_as_written(tmp_path, archive):
    query = "SELECT TOP 2 source_id FROM gaiadr4.gaia_source"
    archive.answers[query] = Table({"source_id": SOURCE_IDS[:2]})
    settings = GaiaSettings(source_ids=SOURCE_IDS[:1], queries={"extra": query})
    manifest = fetch.run(settings, tmp_path, archive=archive)
    extra = [entry for entry in manifest["tables"] if entry["name"] == "extra"][0]
    assert extra["adql"] == query
    assert extra["rows"] == 2


def test_assets(tmp_path, archive):
    assert fetch.assets(tmp_path) == {}
    settings = GaiaSettings(
        source_ids=SOURCE_IDS, download=["epoch astrometry"], tables=["nss_two_body_orbit"]
    )
    fetch.run(settings, tmp_path, archive=archive)
    assets = fetch.assets(tmp_path)
    assert assets["gaia source"] == str(tmp_path / "tables" / "source.ecsv")
    assert set(assets["gaia tables"]) == {"source", "nss_two_body_orbit"}
    assert set(assets["epoch astrometry"]) == {str(i) for i in SOURCE_IDS[:2]}
    assert all(
        os.path.isabs(path) and os.path.exists(path) for path in assets["epoch astrometry"].values()
    )
    assert assets["gaia manifest"] == str(tmp_path / "manifest.json")


def test_rerun_removes_the_old_manifest_first(tmp_path, archive):
    settings = GaiaSettings(source_ids=SOURCE_IDS[:1])
    fetch.run(settings, tmp_path, archive=archive)

    class Broken:
        def query(self, *args, **kwargs):
            raise ArchiveError("down")

    with pytest.raises(ArchiveError):
        fetch.run(settings, tmp_path, archive=Broken())
    # A failed rerun must not look complete
    assert fetch.read_manifest(tmp_path) is None


def test_manifest_records_settings(tmp_path, archive):
    settings = GaiaSettings(source_ids=SOURCE_IDS[:1], format="ecsv")
    fetch.run(settings, tmp_path, archive=archive)
    with open(tmp_path / "manifest.json") as handle:
        manifest = json.load(handle)
    assert GaiaSettings.from_dict(manifest["settings"]) == settings
    assert manifest["asimov-gaia"]
