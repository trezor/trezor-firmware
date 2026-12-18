#!/usr/bin/env python3
from __future__ import annotations

import datetime
import enum
import re
import subprocess
from collections.abc import Iterable, Iterator
from pathlib import Path

import click
import tomllib

LINK_RE = re.compile(r"\[#(\d+)\]")
# Markdown strips surrounding whitespace from reference labels, so "[#123 ]"
# also refers to the "[#123]" link definition.
LINK_LABEL_RE = re.compile(r"\[\s*#(\d+)\s*\]")
ISSUE_URL = "https://github.com/trezor/trezor-firmware/pull/{issue}"

VERSION_HEADER_RE = re.compile(r"## \[([.0-9]+)\]")
DIFF_LINK = "[{new}]: https://github.com/trezor/trezor-firmware/compare/{tag_prefix}{old}...{tag_prefix}{new}\n"

MODELS_RE = re.compile(r"\[([A-Z0-9]{4})(,[A-Z0-9]{4})*\][ ]?")
INTERNAL_MODELS = ("T2T1", "T2B1", "T3B1", "T3T1", "T3W1", "D001")
INTERNAL_MODELS_SKIP = ("D001",)
MODELS_MIN_VERSION = {
    "T2B1": "2.6.3",
    "T3B1": "2.8.3",
    "T3T1": "2.7.2",
    "T3W1": "2.9.3",
}

ROOT = Path(__file__).parent.parent.resolve()

# Crates published on crates.io: their release version must be the one in
# Cargo.toml, and its semver bump must cover the released fragments.
CARGO_PROJECTS = (
    ROOT / "sdk/crates/trezor-app-build",
    ROOT / "sdk/crates/trezor-app-sdk",
    ROOT / "sdk/crates/trezor-app-tool",
)

# Source of truth for all managed changelogs in this repository.
# Please extend it when adding a new project with a managed changelog.
KNOWN_PROJECTS = (
    ROOT / "core",
    ROOT / "core/embed/projects/boardloader",
    ROOT / "core/embed/projects/bootloader",
    ROOT / "core/embed/projects/bootloader_ci",
    ROOT / "core/embed/projects/prodtest",
    ROOT / "legacy/bootloader",
    ROOT / "legacy/firmware",
    ROOT / "legacy/intermediate_fw",
    ROOT / "python",
    *CARGO_PROJECTS,
)

for project in KNOWN_PROJECTS:
    assert project.is_dir(), f"Project {project} does not exist"

IGNORED_FILES = (".gitignore", ".keep")

SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


class Bump(enum.IntEnum):
    """What a release may contain, by semver."""

    PATCH = 0
    FEATURE = 1
    BREAKING = 2


# fragment types that need more than a patch release
BREAKING_TYPES = ("incompatible", "removed")
FEATURE_TYPES = ("added", "changed", "deprecated")


def linkify_changelog(
    changelog_file: Path, only_check: bool = False, drop_unused: bool = False
) -> bool:
    links = {}
    orig_links = {}
    referenced = set()
    result_lines = []

    with open(changelog_file, "r+") as changelog:
        for line in changelog:
            m = LINK_RE.match(line)
            if m:  # line *starts with* issue identifier
                # keep existing links as-is
                orig_links[int(m[1])] = line.replace(m[0] + ": ", "").strip()
            else:
                for issue in LINK_RE.findall(line):
                    links[int(issue)] = ISSUE_URL.format(issue=issue)
                referenced.update(int(issue) for issue in LINK_LABEL_RE.findall(line))
                result_lines.append(line)

        if only_check:
            missing_links = set(links.keys()) - set(orig_links.keys())
            if missing_links:
                click.echo(f"missing links: {missing_links}")
                return False
            else:
                return True

        if drop_unused:
            # keep only the existing links that are referenced in the text
            orig_links = {k: v for k, v in orig_links.items() if k in referenced}
        links.update(orig_links)

        changelog.seek(0)
        changelog.truncate(0)
        for line in result_lines:
            changelog.write(line)
        for marker, url in sorted(links.items()):
            changelog.write(f"[#{marker}]: {url}\n")

    return True


def linkify_gh_diff(changelog_file: Path, tag_prefix: str) -> None:
    linkified = False
    versions = []
    result_lines = []

    with open(changelog_file, "r+") as changelog:
        for line in changelog:
            m = VERSION_HEADER_RE.match(line)
            if m:
                versions.append(m[1])
            result_lines.append(line)

        changelog.seek(0)
        changelog.truncate(0)
        for line in result_lines:
            changelog.write(line)
            if not linkified and VERSION_HEADER_RE.match(line):
                changelog.write(
                    DIFF_LINK.format(
                        tag_prefix=tag_prefix, new=versions[0], old=versions[1]
                    )
                )
                linkified = True


def _expected_day_suffix(day: int) -> str:
    if 11 <= day <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


