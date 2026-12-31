#!/usr/bin/env python3

# Accepts the app's UI results from the latest local run into its fixtures.json
# (core's tests/update_fixtures.py updates core's fixtures instead)

import click

from ui_tests import update_fixtures


@click.command()
@click.option("-r", "--remove-missing", is_flag=True, help="Remove missing tests")
def main(remove_missing: bool) -> None:
    """Update fixtures file with results from latest local test run."""
    print("Updating from local test run...")
    changes_amount = update_fixtures(remove_missing)
    print(f"Updated fixtures.json with data from {changes_amount} tests.")


if __name__ == "__main__":
    main()
