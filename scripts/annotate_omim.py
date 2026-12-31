#!/usr/bin/env python3
"""Add OMIM diseases and PanelApp Australia panels to a FRASER results table.

WHAT IT DOES
    1. Reads the results table (tab, semicolon or comma separated).
    2. Downloads public reference data on the first run, then again when the
       local copy is more than 30 days old (see UPDATE_AFTER_DAYS):
         - genes_to_disease.txt (HPO) : which gene is linked to which disease
         - phenotype.hpoa (HPO)       : disease names and modes of inheritance
         - panelapp_australia.tsv     : genes, panels and ratings, built from
                                        the PanelApp Australia API
       The PanelApp download reads several hundred pages: allow a few minutes.
    3. Looks up each gene of the "hgncSymbol" column in these files.
    4. Inserts six columns right after the gene column (see OUTPUT).
    5. Writes an annotated .tsv file and an .xlsx file.

    Original columns are kept unchanged in the .tsv file. In the .xlsx file,
    numeric columns are stored as numbers so that they can be sorted.
    No row is removed, and no patient data is sent over the Internet.

INSTALLATION
    pip install pandas openpyxl

USAGE
    python annotate_omim.py results_per_junction.tsv

OUTPUT
    <input name>_OMIM.tsv    all rows
    <input name>_OMIM.xlsx   all rows, with filters on every column
                             (use "sampleID" to show one patient), colours
                             (see below) and a second sheet, "Legend"

    Added columns:
      OMIM_diseases     disease names, separated by " | "
      OMIM_ID           OMIM disease numbers, in the same order
      OMIM_inheritance     modes of inheritance, in the same order
                        (AD, AR, XL, XLR, XLD, Mito...; NR = not reported)
      OMIM_n_diseases   number of diseases found
      PanelApp_Australia
                        panels containing the gene, grouped by rating, best
                        rating first: "Green: panel A; panel B | Red: panel C"
                          Green = high evidence, diagnostic grade
                          Amber = moderate evidence
                          Red   = low evidence
      PanelApp_Australia_inheritance
                        modes of inheritance given by these panels, grouped by
                        rating in the same way: "Green: AR | Red: AD"
                          AD, AR, AD/AR, Mito, Other; NR = not reported
                          XLR = X-linked, females affected if biallelic
                          XLD = X-linked, females can be affected if
                                monoallelic
                          "maternally imprinted" or "paternally imprinted" is
                          added when PanelApp says so

    Traceability columns, at the end of the table:
      Annotation_date, HPO_version, PanelApp_Australia_date (download date)

LINKS (.xlsx file only)
    hgncSymbol           gene page on PanelApp Australia, when the gene is there
                         (first gene listed, if the cell holds several)
    OMIM_ID              disease page on OMIM; with several diseases, OMIM
                         search on the gene (Excel allows one link per cell)

COLOURS (.xlsx file only)
    PanelApp text        each part has the colour of its own rating: green,
                         amber or red
    deltaPsi             orange = decrease, blue = increase; the darker, the
                         larger the change
    totalCounts          grey italics when below 20 reads (unreliable)
    whole row            grey text when "blacklist" is TRUE

LIMITATIONS
    - The source is HPO, not the official OMIM file: some disease names or
      modes of inheritance are missing.
    - An empty cell means "nothing found in this source". It does not prove
      that the gene is unrelated to disease.
    - A PanelApp rating applies to one panel: a gene can be Green in one panel
      and Red in another.
    - Genes are matched by exact symbol: outdated symbols are not recognised.
    - The annotation says nothing about whether a splicing or expression
      event is pathogenic.
    - If an update fails (no Internet connection, for example), the previous
      copy is used and a warning gives its date.
    - To force an update, delete the "ref_omim" folder.
"""
import argparse
import csv
import json
import re
import shutil
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date
from pathlib import Path

import pandas as pd

HPO_URL = ("https://github.com/obophenotype/human-phenotype-ontology/"
           "releases/latest/download/")
