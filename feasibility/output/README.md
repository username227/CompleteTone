# 0.11.6: standalone portable output feasibility

Read [the checkpoint record](../../docs/checkpoints/0.11.6-portable-output-feasibility.md).
Neither library is selected by this experiment. Both receive the same
synthetic, two-segment interleaved PCM fixtures, with explicit device
negotiation, no decoding, and no production playback policy.

## Build and run

Linux example (Arch: equivalent packages `base-devel cmake ninja python alsa-lib libpulse pipewire`).
On Ubuntu install `cmake ninja-build g++ python3 pkg-config libasound2-dev
libpulse-dev libpipewire-0.3-dev`. Actual audio backend availability is
reported by SDL's configure summary and observed probe initialization.

```sh
cmake -S feasibility/output -B build/output -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DCT_OUTPUT_ALSA_TEST=ON -DCT_OUTPUT_EXTENDED=ON
cmake --build build/output --parallel 4
ctest --test-dir build/output --output-on-failure
```

Reports are in `build/output/evidence.json`. With ALSA tests disabled
the harness only uses SDL dummy and miniaudio null (not a physical output).
Do not use dummy/null timing as proof of real-time fidelity. ALSA tests
use a fresh temporary private file/null PCM, not the user's usual device.
The file/null PCM is not clocked like real hardware. Verify all payload
samples and channels, not just callback submissions. Zero padding outside
the finite source is recorded; intentional silence **inside** the source
must survive. Correct explicit channel adaptation is verified against an
independently generated exact expected byte sequence.

The default build retrieves hash-pinned SDL3 3.4.0 and miniaudio 0.11.23.
For offline builds supply the unmodified files:
`-DCT_OUTPUT_SDL_ARCHIVE=/path/to/SDL.tar.gz
-DCT_OUTPUT_MINIAUDIO_HEADER=/path/to/miniaudio.h`; both are hash checked.
You can disable either candidate using `-DCT_OUTPUT_SDL=OFF` or
`-DCT_OUTPUT_MINIAUDIO=OFF`. `-DCT_OUTPUT_SYSTEM_SDL=ON` explicitly calls
`find_package(SDL3 3.4.0 EXACT CONFIG REQUIRED)` instead of fetching it;
this is an integration path, not yet a qualified system-version range.
The standalone output directory does not require TagLib, SQLite, FFmpeg,
Qt, or other engine modules. SDL is pinned static/headless; miniaudio is a
single C translation unit with high-level engine, resource manager, node
graph, encoding and decoding disabled. Runtime OS backend libraries may be
linked or loaded dynamically; `ldd` alone cannot see the latter.

## Shared mixer / virtual clock comparison

On a Linux host with `pulseaudio`, `pactl`, `paplay`, `parec`, and socket
access, run:

```sh
python3 feasibility/output/pulse_compare.py \
  --sdl build/output/ct_output_sdl --miniaudio build/output/ct_output_miniaudio \
  --output build/output/pulse-evidence.json --capture-dir build/output/pulse-captures
```

A private PulseAudio daemon, null sink, explicit socket and monitor are
created in a mode-0700 temporary directory and cleaned up. No physical
sink or existing server is used. A paplay reference goes through the
same monitor. Compare exact contiguous S16 PCM, wall time and candidate
callback metrics. If the capture is not exact, the result is not
qualified; a shared runner's timing observations are not hard real-time
acceptance thresholds. Failed probe/empty/short capture fails the harness.
A nonexact paplay reference precludes attributing a failure to either
candidate. The isolated daemon fixes its default/alternate sample rate,
records negotiated monitor/endpoint specs, and retains generated test
PCM only when explicitly requested. Diagnostic near-exact anchors never
satisfy the exact comparison. The PulseAudio server is not PipeWire: PipeWire native and PulseAudio-on-
PipeWire must be measured on the reference system separately.

## Probe interface (test-only)

Both executables take:

```text
PROBE BACKEND FORMAT RATE CHANNELS PERIOD FIRST.raw SECOND.raw DEVICE [CYCLES]
```

The supplied samples must be native little-endian signed 16-bit, packed
24-bit (miniaudio only), signed 32-bit (24-bit effective samples
left-aligned in 32-bit allowed), or IEEE float32, with channel counts 1,
2 or 6 in the qualification fixtures. Six-channel canonical source order
is FL FR FC LFE BL BR, not side-surround. For explicit virtual ALSA
capture mode only, `CT_OUTPUT_MA_PREPERMUTE_ALSA_TEST=1` experimentally
permutes the six-channel samples **outside** the callback when verified
device and client maps are the known ALSA order. The independent evaluator
does not rewrite library output; it checks an independent expected
permutation. `CT_OUTPUT_MA_DEFAULT_MAP_TEST=1` intentionally mismatches
the back-surround source map and is used only as a negative diagnostic.
The source fixture is never modified on disk.

`BACKEND=null` uses the clocked dummy/null endpoints; `alsa` and
`pulseaudio` select those exact drivers (no silent fallback). On SDL,
`pipewire` is also available if compiled. Actual physical playback only
occurs if the owner explicitly invokes a real backend/device with PCM;
the automated harness never does so. `DEVICE=default` or exact enumerated
name; absent or ambiguous names are refused. No audio callbacks contain
our file I/O, allocation, sleeping or contended user locks; library
internals may allocate. Callback timing and requested frames are **not**
device-consumed frames, underrun counts, DAC latency, or leak proofs.
The test controller has bounded waits and allows EOF drain time; it does
not introduce a production polling mechanism or claim a definitive drain.

For Android, use the approved NDK toolchain, for example:
```sh
cmake -S feasibility/output -B build/output-android -G Ninja \
  -DCMAKE_TOOLCHAIN_FILE="$ANDROID_NDK_HOME/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-26 \
  -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
cmake --build build/output-android --parallel 4
```

SDL3 3.4.0's Android JNI code requires Android event/window implementation
sources even for an audio-only caller; the Android build keeps the
platform video subsystem but disables GL/GPU/Vulkan/rendering and the
probe initializes only audio. This is an embedding/portability finding,
not an authorization for a GUI requirement on the portable core.
This is a cross-build of the native prototypes, not an Android application,
Java/JNI bootstrap, routing test, API26 AAudio runtime claim, or 16 KiB
page-size qualification. Miniaudio's pinned source defaults AAudio to
API27 at runtime; the API26 override is not enabled.
