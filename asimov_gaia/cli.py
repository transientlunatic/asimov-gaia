"""
The ``gaiadata`` command, which the asimov pipeline runs as its job and which
can be run by hand::

    gaiadata --settings request.yml --output-dir data/
"""

import logging
import sys

import click

from .archive import ArchiveError
from .fetch import run
from .settings import GaiaSettings, SettingsError


@click.command()
@click.option(
    "--settings",
    "settings_file",
    required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="The request, as YAML (the file asimov renders for a gaiadata analysis).",
)
@click.option(
    "--output-dir",
    default=".",
    show_default=True,
    type=click.Path(file_okay=False),
    help="Where to write the tables, products and manifest.",
)
@click.option("--verbose", "-v", is_flag=True, help="Report each query and request.")
def main(settings_file, output_dir, verbose):
    """Fetch data from the Gaia archive."""
    logging.basicConfig(
        level=logging.INFO if verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        settings = GaiaSettings.from_file(settings_file)
        manifest = run(settings, output_dir)
    except (SettingsError, ArchiveError) as error:
        click.echo(f"gaiadata: {error}", err=True)
        sys.exit(1)
    products = ", ".join(
        f"{name} for {len(record['files'])}" for name, record in manifest["products"].items()
    )
    click.echo(
        f"Fetched {len(manifest['source ids'])} sources from {settings.release}"
        + (f"; {products}" if products else "")
        + "."
    )


if __name__ == "__main__":  # pragma: no cover
    main()
