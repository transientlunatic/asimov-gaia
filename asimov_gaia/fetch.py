"""
Carry out a request: select the sources, fetch everything asked for, and
record what was fetched in a manifest.

The output directory, once :func:`run` has finished::

    tables/source.ecsv             rows of the source table for the sources
    tables/selection.ecsv          the result of `gaia: adql`, if it was used
    tables/<table>.ecsv            rows of each of `gaiadata: tables`
    tables/<query>.ecsv            the result of each of `gaiadata: queries`
    products/<product>/<id>.ecsv   each product in `download`, per source
    manifest.json                  what was asked, sent and written (last)

(with the extension of `gaiadata: format`). Every file is as the archive sent
it, so it can be checked against the archive and read by anything which reads
the format; :func:`asimov_gaia.archive.read_table` reads them with astropy.

``manifest.json`` is written last, and only if everything succeeded, so its
presence means the fetch is complete.
"""

import datetime
import hashlib
import json
import logging
import os
from typing import Any, Dict, List, Optional

from . import __version__, adql
from .archive import EXTENSIONS, ArchiveError, GaiaArchive, TooManySources, read_table
from .settings import GaiaSettings, retrieval_type

logger = logging.getLogger(__name__)

MANIFEST = "manifest.json"
TABLES = "tables"
PRODUCTS = "products"


def _sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _slug(name: str) -> str:
    return name.replace(" ", "_")


def _write_atomic(path, data: bytes):
    partial = f"{path}.partial"
    with open(partial, "wb") as handle:
        handle.write(data)
    os.replace(partial, path)


class Fetcher:
    """
    One request, carried out into one directory.

    Parameters
    ----------
    settings : GaiaSettings
    outdir : str
        Where everything is written. Created if need be.
    archive : GaiaArchive, optional
        The archive to ask; by default the one the settings name.
    """

    def __init__(self, settings: GaiaSettings, outdir: str, archive: Optional[GaiaArchive] = None):
        self.settings = settings
        self.outdir = os.path.abspath(outdir)
        self.archive = archive or GaiaArchive(settings.tap_url, settings.data_url, settings.release)
        self.queries: List[Dict[str, Any]] = []
        self.extension = EXTENSIONS[settings.format]

    def path(self, *parts) -> str:
        return os.path.join(self.outdir, *parts)

    def relative(self, path) -> str:
        return os.path.relpath(path, self.outdir)

    # ------------------------------------------------------------------

    def _save_table(self, name: str, adql_text: str, data: bytes, uploaded=None):
        """Write a table as the archive sent it, and record where it came from."""
        path = self.path(TABLES, f"{name}.{self.extension}")
        _write_atomic(path, data)
        table = read_table(data, self.settings.format)
        record = {
            "name": name,
            "adql": adql_text,
            "rows": len(table),
            "file": self.relative(path),
            "sha256": _sha256(path),
        }
        if uploaded is not None:
            record["uploaded source ids"] = len(uploaded)
        self.queries.append(record)
        return table

    def _query(self, name: str, adql_text: str, maxrec: Optional[int] = None):
        data = self.archive.query(adql_text, maxrec=maxrec, data_format=self.settings.format)
        return self._save_table(name, adql_text, data)

    def _by_source_id(self, name, table, source_ids, columns=()):
        """The rows of ``table`` for ``source_ids``, which are uploaded."""
        from astropy.table import Table

        statement = adql.uploaded(self.settings.schema, table, columns)
        ids = Table({"source_id": list(source_ids)}, dtype=["int64"])
        data = self.archive.query(
            statement, uploads={adql.UPLOAD: ids}, data_format=self.settings.format
        )
        return self._save_table(name, statement, data, uploaded=source_ids)

    def select(self) -> List[int]:
        """Find the sources, and write the source table."""
        s = self.settings
        limit = s.maximum_sources + 1
        if s.selection == "source ids":
            source_ids = list(s.source_ids)
            found = self._by_source_id("source", s.source_table, source_ids, s.columns)
            missing = sorted(set(source_ids) - {int(i) for i in found["source_id"]})
            if missing:
                logger.warning(
                    "%d of the sources are not in %s.%s: %s",
                    len(missing),
                    s.schema,
                    s.source_table,
                    ", ".join(map(str, missing[:20])),
                )
            return source_ids
        if s.selection == "cone":
            statement = adql.cone(
                s.schema, s.source_table, s.cone["ra"], s.cone["dec"], s.cone["radius"], s.columns
            )
            found = self._query("source", statement, maxrec=limit)
            self._check_limit(found)
            return [int(i) for i in found["source_id"]]
        selection = self._query("selection", s.adql, maxrec=limit)
        self._check_limit(selection)
        if "source_id" not in selection.colnames:
            raise ArchiveError(
                "The query in 'gaia: adql' must return a 'source_id' column; it returned "
                f"{', '.join(selection.colnames)}."
            )
        source_ids = list(dict.fromkeys(int(i) for i in selection["source_id"]))
        if source_ids:
            self._by_source_id("source", s.source_table, source_ids, s.columns)
        return source_ids

    def _check_limit(self, table):
        if len(table) > self.settings.maximum_sources:
            raise TooManySources(
                f"The selection matched more than {self.settings.maximum_sources} sources "
                "('gaiadata: maximum sources'). Narrow it, or raise that limit."
            )

    def fetch_product(self, product: str, source_ids: List[int]) -> Dict[str, Any]:
        """Fetch one product for every source, in batches."""
        kind = retrieval_type(product)
        directory = self.path(PRODUCTS, _slug(product))
        os.makedirs(directory, exist_ok=True)
        files = {}
        for batch in adql.chunks(source_ids, self.settings.batch_size):
            logger.info("Fetching %s for %d sources", kind, len(batch))
            found = self.archive.products(kind, batch, data_format=self.settings.format)
            for source_id, data in found.items():
                path = os.path.join(directory, f"{source_id}.{self.extension}")
                _write_atomic(path, data)
                files[str(source_id)] = {"file": self.relative(path), "sha256": _sha256(path)}
        missing = [str(i) for i in source_ids if str(i) not in files]
        if missing:
            logger.warning("%d sources have no %s.", len(missing), kind)
        return {"retrieval type": kind, "files": files, "missing": missing}

    def run(self) -> Dict[str, Any]:
        """
        Carry out the request.

        Returns
        -------
        dict
            The manifest, which has also been written to ``manifest.json``.
        """
        import astropy
        import pyvo

        os.makedirs(self.path(TABLES), exist_ok=True)
        manifest_path = self.path(MANIFEST)
        if os.path.exists(manifest_path):
            # A previous, complete run is being redone: it is no longer complete.
            os.remove(manifest_path)
        started = datetime.datetime.now(datetime.timezone.utc)

        source_ids = self.select()
        logger.info("%d sources selected.", len(source_ids))

        if source_ids:
            for table in self.settings.tables:
                self._by_source_id(table, table, source_ids)
        for name, statement in self.settings.queries.items():
            self._query(name, statement)

        products = {}
        for product in self.settings.download:
            products[product] = self.fetch_product(product, source_ids)

        manifest = {
            "asimov-gaia": __version__,
            "pyvo": pyvo.__version__,
            "astropy": astropy.__version__,
            "started": started.isoformat(),
            "finished": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "settings": self.settings.to_dict(),
            "source ids": [str(i) for i in source_ids],
            "tables": self.queries,
            "products": products,
        }
        _write_atomic(manifest_path, json.dumps(manifest, indent=2).encode())
        return manifest


