<%doc>
  The HTML overview of the nightly clear-signing tests: every registry case by provider
  and contract, with its result on every model. Rendered by `nightly.py summarize --html`.
  The page is static: the data is embedded as JSON and rendered by the script below.
  Texts of the registry are only ever inserted as text (textContent), never as HTML.
</%doc>\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Clear-signing registry tests</title>
<%text>
<style>
:root {
  color-scheme: light;
  --surface: #ffffff;
  --surface-2: #f5f6f8;
  --border: #e1e4e8;
  --text: #191919;
  --text-2: #666666;
  --link: #1b64be;
  --hover: #eef3fb;
  --clear_signed: #0aac23;
  --text_not_found: #257de0;
  --blind_no_format: #8a94a0;
  --blind: #f2a600;
  --error: #dc3c3d;
  --not_run: #6a4ce2;
  --skipped: #d3d7dc;
}
@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --surface: #191919;
    --surface-2: #232323;
    --border: #383838;
    --text: #efefef;
    --text-2: #9c9c9c;
    --link: #6aabf1;
    --hover: #24303f;
    --text_not_found: #338ced;
    --blind: #d28e05;
    --not_run: #9887ef;
    --skipped: #4a4e54;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font: 14px/1.45 Inter, -apple-system, "Segoe UI", Helvetica, Arial, sans-serif;
  color: var(--text);
  background: var(--surface);
}
a { color: var(--link); text-decoration: none; }
a:hover { text-decoration: underline; }
code { font: 12px/1.4 ui-monospace, SFMono-Regular, Menlo, monospace; }
main { max-width: 1200px; margin: 0 auto; padding: 24px; }
h1 { font-size: 22px; margin: 0 0 4px; }
h2 { font-size: 16px; margin: 28px 0 8px; }
.meta { color: var(--text-2); margin-bottom: 16px; }
.meta span + span::before { content: " · "; }

table.models { border-collapse: collapse; width: 100%; }
table.models th, table.models td {
  padding: 6px 10px; border-bottom: 1px solid var(--border); text-align: left;
  vertical-align: middle;
}
table.models th { color: var(--text-2); font-weight: 500; font-size: 12px; }
table.models td.num { text-align: right; font-variant-numeric: tabular-nums; }
table.models td.bar-cell { width: 34%; }

.bar {
  display: flex; gap: 2px; height: 10px; width: 100%; min-width: 80px;
  border-radius: 4px; overflow: hidden; background: var(--surface-2);
}
.bar > span { display: block; height: 100%; min-width: 2px; }

.controls {
  position: sticky; top: 0; z-index: 2; background: var(--surface);
  padding: 10px 0; border-bottom: 1px solid var(--border);
  display: flex; flex-wrap: wrap; gap: 8px 14px; align-items: center;
}
.controls input[type=search] {
  flex: 1 1 260px; padding: 6px 10px; border: 1px solid var(--border);
  border-radius: 6px; background: var(--surface); color: var(--text); font: inherit;
}
.controls select, .controls button {
  padding: 5px 8px; border: 1px solid var(--border); border-radius: 6px;
  background: var(--surface); color: var(--text); font: inherit; cursor: pointer;
}
.controls label { white-space: nowrap; cursor: pointer; }
.legend { display: flex; flex-wrap: wrap; gap: 6px; width: 100%; }
.legend button {
  display: inline-flex; align-items: center; gap: 6px; padding: 3px 9px;
  border: 1px solid var(--border); border-radius: 999px; background: var(--surface);
  color: var(--text); font: inherit; font-size: 13px; cursor: pointer;
}
.legend button.off { opacity: 0.4; text-decoration: line-through; }
.legend .n { color: var(--text-2); font-variant-numeric: tabular-nums; }
.swatch {
  display: inline-block; width: 10px; height: 10px; border-radius: 3px; flex: none;
}

#tree { margin-top: 8px; }
.row {
  display: grid; grid-template-columns: 18px minmax(0, 1fr) 70px 220px 110px;
  gap: 10px; align-items: center; padding: 5px 6px; border-radius: 6px;
  cursor: pointer; user-select: none;
}
.row:hover { background: var(--hover); }
.row .caret { color: var(--text-2); font-size: 11px; text-align: center; }
.row .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.row.level-0 .name { font-weight: 600; }
.row .count, .row .pct {
  color: var(--text-2); text-align: right; font-variant-numeric: tabular-nums;
  font-size: 13px;
}
.children { margin-left: 20px; border-left: 1px solid var(--border); padding-left: 4px; }

