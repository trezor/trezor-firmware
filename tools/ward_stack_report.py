"""HTML pages of a `tools/ward_stack.py` run, for reading in a browser: `RUN_DIR/report/`.

    tools/ward_stack_report.py RUN_DIR

`report/index.html` lists every adapter step with its verdict; each step has ONE PAGE, built from
the same records as its Markdown file in `steps/` (`tools/ward_stack_steps.py`):

    what is tested   the section's and the step's explanation
    protocol flow    the step's messages as a Mermaid sequence diagram
    messages         every line the components logged while the step ran, in time order, each
                     marked with the component that produced it; the components can be hidden
                     one by one, and each component's whole log is linked
    verdict          what the stack caught and what passed, with what the adapter saw

The pages link the component logs at `../<component>.log`, as they lie in the run directory, so
the report reads the same from a local run and from where CI publishes it (the run directory's
`report/` and `*.log`). Diagrams are drawn in the browser by Mermaid, loaded from a CDN.
"""

from __future__ import annotations

import re
import sys
from html import escape
from pathlib import Path

try:
    from tools.ward_stack_steps import (
        COMPONENTS,
        Step,
        read_records,
        render,
        render_diagram,
        split_steps,
    )
except ImportError:  # run as a script from tools/
    from ward_stack_steps import (  # type: ignore[no-redef]
        COMPONENTS,
        Step,
        read_records,
        render,
        render_diagram,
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
.messages td { font: 12.5px/1.4 ui-monospace, SFMono-Regular, Menlo, monospace;
  white-space: pre-wrap; word-break: break-word; }
.messages td.time { white-space: nowrap; color: var(--muted); }
.messages td.who { white-space: nowrap; font-weight: 600; }
.messages tr { border-left: 4px solid var(--c); } .messages td.who { color: var(--c); }
.filters label { margin-right: 1em; white-space: nowrap; color: var(--c); font-weight: 600; }
.flow { overflow-x: auto; border: 1px solid var(--line); border-radius: 6px; padding: 8px; }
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


def step_page(step: Step, previous: Step | None, following: Step | None) -> str:
    sections = _sections(render(step, previous))
    diagram, note = _flow(step, previous)
    shown = [role for role in COMPONENTS if any(r.source == role for r in step.records)]
    nav = ['<a href="index.html">All steps</a>']
    if previous is not None:
        nav.insert(
            0, f'<a href="{previous.stem}.html">&larr; Step {previous.number}</a>'
        )
    if following is not None:
        nav.append(
            f'<a href="{following.stem}.html">Step {following.number} &rarr;</a>'
        )
    rows = "".join(
        f'<tr class="c-{r.source}"><td class=time>{r.time.strftime("%H:%M:%S.%f")[:-3]}</td>'
        f"<td class=who>{escape(COMPONENTS[r.source])}</td><td>{escape(r.text)}</td></tr>"
        for r in step.records
    )
    filters = "".join(
        f'<label class="c-{role}"><input type=checkbox value={role} checked> '
        f"{escape(COMPONENTS[role])}</label>"
        for role in shown
    )
    logs = " · ".join(
        f'<a href="../{role}.log">{escape(COMPONENTS[role])}</a>' for role in shown
    )
    body = [
        f"<nav>{' '.join(nav)}</nav>",
        f"<h1>Step {step.number}: {escape(step.label)}</h1>",
        f"<p>Session {step.session} · section <em>{escape(step.section)}</em> · "
        f'<span class="verdict {step.verdict}">{step.verdict}</span></p>',
        "<h2>What is tested</h2>",
        _markdown(sections.get("What is tested", "")),
        '<h2 id="flow">Protocol flow</h2>',
        f'<div class=flow><pre class="mermaid">{escape(diagram)}</pre></div>',
        f"<div class=muted>{_markdown(note)}</div>",
        '<h2 id="messages">Messages</h2>',
    ]
    if step.records:
        body += [
            f"<p>{len(step.records)} message{'s' if len(step.records) != 1 else ''}, in time "
            "order (UTC), each marked with the component that logged it. Untick a component "
            "to hide its lines.</p>",
            f"<p class=filters>{filters}</p>",
            f"<table class=messages><tr><th>Time</th><th>Component</th><th>Message</th></tr>"
            f"{rows}</table>",
            f'<p class=muted>Whole logs: {logs} · <a href="../full.log">all components'
            "</a></p>",
        ]
    else:
        body.append("<p>No component logged anything during this step.</p>")
    body += ["<h2>Verdict</h2>", _markdown(sections.get("Verdict", ""))]
    return _page(f"Step {step.number}: {step.label}", "\n".join(body))


def index_page(steps: list[Step], results: dict[int, str], run_dir: Path) -> str:
    body = [
        "<h1>WARD stack: steps</h1>",
        "<p>One page per adapter step: what it tests, its protocol flow, every message the "
        "components logged while it ran, and the verdict. <span class=PASSED>PASSED</span>: the "
        "check held. <span class=CAUGHT>CAUGHT</span>: the step attempts something the stack "
        "must refuse, and it did. <span class=FAILED>FAILED</span>: the check did not hold.</p>",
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
        mine = [s for s in steps if s.session == session]
        counts = {v: sum(s.verdict == v for s in mine) for v in VERDICTS}
        body += [
            f"<h2>Session {session}: {escape(results.get(session, 'did not finish'))}</h2>",
            "<p>"
            + ", ".join(
                f'<span class="{v}">{n} {v.lower()}</span>'
                for v, n in counts.items()
                if n
            )
            + ".</p>",
            "<table><tr><th>#</th><th>Section</th><th>Step</th><th>Result</th></tr>",
            *(
                f"<tr><td>{s.number}</td><td>{escape(s.section)}</td>"
                f'<td><a href="{s.stem}.html">{escape(s.label)}</a></td>'
                f'<td class="verdict {s.verdict}">{s.verdict}</td></tr>'
                for s in mine
            ),
            "</table>",
        ]
    return _page("WARD stack steps", "\n".join(body))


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
        mine = [s for s in steps if s.session == session]
        for i, step in enumerate(mine):
            previous = mine[i - 1] if i else None
            following = mine[i + 1] if i + 1 < len(mine) else None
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
