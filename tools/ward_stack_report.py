"""HTML pages of a `tools/ward_stack.py` run, for reading in a browser: `RUN_DIR/report/`.

    tools/ward_stack_report.py RUN_DIR

`report/index.html` lists every adapter step with its verdict; each step has ONE PAGE, built from
the same records as its Markdown file in `steps/` (`tools/ward_stack_steps.py`):

    what is tested   the section's and the step's explanation
    test setup       where each component stands as the step starts
    test scenario    the step's messages as a Mermaid sequence diagram
    messages         every line the components logged while the step ran, in time order, each
                     marked with the component that produced it; the components can be hidden
                     one by one, and the step's own logs are linked: one file per component
                     that logged in it, and all of them together (`report/<step>/*.log`)
    verdict          what the stack caught and what passed, with what the adapter saw

The index links each component's log of the whole run at `../<component>.log`, as it lies in the
run directory, so the report reads the same from a local run and from where CI publishes it (the
run directory's `report/` and `*.log`). Diagrams are drawn in the browser by Mermaid, loaded from
a CDN.
"""

from __future__ import annotations

import re
import sys
from html import escape
from pathlib import Path

try:
    from tools.ward_stack_steps import (
        COMPONENTS,
        Record,
        Step,
        not_taking_part,
        read_records,
        render,
        render_diagram,
        setup_records,
        split_steps,
    )
except ImportError:  # run as a script from tools/
    from ward_stack_steps import (  # type: ignore[no-redef]
        COMPONENTS,
        Record,
        Step,
        not_taking_part,
        read_records,
        render,
        render_diagram,
        setup_records,
        split_steps,
    )

MERMAID = "https://cdn.jsdelivr.net/npm/mermaid@11.4.1/dist/mermaid.esm.min.mjs"
VERDICTS = ("PASSED", "CAUGHT", "FAILED")

_STYLE = """
:root {
  --bg: #ffffff; --fg: #1f2328; --muted: #59636e; --line: #d1d9e0; --code: #f6f8fa;
  --passed: #1a7f37; --caught: #8250df; --failed: #cf222e;
  --relay: #0969da; --wm: #bc4c00; --wardd: #1a7f37; --emulator: #8250df;
  --wardd2: #1b7c83; --emulator2: #a0369a; --adapter: #59636e;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117; --fg: #e6edf3; --muted: #9198a1; --line: #3d444d; --code: #151b23;
    --passed: #3fb950; --caught: #ab7df8; --failed: #f85149;
    --relay: #4493f8; --wm: #f0883e; --wardd: #3fb950; --emulator: #ab7df8;
    --wardd2: #39c5cf; --emulator2: #e57fd5; --adapter: #9198a1;
  }
}
* { box-sizing: border-box; }
body { margin: 0 auto; padding: 16px; max-width: 1280px; background: var(--bg); color: var(--fg);
  font: 15px/1.5 -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; }
a { color: var(--relay); }
h1 { font-size: 1.5em; margin: 0.4em 0; } h2 { font-size: 1.2em; margin-top: 1.6em;
  border-bottom: 1px solid var(--line); padding-bottom: 0.2em; }
nav { display: flex; gap: 1em; flex-wrap: wrap; color: var(--muted); }
code { background: var(--code); padding: 0 0.25em; border-radius: 4px; font-size: 0.9em; }
table { border-collapse: collapse; width: 100%; }
th, td { border-bottom: 1px solid var(--line); padding: 4px 8px; text-align: left;
  vertical-align: top; }
.verdict { font-weight: 600; } .PASSED { color: var(--passed); }
.CAUGHT { color: var(--caught); } .FAILED { color: var(--failed); }
.MVP { font-weight: 600; color: var(--relay); }
.FALLBACK { font-weight: 600; color: var(--wm); }
.INFRA { font-weight: 600; color: var(--adapter); }
.QUEUE { font-weight: 600; color: var(--emulator); }
.CACHE { font-weight: 600; color: var(--wardd); }
.REVISIT { font-weight: 600; color: var(--failed); }
.messages td { font: 12.5px/1.4 ui-monospace, SFMono-Regular, Menlo, monospace;
  white-space: pre-wrap; word-break: break-word; }
.messages td.time { white-space: nowrap; color: var(--muted); }
.messages td.who { white-space: nowrap; font-weight: 600; }
.messages tr { border-left: 4px solid var(--c); } .messages td.who { color: var(--c); }
.filters label { margin-right: 1em; white-space: nowrap; color: var(--c); font-weight: 600; }
.flow { overflow-x: auto; border: 1px solid var(--line); border-radius: 6px; padding: 8px;
  cursor: zoom-in; }
.flow.zoomed { cursor: zoom-out; }
.muted { color: var(--muted); }
""" + "".join(f".c-{role} {{ --c: var(--{role}); }}\n" for role in COMPONENTS)

