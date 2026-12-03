"""
What to fetch from the Gaia archive, and how.

:class:`GaiaSettings` is the one description of a data request. The asimov
pipeline builds it from the ledger (:meth:`GaiaSettings.from_ledger`) and writes
it to the analysis's configuration file; the ``gaiadata`` command reads that
file back (:meth:`GaiaSettings.from_file`). Neither direction needs asimov, so
the same file can be written by hand and run without a ledger.

The ledger keys, which are registered in ``vocabulary.yaml``::

    gaia:                          # usually on the subject
      release: DR4
      source ids: [2018257256114218752]
      # or
      cone: {ra: 293.7998, dec: 21.3409, radius: 5}   # degrees, degrees, arcsec
      # or
      adql: SELECT source_id FROM gaiadr4.bh_two_body_orbit

    download: [epoch astrometry]   # standard asimov term: per-source products
    data:
      format: ecsv                 # standard asimov term: or votable, csv, fits

    gaiadata:                      # on the analysis: how this fetch is done
      tables: [nss_two_body_orbit]
      queries: {neighbours: SELECT ...}
      source table: gaia_source
      columns: [source_id, ra, dec, parallax]
      maximum sources: 10000
      batch size: 100
      tap url: https://gea.esac.esa.int/tap-server/tap
      data url: https://gea.esac.esa.int/data-server/data
"""

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

import yaml

#: The ESA Gaia archive at ESAC.
DEFAULT_TAP_URL = "https://gea.esac.esa.int/tap-server/tap"
DEFAULT_DATA_URL = "https://gea.esac.esa.int/data-server/data"

DEFAULT_RELEASE = "Gaia DR4"
DEFAULT_SOURCE_TABLE = "gaia_source"

#: A guard against a selection which would fetch far more than was meant (a
#: cone in degrees rather than arcseconds, a query without a WHERE).
DEFAULT_MAXIMUM_SOURCES = 10000

#: Sources per request to the data server. It answers a request for several
#: sources with a zip file of one table each.
DEFAULT_BATCH_SIZE = 100

#: The format files are fetched in. ECSV keeps array columns and units, and
#: astropy reads everything the archive writes in it.
DEFAULT_FORMAT = "ecsv"
FORMATS = ("ecsv", "votable", "csv", "fits")

#: The selection keys under ``gaia:``, exactly one of which must be given.
SELECTION_KEYS = ("source ids", "cone", "adql")

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RELEASE = re.compile(r"^(?:gaia)?\s*(e?dr\d+|fpr)$", re.IGNORECASE)


class SettingsError(ValueError):
    """The settings do not describe a request which can be made."""


def normalise_release(release) -> str:
    """
    Give a data release its archive name.

    >>> normalise_release("dr4")
    'Gaia DR4'
    >>> normalise_release("Gaia EDR3")
    'Gaia EDR3'
    """
    text = " ".join(str(release).split())
    match = _RELEASE.match(text.replace(" ", "")) or _RELEASE.match(text)
    if not match:
        raise SettingsError(
            f"'{release}' is not a Gaia data release: give one such as 'DR4' or 'Gaia DR3'."
        )
    return f"Gaia {match.group(1).upper()}"


def release_schema(release: str) -> str:
    """
    The archive's TAP schema for a data release.

    >>> release_schema("Gaia DR4")
    'gaiadr4'
    """
    return normalise_release(release).replace(" ", "").lower()


def retrieval_type(product: str) -> str:
    """
    The data server's ``RETRIEVAL_TYPE`` for a product named in ``download``.

    >>> retrieval_type("epoch astrometry")
    'EPOCH_ASTROMETRY'
    """
    words = str(product).replace("_", " ").replace("-", " ").split()
    if not words:
        raise SettingsError("An empty name was given in 'download'.")
    return "_".join(word.upper() for word in words)


def product_name(product: str) -> str:
    """
    The name a product is known by in the ledger and in assets.

    >>> product_name("EPOCH_ASTROMETRY")
    'epoch astrometry'
    """
    return retrieval_type(product).replace("_", " ").lower()


def _identifier(value, what) -> str:
    text = str(value).strip()
    if not _IDENTIFIER.match(text):
        raise SettingsError(f"'{value}' is not a valid {what}: use letters, digits and '_'.")
    return text


