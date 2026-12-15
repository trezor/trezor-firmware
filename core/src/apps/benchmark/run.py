from typing import TYPE_CHECKING

from .benchmark import run_benchmark
from .benchmarks import benchmarks

if TYPE_CHECKING:
    from trezor.messages import BenchmarkResult, BenchmarkRun

    from .benchmark import Benchmark


def _screen(name: str, benchmark: Benchmark) -> tuple[str, str]:
    """Title and text naming the benchmark: its own, or from the name. The
    last two path segments go on their own lines (no name broken mid-word),
    the rest into the title."""
    screen = getattr(benchmark, "screen", None)
    if screen is not None:
        return screen()
    parts = name.split("/")
    if parts[0] == "crypto":
        parts = parts[1:]
    return " ".join(parts[:-2]) or "Benchmark", "\n".join(parts[-2:])


async def run(msg: BenchmarkRun) -> BenchmarkResult:
    from trezor.ui.layouts.progress import progress

    benchmark_name = msg.name
    if benchmark_name is None:
        raise ValueError("Benchmark not found")

    benchmark = benchmarks.get(benchmark_name)
    if benchmark is None and benchmark_name.startswith("slh/"):
        # Listed by groups, built on request (slh.resolve).
        from .slh import resolve

        benchmark = resolve(benchmark_name)
    if benchmark is None:
        raise ValueError("Benchmark not found")

    # Shown for as long as the benchmark runs; drawn before the timer
    # starts, so it does not count.
    title, text = _screen(benchmark_name, benchmark)
    progress(text, title=title).report(0)

    run_usb_stopped = getattr(benchmark, "run_usb_stopped", None)
    if run_usb_stopped is not None and getattr(benchmark, "usb_stopped", False):
        return run_usb_stopped(benchmark_name)
    return run_benchmark(benchmark)