.case {
  display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 10px;
  align-items: center; padding: 4px 6px; border-radius: 6px; cursor: pointer;
}
.case:hover { background: var(--hover); }
.chips { display: inline-flex; gap: 3px; }
.chip { width: 14px; height: 14px; border-radius: 4px; }
.case .desc { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.case .tags { display: inline-flex; gap: 6px; align-items: center; }
.status-label {
  display: inline-flex; align-items: center; gap: 5px; color: var(--text-2);
  font-size: 12px; white-space: nowrap;
}
.badge {
  font-size: 11px; padding: 1px 7px; border-radius: 999px; white-space: nowrap;
  border: 1px solid var(--border); color: var(--text-2);
}
.details {
  margin: 2px 0 10px 30px; padding: 10px 14px; background: var(--surface-2);
  border-radius: 8px; cursor: auto;
}
.details dl {
  display: grid; grid-template-columns: max-content minmax(0, 1fr);
  gap: 3px 14px; margin: 0 0 10px;
}
.details dt { color: var(--text-2); }
.details dd { margin: 0; overflow-wrap: anywhere; }
.details table { border-collapse: collapse; width: 100%; }
.details th, .details td {
  text-align: left; padding: 4px 8px; border-top: 1px solid var(--border);
  vertical-align: top;
}
.details th { color: var(--text-2); font-weight: 500; font-size: 12px; }
.details ul { margin: 0; padding-left: 18px; }
.empty { color: var(--text-2); padding: 20px 6px; }
.note { color: var(--text-2); font-size: 13px; }
</style>
</%text>
</head>
<body>
<main>
  <h1>Clear-signing registry tests</h1>
  <div class="meta" id="meta"></div>
  <table class="models" id="models"></table>
  <p class="note">
    A case is counted once: in "All models", with its worst result on any model.
    Clear-signed cases whose expected registry texts were not all found on screen are
    still clear-signed: the firmware formats some values differently.
    Blind-signed, no format: the dev definitions have no display format for the
    contract and function. Click a case for its screens on each model.
  </p>

  <h2>Cases by provider and contract</h2>
  <div class="controls">
    <input type="search" id="query" placeholder="Filter by provider, contract, case, test id or address">
    <label>Result on
      <select id="model"></select>
    </label>
    <select id="sort">
      <option value="name">Sort by name</option>
      <option value="worst">Least clear-signed first</option>
    </select>
    <label><input type="checkbox" id="changed"> Changed screens only</label>
    <label><input type="checkbox" id="disagree"> Models differ only</label>
    <button id="expand">Expand all</button>
    <button id="collapse">Collapse all</button>
    <div class="legend" id="legend"></div>
  </div>
  <div id="tree"></div>
</main>
<script id="data" type="application/json">${data_json}</script>
<%text>
<script>
"use strict";
const DATA = JSON.parse(document.getElementById("data").textContent);
const MODELS = DATA.models.map((m) => m.model);

// In the order of the bars: from clear-signed to not tested at all.
const STATUSES = [
  ["clear_signed", "Clear-signed"],
  ["text_not_found", "Clear-signed, text not found"],
  ["blind_no_format", "Blind-signed, no format"],
  ["blind", "Blind-signed"],
  ["error", "Error"],
  ["not_run", "Not run"],
  ["skipped", "Skipped"],
];
const LABEL = Object.fromEntries(STATUSES);
// The result of a case on all models is its worst one, first in this list.
const WORST = ["error", "not_run", "blind", "blind_no_format", "text_not_found", "clear_signed"];
const UI_LABEL = { unchanged: "screens unchanged", changed: "screens changed", new: "new screens" };
// The directory of a test's page in the UI report, see tests/ui_tests/reporting.
const UI_DIR = { unchanged: "passed", changed: "failed", new: "new" };

function screensUrl(c, model) {
  const ui = (c.models[model] || {}).ui;
  if (!ui) return null;
  const page = model + "_" + DATA.lang + "-" + DATA.ui_group + "-" + c.ui_name + ".html";
  return DATA.ui_report_url + UI_DIR[ui] + "/" + encodeURIComponent(page);
}

const state = {
  query: "",
  model: "",
  sort: "name",
  changedOnly: false,
  disagreeOnly: false,
  enabled: new Set(STATUSES.map((s) => s[0])),
  expanded: new Set(),
  open: new Set(),
};

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "style") node.style.cssText = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function color(status) {
  return "var(--" + status + ")";
}

