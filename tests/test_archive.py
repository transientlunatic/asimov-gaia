import io
import zipfile
from unittest import mock

import pytest
import requests

from asimov_gaia import archive as archive_module
from asimov_gaia.archive import ArchiveError, GaiaArchive, read_table, server_message

from .conftest import EPOCH_ASTROMETRY

#: What the data server sent for a retrieval type it does not have for DR4.
ERROR_PAGE = (
    "<html><body><h2>SERVICE ERROR - 500</h2><p><b>Message:</b> No services found for "
    "Reqid: anonymous-1, retrieval type: RVS, compression: null, SOURCE_ID and Gaia DR4"
    "</p></body></html>"
)


class Response:
    def __init__(self, status=200, content=b"", content_type="text/ecsv"):
        self.status_code = status
        self.content = content
        self.headers = {"Content-Type": content_type}

    @property
    def text(self):
        return self.content.decode()


def make_archive(*responses, **kwargs):
    session = mock.Mock()
    session.post.side_effect = list(responses)
    session.get.side_effect = list(responses)
    kwargs.setdefault("backoff", 0)
    return (
        GaiaArchive("https://tap", "https://data", "Gaia DR4", session=session, **kwargs),
        session,
    )


def epoch_bytes():
    with open(EPOCH_ASTROMETRY, "rb") as handle:
        return handle.read()


def zipped(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_server_message():
    assert server_message(ERROR_PAGE).startswith("No services found")
    assert server_message("<p>Just text</p>") == "Just text"


def test_one_source():
    archive, session = make_archive(Response(content=epoch_bytes()))
    files = archive.products("EPOCH_ASTROMETRY", [166309345680003328])
    assert list(files) == [166309345680003328]
    sent = session.post.call_args.kwargs["data"]
    assert sent["RETRIEVAL_TYPE"] == "EPOCH_ASTROMETRY"
    assert sent["RELEASE"] == "Gaia DR4"
    assert sent["FORMAT"] == "ecsv"
    assert sent["DATA_STRUCTURE"] == "DATAMODEL_STANDARD"
    assert len(read_table(files[166309345680003328])) == 3


def test_several_sources_come_as_a_zip():
    data = epoch_bytes()
    content = zipped(
        {
            "EPOCH_ASTROMETRY_Gaia_DR4_1.ecsv": data,
            "EPOCH_ASTROMETRY_Gaia_DR4_2.ecsv": data,
            "EPOCH_ASTROMETRY_Gaia_DR4_3.ecsv": b"",  # no data for this one
            "EPOCH_ASTROMETRY_Gaia_DR4_9.ecsv": data,  # not asked for
            "README.txt": b"x",
        }
    )
    archive, session = make_archive(Response(content=content, content_type="application/zip"))
    files = archive.products("EPOCH_ASTROMETRY", [1, 2, 3])
    assert sorted(files) == [1, 2]
    assert session.post.call_args.kwargs["data"]["ID"] == "1,2,3"


def test_nothing_for_these_sources():
    archive, _ = make_archive(Response(content=b""))
    assert archive.products("EPOCH_PHOTOMETRY", [1]) == {}
    assert archive.products("EPOCH_PHOTOMETRY", []) == {}


def test_refusal_is_reported():
    archive, _ = make_archive(Response(500, ERROR_PAGE.encode(), "text/html"))
    with pytest.raises(ArchiveError, match="No services found"):
        archive.products("RVS", [1])


def test_html_with_200_is_an_error():
    archive, _ = make_archive(Response(200, ERROR_PAGE.encode(), "text/html"))
    with pytest.raises(ArchiveError, match="did not return RVS"):
        archive.products("RVS", [1])


def test_one_file_for_several_sources_is_an_error():
    archive, _ = make_archive(Response(content=epoch_bytes()))
    with pytest.raises(ArchiveError, match="expected a zip"):
        archive.products("EPOCH_ASTROMETRY", [1, 2])


def test_busy_server_is_asked_again():
    archive, session = make_archive(
        Response(503, b"busy", "text/plain"),
        requests.ConnectionError("reset"),
        Response(content=epoch_bytes()),
        retries=3,
    )
    assert list(archive.products("EPOCH_ASTROMETRY", [7])) == [7]
    assert session.post.call_count == 3


def test_retries_run_out():
    archive, _ = make_archive(*[requests.ConnectionError("down")] * 3, retries=2)
    with pytest.raises(ArchiveError, match="could not be reached"):
        archive.products("EPOCH_ASTROMETRY", [7])


class FakeJob:
    def __init__(self, error=None):
        self.error = error
        self.result_uri = "https://tap/async/1/results/result"
        self.deleted = False

    def run(self):
        pass

    def wait(self, **kwargs):
        pass

    def raise_if_error(self):
        if self.error:
            raise self.error

    def delete(self):
        self.deleted = True


def test_query_returns_the_file_as_sent():
    job = FakeJob()
    tap = mock.Mock()
    tap.submit_job.return_value = job
    archive, session = make_archive(
        Response(content=b"# %ECSV 1.0\n"),
    )
    archive._tap = tap
    data = archive.query("SELECT 1", maxrec=5, uploads={"ids": "table"})
    assert data == b"# %ECSV 1.0\n"
    tap.submit_job.assert_called_once_with(
        "SELECT 1", FORMAT="ecsv", maxrec=5, uploads={"ids": "table"}
    )
    session.get.assert_called_once()
    assert job.deleted


def test_bad_query_is_not_retried():
    import pyvo

    tap = mock.Mock()
    tap.submit_job.return_value = FakeJob(pyvo.dal.DALQueryError("syntax error"))
    archive, _ = make_archive()
    archive._tap = tap
    with pytest.raises(ArchiveError, match="rejected the query"):
        archive.query("SELEC 1")
    assert tap.submit_job.call_count == 1


def test_formats_have_readers():
    assert set(archive_module.FORMATS) == set(archive_module.EXTENSIONS)