def _positive_int(value, what) -> int:
    if isinstance(value, bool):
        raise SettingsError(f"'{what}' must be a whole number, not {value!r}.")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise SettingsError(f"'{what}' must be a whole number, not {value!r}.") from None
    if number != float(value) or number < 1:
        raise SettingsError(f"'{what}' must be a whole number of at least 1, not {value!r}.")
    return number


def _source_ids(values) -> List[int]:
    if isinstance(values, (str, int)):
        values = [values]
    if not isinstance(values, (list, tuple)) or not values:
        raise SettingsError("'gaia: source ids' must be a list of Gaia source identifiers.")
    ids = []
    for value in values:
        if isinstance(value, bool):
            raise SettingsError(f"{value!r} is not a Gaia source identifier.")
        text = str(value).strip()
        # Accept a designation ("Gaia DR4 2018...") as well as the number.
        text = text.rsplit(" ", 1)[-1]
        if not text.isdigit():
            raise SettingsError(f"'{value}' is not a Gaia source identifier.")
        ids.append(int(text))
    # Keep the order given, without repeats.
    return list(dict.fromkeys(ids))


def _cone(value) -> Dict[str, float]:
    if not isinstance(value, dict):
        raise SettingsError("'gaia: cone' must have 'ra', 'dec' (degrees) and 'radius' (arcsec).")
    missing = [key for key in ("ra", "dec", "radius") if value.get(key) in (None, "")]
    if missing:
        raise SettingsError(f"'gaia: cone' needs {', '.join(missing)}.")
    try:
        cone = {key: float(value[key]) for key in ("ra", "dec", "radius")}
    except (TypeError, ValueError):
        raise SettingsError("'gaia: cone' values must be numbers.") from None
    if not 0 <= cone["ra"] < 360 or not -90 <= cone["dec"] <= 90:
        raise SettingsError("'gaia: cone' must have 0 <= ra < 360 and -90 <= dec <= 90 degrees.")
    if cone["radius"] <= 0:
        raise SettingsError("'gaia: cone: radius' must be positive (it is in arcseconds).")
    return cone


#: Settings which come from `gaia:` or from standard asimov terms, and so may
#: not be given under `gaiadata:`.
_STANDARD = {"release", "source_ids", "cone", "adql", "download", "format"}