_SCRIPT = (
    """
<script type="module">
  import mermaid from "%s";
  const dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  mermaid.initialize({ startOnLoad: true, theme: dark ? "dark" : "default",
    maxTextSize: 1000000, sequence: { useMaxWidth: true } });
</script>
<script>
  // a wide diagram is fitted to the page; a click shows it at its natural size, scrolling
  for (const flow of document.querySelectorAll(".flow")) {
    flow.title = "Click to zoom";
    flow.addEventListener("click", () => {
      const svg = flow.querySelector("svg");
      if (!svg) return;
      const zoomed = flow.classList.toggle("zoomed");
      svg.style.maxWidth = zoomed ? "none" : "";
      svg.style.width = zoomed ? svg.viewBox.baseVal.width + "px" : "";
      flow.title = zoomed ? "Click to fit the page" : "Click to zoom";
    });
  }
  for (const box of document.querySelectorAll(".filters input")) {
    box.addEventListener("change", () => {
      for (const row of document.querySelectorAll(".messages tr.c-" + box.value)) {
        row.hidden = !box.checked;
      }
    });
  }
</script>
"""
    % MERMAID
)


def _page(title: str, body: str) -> str:
    return (
        "<!doctype html>\n<html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title><style>{_STYLE}</style></head>"
        f"<body>{body}{_SCRIPT}</body></html>\n"
    )


def _markdown(text: str) -> str:
    """Markdown prose of a step file as HTML, its links pointing at the report's pages."""
    from markdown_it import MarkdownIt

    text = re.sub(r"\]\(([^)/]+)\.diagram\.md\)", r"](\1.html#flow)", text)
    text = re.sub(r"\]\(([^)/]+)\.md\)", r"](\1.html)", text)
    return MarkdownIt("commonmark").enable("table").render(text)


def _sections(markdown: str) -> dict[str, str]:
    """`## Heading` -> its Markdown, from one rendered step file."""
    sections: dict[str, str] = {}
    name = ""
    for line in markdown.splitlines():
        if line.startswith("## "):
            name = line[3:].strip()
            sections[name] = ""
        elif name:
            sections[name] += line + "\n"
    return sections


def _flow(step: Step, previous: Step | None) -> tuple[str, str]:
    """The step's sequence diagram and the note that explains how it is drawn."""
    markdown = render_diagram(step, previous)
    diagram = re.search(r"```mermaid\n(.*?)```", markdown, re.S)
    prose = markdown.split("```mermaid")[0]
    paragraphs = [p for p in prose.split("\n\n")[1:] if not p.startswith("Back to the")]
    return (diagram.group(1) if diagram else ""), "\n\n".join(paragraphs)


def _messages(records: list[Record], logs: str) -> list[str]:
    """A table of messages, each marked with the component that logged it, and links to the
    logs cut to them (`<logs><component>.log`, `<logs>all.log`)."""
    shown = [role for role in COMPONENTS if any(r.source == role for r in records)]
    rows = "".join(
        f'<tr class="c-{r.source}"><td class=time>{r.time.strftime("%H:%M:%S.%f")[:-3]}</td>'
        f"<td class=who>{escape(COMPONENTS[r.source])}</td><td>{escape(r.text)}</td></tr>"
        for r in records
    )
    filters = "".join(
        f'<label class="c-{role}"><input type=checkbox value={role} checked> '
        f"{escape(COMPONENTS[role])}</label>"
        for role in shown
    )
    links = " · ".join(
        f'<a href="{logs}{role}.log">{escape(COMPONENTS[role])}</a>' for role in shown
    )
    return [
        f"<p>{len(records)} message{'s' if len(records) != 1 else ''}, in time order (UTC), "
        "each marked with the component that logged it. Untick a component to hide its "
        "lines.</p>",
        f"<p class=filters>{filters}</p>",
        "<table class=messages><tr><th>Time</th><th>Component</th><th>Message</th></tr>"
        f"{rows}</table>",
        f'<p class=muted>Logs: {links} · <a href="{logs}all.log">all components</a></p>',
    ]