GENES_FILE = "genes_to_disease.txt"
DISEASES_FILE = "phenotype.hpoa"

PANELAPP_URL = "https://panelapp-aus.org/api/v1/genes/?format=json"
PANELAPP_FILE = "panelapp_australia.tsv"
# PanelApp confidence level -> rating, from best to worst
PANELAPP_HEADER = ["gene_symbol", "confidence_level", "panel_name",
                   "mode_of_inheritance"]
PANELAPP_RATINGS = {"3": "Green", "2": "Amber", "1": "Red"}

# Reference files older than this are downloaded again
UPDATE_AFTER_DAYS = 30

# HPO terms describing inheritance -> short label written in the output
INHERITANCE_LABELS = {
    "HP:0000006": "AD", "HP:0000007": "AR", "HP:0001417": "XL",
    "HP:0001419": "XLR", "HP:0001423": "XLD", "HP:0001427": "Mito",
    "HP:0001450": "YL", "HP:0010984": "Digenic", "HP:0001426": "Multifactorial",
    "HP:0003745": "Sporadic", "HP:0001442": "Somatic mosaicism",
}

# Text written in the output files (edit here to change the wording)
OMIM_COLUMNS = ["OMIM_diseases", "OMIM_ID", "OMIM_inheritance", "OMIM_n_diseases"]
PANELAPP_COLUMN = "PanelApp_Australia"
PANELAPP_MODE_COLUMN = "PanelApp_Australia_inheritance"
ADDED_COLUMNS = OMIM_COLUMNS + [PANELAPP_COLUMN, PANELAPP_MODE_COLUMN]
TRACE_COLUMNS = ["Annotation_date", "HPO_version", "PanelApp_Australia_date"]
MISSING_NAME = "name missing in HPO, see omim.org"
SUSCEPTIBILITY_TAG = " [susceptibility]"
NOT_REPORTED = "NR"
SHEET_NAME = "Results"
LEGEND_SHEET_NAME = "Legend"

# Excel appearance (hexadecimal colours)
RATING_COLOURS = {"Green": "1E7B34", "Amber": "B36B00", "Red": "C00000"}
DECREASE_COLOUR, NEUTRAL_COLOUR, INCREASE_COLOUR = "F28E2B", "FFFFFF", "5B9BD5"
HEADER_COLOUR = "D9D9D9"
LINK_COLOUR = "0563C1"
FADED_TEXT_COLOUR = "808080"
BASE_FONT = {"name": "Calibri", "size": 11}
DELTA_PSI_LIMIT = 0.5  # change that gets the darkest colour
MINIMUM_READS = 20
PANELAPP_GENE_PAGE = "https://panelapp-aus.org/panels/entities/"
OMIM_DISEASE_PAGE = "https://omim.org/entry/"
OMIM_SEARCH_PAGE = "https://omim.org/search?index=entry&search="
MAXIMUM_LINES = 5  # tallest row; longer texts are still complete in the cell

SAMPLE_COLUMN = "sampleID"
DELTA_PSI_COLUMN = "deltaPsi"
READS_COLUMN = "totalCounts"
BLACKLIST_COLUMN = "blacklist"
FRASER_COLUMNS = [SAMPLE_COLUMN, DELTA_PSI_COLUMN, READS_COLUMN, BLACKLIST_COLUMN]
SEPARATOR = " | "


class DownloadError(Exception):
    """A reference file could not be downloaded."""


def update_reference(target, download):
    """Run download(target) if the local file is missing or too old.

    If the download fails, an existing copy is kept and used.
    """
    if target.exists():
        age_in_days = (time.time() - target.stat().st_mtime) / 86400
        if age_in_days <= UPDATE_AFTER_DAYS:
            return
    print(f"Downloading {target.name} ...")
    try:
        download(target)
    except DownloadError as error:
        if not target.exists():
            raise SystemExit(f"{error}\nCheck the Internet connection or proxy, "
                             "then retry.")
        copy_date = date.fromtimestamp(target.stat().st_mtime)
        print(f"WARNING: update of {target.name} failed, "
              f"using the copy of {copy_date}.\n  {error}")


