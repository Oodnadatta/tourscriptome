"use strict";
/* Annotates a FRASER table in the browser. The file never leaves the computer:
   the only network request is for data/annotations.json, on this same site. */

const RATINGS = ["Green", "Amber", "Red"];
const REQUIRED = ["hgncSymbol", "sampleID", "deltaPsi", "totalCounts", "blacklist"];
const ADDED = ["OMIM_diseases", "OMIM_ID", "OMIM_inheritance", "OMIM_n_diseases",
               "PanelApp_Australia", "PanelApp_Australia_inheritance"];
// Inheritance is written next to each disease or panel list in the two wide columns
const MAIN = ["sampleID", "hgncSymbol", "OMIM_diseases", "PanelApp_Australia", "deltaPsi", "psiValue",
              "counts", "totalCounts", "meanCounts", "padjust", "potentialImpact",
              "seqnames", "start", "end"];
// Traceability columns, written at the end of the table and of the export
const TRACE = ["Annotation_date", "HPO_version", "PanelApp_Australia_date", "Tool_version"];
const MINIMUM_READS = 20;
const DELTA_PSI_LIMIT = 0.5;   // change that gets the darkest colour
const MAXIMUM_ROWS = 2000;     // rows drawn at once, to keep the page fast
const OLD_AFTER_DAYS = 45;

const $ = id => document.getElementById(id);
let reference = null, columns = [], rows = [], sort = { column: null, up: true };
let fileName = "fraser";

/* ---------- reading ---------- */

function parseTable(text) {
  text = text.replace(/^\uFEFF/, "");
  const header = text.split(/\r?\n/, 1)[0];
  const delimiter = ["\t", ";", ","].reduce((best, d) =>
    header.split(d).length > header.split(best).length ? d : best);
  const table = [];
  let row = [], cell = "", quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c !== '"') cell += c;
      else if (text[i + 1] === '"') { cell += '"'; i++; }
      else quoted = false;
    } else if (c === '"' && cell === "") quoted = true;
    else if (c === delimiter) { row.push(cell); cell = ""; }
    else if (c === "\n") { row.push(cell.replace(/\r$/, "")); table.push(row); row = []; cell = ""; }
    else cell += c;
  }
  if (cell !== "" || row.length) { row.push(cell.replace(/\r$/, "")); table.push(row); }
  return table.filter(r => r.length > 1 || r[0] !== "");
}

/* ---------- annotation (same rules as scripts/annotate_omim.py) ---------- */

function splitGenes(cell) {
  const symbols = cell.split(";").map(s => s.trim().replace(/_\d+$/, ""));
  return [...new Set(symbols)].filter(s => s && s !== "NA");
}

const own = (object, key) => Object.hasOwn(object, key) ? object[key] : undefined;

function annotate(row) {
  const genes = splitGenes(row.hgncSymbol), several = genes.length > 1;
  const diseases = [], groups = [];
  for (const gene of genes)
    for (const [name, number, mode] of own(reference.diseases, gene) || [])
      diseases.push({ label: (several ? gene + ": " : "") + name, number, mode });
  for (const rating of RATINGS)
    for (const gene of genes) {
      const entries = (own(reference.panels, gene) || {})[rating];
      if (!entries) continue;
      const unique = i => [...new Set(entries.map(e => e[i]))].sort((a, b) => a < b ? -1 : 1);
      let modes = unique(1);
      if (modes.length > 1) modes = modes.filter(m => m !== "NR");
      groups.push({ rating, label: rating + (several ? ` (${gene})` : "") + ": ",
                    panels: unique(0).join("; "), modes: modes.join("; ") });
    }
  row._genes = genes; row._diseases = diseases; row._groups = groups;
  row.OMIM_diseases = diseases.map(d => d.label).join(" | ");
  row.OMIM_ID = diseases.map(d => d.number).join(" | ");
  row.OMIM_inheritance = diseases.map(d => d.mode).join(" | ");
  row.OMIM_n_diseases = String(diseases.length);
  row.PanelApp_Australia = groups.map(g => g.label + g.panels).join(" | ");
  row.PanelApp_Australia_inheritance = groups.map(g => g.label + g.modes).join(" | ");
}

