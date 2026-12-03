from unittest import mock

from click.testing import CliRunner

from asimov_gaia import cli
from asimov_gaia.archive import ArchiveError


def test_runs_the_request(tmp_path):
    settings = tmp_path / "request.yml"
    settings.write_text("source_ids: [1, 2]\ndownload: [epoch astrometry]\n")
    manifest = {
        "source ids": ["1", "2"],
        "products": {"epoch astrometry": {"files": {"1": {}}, "missing": ["2"]}},
    }
    with mock.patch.object(cli, "run", return_value=manifest) as run:
        result = CliRunner().invoke(
            cli.main, ["--settings", str(settings), "--output-dir", str(tmp_path / "out")]
        )
    assert result.exit_code == 0, result.output
    assert "Fetched 2 sources from Gaia DR4; epoch astrometry for 1." in result.output
    request, outdir = run.call_args.args
    assert request.source_ids == [1, 2]
    assert outdir == str(tmp_path / "out")


def test_bad_settings(tmp_path):
    settings = tmp_path / "request.yml"
    settings.write_text("download: [epoch astrometry]\n")
    result = CliRunner().invoke(cli.main, ["--settings", str(settings)])
    assert result.exit_code == 1
    assert "Nothing says which sources" in result.output


def test_archive_failure(tmp_path):
    settings = tmp_path / "request.yml"
    settings.write_text("source_ids: [1]\n")
    with mock.patch.object(cli, "run", side_effect=ArchiveError("refused")):
        result = CliRunner().invoke(cli.main, ["--settings", str(settings)])
    assert result.exit_code == 1
    assert "gaiadata: refused" in result.output