def download_hpo_file(target):
    """Download one HPO file."""
    # A temporary name avoids keeping a truncated file if this fails
    partial = target.with_suffix(".part")
    try:
        with (urllib.request.urlopen(HPO_URL + target.name, timeout=60) as response,
              open(partial, "wb") as local_file):
            shutil.copyfileobj(response, local_file)
    except OSError as error:
        raise DownloadError(f"Cannot read {HPO_URL + target.name}: {error}")
    partial.replace(target)


def update_all_references(reference_folder):
    """Download the reference files that are missing or too old."""
    reference_folder.mkdir(parents=True, exist_ok=True)
    for file_name in (GENES_FILE, DISEASES_FILE):
        update_reference(reference_folder / file_name, download_hpo_file)
    panelapp_file = reference_folder / PANELAPP_FILE
    if panelapp_file.exists() and not has_expected_columns(panelapp_file):
        panelapp_file.unlink()  # written by an older version of this script
    update_reference(panelapp_file, download_panelapp)


def fetch_json(url, attempts=4):
    """Read one page of an API, retrying after temporary network errors."""
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "annotate_omim.py"})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except (OSError, ValueError) as error:
            if attempt == attempts:
                raise DownloadError(f"Cannot read {url}: {error}")
            time.sleep(2 ** attempt)


def has_expected_columns(path):
    """Tell whether the local PanelApp file has the columns needed here."""
    with open(path, encoding="utf-8") as panels_file:
        panels_file.readline()  # download date
        return panels_file.readline().rstrip("\r\n").split("\t") == PANELAPP_HEADER


def download_panelapp(target):
    """Save all PanelApp Australia gene-panel pairs to a local file.

    The whole database is downloaded, rather than only the genes of interest,
    so that no gene list is sent to the server.
    """
    print("  PanelApp Australia has several hundred pages: allow a few minutes.")
    entries, expected, url = [], None, PANELAPP_URL
    while url:
        page = fetch_json(url)
        expected = page["count"]
        for entry in page["results"]:
            entries.append([entry["entity_name"], str(entry["confidence_level"]),
                            " ".join(entry["panel"]["name"].split()),
                            " ".join((entry["mode_of_inheritance"] or "").split())])
        print(f"\r  {len(entries)} / {expected}", end="", flush=True)
        url = page["next"]
        time.sleep(0.1)  # be gentle with the public server
    print()
    if len(entries) != expected:
        raise DownloadError(f"Incomplete PanelApp download: {len(entries)} entries "
                            f"instead of {expected}.")
    partial = target.with_suffix(".part")
    with open(partial, "w", encoding="utf-8", newline="") as panels_file:
        panels_file.write(f"#downloaded: {date.today()}\n")
        writer = csv.writer(panels_file, delimiter="\t")
        writer.writerow(PANELAPP_HEADER)
        writer.writerows(entries)
    partial.replace(target)


def shorten_inheritance(text):
    """Turn a PanelApp mode of inheritance into a short label, such as "AR".

    Wording that is not recognised is kept as is, rather than guessed.
    """
    lowered = text.lower()
    if not text or lowered.startswith("unknown"):
        return NOT_REPORTED
    if lowered.startswith("both"):
        label = "AD/AR"
    elif lowered.startswith("biallelic"):
        label = "AR"
    elif lowered.startswith("monoallelic"):
        label = "AD"
    elif lowered.startswith("x-linked") and "monoallelic mutations in females" in lowered:
        label = "XLD"
    elif lowered.startswith("x-linked") and "biallelic mutations in females" in lowered:
        label = "XLR"
    elif lowered.startswith("mitochondrial"):
        label = "Mito"
    elif lowered.startswith("other"):
        label = "Other"
    else:
        return text
    for imprinting in ("maternally imprinted", "paternally imprinted"):
        if imprinting in lowered:
            label += f" {imprinting}"
    return label


