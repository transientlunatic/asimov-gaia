"""
asimov-gaia: Gaia archive data for asimov workflows.

The ``gaiadata`` pipeline fetches tables and per-source products (epoch
astrometry, epoch photometry, ...) from the Gaia archive, and offers them as
assets to the analyses which need them. The pieces which do the fetching
(:mod:`asimov_gaia.settings`, :mod:`asimov_gaia.archive`,
:mod:`asimov_gaia.fetch`) do not need asimov.
"""

import importlib.resources

__version__ = "0.1.0"

__all__ = ["vocabulary"]


def vocabulary():
    """
    This plugin's ledger vocabulary, registered through the
    ``asimov.vocabulary`` entry point.
    """
    return importlib.resources.files(__name__).joinpath("vocabulary.yaml")
