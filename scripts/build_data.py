#!/usr/bin/env python3
"""Build site/data/annotations.json, the reference data used by the web page.

Run by GitHub Actions every month (see .github/workflows/publish.yml).
Only public data is used here: HPO and PanelApp Australia. No patient data.

With --reuse, the data already published on the site are kept, without any new
download, if they are less than 31 days old and were built by the same scripts.

If PanelApp Australia cannot be reached, the PanelApp part of the data already
published on the site is reused. If there is none, the page is published
without PanelApp and says so.
"""
import argparse
import hashlib
import json
import os
import sys
import tempfile
import urllib.request
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import annotate_omim as reference  # noqa: E402

OUTPUT = Path(__file__).parent.parent / "site" / "data" / "annotations.json"
REUSE_DURING_DAYS = 31


def scripts_fingerprint():
    """Identify the current scripts, to know whether data must be rebuilt."""
    scripts = sorted(Path(__file__).parent.glob("*.py"))
    return hashlib.sha256(b"".join(s.read_bytes() for s in scripts)).hexdigest()[:12]


def published_data_url():
    """Return the address of the data on the live site, or None outside GitHub."""
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "").lower()
    repository = os.environ.get("GITHUB_REPOSITORY", "").split("/")[-1].lower()
    if not owner:
        return None
    root = f"https://{owner}.github.io/"
    if repository != f"{owner}.github.io":
        root += f"{repository}/"
    return root + "data/annotations.json"


def load_published_data():
    """Return the data of the live site, or None if unavailable or incomplete."""
    url = published_data_url()
    if not url:
        return None
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            published = json.load(response)
    except (OSError, ValueError):
        return None
    return published if published.get("panelapp_date") else None


def collect_panels(folder):
    """Return ({gene: {rating: [[panel, inheritance], ...]}}, download date)."""
    try:
        reference.download_panelapp(folder / reference.PANELAPP_FILE)
    except reference.DownloadError as error:
        print(f"\nWARNING: {error}")
        published = load_published_data()
        if published:
            print(f"Reusing the PanelApp data of {published['panelapp_date']}")
            return published["panels"], published["panelapp_date"]
        print("Publishing without PanelApp")
        return {}, None
    table, download_date = reference.load_panel_table(folder)
    panels = {gene: {rating: sorted(map(list, entries))
                     for rating, entries in ratings.items()}
              for gene, ratings in sorted(table.items())}
    return panels, download_date


def can_be_reused(data):
    """Tell whether published data are recent and built by the same scripts."""
    if not data or data.get("scripts") != scripts_fingerprint():
        return False
    age = date.today() - date.fromisoformat(data["built"])
    panelapp_age = date.today() - date.fromisoformat(data["panelapp_date"])
    return max(age, panelapp_age).days < REUSE_DURING_DAYS


def build_data():
    """Download all sources and return the data used by the web page."""
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        for file_name in (reference.GENES_FILE, reference.DISEASES_FILE):
            print(f"Downloading {file_name} ...")
            reference.download_hpo_file(folder / file_name)
        gene_table, hpo_version = reference.load_gene_table(folder)
        panels, panelapp_date = collect_panels(folder)

    diseases = {gene: sorted(map(list, entries))
                for gene, entries in sorted(gene_table.items())}
    if len(diseases) < 1000:
        raise SystemExit(f"Only {len(diseases)} genes in HPO: format changed?")

    return {"built": str(date.today()), "scripts": scripts_fingerprint(),
            "hpo_version": hpo_version, "panelapp_date": panelapp_date,
            "diseases": diseases, "panels": panels}


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reuse", action="store_true",
                        help="keep the published data if they are still valid")
    arguments = parser.parse_args()

    data = load_published_data() if arguments.reuse else None
    if can_be_reused(data):
        print(f"Reusing the published data of {data['built']}")
    else:
        data = build_data()
    # Commit of the site, written in each export for traceability
    data["tool_version"] = os.environ.get("GITHUB_SHA", "local")[:7]

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                      encoding="utf-8")
    print(f"{OUTPUT}: {len(data['diseases'])} genes with OMIM diseases, "
          f"{len(data['panels'])} genes in PanelApp Australia")


if __name__ == "__main__":
    main()