def load_panel_table(reference_folder):
    """Build {gene symbol: {rating: {(panel name, inheritance), ...}}}.

    Also returns the download date.
    """
    panel_table = defaultdict(lambda: defaultdict(set))
    with open(reference_folder / PANELAPP_FILE, encoding="utf-8") as panels_file:
        download_date = panels_file.readline().split(":", 1)[1].strip()
        for entry in csv.DictReader(panels_file, delimiter="\t"):
            rating = PANELAPP_RATINGS.get(entry["confidence_level"])
            if rating:  # level 0 means that the gene is not rated
                panel_table[entry["gene_symbol"]][rating].add(
                    (entry["panel_name"], shorten_inheritance(entry["mode_of_inheritance"])))
    return panel_table, download_date


def load_disease_details(path):
    """Read disease names and inheritance from phenotype.hpoa.

    Returns (names, inheritance, version); the first two are dictionaries
    keyed by disease identifier, such as "OMIM:613805".
    """
    names, inheritance, version = {}, defaultdict(set), "unknown"
    with open(path, encoding="utf-8") as diseases_file:
        for line in diseases_file:
            if line.startswith("#version"):
                version = line.split(":", 1)[1].strip()
            if not line.startswith("OMIM:"):
                continue
            fields = line.rstrip("\n").split("\t")
            disease_id, disease_name, qualifier, hpo_term = fields[:4]
            aspect = fields[10]  # "I" marks an inheritance term
            names[disease_id] = disease_name
            if aspect == "I" and qualifier != "NOT" and hpo_term in INHERITANCE_LABELS:
                inheritance[disease_id].add(INHERITANCE_LABELS[hpo_term])
    return names, inheritance, version


def load_gene_table(reference_folder):
    """Build {gene symbol: {(disease name, OMIM number, inheritance), ...}}."""
    names, inheritance, version = load_disease_details(reference_folder / DISEASES_FILE)
    gene_table = defaultdict(set)
    with open(reference_folder / GENES_FILE, encoding="utf-8") as genes_file:
        for link in csv.DictReader(genes_file, delimiter="\t"):
            disease_id = link["disease_id"]
            if not disease_id.startswith("OMIM:"):  # skip Orphanet entries
                continue
            name = names.get(disease_id, MISSING_NAME)
            if link["association_type"] == "POLYGENIC":
                name += SUSCEPTIBILITY_TAG
            modes = "/".join(sorted(inheritance[disease_id])) or NOT_REPORTED
            omim_number = disease_id.removeprefix("OMIM:")
            gene_table[link["gene_symbol"]].add((name, omim_number, modes))
    return gene_table, version


def split_genes(gene_cell):
    """List the gene symbols of one cell, which may look like "GENE1;GENE2".

    Suffixes such as "_2", which the pipeline adds to duplicated symbols, are
    removed.
    """
    symbols = [re.sub(r"_\d+$", "", symbol.strip()) for symbol in gene_cell.split(";")]
    # dict.fromkeys removes duplicates while keeping the order
    return [s for s in dict.fromkeys(symbols) if s and s != "NA"]


def find_diseases(symbols, gene_table):
    """Return the four OMIM values for the genes of one cell.

    With several genes, each disease name is prefixed with its gene.
    """
    names, numbers, modes = [], [], []
    for symbol in symbols:
        prefix = f"{symbol}: " if len(symbols) > 1 else ""
        for name, number, mode in sorted(gene_table.get(symbol, ())):
            names.append(prefix + name)
            numbers.append(number)
            modes.append(mode)
    return [SEPARATOR.join(names), SEPARATOR.join(numbers),
            SEPARATOR.join(modes), str(len(names))]


