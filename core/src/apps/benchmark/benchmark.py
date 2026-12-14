import utime
from typing import TYPE_CHECKING

from trezor.messages import BenchmarkResult

if TYPE_CHECKING:
    from typing import Protocol

    class Benchmark(Protocol):
        def prepare(self) -> None: ...

        def run(self) -> None: ...

        def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult: ...


def run_benchmark(benchmark: Benchmark) -> BenchmarkResult:
    # At least 1 s of repetitions, unless the benchmark times one run.
    minimum_duration_us = getattr(benchmark, "minimum_duration_us", 1_000_000)
    benchmark.prepare()
    start_time_us = utime.ticks_us()
    repetitions = 0
    while True:
        benchmark.run()
        repetitions += 1
        duration_us = utime.ticks_diff(utime.ticks_us(), start_time_us)
        if duration_us >= minimum_duration_us:
            break
    return benchmark.get_result(duration_us, repetitions)
