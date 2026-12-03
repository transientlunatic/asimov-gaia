import glob
import os

import pytest
import yaml
from asimov.vocabulary import get_vocabulary

EXAMPLES = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "..", "examples", "*.yaml")))


@pytest.fixture(scope="module")
def vocabulary():
    return get_vocabulary(refresh=True)


def test_terms_are_registered(vocabulary):
    assert "gaiadata" in vocabulary.plugins
    assert vocabulary.lookup("gaia.source ids").type == "list"
    assert vocabulary.lookup("gaia.cone.radius").units == "arcsec"
    assert vocabulary.lookup("gaiadata.maximum sources").type == "integer"
    # gaia: is for every Gaia pipeline, gaiadata: only for this one
    assert vocabulary.lookup("gaia.source ids").owner is None
    assert vocabulary.lookup("gaiadata.tables").owner == "gaiadata"
    assert "epoch astrometry" in vocabulary.assets


def test_no_clashes_with_core(vocabulary):
    assert [c for c in vocabulary.conflicts if c[1] == "gaiadata"] == []


@pytest.mark.parametrize("path", EXAMPLES, ids=os.path.basename)
def test_examples(vocabulary, path):
    with open(path) as handle:
        documents = [d for d in yaml.safe_load_all(handle) if d]
    assert documents
    for document in documents:
        findings = vocabulary.check(document, pipeline=document.get("pipeline"))
        assert [f for f in findings if not _core_gap(vocabulary, f)] == [], [
            str(f) for f in findings
        ]


def _core_gap(vocabulary, finding):
    """
    A finding which only an asimov without etive-io/asimov's shared
    ``download`` and its ``command``/``outputs`` terms reports.
    """
    if finding.kind == "foreign" and finding.dotted == "download":
        return vocabulary.lookup("download").owner == "gwdata"
    if finding.kind == "unknown" and finding.dotted in {"command", "outputs"}:
        return vocabulary.lookup(finding.dotted) is None
    return False
