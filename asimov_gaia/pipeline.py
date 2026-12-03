"""
The ``gaiadata`` asimov pipeline.

Like ``gwdata`` for gravitational-wave data, it analyses nothing: it adds a
step to a workflow which fetches data from the Gaia archive, and offers what it
fetched as assets to the analyses which ``need`` it::

    kind: analysis
    name: fit-orbit
    command: [fit_orbit, --epochs, "{inputs.epoch astrometry}"]
    needs:
      - get-gaia-data

The request is built from the ledger by :class:`~asimov_gaia.settings.GaiaSettings`,
written as the analysis's configuration file (YAML, under the ``.ini`` name
asimov gives every configuration file) and carried out on the cluster by the
``gaiadata`` command. The job needs to reach the archive over HTTPS.
"""

import glob
import html
import importlib.resources
import os
import shutil

from asimov import config
from asimov.pipeline import Pipeline, PipelineException
from asimov.scheduler_utils import create_job_from_dict
from asimov.utils import set_directory

from . import fetch
from .settings import GaiaSettings, SettingsError

EXECUTABLE = "gaiadata"


class GaiaData(Pipeline):
    """Fetch tables and per-source products from the Gaia archive."""

    name = "gaiadata"
    STATUS = {"wait", "stuck", "stopped", "running", "finished"}

    #: How many times ``resurrect`` resubmits before giving up.
    MAX_RESURRECTIONS = 3

    def __init__(self, production, category=None):
        super().__init__(production, category)
        if production.pipeline.lower() != "gaiadata":
            raise PipelineException("Pipeline mismatch")

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    def settings(self) -> GaiaSettings:
        """
        The request this analysis's settings describe.

        Raises
        ------
        PipelineException
            If they do not describe one.
        """
        try:
            return GaiaSettings.from_ledger(self.production.meta)
        except SettingsError as error:
            raise PipelineException(str(error), production=self.production.name) from error

    def before_config(self, dryrun=False):
        """Refuse to write a configuration for an incomplete request."""
        self.settings()

    def render_settings(self) -> str:
        """The configuration file, as YAML; called by the bundled template."""
        return self.settings().to_yaml()

    @property
    def config_template(self):
        return str(importlib.resources.files("asimov_gaia").joinpath("configs/gaiadata.ini"))

    # ------------------------------------------------------------------
    # Running
    # ------------------------------------------------------------------

    def _executable(self):
        candidates = [self.production.meta.get("executable")]
        try:
            environment = config.get("pipelines", "environment")
            candidates.append(os.path.join(environment, "bin", EXECUTABLE))
        except Exception:
            pass
        candidates.append(EXECUTABLE)
        for candidate in candidates:
            if candidate and shutil.which(candidate):
                return shutil.which(candidate)
        raise PipelineException(
            f"Cannot find the {EXECUTABLE} executable: install asimov-gaia in the "
            "pipelines environment, or set 'executable' on the analysis.",
            production=self.production.name,
        )

    def _rundir(self):
        rundir = self.production.rundir
        if rundir is None:
            raise PipelineException(
                "This analysis has no run directory: set 'working directory' on the "
                "subject (or 'rundir' on the analysis).",
                production=self.production.name,
            )
        return rundir

    def build_dag(self, dryrun=False):
        """
        Check the run directory, and find the configuration file.

        There is one job, so nothing to build; the configuration was written by
        ``asimov manage build``.

        Returns
        -------
        str
            The configuration file.
        """
        rundir = self._rundir()
        if not dryrun:
            os.makedirs(rundir, exist_ok=True)
        repository = self.production.event.repository
        if not repository:
            raise PipelineException(
                "The subject has no repository to hold the configuration file.",
                production=self.production.name,
            )
        configs = repository.find_prods(self.production.name, self.category)
        if not configs or (not dryrun and not os.path.exists(configs[0])):
            raise PipelineException(
                f"No configuration file has been made for {self.production.name}: "
                "run 'asimov manage build' first.",
                production=self.production.name,
            )
        return configs[0]

    def submit_dag(self, dryrun=False):
        """Submit the fetch as one job, through the configured scheduler."""
        config_file = self.build_dag(dryrun=dryrun)
        rundir = self._rundir()
        executable = self._executable()
        arguments = ["--settings", config_file, "--output-dir", rundir, "--verbose"]
        scheduler = self.production.meta.get("scheduler", {}) or {}
        name = self.production.name
        description = {
            "executable": executable,
            "arguments": " ".join(arguments),
            "output": os.path.join(rundir, f"{name}.out"),
            "error": os.path.join(rundir, f"{name}.err"),
            "log": os.path.join(rundir, f"{name}.log"),
            "request_cpus": str(scheduler.get("request cpus", 1)),
            "request_memory": str(scheduler.get("request memory", "2048MB")),
            "request_disk": str(scheduler.get("request disk", "4096MB")),
            "getenv": "true",
            "batch_name": f"gaiadata/{self.production.event.name}/{name}",
        }
        accounting_group = scheduler.get("accounting group")
        if accounting_group:
            description["accounting_group_user"] = config.get("condor", "user")
            description["accounting_group"] = accounting_group

        if dryrun:
            print(f"Would submit: {executable} {' '.join(arguments)}")
            print(description)
            return None

        with set_directory(rundir):
            try:
                job_id = self.scheduler.submit(create_job_from_dict(description))
            except (FileNotFoundError, RuntimeError) as error:
                raise PipelineException(
                    f"The gaiadata job could not be submitted: {error}",
                    production=name,
                ) from error
        self.production.status = "running"
        self.production.job_id = int(job_id)
        return int(job_id)

    def detect_completion(self):
        """Complete once the manifest, which the job writes last, exists."""
        rundir = self.production.rundir
        return bool(rundir) and fetch.read_manifest(rundir) is not None

    def after_completion(self):
        super().after_completion()

    def resurrect(self):
        """Resubmit a job which left the queue unfinished, a few times."""
        counter = os.path.join(self._rundir(), ".resurrections")
        try:
            with open(counter) as handle:
                count = int(handle.read().strip() or 0)
        except (FileNotFoundError, ValueError):
            count = 0
        if count < self.MAX_RESURRECTIONS:
            with open(counter, "w") as handle:
                handle.write(str(count + 1))
            self.submit_dag()

    # ------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------

    def collect_assets(self):
        """
        What the fetch provides: see :func:`asimov_gaia.fetch.assets`.

        ``gaia source``, ``gaia tables``, ``gaia manifest``, and one asset per
        product in ``download`` (``epoch astrometry``, ...), mapping each source
        identifier to its file. Nothing until the fetch is complete.
        """
        rundir = self.production.rundir
        return fetch.assets(rundir) if rundir else {}

    #: What every fetch provides; each product in ``download`` is added to these.
    available_outputs = ["gaia source", "gaia tables", "gaia manifest"]

    def get_actual_outputs(self, production):
        """
        The assets this analysis will provide, so asimov can check, before
        anything runs, that what ``needs`` it will find what it asks for.
        """
        try:
            products = GaiaSettings.from_ledger(production.meta).download
        except SettingsError:
            products = []
        return list(self.available_outputs) + list(products)

    def collect_logs(self):
        rundir = self.production.rundir or ""
        messages = {}
        for pattern in ("*.err", "*.out", "*.log"):
            for log in glob.glob(os.path.join(rundir, pattern)):
                with open(log, "r", errors="replace") as handle:
                    messages[os.path.basename(log)] = handle.read()
        return messages

    def html(self):
        manifest = fetch.read_manifest(self.production.rundir) if self.production.rundir else None
        if manifest is None:
            return ""
        settings = manifest.get("settings", {})
        rows = [
            f"<li>{html.escape(entry['name'])}: {entry['rows']} rows</li>"
            for entry in manifest.get("tables", [])
        ]
        rows += [
            f"<li>{html.escape(name)}: {len(record['files'])} sources"
            + (f", {len(record['missing'])} without" if record["missing"] else "")
            + "</li>"
            for name, record in manifest.get("products", {}).items()
        ]
        return (
            "<div class='asimov-pipeline'>"
            f"<p>{len(manifest.get('source ids', []))} sources from "
            f"{html.escape(str(settings.get('release', '')))}</p>"
            f"<ul>{''.join(rows)}</ul></div>"
        )
