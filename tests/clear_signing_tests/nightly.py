#!/usr/bin/env python3

# This file is part of the Trezor project.
#
# Copyright (C) SatoshiLabs and contributors
#
# This library is free software: you can redistribute it and/or modify
# it under the terms of the GNU Lesser General Public License version 3
# as published by the Free Software Foundation.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the License along with this library.
# If not, see <https://www.gnu.org/licenses/lgpl-3.0.html>.

"""The steps of the nightly clear-signing workflow around the tests themselves.

See docs/tests/clear-signing-tests.md.

- `resolve-inputs`: find the trezor/definitions and registry commits to test.
- `chain-ids`: print the chain IDs whose test cases run, to download their definitions.
- `check-definitions`: check that a copy of the dev definitions is usable.
- `fetch-baseline`: get the UI fixtures to compare with, the screens of the last nightly run.
- `summarize`: write the results as Markdown (summary.md.mako), for $GITHUB_STEP_SUMMARY,
  and optionally as an HTML overview of all models (overview.html.mako).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import click
import requests
from mako.template import Template
from registry import (
    CHAIN_IDS,
    VAULT_FLOW_BR_PREFIX,
    RegistryCase,
    definitions_source,
    load_cases,
    read_results,
)

from trezorlib import definitions

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.ui_tests.common import _get_test_name_and_group  # isort:skip


@click.group()
def cli() -> None:
    pass


# --- resolve-inputs --------------------------------------------------------------

DEFINITIONS_REPO = "trezor/definitions"
DEPLOY_WORKFLOW = "deploy-dev-definitions.yaml"
REGISTRY_SUBMODULE = "ethereum/clear-signing-erc7730-registry"
REGISTRY_REPO = "ethereum/clear-signing-erc7730-registry"


def _github_get(path: str) -> dict:
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = requests.get(
        f"https://api.github.com/{path}", headers=headers, timeout=30
    )
    response.raise_for_status()
    return response.json()


def _last_deploy() -> dict:
    runs = _github_get(
        f"repos/{DEFINITIONS_REPO}/actions/workflows/{DEPLOY_WORKFLOW}/runs?per_page=1"
    )["workflow_runs"]
    if not runs:
        raise click.ClickException(f"{DEFINITIONS_REPO} has no {DEPLOY_WORKFLOW} runs")
    run = runs[0]
    url = run["html_url"]
    # A run that did not finish may have left the bucket half-synced (`aws s3 sync --delete`).
    if run["status"] != "completed":
        raise click.ClickException(
            f"The last unsigned dev deploy is still {run['status']}: {url}"
        )
    if run["conclusion"] != "success":
        raise click.ClickException(
            f"The last unsigned dev deploy ended with '{run['conclusion']}', so the dev "
            f"definitions may be incomplete: {url}\nRe-run the deploy."
        )
    return {
        "definitions_sha": run["head_sha"],
        "definitions_ref": run["head_branch"],
        "deploy_run_url": url,
        "deployed_at": run["updated_at"],
    }


@cli.command()
@click.option(
    "--definitions-sha",
    help="Use this trezor/definitions commit instead of the last unsigned dev deploy.",
)
@click.option(
    "-o",
    "--output",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write the inputs as JSON to this file.",
)
def resolve_inputs(definitions_sha: str | None, output: Path | None) -> None:
    """Resolve the inputs of the nightly clear-signing tests.

    The tests run the ERC-7730 registry cases against the unsigned dev definitions. Both
    must come from the same trezor/definitions commit: the one that the last run of its
    "[Deploy] unsigned dev firmware definitions" workflow built (from any branch). The
    registry is the submodule that this commit pins.

    Writes the result as JSON, and as step outputs when $GITHUB_OUTPUT is set.
    """
    if definitions_sha:
        inputs = {
            "definitions_sha": definitions_sha,
            "definitions_ref": None,
            "deploy_run_url": None,
            "deployed_at": None,
        }
    else:
        inputs = _last_deploy()

    submodule = _github_get(
        f"repos/{DEFINITIONS_REPO}/contents/{REGISTRY_SUBMODULE}"
        f"?ref={inputs['definitions_sha']}"
    )
    if submodule.get("type") != "submodule":
        raise click.ClickException(
            f"{REGISTRY_SUBMODULE} is not a submodule at {inputs['definitions_sha']}"
        )
    inputs["registry_repo"] = REGISTRY_REPO
    inputs["registry_sha"] = submodule["sha"]

    text = json.dumps(inputs, indent=2)
    click.echo(text)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n")
    if github_output := os.environ.get("GITHUB_OUTPUT"):
        with open(github_output, "a") as f:
            for key in ("definitions_sha", "registry_sha"):
                f.write(f"{key}={inputs[key]}\n")


# --- check-definitions -----------------------------------------------------------

TIMESTAMPS_FILE = (
    ROOT / "common" / "defs" / "ethereum" / "released-definitions-timestamp.json"
)
FORMAT_VERSION = "2"


def _utc(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


@cli.command("chain-ids")
def print_chain_ids() -> None:
    """Print the chain IDs whose test cases run, separated by spaces."""
    click.echo(" ".join(str(chain_id) for chain_id in CHAIN_IDS))


@cli.command()
@click.argument(
    "definitions_dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option(
    "--chain-id",
    "chain_ids",
    type=int,
    multiple=True,
    default=CHAIN_IDS,
    show_default=True,
    help="Chain to check, repeatable.",
)
def check_definitions(definitions_dir: Path, chain_ids: tuple[int, ...]) -> None:
    """Check DEFINITIONS_DIR, a copy of `<deploy>/v2/definitions/`.

    Every chain must have its network definition: not all of them are built into the
    firmware, and a chain without one points to a failed download.

    The firmware rejects definitions older than its minimum data version, which comes
    from common/defs/ethereum/released-definitions-timestamp.json. Since the dev
    definitions are only deployed on demand, they go stale whenever that timestamp
    moves past them.
    """
    min_timestamp = int(
        datetime.fromisoformat(
            json.loads(TIMESTAMPS_FILE.read_text())[FORMAT_VERSION]
        ).timestamp()
    )
    files: list[Path] = []
    stale: list[Path] = []
    timestamps: list[int] = []
    for chain_id in chain_ids:
        chain_dir = definitions_dir / "eth" / "chain-id" / str(chain_id)
        if not (chain_dir / "network.dat").exists():
            raise click.ClickException(
                f"No network definition in {chain_dir}. Did the download from S3 fail?"
            )
        kinds: Counter[str] = Counter()
        for path in sorted(chain_dir.rglob("*.dat")):
            payload = definitions.Definition.parse(path.read_bytes()).payload
            if payload.version.decode() != FORMAT_VERSION:
                raise click.ClickException(
                    f"{path}: format version {payload.version!r}, "
                    f"expected {FORMAT_VERSION}"
                )
            files.append(path)
            kinds[payload.data_type.name] += 1
            timestamps.append(payload.timestamp)
            if payload.timestamp < min_timestamp:
                stale.append(path)
        counts = ", ".join(f"{kind}: {count}" for kind, count in sorted(kinds.items()))
        click.echo(f"Chain {chain_id}: {counts}")

    click.echo(f"Timestamps: {_utc(min(timestamps))} .. {_utc(max(timestamps))}")
    click.echo(f"Firmware minimum: {_utc(min_timestamp)}")

    if stale:
        raise click.ClickException(
            f"{len(stale)} of {len(files)} dev definitions are older than the minimum "
            f"that the firmware accepts ({_utc(min_timestamp)}), e.g. "
            f"{stale[0].relative_to(definitions_dir)}. "
            "Re-run '[Deploy] unsigned dev firmware definitions' in trezor/definitions."
        )


# --- fetch-baseline --------------------------------------------------------------

FIRMWARE_REPO = "trezor/trezor-firmware"
WORKFLOW = "core-clear-signing.yml"
JOB = "core_clear_signing_test"
LANG = "en"
MODELS = ["T2T1", "T3B1", "T3T1", "T3W1"]
REPORT_URL = (
    "https://data.trezor.io/dev/firmware/ui_report/{run}/{model}-{lang}-{job}-{page}"
)
BASE_FIXTURES = Path(__file__).resolve().parent / "fixtures.json"


def _run_fixtures(run_id: int, model: str) -> dict | None:
    """The screens that a run recorded for `model`, from its UI report."""
    url = REPORT_URL.format(
        run=run_id, model=model, lang=LANG, job=JOB, page="fixtures.results.json"
    )
    response = requests.get(url, timeout=30)
    # S3 answers 403 for objects that do not exist.
    if response.status_code in (403, 404):
        return None
    response.raise_for_status()
    return response.json().get(model, {})


@cli.command()
@click.option(
    "-o",
    "--output",
    type=click.Path(dir_okay=False, path_type=Path),
    required=True,
    help="Write the fixtures to this file.",
)
@click.option(
    "--models",
    "models_json",
    default=json.dumps(MODELS),
    show_default=True,
    help="Models as a JSON list.",
)
@click.option("--branch", default="main", show_default=True)
@click.option(
    "--max-runs",
    type=int,
    default=10,
    show_default=True,
    help="How many earlier runs to look through.",
)
@click.option(
    "--sources",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write which run the fixtures of each model come from as JSON.",
)
def fetch_baseline(
    output: Path,
    models_json: str,
    branch: str,
    max_runs: int,
    sources: Path | None,
) -> None:
    """Get the UI fixtures to compare a run with: the screens of the last nightly run.

    For each model, these are the screens of the last finished scheduled run on BRANCH
    that has them (its `fixtures.results.json` in the UI report). So every nightly run
    shows what changed since the one before, and its own screens are the baseline of
    the next one. Models that no recent run has screens for keep the base fixtures,
    tests/clear_signing_tests/fixtures.json.
    """
    models: list[str] = json.loads(models_json)
    try:
        runs = _github_get(
            f"repos/{FIRMWARE_REPO}/actions/workflows/{WORKFLOW}/runs"
            f"?branch={branch}&event=schedule&status=completed&per_page={max_runs}"
        )["workflow_runs"]
    except requests.HTTPError as e:
        # The workflow is not on the default branch yet.
        if e.response is None or e.response.status_code != 404:
            raise
        runs = []

    fixtures = json.loads(BASE_FIXTURES.read_text())
    used: dict[str, dict | None] = {}
    for model in models:
        for run in runs:
            run_fixtures = _run_fixtures(run["id"], model)
            if run_fixtures is None:
                continue
            fixtures[model] = run_fixtures
            used[model] = {
                "run_id": run["id"],
                "run_number": run["run_number"],
                "run_url": run["html_url"],
                "created_at": run["created_at"],
            }
            count = len(run_fixtures.get("clear_signing_tests", {}))
            click.echo(f"{model}: {count} tests from run {run['html_url']}")
            break
        else:
            used[model] = None
            click.echo(
                f"{model}: no run in the last {len(runs)}, using {BASE_FIXTURES.name}"
            )

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(fixtures, indent=0, sort_keys=True) + "\n")
    if sources:
        sources.parent.mkdir(parents=True, exist_ok=True)
        sources.write_text(json.dumps(used, indent=2) + "\n")


# --- summarize -------------------------------------------------------------------

SUMMARY_TEMPLATE = Path(__file__).resolve().parent / "summary.md.mako"
OVERVIEW_TEMPLATE = Path(__file__).resolve().parent / "overview.html.mako"
# Copied next to the overview: data.trezor.io allows no inline scripts.
OVERVIEW_SCRIPT = Path(__file__).resolve().parent / "overview.js"
# Uploaded next to the UI reports of the run, see the workflow.
OVERVIEW_URL = (
    "https://data.trezor.io/dev/firmware/ui_report/{run}/clear_signing_overview.html"
)
# The UI reports of a run. The page of a single test is {dir}/{test id}.html in it,
# see tests/ui_tests/reporting; the overview builds those links.
UI_REPORT_URL = "https://data.trezor.io/dev/firmware/ui_report/{run}/"
UI_GROUP = "clear_signing_tests"
# The actual screen hashes of each model, `tests/ui_tests/fixtures.results.json` copied
# into the results by the workflow.
SCREENS_GLOB = "fixtures.results.*.json"
# Longer lists are cut, the step summary has a size limit.
MAX_LINES = 300

# The result of a case on one model, for the HTML overview.
CLEAR_SIGNED = "clear_signed"
VAULT_FLOW = "vault_flow"
TEXT_NOT_FOUND = "text_not_found"
BLIND_NO_FORMAT = "blind_no_format"
BLIND = "blind"
ERROR = "error"
NOT_RUN = "not_run"


def _skipped_line(case: RegistryCase) -> str:
    """A skipped case, with the registry test file (descriptor) it comes from."""
    line = f"- `{case.test_id}` in `{case.test_file}`"
    if case.tx is not None:
        line += f": {len(case.tx.data)} bytes of calldata"
    return line


def _vault_flow(result: dict) -> bool:
    """Whether the firmware confirmed the transaction with its ERC-4626 vault flow.

    That flow shows its own texts, not those of the registry's descriptor, so the
    registry's expected texts are not looked for in it.
    """
    return any(
        name.startswith(VAULT_FLOW_BR_PREFIX) for name in result.get("br_names", [])
    )


def _case_status(case: RegistryCase, result: dict | None) -> str:
    if result is None:
        return NOT_RUN
    status = result["status"]
    if status == "blind":
        return BLIND if case.has_display_format else BLIND_NO_FORMAT
    if status == "clear_signed":
        if _vault_flow(result):
            return VAULT_FLOW
        return TEXT_NOT_FOUND if result.get("missing") else CLEAR_SIGNED
    return ERROR


def _ui_name(case: RegistryCase) -> str:
    """The name of a case in the UI tests, see `ui_tests.common.TestCase`.

    Its fixtures name is `{model}_{lang}_{name}`, its UI report page
    `{dir}/{model}_{lang}-{group}-{name}.html`.
    """
    name, group = _get_test_name_and_group(
        f"tests/{UI_GROUP}/test_registry.py::test_registry_case[{case.test_id}]"
    )
    assert group == UI_GROUP
    return name


def _read_screens(results_dir: Path) -> dict[str, dict[str, str]]:
    """The actual screen hashes: {model: {fixtures name: hash}}."""
    screens: dict[str, dict[str, str]] = {}
    for path in sorted(results_dir.glob(SCREENS_GLOB)):
        for model, groups in json.loads(path.read_text()).items():
            screens.setdefault(model, {}).update(groups.get(UI_GROUP, {}))
    return screens


def _ui_status(
    model: str, ui_name: str, screens: dict[str, dict[str, str]], fixtures: dict
) -> str | None:
    """How the screens of a case compare with those of the last run, as in the UI
    report: "unchanged" (passed), "changed" (failed) or "new"; None without screens."""
    fixtures_name = f"{model}_{LANG}_{ui_name}"
    actual = screens.get(model, {}).get(fixtures_name)
    if actual is None:
        return None
    expected = fixtures.get(model, {}).get(UI_GROUP, {}).get(fixtures_name)
    if expected is None:
        return "new"
    return "unchanged" if expected == actual else "changed"


@dataclass
class _ModelRow:
    model: str
    counts: Counter[str]
    report_url: str
    differing_url: str
    # the run whose screens this one was compared with, None for the base fixtures
    baseline: dict | None


@cli.command()
@click.option(
    "--inputs",
    "inputs_file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
)
@click.option(
    "--registry",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    required=True,
)
@click.option(
    "--definitions", required=True, help="Copy or URL of the dev definitions."
)
@click.option(
    "--results",
    "results_dir",
    type=click.Path(file_okay=False, path_type=Path),
    required=True,
)
@click.option(
    "--baseline",
    "baseline_file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="The `fetch-baseline --sources` file.",
)
@click.option(
    "--fixtures",
    "fixtures_file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="The `fetch-baseline -o` file, to tell which screens changed (HTML only).",
)
@click.option(
    "--html",
    "html_file",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Also write an HTML overview of all models to this file, and its script "
    "next to it (same name, .js).",
)
@click.option("--run-id", required=True)
@click.option(
    "--models", "models_json", required=True, help="Tested models as a JSON list."
)
def summarize(
    inputs_file: Path,
    registry: Path,
    definitions: str,
    results_dir: Path,
    baseline_file: Path | None,
    fixtures_file: Path | None,
    html_file: Path | None,
    run_id: str,
    models_json: str,
) -> None:
    """Summarize the test results as Markdown, for $GITHUB_STEP_SUMMARY.

    With --html, also write a page with the result of every case on every model, by
    provider and contract, uploaded next to the UI reports by the workflow.
    """
    inputs = json.loads(inputs_file.read_text())
    baseline = json.loads(baseline_file.read_text()) if baseline_file else {}
    fixtures = json.loads(fixtures_file.read_text()) if fixtures_file else {}
    models: list[str] = json.loads(models_json)
    cases = load_cases(registry, definitions_source(definitions))
    to_run = [case for case in cases if not case.skip_reason]
    results = read_results(results_dir) if results_dir.exists() else {}
    screens = _read_screens(results_dir) if results_dir.exists() else {}

    rows: list[_ModelRow] = []
    # test_id -> ["T3W1: error DataError: ...", ...]
    problems: dict[str, list[str]] = defaultdict(list)
    # test_id -> models; blind-signed although the dev definitions have a display format
    blind: dict[str, list[str]] = defaultdict(list)
    # test_id -> models; blind-signed, the dev definitions have no display format
    no_format: dict[str, list[str]] = defaultdict(list)
    # test_id -> (models, missing texts)
    not_found: dict[str, tuple[list[str], list[str]]] = {}
    # test_id -> model -> the case's result on the model, for the HTML overview
    overview: dict[str, dict[str, dict]] = defaultdict(dict)
    for model in models:
        model_results = results.get(model, {})
        counts: Counter[str] = Counter()
        for case in to_run:
            result = model_results.get(case.test_id)
            status = result["status"] if result else "not run"
            if status == "blind" and not case.has_display_format:
                status = "blind, no format"
            # each case in one column: clear-signed only with all texts found
            if status == "clear_signed" and result:
                if _vault_flow(result):
                    status = "vault flow"
                elif missing := result.get("missing"):
                    status = "text not found"
                    entry = not_found.setdefault(case.test_id, ([], missing))
                    entry[0].append(model)
            counts[status] += 1
            if status == "blind, no format":
                no_format[case.test_id].append(model)
            elif status == "blind":
                blind[case.test_id].append(model)
            elif status not in ("clear_signed", "vault flow", "text not found"):
                detail = (result or {}).get("message", "")
                problems[case.test_id].append(f"{model}: {status} {detail}".strip())

            if html_file:
                entry = {"status": _case_status(case, result)}
                if result and result.get("message"):
                    entry["message"] = result["message"]
                if result and result.get("missing"):
                    entry["missing"] = result["missing"]
                if fixtures_file and (
                    ui := _ui_status(model, _ui_name(case), screens, fixtures)
                ):
                    entry["ui"] = ui
                overview[case.test_id][model] = entry
        report_url, differing_url = (
            REPORT_URL.format(run=run_id, model=model, lang=LANG, job=JOB, page=page)
            for page in ("index.html", "differing_screens.html")
        )
        rows.append(
            _ModelRow(model, counts, report_url, differing_url, baseline.get(model))
        )

    # skip reason -> cases
    skipped: dict[str, list[str]] = defaultdict(list)
    for case in cases:
        if case.skip_reason:
            skipped[case.skip_reason].append(_skipped_line(case))
    summary = Template(filename=str(SUMMARY_TEMPLATE), strict_undefined=True).render(
        inputs=inputs,
        total=len(cases),
        run=len(to_run),
        rows=rows,
        skipped=sorted(skipped.items(), key=lambda item: -len(item[1])),
        problems=sorted(problems.items()),
        blind=sorted(blind.items()),
        no_format=sorted(no_format.items()),
        not_found=sorted(not_found.items()),
        max_lines=MAX_LINES,
        overview_url=OVERVIEW_URL.format(run=run_id) if html_file else None,
    )
    click.echo(summary, nl=False)

    if html_file:
        _write_overview(html_file, inputs, cases, rows, overview, run_id)


def _write_overview(
    html_file: Path,
    inputs: dict,
    cases: list[RegistryCase],
    rows: list[_ModelRow],
    overview: dict[str, dict[str, dict]],
    run_id: str,
) -> None:
    registry_url = (
        f"https://github.com/{inputs.get('registry_repo')}/blob/"
        f"{inputs.get('registry_sha')}/"
    )
    data = {
        "inputs": inputs,
        "run_id": run_id,
        "ui_report_url": UI_REPORT_URL.format(run=run_id),
        "ui_group": UI_GROUP,
        "lang": LANG,
        "run_url": (
            f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
            f"{os.environ.get('GITHUB_REPOSITORY', FIRMWARE_REPO)}/actions/runs/{run_id}"
        ),
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "models": [
            {
                "model": row.model,
                "report_url": row.report_url,
                "differing_url": row.differing_url,
                "baseline": row.baseline,
            }
            for row in rows
        ],
        "cases": [
            _overview_case(case, overview.get(case.test_id, {}), registry_url)
            for case in cases
        ],
    }
    # Safe inside <script>: no "</script>" or "<!--" in the registry's texts can end it.
    data_json = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    script_file = html_file.with_suffix(".js")
    template = Template(filename=str(OVERVIEW_TEMPLATE), strict_undefined=True)
    html_file.parent.mkdir(parents=True, exist_ok=True)
    # render_unicode() always returns str, despite its annotation
    html_file.write_text(
        str(template.render_unicode(data_json=data_json, script_name=script_file.name))
    )
    shutil.copyfile(OVERVIEW_SCRIPT, script_file)


def _overview_case(
    case: RegistryCase, models: dict[str, dict], registry_url: str
) -> dict:
    # The missing texts are usually the same on all models: keep them only once.
    missing = [entry.get("missing") for entry in models.values()]
    shared_missing = (
        missing[0] if missing and missing.count(missing[0]) == len(missing) else None
    )
    if shared_missing:
        models = {
            model: {k: v for k, v in entry.items() if k != "missing"}
            for model, entry in models.items()
        }
    return {
        "id": case.test_id,
        "entity": case.entity,
        "contract": case.descriptor.removeprefix("calldata-"),
        "description": case.description,
        "file_url": registry_url + case.test_file,
        "to": case.tx.to if case.tx else None,
        "selector": case.tx.data[:4].hex() if case.tx else None,
        "has_format": case.has_display_format,
        "skip": case.skip_reason,
        "ui_name": _ui_name(case),
        "missing": shared_missing,
        "models": models,
    }


if __name__ == "__main__":
    cli()