def step_page(
    step: Step,
    previous: Step | None,
    following: Step | None,
    independent: bool = False,
) -> str:
    """One step's page. `independent`: a test of its own on a fresh stack, whose neighbours
    are other tests -- linked for browsing, but nothing it checks is theirs."""
    own = None if independent else previous
    sections = _sections(render(step, own))
    diagram, note = _flow(step, own)
    bystanders = not_taking_part(step)
    nav = ['<a href="index.html">All steps</a>']
    if previous is not None:
        nav.insert(
            0, f'<a href="{previous.stem}.html">&larr; Step {previous.number}</a>'
        )
    if following is not None:
        nav.append(
            f'<a href="{following.stem}.html">Step {following.number} &rarr;</a>'
        )
    body = [
        f"<nav>{' '.join(nav)}</nav>",
        f"<h1>Step {step.number}: {escape(step.label)}</h1>",
        f"<p>Session {step.session} · section <em>{escape(step.section)}</em> · "
        f'<span class="verdict {step.verdict}">{step.verdict}</span>'
        + "".join(f" · <span class={tag}>{tag}</span>" for tag in step.tags)
        + "</p>",
        "<h2>What is tested</h2>",
        _markdown(sections.get("What is tested", "")),
        "<h2>Test setup</h2>",
        _markdown(sections.get("Test setup", "")),
        '<h2 id="flow">Test scenario</h2>',
        *(
            [
                f"<p><strong>Not part of this test step:</strong> {escape(bystanders)}.</p>"
            ]
            if bystanders
            else []
        ),
        "<p class=muted>Click the diagram to see it at full size.</p>",
        f'<div class=flow><pre class="mermaid">{escape(diagram)}</pre></div>',
        f"<div class=muted>{_markdown(note)}</div>",
    ]
    setup = setup_records(step)
    if setup:
        body += [
            '<h2 id="setup-messages">Setup messages</h2>',
            "<details><summary>What the components logged while the setup ran: "
            f"{len(setup)} messages (click to show)</summary>",
            *_messages(setup, f"{step.stem}/setup-"),
            "</details>",
        ]
    body.append('<h2 id="messages">Test messages</h2>')
    if step.records:
        body += _messages(step.records, f"{step.stem}/")
    else:
        body.append("<p>No component logged anything during this step.</p>")
    body += ["<h2>Verdict</h2>", _markdown(sections.get("Verdict", ""))]
    return _page(f"Step {step.number}: {step.label}", "\n".join(body))


