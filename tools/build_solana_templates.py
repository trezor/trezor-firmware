# !/usr/bin/env python3
import json
import os
import subprocess
from pathlib import Path

import click
from mako.template import Template
from munch import Munch, munchify

HERE = Path(__file__).parent
ROOT = HERE.parent.resolve()

TEMPLATES = (
    ROOT / "common" / "defs" / "solana" / "programs.md.mako",
    ROOT / "core" / "src" / "apps" / "solana" / "transaction" / "instructions.py.mako",
    ROOT / "tests" / "device_tests" / "solana" / "construct" / "instructions.py.mako",
    ROOT / "core" / "tests" / "test_apps.solana.predefined_transaction.py.mako",
)

PROGRAMS_JSON = ROOT / "common" / "defs" / "solana" / "programs.json"


def ruff(source: str, dest_path: Path, *args: str) -> str:
    """Runs ruff on `source` as if it were the contents of `dest_path`."""
    result = subprocess.run(
        ["ruff", *args, "--quiet", "--stdin-filename", str(dest_path), "-"],
        input=source,
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if result.returncode != 0:
        raise click.ClickException(f"ruff {args[0]} failed:\n{result.stderr}")
    return result.stdout


def render_single(template_path: Path, programs: Munch) -> str:
    template = Template(filename=str(template_path.resolve()))
    result = str(template.render(programs=programs))
    if ".py" in template_path.suffixes:
        # the same lints as `make style_check`, the unfixable ones fail
        dest_path = template_path.with_suffix("")
        result = ruff(result, dest_path, "check", "--fix")
        result = ruff(result, dest_path, "format")
    return result


@click.command()
@click.option(
    "-c", "--check", is_flag=True, help="Check if the templates are up to date"
)
def build_templates(check: bool) -> None:
    programs = munchify(json.loads(PROGRAMS_JSON.read_text()))
    assert isinstance(programs, Munch)
    prog_stat = PROGRAMS_JSON.stat()
    instructions = sum(len(p.instructions) for p in programs.programs)
    print(
        f"{PROGRAMS_JSON.relative_to(ROOT)}: {len(programs.programs)} programs,"
        f" {instructions} instructions"
    )

    all_ok = True
    for template_path in TEMPLATES:
        assert template_path.suffix == ".mako"
        dest_path = template_path.with_suffix("")
        result = render_single(template_path, programs)

        if check:
            if result != dest_path.read_text():
                print(f"{dest_path} is out of date")
                all_ok = False

        else:
            tmpl_stat = template_path.stat()
            dest_path.write_text(result)
            os.utime(
                dest_path,
                ns=(
                    max(tmpl_stat.st_atime_ns, prog_stat.st_atime_ns),
                    max(tmpl_stat.st_mtime_ns, prog_stat.st_mtime_ns),
                ),
            )
            print(f"Rendered {dest_path.relative_to(ROOT)}")

    if not all_ok:
        raise click.ClickException("Some templates are out of date")


if __name__ == "__main__":
    build_templates()
