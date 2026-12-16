<%doc>
  The HTML overview of the nightly clear-signing tests: every registry case by provider
  and contract, with its result on every model. Rendered by `nightly.py summarize --html`.
  The page is static: the data is embedded as JSON and rendered by overview.js, which
  is a separate file because data.trezor.io allows no inline scripts.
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
  --vault_flow: #0f6e55;
  --text_not_found: #257de0;
  --blind_no_format: #f2b705;
  --blind: #ec6f1c;
  --error: #b8282c;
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
table.models tr.toggle { cursor: pointer; user-select: none; }
table.models tr.toggle:hover { background: var(--hover); }
table.models tr.toggle .caret { color: var(--text-2); font-size: 11px; }
table.models .toggle-button {
  padding: 0; border: 0; background: none; color: inherit; font: inherit; cursor: pointer;
}
table.models tr.nested td:first-child { padding-left: 28px; }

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
    ERC-4626 vault flow: the firmware's own screens for vault deposits, withdrawals and
    redemptions (and Merkl claims), which do not show the registry's texts; not an issue.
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
<script src="${script_name}"></script>
</body>
</html>