def index_page(steps: list[Step], results: dict[int, str], run_dir: Path) -> str:
    body = [
        "<h1>WARD stack: steps</h1>",
        "<p>One page per adapter step: what it tests, its setup, its scenario, every message the "
        "components logged while it ran, and the verdict. <span class=PASSED>PASSED</span>: the "
        "check held. <span class=CAUGHT>CAUGHT</span>: the step attempts something the stack "
        "must refuse, and it did. <span class=FAILED>FAILED</span>: the check did not hold. "
        "<span class=MVP>MVP</span>: the step holds without a WARD "
        "Manager -- nothing it checks is the WM's, and its scenario needs no revert -- so it "
        "applies to the MVP. <span class=FALLBACK>FALLBACK</span>: a feature for extreme "
        "circumstances (the WM cannot be reached), not needed in standard operation. "
        "<span class=INFRA>INFRA</span>: a check of the host side or the services (wardd, the "
        "WM, the relay) that needs no Trezor. <span class=QUEUE>QUEUE</span>: exercises the "
        "device's offline queue (F6). <span class=CACHE>CACHE</span>: exercises the device's "
        "offline cache of sticky records, such as BIP-388 policies (F1). "
        "<span class=REVISIT>REVISIT</span>: records a known gap as it behaves today; once the "
        "gap is fixed, the step's expectation flips.</p>",
        "<p>The stack simulates two hosts, each Suite with Connect and wardd integrated in it; "
        "one adapter process plays Suite/Connect of both. A Trezor is plugged into one host at a "
        "time, and the adapter can plug either Trezor into either host. wardd asks the device "
        "what it needs, the wallet's <code>ward_id</code> included; for a write or a read the "
        "host drives its own device call and wardd serves the entries.</p>",
        "<p class=muted>Component logs: "
        + " · ".join(
            f'<a href="../{role}.log">{escape(title)}</a>'
            for role, title in COMPONENTS.items()
            if (run_dir / f"{role}.log").is_file()
        )
        + ' · <a href="../full.log">all components</a></p>',
    ]
    for session in sorted({s.session for s in steps}):
        mine = [s for s in steps if s.session == session and not s.setup]
        counts = {v: sum(s.verdict == v for s in mine) for v in VERDICTS}
        body += [
            f"<h2>Session {session}: {escape(results.get(session, 'did not finish'))}</h2>",
            "<p>"
            + ", ".join(
                f'<span class="{v}">{n} {v.lower()}</span>'
                for v, n in counts.items()
                if n
            )
            + f"; <span class=MVP>{sum(s.mvp for s in mine)} MVP</span>, "
            + f"<span class=FALLBACK>{sum('FALLBACK' in s.tags for s in mine)} fallback</span>, "
            + f"<span class=INFRA>{sum('INFRA' in s.tags for s in mine)} infra</span>, "
            + f"<span class=QUEUE>{sum('QUEUE' in s.tags for s in mine)} queue</span>, "
            + f"<span class=CACHE>{sum('CACHE' in s.tags for s in mine)} cache</span>, "
            + f"<span class=REVISIT>{sum('REVISIT' in s.tags for s in mine)} revisit</span>"
            + ".</p>",
            "<table><tr><th>#</th><th>Section</th><th>Step</th><th>Result</th></tr>",
            *(
                f"<tr><td>{s.number}</td><td>{escape(s.section)}</td>"
                f'<td><a href="{s.stem}.html">{escape(s.label)}</a></td>'
                f'<td class="verdict {s.verdict}">{s.verdict}'
                + "".join(f" · <span class={tag}>{tag}</span>" for tag in s.tags)
                + "</td></tr>"
                for s in mine
            ),
            "</table>",
        ]
    return _page("WARD stack steps", "\n".join(body))


def _time(record: Record) -> str:
    return record.time.strftime("%H:%M:%S.%f")[:-3]


def write_step_logs(directory: Path, step: Step) -> None:
    """`report/<step>/`: the step's lines only -- one file per component that logged in it,
    and `all.log` with every component's, each line tagged -- and its setup's, `setup-*.log`."""
    logs = directory / step.stem
    logs.mkdir(exist_ok=True)
    for stale in logs.glob("*.log"):
        stale.unlink()
    for prefix, records in (("", step.records), ("setup-", setup_records(step))):
        if not records:
            continue
        for role in COMPONENTS:
            mine = [r for r in records if r.source == role]
            if mine:
                (logs / f"{prefix}{role}.log").write_text(
                    "".join(f"{_time(r)} {r.text}\n" for r in mine)
                )
        (logs / f"{prefix}all.log").write_text(
            "".join(f"{_time(r)} [{COMPONENTS[r.source]}] {r.text}\n" for r in records)
        )


