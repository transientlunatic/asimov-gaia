import pytest

from asimov_gaia.settings import (
    DEFAULT_MAXIMUM_SOURCES,
    GaiaSettings,
    SettingsError,
    normalise_release,
    product_name,
    release_schema,
    retrieval_type,
)


@pytest.mark.parametrize(
    "given, expected",
    [
        ("DR4", "Gaia DR4"),
        ("dr3", "Gaia DR3"),
        ("Gaia DR4", "Gaia DR4"),
        ("gaia edr3", "Gaia EDR3"),
        ("FPR", "Gaia FPR"),
    ],
)
def test_release_names(given, expected):
    assert normalise_release(given) == expected


def test_release_schema():
    assert release_schema("DR4") == "gaiadr4"
    assert release_schema("Gaia EDR3") == "gaiaedr3"


@pytest.mark.parametrize("bad", ["DR", "Hipparcos", "", "DR4b"])
def test_bad_release(bad):
    with pytest.raises(SettingsError):
        normalise_release(bad)


def test_product_names_round_trip():
    assert retrieval_type("epoch astrometry") == "EPOCH_ASTROMETRY"
    assert retrieval_type("Epoch-Photometry") == "EPOCH_PHOTOMETRY"
    assert product_name("EPOCH_ASTROMETRY") == "epoch astrometry"


def test_defaults():
    settings = GaiaSettings(source_ids=[1])
    assert settings.release == "Gaia DR4"
    assert settings.schema == "gaiadr4"
    assert settings.selection == "source ids"
    assert settings.format == "ecsv"
    assert settings.maximum_sources == DEFAULT_MAXIMUM_SOURCES


def test_needs_a_selection():
    with pytest.raises(SettingsError, match="Nothing says which sources"):
        GaiaSettings()


def test_only_one_selection():
    with pytest.raises(SettingsError, match="Only one"):
        GaiaSettings(source_ids=[1], adql="SELECT source_id FROM x")


def test_source_ids_accept_designations_and_drop_repeats():
    settings = GaiaSettings(source_ids=["Gaia DR4 12", 12, "34"])
    assert settings.source_ids == [12, 34]


@pytest.mark.parametrize("bad", [["abc"], [True], [], {"a": 1}])
def test_bad_source_ids(bad):
    with pytest.raises(SettingsError):
        GaiaSettings(source_ids=bad)


def test_cone():
    settings = GaiaSettings(cone={"ra": "10", "dec": -5, "radius": 3})
    assert settings.cone == {"ra": 10.0, "dec": -5.0, "radius": 3.0}
    assert settings.selection == "cone"


@pytest.mark.parametrize(
    "cone",
    [
        {"ra": 10, "dec": 0},
        {"ra": 400, "dec": 0, "radius": 1},
        {"ra": 1, "dec": 0, "radius": -1},
        {"ra": "x", "dec": 0, "radius": 1},
        [1, 2, 3],
    ],
)
def test_bad_cone(cone):
    with pytest.raises(SettingsError):
        GaiaSettings(cone=cone)


def test_tables_and_queries_need_names_of_their_own():
    with pytest.raises(SettingsError, match="taken"):
        GaiaSettings(source_ids=[1], tables=["source"])
    with pytest.raises(SettingsError, match="name of its own"):
        GaiaSettings(source_ids=[1], tables=["a"], queries={"a": "SELECT 1"})
    with pytest.raises(SettingsError, match="not a valid table"):
        GaiaSettings(source_ids=[1], tables=["gaiadr4.nss; DROP"])


def test_columns_always_include_source_id():
    settings = GaiaSettings(source_ids=[1], columns="ra, dec")
    assert settings.columns == ["source_id", "ra", "dec"]


def test_maximum_sources_applies_to_given_ids():
    with pytest.raises(SettingsError, match="maximum"):
        GaiaSettings(source_ids=[1, 2, 3], maximum_sources=2)


@pytest.mark.parametrize("value", [0, 1.5, "x", True])
def test_bad_numbers(value):
    with pytest.raises(SettingsError):
        GaiaSettings(source_ids=[1], batch_size=value)


def test_bad_format_and_url():
    with pytest.raises(SettingsError, match="format"):
        GaiaSettings(source_ids=[1], format="parquet")
    with pytest.raises(SettingsError, match="URL"):
        GaiaSettings(source_ids=[1], tap_url="ftp://example")


def test_from_ledger():
    meta = {
        "gaia": {"release": "DR4", "source ids": [5, 6]},
        "download": ["epoch astrometry", "EPOCH_PHOTOMETRY"],
        "gaiadata": {"tables": ["nss_two_body_orbit"], "batch size": 10},
        "interferometers": ["H1"],  # inherited from elsewhere, and ignored
    }
    settings = GaiaSettings.from_ledger(meta)
    assert settings.source_ids == [5, 6]
    assert settings.download == ["epoch astrometry", "epoch photometry"]
    assert settings.tables == ["nss_two_body_orbit"]
    assert settings.batch_size == 10


def test_from_ledger_refuses_unknown_gaiadata_keys():
    with pytest.raises(SettingsError, match="not a setting"):
        GaiaSettings.from_ledger({"gaia": {"source ids": [1]}, "gaiadata": {"tabels": ["x"]}})
    # Selection belongs under gaia:, not gaiadata:
    with pytest.raises(SettingsError, match="not a setting"):
        GaiaSettings.from_ledger({"gaia": {"source ids": [1]}, "gaiadata": {"source ids": [2]}})


def test_file_round_trip(tmp_path):
    settings = GaiaSettings(
        cone={"ra": 1, "dec": 2, "radius": 3}, download=["epoch astrometry"], tables=["x"]
    )
    path = tmp_path / "settings.yml"
    path.write_text(settings.to_yaml())
    assert GaiaSettings.from_file(path) == settings


def test_unknown_keys_in_file(tmp_path):
    path = tmp_path / "settings.yml"
    path.write_text("source_ids: [1]\nfoo: 2\n")
    with pytest.raises(SettingsError, match="foo"):
        GaiaSettings.from_file(path)


def test_format_comes_from_the_standard_term():
    meta = {"gaia": {"source ids": [1]}, "data": {"format": "VOTable"}}
    assert GaiaSettings.from_ledger(meta).format == "votable"
    with pytest.raises(SettingsError, match="not a setting"):
        GaiaSettings.from_ledger({"gaia": {"source ids": [1]}, "gaiadata": {"format": "csv"}})