def find_panels(symbols, panel_table):
    """Return the two PanelApp Australia values for the genes of one cell."""
    panel_groups, mode_groups = [], []
    for rating in PANELAPP_RATINGS.values():
        for symbol in symbols:
            entries = panel_table.get(symbol, {}).get(rating)
            if not entries:
                continue
            panels = sorted({panel for panel, mode in entries})
            modes = sorted({mode for panel, mode in entries})
            if len(modes) > 1 and NOT_REPORTED in modes:
                modes.remove(NOT_REPORTED)  # another panel gives the answer
            label = f"{rating} ({symbol}): " if len(symbols) > 1 else f"{rating}: "
            panel_groups.append(label + "; ".join(panels))
            mode_groups.append(label + "; ".join(modes))
    return [SEPARATOR.join(panel_groups), SEPARATOR.join(mode_groups)]


def read_results(path):
    """Read the results table as text, so that no original value is altered."""
    with open(path, encoding="utf-8-sig") as results_file:
        header = results_file.readline()
    delimiter = max("\t;,", key=header.count)
    return pd.read_csv(path, sep=delimiter, dtype=str, keep_default_na=False,
                       encoding="utf-8-sig")


def add_annotation(results, gene_column, gene_table, panel_table):
    """Insert the OMIM and PanelApp columns right after the gene column."""
    rows = []
    for cell in results[gene_column]:
        symbols = split_genes(cell)
        rows.append(find_diseases(symbols, gene_table)
                    + find_panels(symbols, panel_table))
    annotation = pd.DataFrame(rows, columns=ADDED_COLUMNS, index=results.index)
    # Drop columns left by a previous run, so the script can be run again
    results = results.drop(columns=[c for c in ADDED_COLUMNS + TRACE_COLUMNS
                                    if c in results.columns])
    position = results.columns.get_loc(gene_column) + 1
    return pd.concat([results.iloc[:, :position], annotation,
                      results.iloc[:, position:]], axis=1)


def convert_numeric_columns(table):
    """Turn fully numeric columns into numbers, so that Excel can sort them."""
    table = table.copy()
    for column in table.columns:
        if column == "OMIM_ID":
            continue
        is_missing = table[column].isin(["NA", ""])
        numbers = pd.to_numeric(table[column].mask(is_missing), errors="coerce")
        if numbers.notna().any() and numbers.notna().sum() == (~is_missing).sum():
            table[column] = numbers
    return table


def solid_fill(colour):
    """Return an Excel background of the given colour."""
    from openpyxl.styles import PatternFill
    return PatternFill("solid", start_color=colour, end_color=colour)


def colour_ratings(text):
    """Return a PanelApp text whose parts have the colour of their rating."""
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont

    parts = []
    for group in text.split(SEPARATOR):
        rating = re.match(r"\w+", group)[0]  # "Green (GENE1): ..." -> "Green"
        font = InlineFont(rFont=BASE_FONT["name"], sz=BASE_FONT["size"],
                          color=RATING_COLOURS[rating])
        parts += [SEPARATOR, TextBlock(font, group)] if parts else [TextBlock(font, group)]
    return CellRichText(*parts)


def add_links(sheet, table, gene_column):
    """Make gene symbols and OMIM numbers clickable."""
    from openpyxl.styles import Font

    link_font = Font(**BASE_FONT, color=LINK_COLOUR, underline="single")
    positions = {column: number for number, column in enumerate(table.columns, 1)}
    for row, record in enumerate(table.to_dict("records"), 2):
        symbols = split_genes(record[gene_column])
        links = {}
        if record[PANELAPP_COLUMN]:
            # With several genes, the text names them: "Green (GENE1): ..."
            named = re.match(r"\w+ \((.+?)\): ", record[PANELAPP_COLUMN])
            symbol = named[1] if named and len(symbols) > 1 else symbols[0]
            links[gene_column] = PANELAPP_GENE_PAGE + urllib.parse.quote(symbol)
        numbers = record["OMIM_ID"].split(SEPARATOR) if record["OMIM_ID"] else []
        if len(numbers) == 1:
            links["OMIM_ID"] = OMIM_DISEASE_PAGE + numbers[0]
        elif numbers:
            named = record["OMIM_diseases"].split(": ")[0]
            symbol = named if len(symbols) > 1 else symbols[0]
            links["OMIM_ID"] = OMIM_SEARCH_PAGE + urllib.parse.quote(symbol)
        for column, address in links.items():
            cell = sheet.cell(row, positions[column])
            cell.hyperlink = address
            cell.font = link_font


