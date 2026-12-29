# Checkpoint 0.11 feasibility infrastructure

This is an isolated experimental C++20 project, **not** the CompleteTone engine.
It does not select a backend, expose production APIs, build any GUI, access a
music library or implement periodic monitoring. Later probes can opt into only
their own dependencies. Python and FFmpeg CLI are fixture/test tools here, not
engine dependencies. The separate Phase 1 foundation will use the approved
GoogleTest/GoogleMock and pinned dependency policy; this small smoke test uses
CTest and Python without fetching a C++ test framework.

## Run locally

Prerequisites: CMake ≥ 3.22, a C++20 compiler (GCC 12+ or Clang 15+),
Python ≥ 3.8 and FFmpeg CLI with native FLAC encoding/decoding. Ninja is optional.
Arch Linux: install the normal `cmake ninja gcc clang python ffmpeg` packages.
On QNAP use a compatible native toolchain or development environment with the
same prerequisites; verify versions and CPU architecture. Running from a remote
mount is **not** equivalent to running directly on the NAS. No QNAP toolchain
or runtime qualification is implied.

From repository root, using a new disposable build directory:

```sh
cmake -S feasibility -B build/feasibility -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build/feasibility --parallel
ctest --test-dir build/feasibility --output-on-failure
```

Omit `-G Ninja` if using Make. Set `-DCMAKE_CXX_COMPILER=clang++` on a fresh
build to use Clang. Use a separate Debug build for diagnostic testing.
`-DBUILD_TESTING=OFF` builds the C++ probe without Python/FFmpeg.

Generate a retained disposable corpus and a smoke report; the destination corpus
and report must not already exist:

```sh
python3 feasibility/tools/generate_fixtures.py build/feasibility/corpus
python3 feasibility/tools/run_benchmark.py \
  --storage 'local SSD (example; record actual storage)' --access local \
  --cache uncontrolled --revision "$(git rev-parse HEAD)" \
  --output build/feasibility/smoke.json -- \
  build/feasibility/ct_fixture_read build/feasibility/corpus/tagged.flac
```

The generator takes no source-media input. It refuses existing output directories,
including symlinks; its only writes are within the newly created corpus. CTest
creates and removes its own temporary directory. Keep experimental writes,
corruption and failure injection confined to disposable generated copies.
Never point destructive probes at an actual collection. No real music is needed.

## Corpus and oracle

- 44.1 kHz mono 16-bit PCM, 96 kHz stereo 24-bit PCM, 48 kHz stereo 16-bit
  continuous signal and two contiguous splits; integer silence, impulses and
  distinct channel sequences. WAV PCM hashes, exact sample count/parameters,
  and file hashes are in the manifest.
- FLAC encoding of the stereo 24-bit reference, containing actual repeated
  native Vorbis-comment fields, Unicode, separator-delimited genre, raw invalid
  and empty fields, playback-group/order and provisional secondary album fields,
  and two actual PNG picture blocks with distinct content. The fixture-only
  metadata encoder does not use the prospective tagging backend.
- FFmpeg CLI decodes the tagged FLAC and the test compares exact PCM bytes
  against the original WAV, not against a lossy encode. A small independent
  structure reader in the test checks actual comment and picture blocks.
  Repeated generation with the same tool versions must reproduce the manifest.
  Encoder/file bytes can differ across versions; record the encoder version.
- The alternative picture is a distinct test picture, not an approved
  association convention. MP3/ID3, further formats, malformed media, third-party
  round trips and large workloads are for subsequent targeted qualification.

## Measurements

The interface library provides a steady-clock stopwatch and a count/rate
measurement. The example reads fixture bytes and sums them; it is not a tag,
decode, filesystem or competitive benchmark. The timed scope includes opening,
reading and summing, not subprocess startup. The Python wrapper records a UTC
timestamp, revision, system/architecture and caller-specified storage/access/cache
conditions, probe command, compiler/build configuration (from the probe), raw
counts, seconds, units/second and peak child-process RSS on Linux/macOS (bytes;
null on unsupported systems). RSS is lifetime peak, not operation-specific.
Use a fresh wrapper process for each repetition. Unknown conditions should be
reported as unknown/uncontrolled, not inferred. Record actual hardware/device,
dependency versions, workload and cache procedure alongside later real baselines;
compare equivalent operations and report variation and omissions.

The smoke test checks correctness and valid reporting, not performance targets.
CI runs compiler-specific builds and retains a smoke report and manifest per lane.
CI timings do not establish competitive performance, audio-path or device fitness.

## Optional TagLib evaluation

For checkpoint 0.11.2, see [TagLib feasibility](taglib/README.md). It is
opt-in and does not introduce a dependency for the base fixture infrastructure.

### Optional artwork optimization (0.11.3)

The private, fixture-only stb evaluator is disabled by default. Enable
`CT_FEASIBILITY_ARTWORK=ON` or configure `feasibility/artwork` by itself.
See [artwork feasibility](artwork/README.md) for pinned dependency,
qualification and limitations; no mandatory image or audio runtime is added.

### Optional SQLite database feasibility (0.11.4)

Enable `CT_FEASIBILITY_SQLITE=ON` or configure `feasibility/sqlite` independently.
The pinned static amalgamation uses synthetic records only; the experiment is
not the production Library. See [SQLite feasibility](sqlite/README.md) for
reproduction, recovery checks, and the optional DuckDB comparison.

### Optional FFmpeg decoding feasibility (0.11.5)

Enable `CT_FEASIBILITY_DECODER=ON` or configure `feasibility/decoder`
independently. The native decoder consumes FFmpeg libraries directly and
compares generated PCM with independent references; no audio device,
database or tagging dependency is required. See [decoder feasibility](decoder/README.md)
for pinned/system build and qualification limitations.
