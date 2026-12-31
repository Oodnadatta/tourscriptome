# FRASER annotation viewer

A web page that annotates FRASER aberrant splicing results
(`results_per_junction.tsv`) with OMIM diseases and PanelApp Australia gene
panels, including modes of inheritance.

**Live page:** https://oodnadatta.github.io/tourscriptome/

## Features

- Annotation of each gene with its OMIM diseases, PanelApp Australia panels and
  evidence ratings
- Filtering by sample, gene, disease, deltaPsi and rating
- Direct links to OMIM and PanelApp Australia
- Export of the full annotated table in TSV format, with annotation date and
  reference data versions

## Data processing

Input files are processed locally in the browser and are not uploaded to any
server. Reference data are refreshed monthly by GitHub Actions.

## Repository structure

| Path | Description |
|---|---|
| `site/` | Web page and example dataset (fictitious values) |
| `scripts/build_data.py` | Builds the reference data used by the web page |
| `scripts/annotate_omim.py` | Command-line version, with Excel output |
| `.github/workflows/publish.yml` | Monthly data update and site deployment |

## Command-line usage (optional)

The web page requires no installation. The same annotation is also available as
a standalone Python script, for use in a pipeline or to generate a colour-coded
Excel file. It requires Python 3.9 or later and downloads the reference data
automatically.

```bash
pip install pandas openpyxl
python scripts/annotate_omim.py results_per_junction.tsv
```

The annotated table is written in TSV and Excel formats, next to the input file.

## Data sources

- [Human Phenotype Ontology](https://hpo.jax.org): gene–disease associations,
  OMIM identifiers and modes of inheritance
- [PanelApp Australia](https://panelapp-aus.org): gene panels, evidence ratings
  and modes of inheritance