def colour_cells(sheet, table):
    """Colour the rows of the main sheet (see COLOURS in the documentation)."""
    from openpyxl.formatting.rule import ColorScaleRule
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    faded = Font(**BASE_FONT, color=FADED_TEXT_COLOUR)
    faded_italic = Font(**BASE_FONT, color=FADED_TEXT_COLOUR, italic=True)
    positions = {column: number for number, column in enumerate(table.columns, 1)}

    for row, record in enumerate(table.to_dict("records"), 2):
        if str(record[BLACKLIST_COLUMN]).upper() == "TRUE":
            for number in positions.values():
                sheet.cell(row, number).font = faded
        reads = pd.to_numeric(record[READS_COLUMN], errors="coerce")
        if pd.notna(reads) and reads < MINIMUM_READS:
            sheet.cell(row, positions[READS_COLUMN]).font = faded_italic
        if record[PANELAPP_COLUMN]:
            for column in (PANELAPP_COLUMN, PANELAPP_MODE_COLUMN):
                sheet.cell(row, positions[column]).value = colour_ratings(record[column])

    if len(table):
        letter = get_column_letter(positions[DELTA_PSI_COLUMN])
        sheet.conditional_formatting.add(
            f"{letter}2:{letter}{len(table) + 1}",
            ColorScaleRule(start_type="num", start_value=-DELTA_PSI_LIMIT,
                           start_color=DECREASE_COLOUR,
                           mid_type="num", mid_value=0, mid_color=NEUTRAL_COLOUR,
                           end_type="num", end_value=DELTA_PSI_LIMIT,
                           end_color=INCREASE_COLOUR))


def add_legend(workbook):
    """Add a sheet explaining the colours."""
    from openpyxl.styles import Alignment, Font

    legend = [
        ("PanelApp: green text", None,
         "High evidence in these panels."),
        ("PanelApp: amber text", None,
         "Moderate evidence in these panels."),
        ("PanelApp: red text", None, "Low evidence in these panels."),
        ("PanelApp: empty", None,
         "Gene not found or not rated in PanelApp Australia."),
        ("deltaPsi: orange background", DECREASE_COLOUR,
         "Junction used less than expected. The darker, the larger the change."),
        ("deltaPsi: blue background", INCREASE_COLOUR,
         "Junction used more than expected. The darker, the larger the change."),
        ("totalCounts in grey italics", None,
         f"Fewer than {MINIMUM_READS} reads: low reliability."),
        ("Grey row", None, "blacklist = TRUE: low-reliability region."),
        ("Link on hgncSymbol", None, "Gene page in PanelApp Australia."),
        ("Link on OMIM_ID", None,
         "OMIM disease page, or gene search when there are several diseases."),
    ]
    sheet = workbook.create_sheet(LEGEND_SHEET_NAME)
    sheet.append(["Item", "Meaning"])
    for cell in sheet[1]:
        cell.font = Font(**BASE_FONT, bold=True)
    for row, (name, colour, meaning) in enumerate(legend, 2):
        sheet.append([name, meaning])
        sheet.cell(row, 1).alignment = Alignment(vertical="top")
        sheet.cell(row, 2).alignment = Alignment(wrap_text=True, vertical="top")
        if colour:
            sheet.cell(row, 1).fill = solid_fill(colour)
    for row, rating in enumerate(RATING_COLOURS, 2):
        sheet.cell(row, 1).font = Font(**BASE_FONT, color=RATING_COLOURS[rating])
    sheet["A8"].font = Font(**BASE_FONT, color=FADED_TEXT_COLOUR, italic=True)
    sheet["A9"].font = Font(**BASE_FONT, color=FADED_TEXT_COLOUR)
    for address in ("A10", "A11"):
        sheet[address].font = Font(**BASE_FONT, color=LINK_COLOUR, underline="single")
    sheet.column_dimensions["A"].width = 34
    sheet.column_dimensions["B"].width = 80


