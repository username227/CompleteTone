# Optional artwork optimization feasibility

Fixture-only, explicit JPEG/PNG optimization with pinned stb and static Little CMS sources; no
FFmpeg or TagLib required for the standalone target. Disabled by default in
the wider feasibility build.

See [checkpoint evidence](../../docs/checkpoints/0.11.3-artwork-optimization-feasibility.md)
for the original experiment and the [follow-up qualification](../../docs/checkpoints/0.11.3-artwork-color-and-compaction-qualification.md) for color, EXIF orientation, byte caps, explicit storage reclamation, tests and remaining limitations.

```sh
cmake -S feasibility/artwork -B build/artwork-standalone
cmake --build build/artwork-standalone
ctest --test-dir build/artwork-standalone --output-on-failure
```

For offline source supply set `CT_STB_SOURCE_DIR` to a directory containing
all three exact pinned headers and LICENSE. Set `CT_LCMS_ARCHIVE` to the exact pinned Little CMS archive for offline configuration. Hash checks are mandatory. No extra shared image runtime libraries required.
Python/Pillow are test dependencies only; use `-DBUILD_TESTING=OFF` for
standalone compilation without them.
