// The script of the clear-signing overview (overview.html.mako), copied next to it by
// `nightly.py summarize --html`. It is a separate file because data.trezor.io allows no
// inline scripts (Content-Security-Policy). The texts of the registry are only ever
// inserted as text (textContent), never as HTML.
"use strict";
const DATA = JSON.parse(document.getElementById("data").textContent);
const MODELS = DATA.models.map((m) => m.model);

// In the order of the bars: from clear-signed to not tested at all.
const STATUSES = [
  ["clear_signed", "Clear-signed"],
  ["vault_flow", "ERC-4626 vault flow"],
  ["text_not_found", "Clear-signed, text not found"],
  ["blind_no_format", "Blind-signed, no format"],
  ["blind", "Blind-signed"],
  ["error", "Error"],
  ["not_run", "Not run"],
  ["skipped", "Skipped"],
];
const LABEL = Object.fromEntries(STATUSES);
const CLEAR_SHARE_TITLE = "clear-signed (also with texts not found) or the ERC-4626 vault flow";
// The result of a case on all models is its worst one, first in this list.
const WORST = ["error", "not_run", "blind", "blind_no_format", "text_not_found", "vault_flow", "clear_signed"];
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
  // Collapsed by the user although a search would expand them; forgotten when the search changes.
  collapsed: new Set(),
  // A search expands the groups with its matches, until "Collapse all".
  autoExpand: true,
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

// The attributes of a div that opens and closes like a button, with the mouse or the keyboard.
// render() replaces it, so it carries a key under which render() gives it the focus back.
function toggle(focusKey, expanded, onToggle) {
  return {
    role: "button",
    tabindex: "0",
    "aria-expanded": String(expanded),
    "data-focus": focusKey,
    onclick: onToggle,
    onkeydown: (event) => {
      if (event.target !== event.currentTarget || (event.key !== "Enter" && event.key !== " ")) return;
      event.preventDefault();
      onToggle();
    },
  };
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
  if (!MODELS.length) return "not_run";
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
  // not blind-signed: the firmware showed what the transaction does
  return (counts.clear_signed + counts.vault_flow + counts.text_not_found) / total;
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
  head.append(el("th", { style: "text-align:right", title: CLEAR_SHARE_TITLE }, "Clear-signed"), el("th", {}, "UI report"),
    el("th", {}, "Compared with"));
  table.append(el("thead", {}, head));
  const body = el("tbody");
  // The models usually agree, so their rows are collapsed under "All models".
  const collapsible = MODELS.length > 1;
  const modelRows = DATA.models.map((m) => {
    const tr = modelRow(m.model, countStatuses(DATA.cases, m.model), collapsible);
    tr.append(
      el("td", {}, link(m.report_url, "report"), " · ", link(m.differing_url, "differing screens")),
      el("td", {}, m.baseline
        ? link(m.baseline.run_url, "#" + m.baseline.run_number + " (" + m.baseline.created_at.slice(0, 10) + ")")
        : "fixtures.json"),
    );
    tr.hidden = collapsible;
    return tr;
  });
  if (collapsible) {
    const differ = DATA.cases.filter(modelsDiffer).length;
    const caret = el("span", { class: "caret" }, "▶");
    // The row is clicked with the mouse, the button in it also with the keyboard.
    const button = el("button", { type: "button", class: "toggle-button", "aria-expanded": "false" },
      caret, " All models");
    const tr = modelRow(button, countStatuses(DATA.cases, ""), false);
    tr.className = "toggle";
    tr.title = "Show or hide the results of each model";
    tr.append(el("td", { class: "note", colspan: "2" },
      "worst result of each case; ",
      differ ? differ + (differ === 1 ? " case differs" : " cases differ") + " between models" : "all models agree",
      " · click for each model and its UI report"));
    tr.addEventListener("click", () => {
      const open = modelRows[0].hidden;
      for (const row of modelRows) row.hidden = !open;
      caret.textContent = open ? "▼" : "▶";
      button.setAttribute("aria-expanded", String(open));
    });
    body.append(tr);
  }
  body.append(...modelRows);
  table.append(body);
}

function modelRow(name, counts, nested) {
  const tr = el("tr", { class: nested ? "nested" : null },
    el("td", {}, el("strong", {}, name)), el("td", { class: "bar-cell" }, bar(counts)));
  for (const [status] of STATUSES) tr.append(el("td", { class: "num" }, counts[status]));
  tr.append(el("td", { class: "num" }, percent(clearShare(counts))));
  return tr;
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
      "aria-pressed": String(state.enabled.has(status)),
      "data-focus": "status:" + status,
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
  query.addEventListener("input", () => {
    state.query = query.value.trim().toLowerCase();
    state.collapsed.clear();
    state.autoExpand = true;
    render();
  });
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
    state.collapsed.clear();
    render();
  });
  document.getElementById("collapse").addEventListener("click", () => {
    state.expanded.clear();
    state.collapsed.clear();
    state.autoExpand = false;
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
  const autoExpanded = Boolean(state.autoExpand && state.query && total <= 200);
  const expanded = !state.collapsed.has(key) && (state.expanded.has(key) || autoExpanded);
  const wrapper = el("div");
  const row = el("div", {
    class: "row level-" + level,
    ...toggle("group:" + key, expanded, () => {
      if (expanded) {
        state.expanded.delete(key);
        state.collapsed.add(key);
      } else {
        state.expanded.add(key);
        state.collapsed.delete(key);
      }
      render();
    }),
  },
  el("span", { class: "caret" }, expanded ? "▼" : "▶"),
  el("span", { class: "name", title: node.name }, node.name),
  el("span", { class: "count" }, total + (total === 1 ? " case" : " cases")),
  bar(node.counts),
  el("span", { class: "pct", title: CLEAR_SHARE_TITLE }, percent(clearShare(node.counts)) + " clear"));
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
    ...toggle("case:" + c.id, isOpen, () => {
      if (state.open.has(c.id)) state.open.delete(c.id);
      else state.open.add(c.id);
      render();
    }),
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
      const intro = s === "vault_flow"
        ? "Registry texts not shown (the vault flow shows its own, not an issue):"
        : "Expected texts not found:";
      details = el("div", {}, el("span", { class: "note" }, intro),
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
  const focused = document.activeElement && document.activeElement.getAttribute("data-focus");
  renderTree();
  if (focused) {
    const node = document.querySelector('[data-focus="' + CSS.escape(focused) + '"]');
    if (node) node.focus();
  }
}

function renderTree() {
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