def write_excel(table, path, gene_column):
    """Write the table to an Excel file with filters, colours, links and a legend."""
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    widths = {"OMIM_diseases": 60, "OMIM_ID": 22, "OMIM_inheritance": 22,
              PANELAPP_COLUMN: 60, PANELAPP_MODE_COLUMN: 30, SAMPLE_COLUMN: 28,
              "potentialImpact": 30, "hgncSymbol": 22, "OMIM_n_diseases": 19}
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        convert_numeric_columns(table).to_excel(writer, sheet_name=SHEET_NAME,
                                                index=False)
        sheet = writer.sheets[SHEET_NAME]
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for number, column in enumerate(table.columns, 1):
            header = sheet.cell(1, number)
            header.font = Font(**BASE_FONT, bold=True)
            header.fill = solid_fill(HEADER_COLOUR)
            sheet.column_dimensions[get_column_letter(number)].width = (
                widths.get(column, 14))
            for row in range(2, sheet.max_row + 1):
                sheet.cell(row, number).alignment = Alignment(
                    wrap_text=column in ADDED_COLUMNS, vertical="top")
        for row, record in enumerate(table.to_dict("records"), 2):
            lines = max(len(record[column]) // (widths.get(column, 14) - 5) + 1
                        for column in ADDED_COLUMNS)
            sheet.row_dimensions[row].height = 15 * min(lines, MAXIMUM_LINES)
        colour_cells(sheet, table)
        add_links(sheet, table, gene_column)
        add_legend(writer.book)


def parse_arguments():
    """Define and read the command-line options."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", type=Path, help="FRASER table (results_per_junction)")
    parser.add_argument("--column", default="hgncSymbol",
                        help="column holding gene symbols (default: %(default)s)")
    parser.add_argument("--output", metavar="NAME",
                        help="output name without extension (default: <input>_OMIM)")
    parser.add_argument("--references", type=Path, default=Path("ref_omim"),
                        help="folder for the reference files (default: %(default)s)")
    return parser.parse_args()


def main():
    arguments = parse_arguments()

    results = read_results(arguments.results)
    missing = [column for column in [arguments.column, *FRASER_COLUMNS]
               if column not in results.columns]
    if missing:
        raise SystemExit(f"This does not look like a FRASER table: "
                         f"missing columns {missing}")

    update_all_references(arguments.references)
    gene_table, version = load_gene_table(arguments.references)
    panel_table, panelapp_date = load_panel_table(arguments.references)
    annotated = add_annotation(results, arguments.column, gene_table, panel_table)
    for column, value in zip(TRACE_COLUMNS, (str(date.today()), version, panelapp_date)):
        annotated[column] = value

    output = arguments.output or arguments.results.with_name(
        arguments.results.stem + "_OMIM")
    annotated.to_csv(f"{output}.tsv", sep="\t", index=False)
    write_excel(annotated, f"{output}.xlsx", arguments.column)

    annotated_rows = (annotated["OMIM_n_diseases"] != "0").sum()
    panel_rows = (annotated[PANELAPP_COLUMN] != "").sum()
    print(f"Sources: HPO version {version}; "
          f"PanelApp Australia downloaded on {panelapp_date}")
    print(f"{len(annotated)} rows, {annotated_rows} with at least one OMIM disease, "
          f"{panel_rows} in at least one PanelApp Australia panel")
    print(f"Written: {output}.tsv and {output}.xlsx")


if __name__ == "__main__":
    main()
