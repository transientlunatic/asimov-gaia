"""
Against the real ESA Gaia archive. Not run by default: ``pytest -m live``.

Each test makes a small request, but the archive's asynchronous jobs can take
minutes when it is busy.
"""

import pytest

from asimov_gaia import fetch
from asimov_gaia.archive import read_table
from asimov_gaia.settings import GaiaSettings

pytestmark = pytest.mark.live

GAIA_BH1 = 4373465352415301632


def test_source_ids_with_epoch_astrometry(tmp_path):
    settings = GaiaSettings(
        source_ids=[GAIA_BH1], download=["epoch astrometry"], tables=["bh_two_body_orbit"]
    )
    manifest = fetch.run(settings, tmp_path)
    assets = fetch.assets(tmp_path)

    source = read_table(assets["gaia source"])
    assert list(source["source_id"]) == [GAIA_BH1]
    orbit = read_table(assets["gaia tables"]["bh_two_body_orbit"])
    assert orbit["gaia_black_hole_name"][0] == "Gaia-BH1"

    epochs = read_table(assets["epoch astrometry"][str(GAIA_BH1)])
    assert len(epochs) > 20
    assert str(epochs["centroid_pos_al"].unit) == "mas"
    assert manifest["products"]["epoch astrometry"]["missing"] == []


def test_cone_and_batches(tmp_path):
    # A few arcseconds around Gaia BH1, in batches of one, so the data server's
    # single-file and zip answers are both exercised.
    settings = GaiaSettings(
        cone={"ra": 262.17120, "dec": -0.58109, "radius": 20},
        columns=["ra", "dec", "phot_g_mean_mag"],
        download=["epoch astrometry"],
        batch_size=1,
        maximum_sources=50,
    )
    manifest = fetch.run(settings, tmp_path)
    assert str(GAIA_BH1) in manifest["source ids"]
    source = read_table(fetch.assets(tmp_path)["gaia source"])
    assert source.colnames == ["source_id", "ra", "dec", "phot_g_mean_mag"]