def validate_date(date: str, project: Path) -> None:
    _MONTHS = (
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    )
    _DATE_DAY_SUFFIX_RE = re.compile(
        r"^([1-9]|[12][0-9]|3[01])(st|nd|rd|th) (" + "|".join(_MONTHS) + r") \d{4}$"
    )
    m = _DATE_DAY_SUFFIX_RE.match(date)
    if not m:
        raise click.BadParameter(
            "Expected format: '18th March 2026'.", param_hint="--date"
        )
    day = int(m.group(1))
    suffix = m.group(2)
    expected_suffix = _expected_day_suffix(day)
    if suffix != expected_suffix:
        raise click.BadParameter(
            f"Invalid day suffix '{day}{suffix}', expected '{day}{expected_suffix}'.",
            param_hint="--date",
        )


def current_date(project: Path) -> str:
    today = datetime.datetime.now()
    daysuffix = _expected_day_suffix(today.day)
    return today.strftime(f"%-d{daysuffix} %B %Y")


def filter_changelog(changelog_file: Path, internal_name: str) -> None:
    def filter_line(line: str) -> str | None:
        m = MODELS_RE.search(line)
        if not m:
            return line
        if internal_name in m[0]:
            return MODELS_RE.sub("", line, count=1)
        else:
            return None

    destination_file = changelog_file.with_suffix(f".{internal_name}.md")
    min_version = MODELS_MIN_VERSION.get(internal_name)
    with (
        open(changelog_file, "r") as changelog,
        open(destination_file, "w") as destination,
    ):
        reached_min = False
        for line in changelog:
            version = VERSION_HEADER_RE.match(line)
            if version:
                if reached_min:
                    break
                if min_version and version.group(1) == min_version:
                    reached_min = True
            res = filter_line(line)
            if res is not None:
                destination.write(res)

        # Copy the link definitions skipped by the truncation, so that the links
        # keep their URLs from the main changelog
        for line in changelog:
            if LINK_RE.match(line):
                destination.write(line)

    # Drop empty sub-sections
    destination_file.write_text(re.sub(r"### .*\n\n", "", destination_file.read_text()))

    # Ensure issue links are present, and drop links copied from the main
    # changelog that the model doesn't use
    linkify_changelog(destination_file, drop_unused=True)


def _iter_fragments(project: Path) -> Iterator[Path]:
    fragments_dir = project / ".changelog.d"
    files = (f for f in fragments_dir.iterdir() if f.is_file())
    for fragment in files:
        if fragment.name in IGNORED_FILES:
            continue
        yield fragment


def check_fragments_style(project: Path) -> None:
    success = True
    for fragment in _iter_fragments(project):
        fragment_text = fragment.read_text().strip()
        if not fragment_text.endswith("."):
            click.echo(f"Changelog '{fragment}' must end with a period.")
            success = False
        if fragment_text.startswith("[") and not MODELS_RE.search(fragment_text):
            click.echo(f"Wrong model specifier in '{fragment}'")
            success = False

    if not success:
        raise click.ClickException(f"Changelog style error: {project}")
    else:
        click.echo(f"Changelog style OK: {project}")


def fix_fragments_style(project: Path) -> None:
    for fragment in _iter_fragments(project):
        fragment_text = fragment.read_text().rstrip()
        if not fragment_text.endswith("."):
            fragment.write_text(fragment_text + ".\n")
            click.echo(f"Changelog '{fragment}' style fixed.")


def generate_filtered(project: Path, changelog: Path) -> None:
    if project.parts[-1] != "core":
        return

    for internal_name in INTERNAL_MODELS:
        if internal_name in INTERNAL_MODELS_SKIP:
            continue
        filter_changelog(changelog, internal_name)


def parse_semver(version: str) -> tuple[int, int, int]:
    m = SEMVER_RE.match(version)
    if not m:
        raise click.ClickException(f"Version must be MAJOR.MINOR.PATCH: {version}")
    major, minor, patch = m.groups()
    return int(major), int(minor), int(patch)


def release_bump(old: str, new: str) -> Bump:
    """What a release of `new` after `old` may contain, by Cargo's semver
    rules: the leftmost non-zero component is the major one, so `0.y.z` can
    break the API in `y` and add features in `z`, and `0.0.z` breaks it in
    every release."""
    old_v, new_v = parse_semver(old), parse_semver(new)
    if new_v <= old_v:
        raise click.ClickException(f"Version {new} must be above {old}.")
    if old_v[0] > 0:
        if new_v[0] != old_v[0]:
            return Bump.BREAKING
        return Bump.FEATURE if new_v[1] != old_v[1] else Bump.PATCH
    if old_v[1] > 0:
        if new_v[:2] != old_v[:2]:
            return Bump.BREAKING
        return Bump.FEATURE
    return Bump.BREAKING


