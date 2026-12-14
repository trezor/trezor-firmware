#!/usr/bin/env python3
from __future__ import annotations

import json
import logging
import os
import platform
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TextIO

import click

import trezorlib.debuglink
import trezorlib.device
from trezorlib._internal.emulator import MAX_PORT_OFFSET, CoreEmulator, TropicModel
from trezorlib.cli.debug import record_screen
from trezorlib.testing import translations

try:
    import inotify.adapters
except Exception:
    inotify = None


HERE = Path(__file__).resolve().parent
MICROPYTHON = HERE / "build" / "artifacts" / "latest" / "firmware-emu"
TROPIC_MODEL_CONFIG = (
    HERE.parent / "tests" / "tropic_model" / "firmware_config" / "current.yml"
)
SRC_DIR = HERE / "src"

PROFILE_BASE = Path.home() / ".trezoremu"

TREZOR_STORAGE_FILES = (
    CoreEmulator.STORAGE_FILENAME,
    CoreEmulator.SDCARD_FILENAME,
)


def run_command_with_emulator(emulator: CoreEmulator, command: list[str]) -> int:
    with emulator:
        # first start the subprocess
        process = subprocess.Popen(command)
        # After the subprocess is started, ignore SIGINT in parent
        # (so that we don't need to handle KeyboardInterrupts)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        # SIGINTs will be sent to all children by the OS, so we should be able to safely
        # wait for their exit.
        return process.wait()


def run_emulator(emulator: CoreEmulator) -> int:
    with emulator:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        return emulator.wait()


def watch_emulator(emulator: CoreEmulator) -> int:
    assert inotify is not None
    watch = inotify.adapters.InotifyTree(str(SRC_DIR))
    try:
        for ev in watch.event_gen(yield_nones=False):
            assert ev is not None
            type_names = ev[1]
            if "IN_CLOSE_WRITE" in type_names:
                emulator.restart()
    except KeyboardInterrupt:
        emulator.stop()
    return 0


def run_debugger(
    emulator: CoreEmulator,
    gdb_script_file: str | Path | None,
    valgrind: bool = False,
    run_command: list[str] | None = None,
    tropic_model: TropicModel | None = None,
) -> None:
    os.chdir(emulator.workdir)
    env = emulator.make_env()
    if valgrind:
        dbg_command = [
            "valgrind",
            "-v",
            "--tool=callgrind",
            "--read-inline-info=yes",
            str(emulator.executable),
        ] + emulator.make_args()
    elif platform.system() == "Darwin":
        env["PATH"] = "/usr/bin"
        dbg_command = [
            "lldb",
            "-f",
            str(emulator.executable),
            "--",
        ] + emulator.make_args()
    else:
        # Optionally run a gdb script from a file
        if gdb_script_file is None:
            dbg_command = ["gdb"]
        else:
            dbg_command = ["gdb", "-x", str(HERE / gdb_script_file)]
        dbg_command += ["--args", str(emulator.executable)]
        dbg_command += emulator.make_args()

    if not run_command:
        if tropic_model and tropic_model.process and tropic_model.process.pid:
            click.echo(
                f"Warning: Tropic01 model (PID {tropic_model.process.pid}) left running",
                err=True,
            )
        os.execvpe(dbg_command[0], dbg_command, env)
    else:
        dbg_process = subprocess.Popen(dbg_command, env=env)
        run_process = subprocess.Popen(run_command, env=env, shell=True)
        rc = run_process.wait()
        dbg_process.send_signal(signal.SIGINT)
        sys.exit(rc)


def _from_env(name: str) -> bool:
    return os.environ.get(name) == "1"


