"""
A client for the Gaia archive: its TAP service, through pyvo, and its data
server, which hands out the per-source products (epoch astrometry, epoch
photometry, spectra) that are not in TAP tables.

Nothing here knows about asimov.
"""

import html
import io
import logging
import re
import time
import zipfile
from typing import Any, Dict, Iterable, Optional

import requests

logger = logging.getLogger(__name__)

#: Statuses worth asking again for: the archive is busy, not refusing.
RETRY_STATUSES = {429, 502, 503, 504}

_ZIP_MAGIC = b"PK\x03\x04"
_TRAILING_ID = re.compile(r"(\d+)\.(?:xml|vot|ecsv|csv|fits)(?:\.gz)?$", re.IGNORECASE)
_MESSAGE = re.compile(r"Message:?\s*(?:</[^>]+>\s*|<[^>]+>\s*)*([^<]+)", re.IGNORECASE)


class ArchiveError(RuntimeError):
    """The archive refused a request, or answered with something unusable."""


class TooManySources(ArchiveError):
    """A selection matched more sources than the request allows."""


def server_message(text: str) -> str:
    """
    The useful part of an error page from the archive.

    >>> server_message("<b>Message:</b> Unknown retrieval type: 'X'</p>")
    "Unknown retrieval type: 'X'"
    """
    match = _MESSAGE.search(text or "")
    if match:
        return " ".join(html.unescape(match.group(1)).split())
    stripped = re.sub(r"<[^>]+>", " ", text or "")
    return " ".join(stripped.split())[:300] or "(no message)"