function swatch(status, cls) {
  return el("span", { class: cls || "swatch", style: "background:" + color(status) });
}

function link(href, text) {
  return href ? el("a", { href: href, target: "_blank", rel: "noopener" }, text) : text;
}

// --- results ---------------------------------------------------------------------

function modelStatus(c, model) {
  if (c.skip) return "skipped";
  return (c.models[model] || {}).status || "not_run";
}

function caseStatus(c, model) {
  if (c.skip) return "skipped";
  if (model) return modelStatus(c, model);
  let worst = "clear_signed";
  for (const m of MODELS) {
    const s = modelStatus(c, m);
    if (WORST.indexOf(s) < WORST.indexOf(worst)) worst = s;
  }
  return worst;
}

function modelsDiffer(c) {
  return !c.skip && new Set(MODELS.map((m) => modelStatus(c, m))).size > 1;
}

function changedModels(c) {
  return MODELS.filter((m) => ["changed", "new"].includes((c.models[m] || {}).ui));
}

function countStatuses(cases, model) {
  const counts = Object.fromEntries(STATUSES.map((s) => [s[0], 0]));
  for (const c of cases) counts[caseStatus(c, model)] += 1;
  return counts;
}

function clearShare(counts) {
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  if (!total) return 0;
  return (counts.clear_signed + counts.text_not_found) / total;
}

function percent(share) {
  return (share * 100).toFixed(share > 0 && share < 0.01 ? 1 : 0) + "%";
}

function bar(counts) {
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  const node = el("div", { class: "bar", role: "img" });
  const parts = [];
  for (const [status, label] of STATUSES) {
    const n = counts[status];
    if (!n) continue;
    parts.push(label + ": " + n);
    node.append(el("span", {
      style: "flex:" + n + " 0 0;background:" + color(status),
      title: label + ": " + n + " of " + total,
    }));
  }
  node.setAttribute("aria-label", parts.join(", "));
  return node;
}

// --- header ----------------------------------------------------------------------

function short(sha) {
  return sha ? sha.slice(0, 10) : "?";
}

function renderMeta() {
  const i = DATA.inputs;
  const meta = document.getElementById("meta");
  const defs = el("span", {}, "Definitions: ",
    i.definitions_ref ? i.definitions_ref + " @ " : "",
    link("https://github.com/trezor/definitions/commit/" + i.definitions_sha, short(i.definitions_sha)));
  if (i.deploy_run_url) defs.append(", ", link(i.deploy_run_url, "deployed " + i.deployed_at));
  meta.append(
    defs,
    el("span", {}, "Registry: ",
      link("https://github.com/" + i.registry_repo + "/tree/" + i.registry_sha, short(i.registry_sha))),
    el("span", {}, link(DATA.run_url, "Workflow run " + DATA.run_id)),
    el("span", {}, DATA.generated),
  );
  document.title = "Clear-signing registry tests, run " + DATA.run_id;
}

function renderModels() {
  const table = document.getElementById("models");
  const head = el("tr", {}, el("th", {}, "Model"), el("th", {}, "Results"));
  for (const [, label] of STATUSES) head.append(el("th", { style: "text-align:right" }, label));
  head.append(el("th", { style: "text-align:right" }, "Clear-signed"), el("th", {}, "UI report"),
    el("th", {}, "Compared with"));
  table.append(el("thead", {}, head));
  const body = el("tbody");
  const rows = DATA.models.map((m) => [m.model, m]);
  if (MODELS.length > 1) rows.push(["All models", null]);
  for (const [name, m] of rows) {
    const counts = countStatuses(DATA.cases, m ? m.model : "");
    const tr = el("tr", {}, el("td", {}, el("strong", {}, name)), el("td", { class: "bar-cell" }, bar(counts)));
    for (const [status] of STATUSES) tr.append(el("td", { class: "num" }, counts[status]));
    tr.append(el("td", { class: "num" }, percent(clearShare(counts))));
    if (m) {
      tr.append(
        el("td", {}, link(m.report_url, "report"), " · ", link(m.differing_url, "differing screens")),
        el("td", {}, m.baseline
          ? link(m.baseline.run_url, "#" + m.baseline.run_number + " (" + m.baseline.created_at.slice(0, 10) + ")")
          : "fixtures.json"),
      );
    } else {
      tr.append(el("td", { class: "note" }, "worst result of each case"), el("td"));
    }
    body.append(tr);
  }
  table.append(body);
}

