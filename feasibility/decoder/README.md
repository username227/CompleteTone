# FFmpeg decoder feasibility (0.11.5–0.11.8)

Private standalone C++20 prototype, not a player or production decoder API.
Only deterministic generated non-musical PCM is used. No source music,
tagging, database, device output or resampling is involved.

## Pinned LGPL experiment (Linux)

Prerequisites: CMake 3.22+, C/C++20 toolchain, Make, pkg-config, curl, tar,
Python 3.8+, system FFmpeg CLI (fixture encoding/reference testing only).
The CLI needs FLAC, ALAC, PCM, TTA, WavPack, native AAC, libmp3lame,
libvorbis and libopus encoders. The 0.11.8 qualification additionally
requires the **test-only** shared runtimes libsndfile and mpg123
(on Ubuntu/Debian: libsndfile1 and libmpg123-0) for independent Ogg
Vorbis and MP3 comparisons. Neither is linked into the engine.

The exact AAC/MP4 fixtures need the MP4 muxer's `-movie_timescale`
option. Older test hosts (Ubuntu 22.04's FFmpeg 4.4) lack this option.
After building the pinned libraries, use the same verified archive to
build a separate minimal test-only encoder if the system CLI lacks it:

```sh
bash feasibility/decoder/build-aac-fixture-cli.sh build/ffmpeg-aac-fixtures \
  build/ffmpeg-pinned/ffmpeg.tar.gz
```

Set `-DCT_DECODER_AAC_FFMPEG="$PWD/build/ffmpeg-aac-fixtures/FFmpeg-n7.1.6/ffmpeg"`
when configuring CMake, or pass `--aac-ffmpeg` with that executable to
both quick and extended evaluator/qualification runs. The system CLI is still used for
all other fixture generation and all CLI reference decoding. The separate
CLI has statically linked FFmpeg components and is not linked into the
probe or distributed with the engine. The exact AAC frame-count assertions
and the default-timescale AAC comparison remain unchanged; the report
records both CLI versions.

```sh
bash feasibility/decoder/build-pinned.sh build/ffmpeg-pinned
export PKG_CONFIG_PATH="$PWD/build/ffmpeg-pinned/install/lib/pkgconfig"
cmake -S feasibility/decoder -B build/decoder -DCMAKE_BUILD_TYPE=Release \
  -DCT_DECODER_RUNTIME_DIR="$PWD/build/ffmpeg-pinned/install/lib"
cmake --build build/decoder --parallel
ctest --test-dir build/decoder --output-on-failure
python3 feasibility/decoder/evaluate.py --probe build/decoder/ct_decoder_probe \
  --library-dir build/ffmpeg-pinned/install/lib --output build/decoder-evidence.json
```

Build directory for the native FFmpeg script must not exist. Optional
second argument is the exact pinned archive for offline acquisition; its
SHA-256 is checked. CC and CT_FFMPEG_JOBS select the C compiler and bounded
build parallelism. The reduced 7.1.6 reference is shared, LGPL, without
autodetected external libraries, GPL/nonfree options, networking or
x86 assembly. It enables only a selected subset of local audio
demuxers/decoders. It is not the final supported codec set or optimized
production build. The native libraries still depend on libswresample
internally; the CompleteTone probe does not call a conversion API.

Use the runtime directory argument for the native subprocess only. Do
not export the pinned library directory into the reference CLI environment:
when shared-library major versions match, that can accidentally mix
incompatible configurations. For manual native commands on Linux, set
LD_LIBRARY_PATH to the pinned install lib directory for just that command.
Check actual runtime linkage with ldd under that same environment.

## Qualified system build path

A separate build directory can resolve installed development libraries
through ordinary pkg-config, with a version floor of FFmpeg 5.1 (channel
layout APIs). This is not a claim that every 5.1+ build is qualified.

```sh
cmake -S feasibility/decoder -B build/decoder-system -DCMAKE_BUILD_TYPE=Release
cmake --build build/decoder-system --parallel
ctest --test-dir build/decoder-system --output-on-failure
```

The probe refuses nonfree configurations and by default requires actual
LGPL library license strings. Some distribution builds report GPL.
For **non-distributed comparative tests only**, explicitly pass
`-DCT_DECODER_ALLOW_GPL_TEST=ON`. That does not approve GPL-linked
production distribution or change CompleteTone's MIT source license.
Downstream linking/redistribution must satisfy the relevant licenses.

The parent feasibility project enables this same target via
`-DCT_FEASIBILITY_DECODER=ON`; it remains OFF by default.

## Test semantics

The evaluator creates fresh marked temporary directories and never reads
actual media. Optional JSON destination must not already exist. The probe
refuses arbitrary paths, missing markers, symbolic-link inputs/outputs and
overwriting output files. It accepts only local file protocol and selected
audio containers. The serialization to raw PCM exists for tests, not a
production intermediate file. `--quick` exercises all format and error
checks with short files; full mode also repeats a 15-second 192 kHz FLAC
decode three times. A reference comparing two FFmpeg consumers is an
integration check, not independent codec conformance.

Native-timestamp seek is explicitly experimental; some lossy codecs may
return incorrect samples despite successful seeks. The restart method
decodes sequentially from the beginning and returns exact slices of the
already-qualified sequential presentation for all tested formats. It is
not an efficient production random-access strategy. AAC MP4 presentation
duration is honored only for the explicitly supported sample-unit
zero-start timeline; raw mode reports all decoded frames for comparison.
The narrow first-and-EOS Vorbis correction also applies a verified explicit
terminal granule without numerical sample modification. No duration guessing
or silence trimming is done. Failure can leave a
partial test output, which must never be interpreted as a successful
decode.

See [0.11.5 detailed evidence](../../docs/checkpoints/0.11.5-ffmpeg-decoding-feasibility.md)
for exact results and unqualified conditions.


## Remaining decoder qualification (0.11.8)

By default the standalone CTest configuration runs the independent
`feasibility_decoder_remaining` regression (12-second inputs) and writes
`qualification-evidence.json` in the decoder binary directory. Run the
longer (60-second) study explicitly:

```sh
python3 feasibility/decoder/qualification.py \
  --probe build/decoder/ct_decoder_probe \
  --library-dir build/ffmpeg-pinned/install/lib \
  --extended --output build/decoder-qualification-extended.json
```

Pass `--aac-ffmpeg` as above on older fixture-generator hosts.
`CT_DECODER_QUALIFICATION=OFF` skips only this additional study (CI
uses it in the secondary output build because the primary decoder
build has already run it); the original decoder and integrated signal
path tests remain enabled. Fresh fixture directories, no original
media. The report distinguishes count, independent-reference numeric
alignment and byte-exact sequential/seek results.

Probe strategies: `restart` (exact sequential origin decode);
`advance` (retain the current native frame and decoder state for
forward seeks, reopen for backward targets); `native`, `preroll:FRAMES`
and `fresh-preroll:FRAMES` (experimental timestamp approaches, latter
reopens context before the timestamp seek). Exactness is tested
against native sequential PCM, not original lossy encoder inputs.
The corrected Ogg first/EOS scope refuses native timestamp seek;
ordinary multi-page files retain normal FFmpeg behavior. `raw`
returns the untrimmed native overlap PCM for the narrow corrected
case and decoded frames before the explicit AAC presentation extent.

See [0.11.8 report](../../docs/checkpoints/0.11.8-remaining-decoder-qualification.md)
for scoped source limits, measured evidence and remaining decisions.
