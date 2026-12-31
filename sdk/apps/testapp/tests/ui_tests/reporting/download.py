from __future__ import annotations

import io
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import requests

RECORDS_WEBSITE = "https://data.trezor.io/dev/firmware/ui_tests/"
MASTER_WEBSITE = "https://raw.githubusercontent.com/trezor/trezor-firmware/master/"
FIXTURES_CURRENT = Path(__file__).resolve().parent.parent / "fixtures.json"
# (connect, read) in seconds, so a stalled server can't block the report
DOWNLOAD_TIMEOUT = (10, 60)


def fetch_recorded(hash: str, path: Path) -> None:
    zip_src = RECORDS_WEBSITE + hash + ".zip"

    r = requests.get(zip_src, timeout=DOWNLOAD_TIMEOUT)
    if not r.ok:
        raise RuntimeError(f"No such recorded collection was found on '{zip_src}'.")

    # Extract next to `path`, then replace it: no stale screens from an older
    # collection, and `path` stays as it was if extraction fails
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{path.name}-", dir=path.parent))
    try:
        with zipfile.ZipFile(io.BytesIO(r.content), "r") as z:
            z.extractall(tmp)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    shutil.rmtree(path, ignore_errors=True)
    tmp.rename(path)


class MasterFixturesMissing(Exception):
    """Master has no fixtures for this app yet."""


def fixtures_master_url() -> str:
    """URL of this app's fixtures.json on master."""
    for root in FIXTURES_CURRENT.parents:
        if (root / ".git").exists():
            return MASTER_WEBSITE + FIXTURES_CURRENT.relative_to(root).as_posix()
    raise RuntimeError(f"{FIXTURES_CURRENT} is not in a git checkout")


def fetch_fixtures_master() -> dict[str, Any]:
    url = fixtures_master_url()
    r = requests.get(url, timeout=DOWNLOAD_TIMEOUT)
    if r.status_code == 404:
        raise MasterFixturesMissing(url)
    r.raise_for_status()
    return r.json()
