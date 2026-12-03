"""
The ADQL queries a request is made of.

They are built here, as text, so they can be tested and recorded in the
manifest exactly as they were sent.
"""

from typing import Iterable, Iterator, List, Sequence


def chunks(values: Sequence, size: int) -> Iterator[List]:
    """Split ``values`` into lists of at most ``size``, in order."""
    for start in range(0, len(values), size):
        yield list(values[start : start + size])


#: The name the selected source identifiers are uploaded under.
UPLOAD = "ids"


def _columns(columns: Iterable[str], alias: str = "") -> str:
    columns = list(columns or [])
    prefix = f"{alias}." if alias else ""
    return ", ".join(f"{prefix}{column}" for column in columns) if columns else f"{prefix}*"


def uploaded(schema: str, table: str, columns=()) -> str:
    """
    The rows of a table for the sources uploaded as ``TAP_UPLOAD.ids``.

    An upload, rather than a list in the query, keeps a request for many
    sources to one query and one file.

    >>> uploaded("gaiadr4", "gaia_source", ["source_id", "ra"])  # doctest: +NORMALIZE_WHITESPACE
    'SELECT t.source_id, t.ra FROM gaiadr4.gaia_source AS t
    JOIN TAP_UPLOAD.ids AS u ON t.source_id = u.source_id'
    """
    return (
        f"SELECT {_columns(columns, 't')} FROM {schema}.{table} AS t "
        f"JOIN TAP_UPLOAD.{UPLOAD} AS u ON t.source_id = u.source_id"
    )


def cone(schema: str, table: str, ra: float, dec: float, radius: float, columns=()) -> str:
    """
    The rows of a table within ``radius`` arcseconds of (``ra``, ``dec``) degrees.

    >>> cone("gaiadr4", "gaia_source", 10.0, -5.0, 3.6)  # doctest: +NORMALIZE_WHITESPACE
    "SELECT * FROM gaiadr4.gaia_source WHERE 1 = CONTAINS(POINT('ICRS', ra, dec),
    CIRCLE('ICRS', 10.0, -5.0, 0.001))"
    """
    degrees = radius / 3600.0
    return (
        f"SELECT {_columns(columns)} FROM {schema}.{table} WHERE 1 = CONTAINS("
        f"POINT('ICRS', ra, dec), CIRCLE('ICRS', {ra!r}, {dec!r}, {degrees!r}))"
    )
