"""
A fake Gaia archive, which answers from tables held in memory and from real
DR4 responses saved in ``tests/data``, so that no test needs the network.
"""

import io
import os
import re

import numpy as np
import pytest
from astropy.table import Table

DATA = os.path.join(os.path.dirname(__file__), "data")

#: A real DR4 epoch-astrometry response (trimmed to three transits).
EPOCH_ASTROMETRY = os.path.join(DATA, "epoch_astrometry_166309345680003328.ecsv")
#: Real DR4 gaia_source rows for three black-hole candidates.
GAIA_SOURCE = os.path.join(DATA, "gaia_source_dr4.ecsv")

SOURCE_IDS = [166309345680003328, 269409795101728128, 440950243448389760]


def ecsv(table):
    buffer = io.StringIO()
    table.write(buffer, format="ascii.ecsv")
    return buffer.getvalue().encode()


class FakeArchive:
    """
    Stands in for :class:`asimov_gaia.archive.GaiaArchive`.

    ``tables`` maps a table name (without schema) to its rows. A query on
    ``TAP_UPLOAD.ids`` returns the rows whose ``source_id`` was uploaded; a
    cone returns every row; anything else is looked up in ``answers``.
    """

    def __init__(self, tables=None, answers=None, products=None):
        self.tables = tables or {}
        self.answers = answers or {}
        self.products_by_type = products or {}
        self.queries = []
        self.product_requests = []

    def query(self, adql, maxrec=None, uploads=None, data_format="ecsv"):
        self.queries.append({"adql": adql, "maxrec": maxrec, "uploads": uploads})
        if adql in self.answers:
            table = self.answers[adql]
        else:
            name = re.search(r"FROM \w+\.(\w+)", adql).group(1)
            table = self.tables[name]
            if uploads:
                wanted = set(int(i) for i in uploads["ids"]["source_id"])
                table = table[[int(i) in wanted for i in table["source_id"]]]
        if maxrec:
            table = table[:maxrec]
        return ecsv(table)

    def products(self, retrieval_type, source_ids, data_format="ecsv"):
        self.product_requests.append((retrieval_type, list(source_ids)))
        available = self.products_by_type.get(retrieval_type, {})
        return {int(i): available[int(i)] for i in source_ids if int(i) in available}


@pytest.fixture
def source_table():
    return Table.read(GAIA_SOURCE, format="ascii.ecsv")


@pytest.fixture
def epoch_bytes():
    with open(EPOCH_ASTROMETRY, "rb") as handle:
        return handle.read()


@pytest.fixture
def archive(source_table, epoch_bytes):
    orbits = Table(
        {
            "source_id": np.array([SOURCE_IDS[0], SOURCE_IDS[0], SOURCE_IDS[2]], dtype="int64"),
            "period": [100.0, 200.0, 300.0],
        }
    )
    return FakeArchive(
        tables={"gaia_source": source_table, "nss_two_body_orbit": orbits},
        products={"EPOCH_ASTROMETRY": {SOURCE_IDS[0]: epoch_bytes, SOURCE_IDS[1]: epoch_bytes}},
    )
