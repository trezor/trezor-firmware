import os
import shutil
import sys
from collections.abc import Iterable
from multiprocessing import Pool
from pathlib import Path

import click

ROOT = Path(__file__).resolve().parent.parent
# Optional env `UI_APP_ROOT`: path (relative to ROOT) of the app whose
# `tests/ui_tests` package to prepare. Defaults to the repo root, i.e. Core's own
# tests. Used to also prepare reports for a modular app's tests (e.g.
# `sdk/apps/tron`), whose `tests/ui_tests/common.py` is a self-contained copy
# with a simpler fixtures schema (no `group` level).
APP_ROOT = (ROOT / os.environ.get("UI_APP_ROOT", ".")).resolve()

sys.path.insert(0, str(APP_ROOT))
from tests.ui_tests.common import TestResult, get_current_fixtures  # isort:skip

FIXTURES = get_current_fixtures()


def compute_hash(result: TestResult) -> TestResult | None:
    if not result.passed or result.expected_hash != result.actual_hash:
        print("WARNING: skipping failed test", result.test.id)
        return None

    actual_hash = result.actual_hash
    model_fixtures = FIXTURES.get(result.test.model, {})
    group = getattr(result.test, "group", None)
    if group is not None:
        model_fixtures = model_fixtures.get(group, {})
    expected_hash = model_fixtures.get(result.test.fixtures_name)
    assert result.expected_hash == actual_hash
    assert expected_hash == actual_hash
    return result


def create_zip(item: tuple[str, TestResult]) -> None:
    archive_path, result = item
    shutil.make_archive(archive_path, "zip", result.test.actual_dir)


@click.command()
@click.option(
    "--all",
    "all_screens",
    is_flag=True,
    help="Archive the screens of every test, also the failed and the new ones. For "
    "tests whose next run compares with this one (tests/clear_signing_tests), so "
    "that its report can download these screens to show the differences.",
)
def main(all_screens: bool) -> None:
    with Pool() as pool:
        all_results = list(TestResult.recent_results())
        print(f"Hashing {len(all_results)} results")
        checked: Iterable[TestResult | None]
        if all_screens:
            checked = all_results
        else:
            # skip failed tests
            checked = pool.imap_unordered(compute_hash, all_results)
        # deduplicate results by `actual_hash`
        results_map = {
            str(ROOT / "ci/ui_test_records" / result.actual_hash): result
            for result in checked
            if result is not None
        }
        print(f"Creating {len(results_map)} ZIP files")
        for _ in pool.imap_unordered(create_zip, results_map.items()):
            pass


if __name__ == "__main__":
    main()
