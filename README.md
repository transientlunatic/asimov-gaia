# asimov-gaia

Gaia archive data for [asimov](https://github.com/etive-io/asimov) workflows.

The `gaiadata` pipeline works like `gwdata` does for gravitational-wave data: it
analyses nothing, but adds a step to a workflow which fetches data from the
[Gaia archive](https://gea.esac.esa.int/archive/) and offers it, as assets, to
the analyses which `need` it. Analyses of Gaia data (orbit fits, population
studies, ...) can be built separately, and rely only on those assets.

It was written for Gaia DR4, which is the first release with per-transit
("epoch") astrometry, and works with earlier releases too.

## What it fetches

For a set of sources, chosen by identifier, by a cone, or by an ADQL query:

- their rows of the source table (`gaia_source` by default);
- their rows of any other tables of the release (for example
  `nss_two_body_orbit`, `bh_two_body_orbit`);
- the results of further ADQL queries, run as written;
- per-source products from the archive's data server, such as epoch
  astrometry.

Every file is kept exactly as the archive sent it, in
[ECSV](https://github.com/astropy/astropy-APEs/blob/main/APE6.rst) by default.
ECSV keeps units, descriptions and array columns: the per-CCD values of epoch
astrometry, and DR4's two-dimensional `char` columns, which astropy cannot read
from a VOTable. A `manifest.json` records the settings, every query sent, and
every file written with its SHA-256 checksum. It is written last, and its
presence is how the pipeline knows the fetch is complete.

## Installing

```bash
pip install git+https://github.com/transientlunatic/asimov-gaia
```

The job needs to reach `gea.esac.esa.int` over HTTPS. On a cluster whose
worker nodes cannot, run it with asimov's local scheduler (`[scheduler] type =
local`) or on a node which can.

## Using it

A subject says which sources it is; a `gaiadata` analysis says what to fetch
for it (see [`examples/`](examples)):

```yaml
kind: subject
name: Gaia-BH1
gaia:
  release: DR4
  source ids: [4373465352415301632]
---
kind: analysis
name: get-gaia-data
event: Gaia-BH1
pipeline: gaiadata
download:
  - epoch astrometry
gaiadata:
  tables: [nss_two_body_orbit, bh_two_body_orbit]
```

```bash
asimov apply -f examples/gaia-bh1.yaml
asimov manage build submit
asimov monitor
```

An analysis which `needs: [get-gaia-data]` gets these assets:

| Asset | Contents |
| --- | --- |
| `gaia source` | the source table's rows for the sources |
| `gaia tables` | every table, by name: `source`, `selection` (for `gaia: adql`), each of `gaiadata: tables` and `gaiadata: queries` |
| `epoch astrometry`, ... | one per product in `download`, mapping each source identifier to its file |
| `gaia manifest` | the manifest |

With asimov's built-in command pipeline these are placeholders:
`{inputs.epoch astrometry}` is every source's file,
`{inputs.gaia tables.bh_two_body_orbit}` one table. In Python,
`asimov_gaia.archive.read_table(path)` reads any of them as an astropy table.

### Settings

`gaia:` describes the sources, and is meant to be read by any pipeline which
works on Gaia data. Give exactly one of `source ids`, `cone` and `adql`.

| Key | Meaning |
| --- | --- |
| `gaia: release` | `DR4` (default), `DR3`, `EDR3`, ... |
| `gaia: source ids` | source identifiers or designations |
| `gaia: cone` | `ra`, `dec` (degrees, ICRS) and `radius` (arcseconds) |
| `gaia: adql` | a query whose `source_id` column lists the sources |

Two standard asimov terms are used as other data-fetching pipelines use them:

- `download` lists the per-source products, by the data server's retrieval
  type written in words: `epoch astrometry` is `EPOCH_ASTROMETRY`;
- `data: format` is the format files are fetched in: `ecsv` (the default),
  `votable`, `csv` or `fits`.

`gaiadata:` holds what only this pipeline uses:

| Key | Default | Meaning |
| --- | --- | --- |
| `tables` | none | tables of the release whose rows for the sources are fetched |
| `queries` | none | further ADQL queries, by the name their result is saved as |
| `source table` | `gaia_source` | the table sources are selected from; `all_source_astrometry` includes those without a full solution |
| `columns` | all | columns of the source table |
| `maximum sources` | 10000 | the fetch stops if a selection matches more |
| `batch size` | 100 | sources per request to the data server |
| `tap url`, `data url` | the ESA archive | another archive, or a mirror |

### Without asimov

The `gaiadata` command does the fetching, and reads the file asimov renders
for an analysis. It can be run by hand:

```yaml
# request.yml
release: DR4
adql: SELECT source_id FROM gaiadr4.bh_two_body_orbit WHERE confidence_level = 1
download: [epoch astrometry]
tables: [nss_two_body_orbit]
```

```bash
gaiadata --settings request.yml --output-dir data/ --verbose
```

## The archive, as of DR4

What was found while writing this, in December 2026:

- The DR4 tables are in the `gaiadr4` schema of the TAP service. Queries are
  run as asynchronous jobs, which are not cut off at the synchronous row limit,
  and the selected sources are uploaded (`TAP_UPLOAD`) rather than listed in
  the query.
- Epoch astrometry comes from the data server
  (`/data-server/data?RETRIEVAL_TYPE=EPOCH_ASTROMETRY&RELEASE=Gaia DR4`), one
  file per source; several sources come as a zip file. The DataLink `links`
  endpoint did not answer.
- `EPOCH_PHOTOMETRY` for DR4 fails on the server (HTTP 500), and the other
  retrieval types tried (`XP_SAMPLED`, `RVS`, `MCMC_GSPPHOT`) answered "no
  services found" for DR4. The data server's message is reported as it was
  sent, and the fetch fails rather than carrying on without the product.
- A small request takes a few minutes, most of it waiting in the archive's
  job queue.

## Development

```bash
pip install -e ".[dev]"
pytest                # against a fake archive
pytest -m live        # against the real one (minutes)
```

The tests use real DR4 responses, trimmed, saved in `tests/data`.
