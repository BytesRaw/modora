# modora-speedups

Optional native code for Modora (PLAN P9.3, ARCHITECTURE §12), built with PyO3 and maturin.
Every function has a pure-Python twin in `modora.tools._py_speedups` and both pass the same
tests (`packages/modora/tests/tools/test_speedups.py`); Modora picks this package when it is
installed **and** measured faster than the Python one (`NATIVE_FASTER` in
`modora.tools.speedups`), unless `MODORA_NO_SPEEDUPS=1`.

`encode_rows` (rows → a JSON array of objects, ARCHITECTURE §12) is the first candidate:
22.3 ms for 10,000 rows × 6 columns against 15.8 ms for dicts + orjson, so Modora keeps the
Python version. It stays here as the tested example of the build and test pipeline.

```bash
cd packages/modora-speedups
uvx maturin build --release            # needs a Rust toolchain (rustup)
uv pip install target/wheels/modora_speedups-*.whl
```

It is not a member of the uv workspace, so `uv sync` never needs Rust; CI builds wheels for
Linux, Windows and macOS with `maturin-action`. Only hot spots measured by profiling go here,
and none of them in field descriptors, recordset iteration or business logic.