def fragment_type(fragment: Path) -> str:
    # `1234.fixed` or `1234.fixed.1`
    return fragment.name.split(".")[1]


def required_bump(fragment_types: Iterable[str]) -> Bump:
    """The smallest release that may ship fragments of these types."""
    types = set(fragment_types)
    if types & set(BREAKING_TYPES):
        return Bump.BREAKING
    if types & set(FEATURE_TYPES):
        return Bump.FEATURE
    return Bump.PATCH


def cargo_version(project: Path) -> str:
    with open(project / "Cargo.toml", "rb") as f:
        return tomllib.load(f)["package"]["version"]


def last_release(changelog: Path) -> str | None:
    """The newest version in `changelog`, `None` before the first release."""
    for line in changelog.read_text().splitlines():
        if m := VERSION_HEADER_RE.match(line):
            return m[1]
    return None


def check_cargo_release(project: Path, version: str) -> None:
    """Fails unless `version` is in Cargo.toml and its bump covers the
    fragments."""
    if version != cargo_version(project):
        raise click.ClickException(
            f"Set the version in {project / 'Cargo.toml'} to {version} first."
        )
    previous = last_release(project / "CHANGELOG.md")
    if previous is None:
        return
    bump = release_bump(previous, version)
    types = sorted({fragment_type(f) for f in _iter_fragments(project)})
    needed = required_bump(types)
    if bump < needed:
        raise click.ClickException(
            f"{previous} -> {version} is a {bump.name} release, but the "
            f"fragments ({', '.join(types)}) need a {needed.name} one."
        )


def check_cargo_version(project: Path) -> None:
    """Fails if Cargo.toml was bumped without a release in the changelog."""
    previous = last_release(project / "CHANGELOG.md")
    version = cargo_version(project)
    if previous is not None and version != previous:
        raise click.ClickException(
            f"{project / 'Cargo.toml'} has version {version}, but the last "
            f"release in CHANGELOG.md is {previous}: bump it only when releasing."
        )


@click.group()
def cli() -> None:
    pass


@cli.command()
def check() -> None:
    """Check the style of all changelog fragments, and that crate versions
    match their changelogs."""
    for project in KNOWN_PROJECTS:
        check_fragments_style(project)
    for project in CARGO_PROJECTS:
        check_cargo_version(project)


@cli.command()
def style() -> None:
    """Fix the style of all changelog fragments."""
    for project in KNOWN_PROJECTS:
        fix_fragments_style(project)


@cli.command()
@click.argument(
    "project",
    type=click.Path(
        exists=True,
        dir_okay=True,
        file_okay=False,
        resolve_path=True,
        path_type=Path,
    ),
)
@click.argument(
    "version",
    type=str,
    required=False,
)
@click.option("--date", help="Specify release date (default: today).")
@click.option(
    "--check", is_flag=True, help="Dry run, do not actually create changelog."
)
@click.option(
    "--only-models",
    is_flag=True,
    help="Only regenerate the model-changelogs from the main one.",
)
def generate(
    project: Path,
    version: str | None,
    date: str | None,
    check: bool,
    only_models: bool,
) -> None:
    """Generate changelog for given project (core, python, legacy/firmware,
    legacy/bootloader).

    - Run towncrier to assemble changelog from fragments in .changelog.d/.

    - Find all occurences of "[#123]" in text, and add a Markdown link to the
      referenced issue.

    - Tell git to stage changed files.
    """
    if project not in KNOWN_PROJECTS:
        try:
            path_for_print = project.relative_to(ROOT)
        except ValueError:
            raise click.ClickException(
                f"Paths outside the repository are not supported (path was: {project})."
            )
        raise click.ClickException(
            f"Please add '{path_for_print}' to `KNOWN_PROJECTS` to be part of our managed changelogs."
        )

    changelog = project / "CHANGELOG.md"

    if not changelog.exists():
        raise click.ClickException(f"{changelog} not found")

    if version is None:
        if not check and not only_models:
            raise click.ClickException("Version argument is required.")
        version = "unreleased"

    if date is None:
        date = current_date(project)
    else:
        validate_date(date, project)

    if only_models:
        generate_filtered(project, changelog)
        return

    if project in CARGO_PROJECTS and version != "unreleased":
        check_cargo_release(project, version)

    args = ["towncrier", "build", "--yes", "--version", version, "--date", date]
    if check:
        args.append("--draft")
    subprocess.run(args, cwd=project, check=True)

    if not check:
        linkify_changelog(changelog)

        # python changelog has links to github diffs
        if project.parts[-1] == "python":
            linkify_gh_diff(changelog, tag_prefix="python/v")

        # core changelog for each model
        generate_filtered(project, changelog)

        # towncrier calls git add before we do linkification, stage the changes too
        subprocess.run(["git", "add", changelog], check=True)


if __name__ == "__main__":
    cli()
