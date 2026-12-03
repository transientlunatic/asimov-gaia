import configparser
import os
from unittest import mock

import pytest
import yaml
from asimov.pipeline import PipelineException

from asimov_gaia import fetch
from asimov_gaia import pipeline as pipeline_module
from asimov_gaia.pipeline import GaiaData
from asimov_gaia.settings import GaiaSettings

from .conftest import SOURCE_IDS


@pytest.fixture
def production(tmp_path):
    production = mock.MagicMock()
    production.name = "get-gaia-data"
    production.pipeline = "gaiadata"
    production.category = "analyses"
    production.rundir = str(tmp_path / "working" / "get-gaia-data")
    production.event.name = "Gaia-BH1"
    config_file = tmp_path / "repository" / "analyses" / "get-gaia-data.ini"
    config_file.parent.mkdir(parents=True)
    production.event.repository.find_prods.return_value = [str(config_file)]
    production.meta = {
        "gaia": {"release": "DR4", "source ids": [SOURCE_IDS[0]]},
        "download": ["epoch astrometry"],
        "gaiadata": {"tables": ["nss_two_body_orbit"]},
        "scheduler": {"request memory": "1024MB", "accounting group": "gaia.dev"},
    }
    return production


@pytest.fixture(autouse=True)
def asimov_config(monkeypatch):
    values = {("condor", "user"): "albert.einstein"}

    def get(section, option):
        try:
            return values[(section, option)]
        except KeyError:
            raise configparser.NoOptionError(option, section)

    monkeypatch.setattr(pipeline_module.config, "get", get)


def test_name_mismatch(production):
    production.pipeline = "bilby"
    with pytest.raises(PipelineException, match="mismatch"):
        GaiaData(production)


def test_before_config_refuses_an_incomplete_request(production):
    production.meta["gaia"] = {"release": "DR4"}
    with pytest.raises(PipelineException, match="Nothing says which sources"):
        GaiaData(production).before_config()


def test_template_renders_the_settings(production):
    """Render the bundled template the way Analysis.make_config does."""
    from liquid import Liquid

    pipeline = GaiaData(production)
    rendered = Liquid(pipeline.config_template).render(
        production=production, analysis=production, pipeline=pipeline, config=None
    )
    settings = GaiaSettings.from_dict(yaml.safe_load(rendered))
    assert settings.source_ids == [SOURCE_IDS[0]]
    assert settings.download == ["epoch astrometry"]
    assert settings.tables == ["nss_two_body_orbit"]
    # Nothing derived was written into the ledger
    assert set(production.meta) == {"gaia", "download", "gaiadata", "scheduler"}


def test_build_dag(production):
    pipeline = GaiaData(production)
    with pytest.raises(PipelineException, match="manage build"):
        pipeline.build_dag()
    config_file = production.event.repository.find_prods.return_value[0]
    open(config_file, "w").close()
    assert pipeline.build_dag() == config_file
    assert os.path.isdir(production.rundir)


def test_build_dag_needs_a_rundir(production):
    production.rundir = None
    with pytest.raises(PipelineException, match="run directory"):
        GaiaData(production).build_dag()


def test_submit(production):
    config_file = production.event.repository.find_prods.return_value[0]
    open(config_file, "w").close()
    pipeline = GaiaData(production)
    pipeline._scheduler = mock.Mock()
    pipeline._scheduler.submit.return_value = 1234
    with mock.patch.object(
        pipeline_module.shutil, "which", side_effect=lambda x: f"/env/bin/{os.path.basename(x)}"
    ):
        assert pipeline.submit_dag() == 1234
    job = pipeline._scheduler.submit.call_args.args[0]
    description = job.to_dict() if hasattr(job, "to_dict") else vars(job)
    text = str(description)
    assert "/env/bin/gaiadata" in text
    assert f"--settings {config_file}" in text
    assert f"--output-dir {production.rundir}" in text
    assert production.status == "running"
    assert production.job_id == 1234


def test_submit_dryrun_submits_nothing(production, capsys):
    pipeline = GaiaData(production)
    pipeline._scheduler = mock.Mock()
    with mock.patch.object(pipeline_module.shutil, "which", return_value="/env/bin/gaiadata"):
        assert pipeline.submit_dag(dryrun=True) is None
    pipeline._scheduler.submit.assert_not_called()
    assert "accounting_group" in capsys.readouterr().out


def test_missing_executable(production):
    config_file = production.event.repository.find_prods.return_value[0]
    open(config_file, "w").close()
    with mock.patch.object(pipeline_module.shutil, "which", return_value=None):
        with pytest.raises(PipelineException, match="Cannot find"):
            GaiaData(production).submit_dag()


def test_scheduler_failure(production):
    config_file = production.event.repository.find_prods.return_value[0]
    open(config_file, "w").close()
    pipeline = GaiaData(production)
    pipeline._scheduler = mock.Mock()
    pipeline._scheduler.submit.side_effect = RuntimeError("no schedd")
    with mock.patch.object(pipeline_module.shutil, "which", return_value="/env/bin/gaiadata"):
        with pytest.raises(PipelineException, match="no schedd"):
            pipeline.submit_dag()


def test_completion_and_assets(production, archive):
    pipeline = GaiaData(production)
    assert not pipeline.detect_completion()
    assert pipeline.collect_assets() == {}
    fetch.run(pipeline.settings(), production.rundir, archive=archive)
    assert pipeline.detect_completion()
    assets = pipeline.collect_assets()
    assert set(assets["epoch astrometry"]) == {str(SOURCE_IDS[0])}
    assert "nss_two_body_orbit" in assets["gaia tables"]
    assert "1 sources from Gaia DR4" in pipeline.html()
    pipeline.after_completion()
    assert production.status == "finished"


def test_resurrect_is_capped(production):
    os.makedirs(production.rundir)
    pipeline = GaiaData(production)
    with mock.patch.object(GaiaData, "submit_dag") as submit:
        for _ in range(GaiaData.MAX_RESURRECTIONS + 2):
            pipeline.resurrect()
    assert submit.call_count == GaiaData.MAX_RESURRECTIONS


def test_logs(production):
    os.makedirs(production.rundir)
    with open(os.path.join(production.rundir, "get-gaia-data.err"), "w") as handle:
        handle.write("oops")
    assert GaiaData(production).collect_logs() == {"get-gaia-data.err": "oops"}


def test_outputs_are_declared(production):
    pipeline = GaiaData(production)
    assert pipeline.get_actual_outputs(production) == [
        "gaia source",
        "gaia tables",
        "gaia manifest",
        "epoch astrometry",
    ]
    production.meta["gaia"] = {}
    assert "epoch astrometry" not in pipeline.get_actual_outputs(production)
