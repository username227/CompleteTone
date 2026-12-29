# Optional artwork optimization feasibility

Fixture-only, explicit JPEG/PNG optimization with pinned stb sources; no
FFmpeg or TagLib required for the standalone target. Disabled by default in
the wider feasibility build.

See [checkpoint evidence](../../docs/checkpoints/0.11.3-artwork-optimization-feasibility.md)
for independent size/quality tests, embedding qualification, refusal cases
and unresolved color-management, security and padding-compaction policy.

```sh
cmake -S feasibility/artwork -B build/artwork-standalone
cmake --build build/artwork-standalone
ctest --test-dir build/artwork-standalone --output-on-failure
```

For offline source supply set `CT_STB_SOURCE_DIR` to a directory containing
all three exact pinned headers and LICENSE. Hash checks are mandatory.
Python/Pillow are test dependencies only; use `-DBUILD_TESTING=OFF` for
standalone compilation without them.