@dataclass
class GaiaSettings:
    """
    A complete request to the archive.

    Exactly one of ``source_ids``, ``cone`` and ``adql`` says which sources
    are wanted. Every source selected gets its row of ``source_table``, its row
    of each of ``tables`` (if it has one), and each product in ``download``.
    Each of ``queries`` is run as it is written.
    """

    release: str = DEFAULT_RELEASE
    source_ids: Optional[List[int]] = None
    cone: Optional[Dict[str, float]] = None
    adql: Optional[str] = None
    download: List[str] = field(default_factory=list)
    tables: List[str] = field(default_factory=list)
    queries: Dict[str, str] = field(default_factory=dict)
    source_table: str = DEFAULT_SOURCE_TABLE
    columns: List[str] = field(default_factory=list)
    maximum_sources: int = DEFAULT_MAXIMUM_SOURCES
    batch_size: int = DEFAULT_BATCH_SIZE
    format: str = DEFAULT_FORMAT
    tap_url: str = DEFAULT_TAP_URL
    data_url: str = DEFAULT_DATA_URL

    def __post_init__(self):
        self.validate()

    @property
    def schema(self) -> str:
        """The TAP schema of the release, for example ``gaiadr4``."""
        return release_schema(self.release)

    @property
    def selection(self) -> str:
        """Which of ``source ids``, ``cone`` and ``adql`` selects the sources."""
        return {"source_ids": "source ids", "cone": "cone", "adql": "adql"}[
            next(
                key
                for key in ("source_ids", "cone", "adql")
                if getattr(self, key) not in (None, [], "")
            )
        ]

    def validate(self):
        """
        Normalise the settings, and check they make one request.

        Raises
        ------
        SettingsError
            If they do not.
        """
        self.release = normalise_release(self.release)
        given = [
            name
            for name, value in zip(SELECTION_KEYS, (self.source_ids, self.cone, self.adql))
            if value not in (None, [], "")
        ]
        if not given:
            raise SettingsError(
                "Nothing says which sources to fetch: give one of "
                "'gaia: source ids', 'gaia: cone' or 'gaia: adql'."
            )
        if len(given) > 1:
            raise SettingsError(
                f"Only one of 'gaia: source ids', 'gaia: cone' and 'gaia: adql' may be "
                f"given, not {' and '.join(given)}."
            )
        if self.source_ids is not None:
            self.source_ids = _source_ids(self.source_ids)
        if self.cone is not None:
            self.cone = _cone(self.cone)
        if self.adql is not None:
            self.adql = " ".join(str(self.adql).split())
        if isinstance(self.download, str):
            self.download = [self.download]
        self.download = list(dict.fromkeys(product_name(p) for p in (self.download or [])))
        if isinstance(self.tables, str):
            self.tables = [self.tables]
        self.tables = list(dict.fromkeys(_identifier(t, "table") for t in self.tables or []))
        if not isinstance(self.queries or {}, dict):
            raise SettingsError("'gaiadata: queries' must map a name to an ADQL query.")
        self.queries = {
            _identifier(name, "query name"): " ".join(str(query).split())
            for name, query in (self.queries or {}).items()
        }
        clashes = (set(self.queries) & set(self.tables)) | (
            {"selection", "source"} & (set(self.queries) | set(self.tables))
        )
        if clashes:
            raise SettingsError(
                f"{', '.join(sorted(clashes))}: each table and query needs a name of its own, "
                "and 'selection' and 'source' are taken."
            )
        self.source_table = _identifier(self.source_table, "table")
        if isinstance(self.columns, str):
            self.columns = [c.strip() for c in self.columns.split(",")]
        self.columns = [_identifier(c, "column") for c in self.columns or []]
        if self.columns and "source_id" not in self.columns:
            self.columns.insert(0, "source_id")
        self.maximum_sources = _positive_int(self.maximum_sources, "gaiadata: maximum sources")
        self.batch_size = _positive_int(self.batch_size, "gaiadata: batch size")
        if self.source_ids is not None and len(self.source_ids) > self.maximum_sources:
            raise SettingsError(
                f"{len(self.source_ids)} sources were given, more than 'gaiadata: maximum "
                f"sources' ({self.maximum_sources}) allows."
            )
        self.format = str(self.format).strip().lower()
        if self.format not in FORMATS:
            raise SettingsError(
                f"'gaiadata: format' must be one of {', '.join(FORMATS)}, not {self.format!r}."
            )
        for name in ("tap_url", "data_url"):
            if not str(getattr(self, name)).startswith(("http://", "https://")):
                raise SettingsError(f"'gaiadata: {name.replace('_', ' ')}' must be an http(s) URL.")

    # ------------------------------------------------------------------
    # Reading and writing
    # ------------------------------------------------------------------

    @classmethod
    def from_ledger(cls, meta: Dict[str, Any]) -> "GaiaSettings":
        """
        The request an analysis's settings describe.

        Parameters
        ----------
        meta : dict
            The analysis's settings, with those it inherits from its subject
            (``production.meta``).
        """
        gaia = meta.get("gaia") or {}
        own = meta.get("gaiadata") or {}
        if not isinstance(gaia, dict) or not isinstance(own, dict):
            raise SettingsError("'gaia' and 'gaiadata' must be sections of settings.")
        values = {
            "release": gaia.get("release", DEFAULT_RELEASE),
            "source_ids": gaia.get("source ids"),
            "cone": gaia.get("cone"),
            "adql": gaia.get("adql"),
            "download": meta.get("download") or [],
        }
        data_format = (
            (meta.get("data") or {}).get("format") if isinstance(meta.get("data"), dict) else None
        )
        if data_format is not None:
            values["format"] = data_format
        for key, value in own.items():
            attribute = str(key).replace(" ", "_")
            if attribute not in cls.__dataclass_fields__ or attribute in _STANDARD:
                raise SettingsError(f"'gaiadata: {key}' is not a setting of the gaiadata pipeline.")
            values[attribute] = value
        return cls(**values)

    def to_dict(self) -> Dict[str, Any]:
        """The settings, as the ``gaiadata`` command reads them."""
        data = asdict(self)
        return {key: value for key, value in data.items() if value not in (None, [], {})}

    def to_yaml(self) -> str:
        return yaml.safe_dump(self.to_dict(), sort_keys=False, default_flow_style=False)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GaiaSettings":
        if not isinstance(data, dict):
            raise SettingsError("The settings file must be a mapping.")
        unknown = set(data) - set(cls.__dataclass_fields__)
        if unknown:
            raise SettingsError(f"Unknown settings: {', '.join(sorted(unknown))}.")
        return cls(**data)

    @classmethod
    def from_file(cls, path) -> "GaiaSettings":
        with open(path, "r") as handle:
            return cls.from_dict(yaml.safe_load(handle))