function loadText(text, name) {
  const table = parseTable(text), header = table[0] || [];
  const missing = REQUIRED.filter(c => !header.includes(c));
  if (missing.length)
    throw new Error("This does not look like a FRASER table. Missing columns: " + missing.join(", "));
  const original = header.filter(c => !ADDED.includes(c) && !TRACE.includes(c));
  const position = original.indexOf("hgncSymbol") + 1;
  columns = [...original.slice(0, position), ...ADDED, ...original.slice(position), ...TRACE];
  const now = new Date();
  const today = [now.getFullYear(), now.getMonth() + 1, now.getDate()]
    .map(n => String(n).padStart(2, "0")).join("-");
  const trace = { Annotation_date: today, HPO_version: reference.hpo_version,
                  PanelApp_Australia_date: reference.panelapp_date || "unavailable",
                  Tool_version: reference.tool_version };
  rows = table.slice(1).map(cells => {
    const row = {};
    header.forEach((c, i) => { row[c] = cells[i] ?? ""; });
    annotate(row);
    return Object.assign(row, trace);
  });
  fileName = name.replace(/\.[^.]*$/, "");
  sort = { column: null, up: true };
  const samples = [...new Set(rows.map(r => r.sampleID))].sort();
  $("sample").replaceChildren(new Option(`All (${samples.length})`, ""),
                              ...samples.map(s => new Option(s, s)));
  $("search").value = "";
  $("delta").value = "0";
  for (const id of ["green", "blacklist"]) $(id).checked = false;
  $("results").hidden = false;
  draw();
}

/* ---------- display ---------- */

function element(tag, text, className) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;   // text only: never HTML
  if (className) e.className = className;
  return e;
}

function link(text, address) {
  const a = element("a", text);
  a.href = address; a.target = "_blank"; a.rel = "noopener noreferrer";
  return a;
}

const isNumber = v => v !== "" && Number.isFinite(Number(v));

function visibleRows() {
  const sample = $("sample").value, words = $("search").value.trim().toLowerCase();
  const delta = Number($("delta").value);
  const kept = rows.filter(r =>
    (!sample || r.sampleID === sample) &&
    (!words || (r.hgncSymbol + " " + r.OMIM_diseases + " " + r.OMIM_ID).toLowerCase().includes(words)) &&
    (!delta || Math.abs(Number(r.deltaPsi)) >= delta) &&
    (!$("green").checked || r._groups.some(g => g.rating === "Green")) &&
    (!$("blacklist").checked || r.blacklist.toUpperCase() !== "TRUE"));
  if (sort.column) {
    const c = sort.column, way = sort.up ? 1 : -1;
    kept.sort((a, b) => {
      const x = a[c], y = b[c];
      const emptyX = x === "" || x === "NA", emptyY = y === "" || y === "NA";
      if (emptyX || emptyY) return emptyX - emptyY;   // empty cells always last
      return way * (isNumber(x) && isNumber(y) ? x - y : x.localeCompare(y));
    });
  }
  return kept;
}

function changeColour(value) {
  const strength = Math.min(Math.abs(value) / DELTA_PSI_LIMIT, 1);
  const target = value < 0 ? [242, 142, 43] : [91, 155, 213];
  return `rgb(${target.map(t => Math.round(255 + (t - 255) * strength)).join(",")})`;
}

function drawCell(row, column) {
  const td = element("td");
  if (column === "hgncSymbol") {
    row.hgncSymbol.split(";").forEach((shown, i) => {
      const gene = splitGenes(shown)[0];
      if (i) td.append("; ");
      td.append(gene && own(reference.panels, gene)
        ? link(shown, "https://panelapp-aus.org/panels/entities/" + encodeURIComponent(gene)) : shown);
    });
  } else if (column === "OMIM_diseases") {
    td.className = "wide";
    for (const d of row._diseases) {
      const line = element("div");
      line.append(link(d.label, "https://omim.org/entry/" + d.number), element("span", " · " + d.mode, "mode"));
      td.append(line);
    }
  } else if (column === "OMIM_inheritance" || column === "OMIM_ID") {
    for (const d of row._diseases) td.append(element("div", column === "OMIM_ID" ? d.number : d.mode));
  } else if (column.startsWith("PanelApp_Australia")) {
    const isMode = column !== "PanelApp_Australia";
    if (!isMode) td.className = "wide";
    for (const g of row._groups) {
      const line = element("div", g.label + (isMode ? g.modes : g.panels), g.rating);
      if (!isMode) line.append(element("span", " · " + g.modes, "mode"));
      td.append(line);
    }
  } else {
    td.textContent = row[column];
    if (isNumber(row[column])) td.className = "number";
    if (column === "deltaPsi" && isNumber(row[column])) {
      const badge = element("span", row[column], "badge");
      badge.style.backgroundColor = changeColour(Number(row[column]));
      td.replaceChildren(badge);
    }
    if (column === "totalCounts" && isNumber(row[column]) && Number(row[column]) < MINIMUM_READS) td.classList.add("low");
  }
  return td;
}