// --- controls --------------------------------------------------------------------

function matchesQuery(c) {
  if (!state.query) return true;
  const haystack = [c.id, c.description, c.entity, c.contract, c.to || ""].join("\n").toLowerCase();
  return state.query.split(/\s+/).every((word) => haystack.includes(word));
}

function matchesOthers(c) {
  if (state.changedOnly && !changedModels(c).length) return false;
  if (state.disagreeOnly && !modelsDiffer(c)) return false;
  return matchesQuery(c);
}

function renderLegend(candidates) {
  const legend = document.getElementById("legend");
  legend.replaceChildren();
  const counts = countStatuses(candidates, state.model);
  for (const [status, label] of STATUSES) {
    legend.append(el("button", {
      class: state.enabled.has(status) ? "" : "off",
      title: "Show or hide: " + label,
      onclick: () => {
        if (state.enabled.has(status)) state.enabled.delete(status);
        else state.enabled.add(status);
        render();
      },
    }, swatch(status), label, el("span", { class: "n" }, counts[status])));
  }
}

function setupControls() {
  const select = document.getElementById("model");
  select.append(el("option", { value: "" }, "all models (worst)"));
  for (const m of MODELS) select.append(el("option", { value: m }, m));
  select.addEventListener("change", () => { state.model = select.value; render(); });
  const sort = document.getElementById("sort");
  sort.addEventListener("change", () => { state.sort = sort.value; render(); });
  const query = document.getElementById("query");
  query.addEventListener("input", () => { state.query = query.value.trim().toLowerCase(); render(); });
  const changed = document.getElementById("changed");
  changed.addEventListener("change", () => { state.changedOnly = changed.checked; render(); });
  if (!DATA.cases.some((c) => MODELS.some((m) => (c.models[m] || {}).ui))) changed.parentNode.hidden = true;
  const disagree = document.getElementById("disagree");
  disagree.addEventListener("change", () => { state.disagreeOnly = disagree.checked; render(); });
  if (MODELS.length < 2) disagree.parentNode.hidden = true;
  document.getElementById("expand").addEventListener("click", () => {
    for (const c of DATA.cases) {
      state.expanded.add(c.entity);
      state.expanded.add(c.entity + "/" + c.contract);
    }
    render();
  });
  document.getElementById("collapse").addEventListener("click", () => {
    state.expanded.clear();
    state.open.clear();
    render();
  });
}

// --- tree ------------------------------------------------------------------------

function group(cases, key) {
  const groups = new Map();
  for (const c of cases) {
    const k = key(c);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(c);
  }
  const entries = [...groups.entries()].map(([name, items]) => ({
    name: name, cases: items, counts: countStatuses(items, state.model),
  }));
  entries.sort((a, b) => {
    if (state.sort === "worst") {
      const d = clearShare(a.counts) - clearShare(b.counts);
      if (d) return d;
    }
    return a.name.localeCompare(b.name, undefined, { sensitivity: "base", numeric: true });
  });
  return entries;
}

function groupRow(level, key, node, renderChildren) {
  const total = node.cases.length;
  // A filter by text shows its matches without clicking through.
  const expanded = state.expanded.has(key) || (state.query && total <= 200);
  const wrapper = el("div");
  const row = el("div", {
    class: "row level-" + level,
    onclick: () => {
      if (state.expanded.has(key)) state.expanded.delete(key);
      else state.expanded.add(key);
      render();
    },
  },
  el("span", { class: "caret" }, expanded ? "▼" : "▶"),
  el("span", { class: "name", title: node.name }, node.name),
  el("span", { class: "count" }, total + (total === 1 ? " case" : " cases")),
  bar(node.counts),
  el("span", { class: "pct", title: "clear-signed" }, percent(clearShare(node.counts)) + " clear"));
  wrapper.append(row);
  if (expanded) wrapper.append(el("div", { class: "children" }, renderChildren()));
  return wrapper;
}