class GaiaArchive:
    """
    One archive, and one data release in it.

    Parameters
    ----------
    tap_url, data_url : str
        The TAP service and the data server.
    release : str
        The data release, as the data server names it (``Gaia DR4``).
    session : requests.Session, optional
        Used for every request to the data server; tests pass a fake one.
    tap : pyvo.dal.TAPService, optional
        As ``session``, for the TAP service.
    retries : int
        How many more times a request is made when the archive is busy or the
        connection fails.
    """

    def __init__(
        self,
        tap_url: str,
        data_url: str,
        release: str,
        session: Optional[requests.Session] = None,
        tap=None,
        retries: int = 3,
        timeout: float = 600,
        backoff: float = 5,
    ):
        self.tap_url = tap_url
        self.data_url = data_url
        self.release = release
        self.session = session or requests.Session()
        self._tap = tap
        self.retries = retries
        self.timeout = timeout
        self.backoff = backoff

    @property
    def tap(self):
        if self._tap is None:
            import pyvo

            self._tap = pyvo.dal.TAPService(self.tap_url, session=self.session)
        return self._tap

    # ------------------------------------------------------------------
    # TAP
    # ------------------------------------------------------------------

    def query(
        self,
        adql: str,
        maxrec: Optional[int] = None,
        uploads: Optional[Dict[str, Any]] = None,
        data_format: str = "ecsv",
    ) -> bytes:
        """
        Run a query, as an asynchronous job, and return its result as the
        archive sent it.

        Asynchronous jobs are not cut off at the row limit of synchronous ones.
        The result is not parsed here: astropy cannot read everything the
        archive writes in a VOTable (it has no multidimensional ``char``
        columns), and the file is kept exactly as it was sent.

        Parameters
        ----------
        adql : str
            The query.
        maxrec : int, optional
            The most rows wanted; the archive stops there.
        uploads : dict, optional
            Tables to upload, by name (``TAP_UPLOAD.<name>`` in the query).
        data_format : str
            The archive's ``FORMAT``: ``ecsv``, ``votable``, ``csv`` or ``fits``.

        Returns
        -------
        bytes
        """
        import pyvo

        logger.info("TAP: %s", adql if len(adql) < 300 else adql[:300] + " ...")
        attempt = 0
        while True:
            job = None
            try:
                kwargs = {"FORMAT": data_format}
                if maxrec:
                    kwargs["maxrec"] = maxrec
                if uploads:
                    kwargs["uploads"] = uploads
                job = self.tap.submit_job(adql, **kwargs)
                job.run()
                job.wait(phases=["COMPLETED", "ERROR", "ABORTED"], timeout=self.timeout)
                job.raise_if_error()
                response = self._get(job.result_uri)
                return response.content
            except pyvo.dal.DALQueryError as error:
                # The query itself is wrong: asking again will not help.
                raise ArchiveError(f"The archive rejected the query: {error}") from error
            except (pyvo.dal.DALServiceError, requests.RequestException) as error:
                attempt += 1
                if attempt > self.retries:
                    raise ArchiveError(f"The TAP service could not be reached: {error}") from error
                self._wait(attempt, error)
            finally:
                if job is not None:
                    try:
                        job.delete()
                    except Exception:  # the result is already in hand
                        pass

    # ------------------------------------------------------------------
    # Data server
    # ------------------------------------------------------------------

    def products(
        self, retrieval_type: str, source_ids: Iterable[int], data_format: str = "ecsv"
    ) -> Dict[int, bytes]:
        """
        Fetch one product for some sources.

        Parameters
        ----------
        retrieval_type : str
            The data server's name for it, such as ``EPOCH_ASTROMETRY``.
        source_ids : iterable of int
            The sources, all in one request.
        data_format : str
            ``ecsv`` and ``votable`` keep array columns (one value per CCD) and
            units; ``csv`` turns them into text.

        Returns
        -------
        dict
            The file for each source which has the product. A source without
            it is left out.

        Raises
        ------
        ArchiveError
            If the data server refuses the request.
        """
        ids = [int(source_id) for source_id in source_ids]
        if not ids:
            return {}
        params = {
            "RETRIEVAL_TYPE": retrieval_type,
            "ID": ",".join(str(source_id) for source_id in ids),
            "RELEASE": self.release,
            "FORMAT": data_format,
            "DATA_STRUCTURE": "DATAMODEL_STANDARD",
            "VALID_DATA": "false",
        }
        response = self._post(self.data_url, params)
        content = response.content
        if not content.strip():
            return {}
        content_type = response.headers.get("Content-Type", "")
        if content.startswith(_ZIP_MAGIC):
            return self._unzip(content, ids)
        if "html" in content_type.lower() or content.lstrip()[:15].lower().startswith(
            (b"<!doctype html", b"<html")
        ):
            raise ArchiveError(
                f"The data server did not return {retrieval_type}: "
                f"{server_message(content.decode('utf-8', 'replace'))}"
            )
        if len(ids) == 1:
            return {ids[0]: content}
        raise ArchiveError(
            f"The data server answered a request for {len(ids)} sources with one file "
            f"({content_type or 'unknown type'}); expected a zip file of one per source."
        )

    def _unzip(self, content: bytes, ids) -> Dict[int, bytes]:
        files = {}
        wanted = set(ids)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            for name in archive.namelist():
                if name.endswith("/"):
                    continue
                match = _TRAILING_ID.search(name)
                if not match:
                    logger.warning("Ignoring %s in the data server's answer.", name)
                    continue
                source_id = int(match.group(1))
                if source_id not in wanted:
                    logger.warning("The data server sent %s, which was not asked for.", name)
                    continue
                data = archive.read(name)
                if data.strip():
                    files[source_id] = data
        return files

    def _get(self, url) -> requests.Response:
        return self._request("get", url)

    def _post(self, url, params) -> requests.Response:
        return self._request("post", url, data=params)

    def _request(self, method, url, **kwargs) -> requests.Response:
        attempt = 0
        while True:
            try:
                response = getattr(self.session, method)(url, timeout=self.timeout, **kwargs)
            except requests.RequestException as error:
                attempt += 1
                if attempt > self.retries:
                    raise ArchiveError(f"The archive could not be reached: {error}") from error
                self._wait(attempt, error)
                continue
            if response.status_code in RETRY_STATUSES and attempt < self.retries:
                attempt += 1
                self._wait(attempt, f"HTTP {response.status_code}")
                continue
            if response.status_code >= 400:
                raise ArchiveError(
                    f"The archive refused the request (HTTP {response.status_code}): "
                    f"{server_message(response.text)}"
                )
            return response

    def _wait(self, attempt, reason):
        delay = self.backoff * 2 ** (attempt - 1)
        logger.warning("The archive did not answer (%s); trying again in %ss.", reason, delay)
        time.sleep(delay)


#: The archive's formats, and what astropy calls them.
FORMATS = {"ecsv": "ascii.ecsv", "votable": "votable", "csv": "csv", "fits": "fits"}

#: The extension a file in each format is saved with.
EXTENSIONS = {"ecsv": "ecsv", "votable": "vot", "csv": "csv", "fits": "fits"}


def read_table(source, data_format: str = "ecsv"):
    """
    Read a table the archive sent, from bytes or a path.

    Parameters
    ----------
    source : bytes or str
    data_format : str
        One of :data:`FORMATS`.

    Returns
    -------
    astropy.table.Table
    """
    import warnings

    from astropy.table import Table
    from astropy.units import UnitsWarning

    if isinstance(source, (bytes, bytearray)):
        source = io.BytesIO(source)
    with warnings.catch_warnings():
        # The archive's units are not all ones astropy knows; they are kept as text.
        warnings.simplefilter("ignore", UnitsWarning)
        return Table.read(source, format=FORMATS[data_format])