def write_tests_report(root: Path, tests: list[tuple[int, int, Path, str]]) -> Path:
    """`ROOT/report/`: one page per test -- each step checked on a fresh stack in its own run
    directory (`tests` are (session, step number, run directory, what went wrong or "")) -- and
    an index over them, session by session, each test linking its run."""
    try:
        from tools.ward_stack_steps import SESSIONS, tested_step
    except ImportError:  # run as a script from tools/
        from ward_stack_steps import SESSIONS, tested_step  # type: ignore[no-redef]

    directory = root / "report"
    directory.mkdir(exist_ok=True)
    for stale in directory.glob("s*-*.html"):
        stale.unlink()
    found = [(sn, n, d, problem, tested_step(d)) for sn, n, d, problem in tests]
    checked = [
        step for _, n, _, _, step in found if step is not None and step.number == n
    ]
    for i, step in enumerate(checked):
        previous = checked[i - 1] if i else None
        following = checked[i + 1] if i + 1 < len(checked) else None
        write_step_logs(directory, step)
        (directory / f"{step.stem}.html").write_text(
            step_page(step, previous, following, independent=True)
        )
    body = [
        "<h1>WARD stack: one test per step</h1>",
        "<p>Every step is a test of its own: the stack starts fresh -- new emulators, new "
        "wardd stores, a new WM and relay -- runs a short setup, only what the step's section "
        "stands on (the session's first steps, the section's preparations, and its steps before "
        "this one), and checks that one step. Each page shows the test's setup, its scenario, the messages of the "
        "setup and of the test, and the verdict; <em>run</em> is the test's whole log.</p>",
    ]
    for session in sorted({f[0] for f in found}):
        mine = [f for f in found if f[0] == session]
        ok = [
            step for _, n, _, _, step in mine if step is not None and step.number == n
        ]
        rows = []
        for _, n, run_dir, problem, step in mine:
            run = f'<a href="../tests/{run_dir.name}/full.log">run</a>'
            if step is None or step.number != n:
                rows.append(
                    f"<tr><td>{n}</td><td></td>"
                    f"<td>{escape(problem or 'the test checked nothing')}</td>"
                    f'<td class="verdict FAILED">FAILED</td><td>{run}</td></tr>'
                )
                continue
            rows.append(
                f"<tr><td>{n}</td><td>{escape(step.section)}</td>"
                f'<td><a href="{step.stem}.html">{escape(step.label)}</a></td>'
                f'<td class="verdict {step.verdict}">{step.verdict}'
                + "".join(f" · <span class={tag}>{tag}</span>" for tag in step.tags)
                + f"</td><td>{run}</td></tr>"
            )
        failed = (len(mine) - len(ok)) + sum(s.verdict == "FAILED" for s in ok)
        counts = {v: sum(s.verdict == v for s in ok) for v in VERDICTS}
        body += [
            f"<h2>Session {session}, {escape(SESSIONS.get(session, ''))}: "
            f"{'all tests passed' if not failed else f'{failed} FAILED'}</h2>",
            "<p>"
            + ", ".join(
                f'<span class="{v}">{n} {v.lower()}</span>'
                for v, n in counts.items()
                if n
            )
            + f"; <span class=MVP>{sum(s.mvp for s in ok)} MVP</span>, "
            + f"<span class=FALLBACK>{sum('FALLBACK' in s.tags for s in ok)} fallback</span>, "
            + f"<span class=INFRA>{sum('INFRA' in s.tags for s in ok)} infra</span>, "
            + f"<span class=QUEUE>{sum('QUEUE' in s.tags for s in ok)} queue</span>, "
            + f"<span class=CACHE>{sum('CACHE' in s.tags for s in ok)} cache</span>, "
            + f"<span class=REVISIT>{sum('REVISIT' in s.tags for s in ok)} revisit</span>.</p>",
            "<table><tr><th>#</th><th>Section</th><th>Step</th><th>Result</th><th></th></tr>",
            *rows,
            "</table>",
        ]
    index = directory / "index.html"
    index.write_text(_page("WARD stack tests", "\n".join(body)))
    return index


def write_report(run_dir: Path) -> Path | None:
    """Write `RUN_DIR/report/`; returns its index, or None when the run has no step yet."""
    timeline = run_dir / "full.log"
    if not timeline.is_file():
        return None
    steps, results = split_steps(read_records(timeline))
    if not steps:
        return None
    directory = run_dir / "report"
    directory.mkdir(exist_ok=True)
    for stale in directory.glob("s*-*.html"):
        stale.unlink()
    for session in sorted({s.session for s in steps}):
        mine = [s for s in steps if s.session == session and not s.setup]
        for i, step in enumerate(mine):
            previous = mine[i - 1] if i else None
            following = mine[i + 1] if i + 1 < len(mine) else None
            write_step_logs(directory, step)
            (directory / f"{step.stem}.html").write_text(
                step_page(step, previous, following)
            )
    index = directory / "index.html"
    index.write_text(index_page(steps, results, run_dir))
    return index


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    index = write_report(Path(sys.argv[1]))
    if index is None:
        print("No steps: the run has no full.log, or the adapter recorded no step yet.")
        return 1
    print(f"Report: {index}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
