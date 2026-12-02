"""The Rust host prover. Each replica owns one isolated WebAssembly instance."""

from __future__ import annotations

from functools import lru_cache
from importlib.resources import files
from threading import Lock
from typing import cast

import wasmtime


@lru_cache(maxsize=1)
def _module() -> tuple[wasmtime.Engine, wasmtime.Module]:
    data = files("trezorlib").joinpath("ward_prover.wasm").read_bytes()
    engine = wasmtime.Engine()
    return engine, wasmtime.Module(engine, data)


class Prover:
    def __init__(self) -> None:
        engine, module = _module()
        self.store = wasmtime.Store(engine)
        exports = wasmtime.Instance(self.store, module, []).exports(self.store)
        self.memory = cast(wasmtime.Memory, exports["memory"])
        self.functions = {
            key: value
            for key, value in exports.items()
            if isinstance(value, wasmtime.Func)
        }
        self.key = self.functions["key_ptr"](self.store)
        self.commit = self.functions["commit_ptr"](self.store)
        self.lock = Lock()

    def _write(self, pointer: int, value: bytes) -> None:
        if len(value) != 32:
            raise ValueError("WARD trie operands must be 32 bytes")
        self.memory.write(self.store, value, pointer)

    def set(self, key: bytes, digest: bytes) -> None:
        with self.lock:
            self._write(self.key, key)
            self._write(self.commit, digest)
            self.functions["set"](self.store)

    def remove(self, key: bytes) -> None:
        with self.lock:
            self._write(self.key, key)
            self.functions["remove"](self.store)

    def _read(self, operation: str) -> bytes:
        length = self.functions[operation](self.store)
        start = self.functions["output_ptr"](self.store)
        return bytes(self.memory.read(self.store, start, start + length))

    def root(self, rebuild: bool = False) -> bytes:
        with self.lock:
            return self._read("rebuild_root" if rebuild else "root")

    def proof(self, key: bytes) -> bytes:
        with self.lock:
            self._write(self.key, key)
            return self._read("prove")