function draw() {
  const shown = $("all").checked ? columns : MAIN.filter(c => columns.includes(c));
  const kept = visibleRows(), headerRow = element("tr");
  for (const c of shown) {
    const th = element("th"), arrow = sort.column === c ? (sort.up ? " ▲" : " ▼") : "";
    const button = element("button", c + arrow);
    button.type = "button";
    button.addEventListener("click", () => {
      sort = { column: c, up: sort.column === c ? !sort.up : true };
      draw();
    });
    if (arrow) th.setAttribute("aria-sort", sort.up ? "ascending" : "descending");
    th.append(button);
    headerRow.append(th);
  }
  document.querySelector("thead").replaceChildren(headerRow);
  document.querySelector("tbody").replaceChildren(...kept.slice(0, MAXIMUM_ROWS).map(r => {
    const tr = element("tr");
    if (r.blacklist.toUpperCase() === "TRUE") tr.className = "blacklisted";
    tr.append(...shown.map(c => drawCell(r, c)));
    return tr;
  }));
  $("count").textContent = `${kept.length} of ${rows.length} rows` +
    (kept.length > MAXIMUM_ROWS ? `. Only the first ${MAXIMUM_ROWS} are displayed. The export contains all rows.` : "");
}

// Always exports every row, in the original order, whatever the filters
function exportTable() {
  const quote = v => /["\t\r\n]/.test(v) ? '"' + v.replaceAll('"', '""') + '"' : v;
  const lines = [columns, ...rows.map(r => columns.map(c => r[c]))];
  const blob = new Blob([lines.map(l => l.map(quote).join("\t")).join("\n") + "\n"],
                        { type: "text/tab-separated-values" });
  const a = element("a");
  a.href = URL.createObjectURL(blob);
  a.download = fileName + "_OMIM.tsv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/* ---------- start ---------- */

function say(text, isError) {
  $("message").textContent = text;
  $("message").className = isError ? "error" : "";
}

async function openSource(getText, name) {
  try {
    say("Reading " + name + "…");
    await ready;
    loadText(await getText(), name);
    say(name + " has been annotated.");
  } catch (error) {
    $("results").hidden = true;
    say(error.message, true);
  }
}

function openFile(file) {
  if (!file) return;
  if (/\.xlsx?$/i.test(file.name)) {
    $("results").hidden = true;
    say("Excel files are not supported. Please choose the .tsv or .csv file.", true);
    return;
  }
  openSource(() => file.text(), file.name);
}

async function getSiteFile(path) {
  const response = await fetch(path, { cache: "no-cache" });
  if (!response.ok) throw new Error(`Site file not found: ${path}`);
  return response;
}

async function loadReference() {
  reference = await (await getSiteFile("data/annotations.json")).json();
  const age = (Date.now() - Date.parse(reference.built)) / 86400000;
  $("versions").textContent = `Reference data updated on ${reference.built}. HPO ${reference.hpo_version}. ` +
    (reference.panelapp_date ? `PanelApp Australia ${reference.panelapp_date}.`
                             : "PanelApp Australia UNAVAILABLE: its columns are empty.") +
    ` Tool version ${reference.tool_version}.` +
    (age > OLD_AFTER_DAYS ? " Warning: the monthly update is no longer working." : "");
  if (age > OLD_AFTER_DAYS || !reference.panelapp_date) $("versions").className = "old";
}

const ready = loadReference();
ready.catch(() => {
  $("versions").textContent = "The reference data could not be loaded.";
  $("versions").className = "old";
});

$("file").addEventListener("change", e => { openFile(e.target.files[0]); e.target.value = ""; });
$("example").addEventListener("click", () =>
  openSource(async () => (await getSiteFile("example_dataset.tsv")).text(), "example_dataset.tsv"));
for (const id of ["sample", "search", "delta", "green", "blacklist", "all"]) $(id).addEventListener("input", draw);
$("export").addEventListener("click", exportTable);
// Accept a drop anywhere: otherwise the browser would open the file itself
addEventListener("dragover", e => { e.preventDefault(); $("drop").classList.add("over"); });
addEventListener("dragleave", () => $("drop").classList.remove("over"));
addEventListener("drop", e => {
  e.preventDefault();
  $("drop").classList.remove("over");
  openFile(e.dataTransfer.files[0]);
});