@click.command(
    context_settings=dict(ignore_unknown_options=True, allow_interspersed_args=False)
)
@click.option(
    "-a",
    "--disable-animation/--enable-animation",
    default=_from_env("TREZOR_DISABLE_ANIMATION"),
    help="Disable animation",
)
@click.option(
    "-c",
    "--command",
    "run_command",
    is_flag=True,
    help="Run command while emulator is running",
)
@click.option(
    "-d",
    "--production/--no-production",
    default=_from_env("PYOPT"),
    help="Production mode (debuglink disabled)",
)
@click.option(
    "-D", "--debugger", is_flag=True, help="Run emulator in debugger (gdb/lldb)"
)
@click.option("-e", "--erase", is_flag=True, help="Erase profile before running")
@click.option(
    "--display-scale",
    type=click.FloatRange(0.25, 16),
    default=1,
    show_default=True,
    help="Scale emulator window by this factor, e.g. 0.5 for half size",
)
@click.option(
    "--executable",
    type=click.Path(exists=True, dir_okay=False),
    default=os.environ.get("MICROPYTHON"),
    help="Alternate emulator executable",
)
@click.option(
    "--emulator-properties",
    is_flag=True,
    help="Print the emulator's build properties as JSON and exit",
)
@click.option(
    "-g",
    "--profiling/--no-profiling",
    default=_from_env("TREZOR_PROFILING"),
    help="Run with profiler wrapper",
)
@click.option(
    "-G",
    "--alloc-profiling/--no-alloc-profiling",
    default=_from_env("TREZOR_MEMPERF"),
    help="Profile memory allocation (requires special micropython build)",
)
@click.option(
    "-h",
    "--headless",
    is_flag=True,
    help="Headless mode (no display, disables animation)",
)
@click.option("--heap-size", metavar="SIZE", default="20M", help="Configure heap size")
@click.option(
    "-l",
    "--lang",
    type=click.Choice(translations.LANGUAGES),
    help="Set device language (e.g. cs)",
)
@click.option("--main", help="Path to python main file")
@click.option(
    "--mnemonic",
    "mnemonics",
    multiple=True,
    help="Initialize device with given mnemonic. Specify multiple times for Shamir shares.",
)
@click.option(
    "--log-memory/--no-log-memory",
    default=_from_env("TREZOR_LOG_MEMORY"),
    help="Print memory usage after workflows",
)
@click.option(
    "-o",
    "--output",
    type=click.File("w"),
    default="-",
    help="Redirect emulator output to file",
)
@click.option("-p", "--profile", metavar="NAME", help="Profile name or path")
@click.option(
    "-P",
    "--port",
    metavar="PORT",
    type=click.IntRange(1, 65535 - MAX_PORT_OFFSET),
    default=int(os.environ.get("TREZOR_UDP_PORT", 0)) or None,
    help="UDP port number",
)
@click.option("-q", "--quiet", is_flag=True, help="Silence emulator output")
@click.option(
    "-r",
    "--record-dir",
    help="Directory where to record screen changes",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
)
@click.option(
    "-s",
    "--slip0014",
    is_flag=True,
    help="Initialize device with SLIP-14 seed (all all all...)",
)
@click.option(
    "--experimental",
    is_flag=True,
    help="With -s or -m, also enable experimental features (WARD needs them)",
)
@click.option(
    "-S",
    "--script-gdb-file",
    type=click.Path(exists=True, dir_okay=False),
    help="Run gdb with an init file",
)
@click.option(
    "-t", "--temporary-profile", is_flag=True, help="Create an empty temporary profile"
)
@click.option(
    "--tropic-emulator/--no-tropic-emulator", default=None, help="Start Tropic01 model"
)
@click.option(
    "--tropic-emulator-config",
    type=click.Path(exists=True, dir_okay=False),
    default=TROPIC_MODEL_CONFIG,
    help="Tropic01 model configuration file",
)
@click.option(
    "--tropic-model-port",
    type=click.IntRange(1, 65535),
    default=None,
    help="Port of the Tropic01 model. Defaults to a free port for the auto-started model, or to 28992 for an externally managed one (--no-tropic-emulator).",
)
@click.option(
    "-V", "--valgrind", is_flag=True, help="Use valgrind instead of debugger (-D)"
)
@click.option("-w", "--watch", is_flag=True, help="Restart emulator if sources change")
@click.option(
    "-X",
    "--extra-arg",
    "extra_args",
    multiple=True,
    help="Extra argument to pass to micropython",
)
@click.argument("command", nargs=-1, type=click.UNPROCESSED)
def cli(
    disable_animation: bool,
    run_command: bool,
    production: bool,
    debugger: bool,
    erase: bool,
    display_scale: float,
    executable: str | Path,
    emulator_properties: bool,
    profiling: bool,
    alloc_profiling: bool,
    headless: bool,
    heap_size: str,
    lang: str | None,
    main: str,
    mnemonics: list[str],
    log_memory: bool,
    profile: str,
    port: int,
    output: TextIO | None,
    quiet: bool,
    record_dir: Path | None,
    slip0014: bool,
    experimental: bool,
    script_gdb_file: str | Path | None,
    temporary_profile: bool,
    tropic_emulator: bool | None,
    tropic_emulator_config: Path,
    tropic_model_port: int | None,
    valgrind: bool,
    watch: bool,
    extra_args: list[str],
    command: list[str],
) -> None:
    """Run the trezor-core emulator.

    If -c is specified, extra arguments are treated as a command that is executed with
    the running emulator. This command can access the following environment variables:

    \b
    TREZOR_PROFILE_DIR - path to storage directory
    TREZOR_PATH - trezorlib connection string
    TREZOR_UDP_PORT - UDP port on which the emulator listens
    TREZOR_FIDO2_UDP_PORT - UDP port for FIDO2

    By default, emulator output goes to stdout. If silenced with -q, it is redirected
    to $TREZOR_PROFILE_DIR/trezor.log. You can also specify a custom path with -o.

    This emulator is for development purposes only. Any other usage of the emulator is
    discouraged. Doing so runs the risk of losing funds. It uses a pseudo random number
    generator, and thus no guarantee on its entropy is made. Security and hardening
    efforts are only made available on physical Trezor hardware.

    """
    if executable:
        executable = Path(executable)
    else:
        executable = MICROPYTHON

    if command and not run_command:
        raise click.ClickException("Extra arguments found. Did you mean to use -c?")

    if run_command and not command:
        raise click.ClickException("No command to run with -c.")

    if watch and (command or debugger):
        raise click.ClickException("Cannot use -w together with -c or -D")

    if watch and inotify is None:
        raise click.ClickException("inotify module is missing, install with pip")

    if main and (profiling or alloc_profiling):
        raise click.ClickException("Cannot use --main and -g together")

    if slip0014 and mnemonics:
        raise click.ClickException("Cannot use -s and --mnemonic together")

    if experimental and not (slip0014 or mnemonics):
        raise click.ClickException(
            "--experimental needs a seed to set up: use -s or --mnemonic"
        )

    if slip0014:
        mnemonics = [" ".join(["all"] * 12)]

    if mnemonics and debugger:
        raise click.ClickException("Cannot load mnemonics when running in debugger")

    if mnemonics and production:
        raise click.ClickException("Cannot load mnemonics in production mode")

    if lang and (debugger or valgrind):
        raise click.ClickException("Cannot set language when running in debugger")

    if lang and production:
        raise click.ClickException("Cannot set language in production mode")

    if profiling or alloc_profiling:
        main_args = ["-m", "prof"]
    elif main:
        main_args = [main]
    else:
        main_args = ["-m", "main"]

    if profile and temporary_profile:
        raise click.ClickException("Cannot use -p and -t together")

    tempdir = None
    if profile:
        if "/" in profile:
            profile_dir = Path(profile)
        else:
            profile_dir = PROFILE_BASE / profile

    elif temporary_profile:
        tempdir = tempfile.TemporaryDirectory(prefix="trezor-emulator-")
        profile_dir = Path(tempdir.name)

    elif "TREZOR_PROFILE_DIR" in os.environ:
        profile_dir = Path(os.environ["TREZOR_PROFILE_DIR"])

    else:
        profile_dir = Path("/var/tmp")

    if quiet:
        output = None

    logger = logging.getLogger("trezorlib._internal.emulator")
    logger.setLevel(logging.INFO)
    logger.addHandler(logging.StreamHandler())

    emulator = CoreEmulator(
        executable,
        profile_dir,
        logfile=output,
        port=port,
        headless=headless,
        debug=not production,
        extra_args=extra_args,
        main_args=main_args,
        heap_size=heap_size,
        disable_animation=disable_animation,
        workdir=SRC_DIR,
        tropic_model_port=tropic_model_port,
        display_scale=display_scale,
    )

    if emulator_properties:
        properties = emulator.properties()
        if not properties:
            raise click.ClickException("Failed to read the emulator properties")
        click.echo(json.dumps(properties))
        return

    if erase:
        for entry in TREZOR_STORAGE_FILES:
            (profile_dir / entry).unlink(missing_ok=True)

    emulator_env = dict(
        TREZOR_PATH=f"udp:127.0.0.1:{emulator.port}",
        TREZOR_PROFILE_DIR=str(profile_dir.resolve()),
        TREZOR_UDP_PORT=str(emulator.port),
        TREZOR_FIDO2_UDP_PORT=str(emulator.fido2_port()),
        TREZOR_SRC=str(SRC_DIR),
    )
    os.environ.update(emulator_env)
    for k, v in emulator_env.items():
        click.echo(f"{k}={v}")

    if log_memory:
        os.environ["TREZOR_LOG_MEMORY"] = "1"

    if alloc_profiling:
        os.environ["TREZOR_MEMPERF"] = "1"

    tropic_model = None
    tropic_emulator_needed = tropic_emulator
    if tropic_emulator_needed is None:
        tropic_emulator_needed = emulator.properties().get("tropic", False)
    if tropic_emulator_needed:
        tropic_model = TropicModel(
            profile_dir=str(profile_dir),
            configfile=tropic_emulator_config,
            port=tropic_model_port,
        )
        try:
            tropic_model.start()
        except Exception as exc:
            raise click.ClickException(
                f"Failed to start the Tropic01 model: {exc.__class__.__name__}: {exc}. "
                "Use --no-tropic-emulator to point the emulator at an external model."
            )
        # Without `--tropic-model-port`, the model reserved a free port while
        # the emulator still holds the default, so point the emulator at the
        # model. With the option, both already use it and this changes nothing.
        emulator.tropic_model_port = tropic_model.port
    if tropic_emulator is not None or tropic_emulator_needed:
        click.echo(f"TROPIC_MODEL_PORT={emulator.tropic_model_port}")
        os.environ["TROPIC_MODEL_PORT"] = str(emulator.tropic_model_port)

    if debugger or valgrind:
        run_debugger(emulator, script_gdb_file, valgrind, command, tropic_model)
        raise RuntimeError("run_debugger should not return")

    emulator.start()

    if mnemonics:
        if slip0014:
            label = "SLIP-0014"
        elif profile:
            label = profile_dir.name
        else:
            label = "Emulator"

        if emulator._client is None:
            raise click.ClickException(
                "This emulator build does not expose DebugLink, so it cannot initialize "
                "a mnemonic. Rebuild with --debug-link, or use --pyopt false which "
                "enables DebugLink by default."
            )
        emulator.client.wipe_device()
        trezorlib.debuglink.load_device(
            emulator.client.get_session(passphrase=None),
            mnemonics,
            pin=None,
            passphrase_protection=False,
            label=label,
        )
        if experimental:
            trezorlib.device.apply_settings(
                emulator.client.get_session(passphrase=None), experimental_features=True
            )

    if lang:
        try:
            session = emulator.client.get_session(passphrase=None)
        except RuntimeError:
            raise click.ClickException("Cannot set language: debuglink not available.")
        translations.set_language(session, lang)

    if record_dir:
        record_screen(emulator.transport, record_dir)

    if run_command:
        ret = run_command_with_emulator(emulator, command)
    elif watch:
        ret = watch_emulator(emulator)
    else:
        ret = run_emulator(emulator)

    if tropic_model:
        try:
            tropic_model.stop()
        except Exception as exc:
            click.echo(
                f"Error stopping Tropic01 model: {exc.__class__.__name__}: {exc}",
                err=True,
            )

    if tempdir is not None:
        tempdir.cleanup()
    sys.exit(ret)


if __name__ == "__main__":
    cli()