def run(settings: GaiaSettings, outdir: str, archive: Optional[GaiaArchive] = None):
    """Carry out ``settings`` into ``outdir``; see :class:`Fetcher`."""
    return Fetcher(settings, outdir, archive).run()


def read_manifest(outdir: str) -> Optional[Dict[str, Any]]:
    """The manifest of a complete fetch into ``outdir``, or None."""
    try:
        with open(os.path.join(outdir, MANIFEST)) as handle:
            return json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def assets(outdir: str) -> Dict[str, Any]:
    """
    What a complete fetch provides, as asimov assets (absolute paths).

    * ``gaia source``: the source table;
    * ``gaia tables``: every table, by name (``source``, ``selection``, each
      of ``gaiadata: tables`` and ``gaiadata: queries``);
    * one asset per product in ``download`` (``epoch astrometry``...), as a
      mapping from source identifier to file;
    * ``gaia manifest``: the manifest.

    Empty if the fetch is not complete.
    """
    manifest = read_manifest(outdir)
    if manifest is None:
        return {}
    absolute = lambda path: os.path.join(os.path.abspath(outdir), path)  # noqa: E731
    tables = {entry["name"]: absolute(entry["file"]) for entry in manifest.get("tables", [])}
    found = {"gaia manifest": absolute(MANIFEST), "gaia tables": tables}
    if "source" in tables:
        found["gaia source"] = tables["source"]
    for product, record in (manifest.get("products") or {}).items():
        found[product] = {
            source_id: absolute(entry["file"]) for source_id, entry in record["files"].items()
        }
    return found