function caseRow(c) {
  const status = caseStatus(c, state.model);
  const chips = el("span", { class: "chips" });
  for (const m of MODELS) {
    const s = modelStatus(c, m);
    chips.append(el("span", {
      class: "chip", style: "background:" + color(s), title: m + ": " + LABEL[s], "aria-label": m + ": " + LABEL[s],
    }));
  }
  const tags = el("span", { class: "tags" });
  const changed = changedModels(c);
  if (changed.length) tags.append(el("span", { class: "badge", title: "The screens differ from the last nightly run" },
    "screens changed: " + changed.join(", ")));
  if (!state.model && modelsDiffer(c)) tags.append(el("span", { class: "badge" }, "models differ"));
  tags.append(el("span", { class: "status-label" }, swatch(status), LABEL[status]));

  const wrapper = el("div");
  const isOpen = state.open.has(c.id);
  wrapper.append(el("div", {
    class: "case",
    title: c.id,
    onclick: () => {
      if (state.open.has(c.id)) state.open.delete(c.id);
      else state.open.add(c.id);
      render();
    },
  }, chips, el("span", { class: "desc" }, c.description || c.id), tags));
  if (isOpen) wrapper.append(caseDetails(c));
  return wrapper;
}

function caseDetails(c) {
  const dl = el("dl", {},
    el("dt", {}, "Test id"), el("dd", {}, el("code", {}, c.id)),
    el("dt", {}, "Registry test file"), el("dd", {}, link(c.file_url, c.file_url.split("/").slice(-3).join("/"))));
  if (c.to) {
    dl.append(el("dt", {}, "Contract, selector"), el("dd", {}, el("code", {}, c.to + "  0x" + c.selector)));
    dl.append(el("dt", {}, "Display format"), el("dd", {}, c.has_format ? "in the dev definitions" : "not in the dev definitions"));
  }
  if (c.skip) {
    dl.append(el("dt", {}, "Skipped"), el("dd", {}, c.skip));
    return el("div", { class: "details" }, dl);
  }
  const table = el("table", {}, el("tr", {},
    el("th", {}, "Model"), el("th", {}, "Result"), el("th", {}, "Screens"), el("th", {}, "Details")));
  for (const m of MODELS) {
    const r = c.models[m] || {};
    const s = modelStatus(c, m);
    const missing = r.missing || c.missing;
    let details = "";
    if (r.message) details = el("code", {}, r.message);
    else if (missing && missing.length) {
      details = el("div", {}, el("span", { class: "note" }, "Expected texts not found:"),
        el("ul", {}, missing.map((text) => el("li", {}, text))));
    }
    table.append(el("tr", {},
      el("td", {}, m),
      el("td", {}, el("span", { class: "status-label" }, swatch(s), LABEL[s])),
      el("td", {}, r.ui ? link(screensUrl(c, m), UI_LABEL[r.ui]) : "–"),
      el("td", {}, details)));
  }
  return el("div", { class: "details" }, dl, table);
}

function render() {
  const candidates = DATA.cases.filter(matchesOthers);
  renderLegend(candidates);
  const cases = candidates.filter((c) => state.enabled.has(caseStatus(c, state.model)));
  const tree = document.getElementById("tree");
  tree.replaceChildren();
  if (!cases.length) {
    tree.append(el("div", { class: "empty" }, "No cases match the filters."));
    return;
  }
  for (const provider of group(cases, (c) => c.entity)) {
    tree.append(groupRow(0, provider.name, provider, () =>
      group(provider.cases, (c) => c.contract).map((contract) => {
        const key = provider.name + "/" + contract.name;
        return groupRow(1, key, contract, () => {
          const sorted = contract.cases.slice();
          if (state.sort === "worst") {
            // the reverse of the bars: skipped and not run first
            const index = (c) => STATUSES.findIndex((s) => s[0] === caseStatus(c, state.model));
            sorted.sort((a, b) => index(b) - index(a));
          }
          return sorted.map(caseRow);
        });
      })));
  }
}

renderMeta();
renderModels();
setupControls();
render();
</script>
</%text>
</body>
</html>
