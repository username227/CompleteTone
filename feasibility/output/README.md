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
Both virtual ALSA configurations are self-contained: never include the
system ALSA configuration, whose distribution hooks can override the
private default PCM (observed with Arch Linux's PipeWire default). This
also applies to the deliberate plug-conversion negative control.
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

## 0.11.9 owner-run reference device qualification

Read [the comparative checkpoint](../../docs/checkpoints/0.11.9-comparative-device-output-qualification.md).
The new quick tests use isolated software endpoints only. Build as at the
top of this README. Run `ctest --test-dir build/output --output-on-failure`
and examine `device-qualification.json`. A strict pre-start check validates
library client/negotiated rate, format and mono/stereo map; an end check
is not continuous runtime stability or actual hardware/DAC proof. The
converting PCM negative control demonstrates why independent delivery
evidence is still necessary. Probe environment
`CT_OUTPUT_REQUIRE_NATIVE=1` is explicit; no production behavior is set.

### Direct hardware — explicit opt-in, Linux

Only reference owner-run commands below produce physical audio. Use safe
listening levels; fixtures use low-amplitude generated noise, not music.
No services or audio configuration are changed. Enumerate with:

```sh
aplay -l
build/output/ct_output_sdl alsa --list
build/output/ct_output_miniaudio alsa --list
```

Replace `hw:1,0` with the chosen playback PCM from `aplay -l`. Do not assume
that example is your hardware. Run the same target and formats for both:

```sh
python3 feasibility/output/owner_hardware.py \
  --sdl build/output/ct_output_sdl \
  --miniaudio build/output/ct_output_miniaudio \
  --device hw:1,0 --case cd --case 48k --case hi96 --case hi192 \
  --confirm-physical-output --output direct-hardware.json
```

The owner can additionally add `--test-contention`: this attempts a
brief **silent** identical-format second ALSA open only when the first
stream's PID is observed in kernel status, then retests after closure.
The evidence includes errors, actual hw_params, PCM status, PID
correlation and before/after observations. Hardware busy or unsupported
format is recorded, not worked around automatically; do not forcibly
kill a sound server to obtain positive results. A busy second open with
a successful post-close reference indicates contention on that specific
hardware under those conditions, not universal exclusivity. If kernel
PID isn't exposed, attribution remains unqualified. Real captured
digital loopback with independent clock/format and exact reference
comparison is required for any stronger end-to-end PCM fidelity claim;
avoid analog or Bluetooth capture as proof of identical integer samples.

### PipeWire and optional ViPER — reference host

Generate a fresh fixture directory (no playback during generation):

```sh
python3 feasibility/output/device_qualification.py --prepare ct-reference-fixtures
build/output/ct_output_sdl pipewire --list
build/output/ct_output_miniaudio pulseaudio --list
```

Use exact enumerated device names for the intended common physical
sink or the explicit current default if routing is independently
verified. The two libraries may list different human-readable names
for the same sink. Retain the JSON stdout and stderr; these commands
play the same synthetic 48 kHz stereo source (substitute exact device
names for `default` if desired):

```sh
CT_OUTPUT_REQUIRE_NATIVE=1 build/output/ct_output_sdl pipewire s16 48000 2 256 \
  ct-reference-fixtures/48k-a.raw ct-reference-fixtures/48k-b.raw default
CT_OUTPUT_REQUIRE_NATIVE=1 build/output/ct_output_miniaudio pulseaudio s16 48000 2 256 \
  ct-reference-fixtures/48k-a.raw ct-reference-fixtures/48k-b.raw default
```

Repeat equivalent cases from manifest.json (cd 44100 s16 stereo;
hi96 96000 s32 effective 24 stereo; hi192 192000 full s32 stereo; float
48000 f32 stereo). A strict refusal is valid evidence; for a separate,
explicitly labelled conversion diagnostic rerun without that setting.
Record `pactl info`, `pactl list short sinks`, `wpctl status`, `pw-top`
while playing and relevant `pw-dump` nodes/links/Format; note PipeWire
graph and real device rate/format, which candidate driver connects,
physical sink route and CPU/resources. Owner can use a local monitor
capture at identical rate/format with independent source reference and
the exact frame-contiguous comparator; difference in graph/monitor
representation must be documented, not silently normalized.
Avoid recording unrelated streams or sharing private system metadata.
Compare with ViPER bypassed and then explicitly enabled using current
owner controls; do not script resetting the user's graph or DSP.
Enabled DSP's changed PCM is expected and cannot be called bit-perfect.
Verify routing to the intended sink, bypass, no unexpected additional
conversion, visually/device-observed underruns, disconnect/reconnect
and explicit fresh session; record actual failure vs completed
submission, not inferred playback. Do not unplug a device holding
important work or force a bad route. Mixed-rate sessions are distinct
from truly uninterrupted same-rate gapless playback.

For a disposable Linux runner with no physical PCM and all PipeWire
packages, the isolated automated study runs separate from the owner
graph:

```sh
dbus-run-session -- python3 feasibility/output/pipewire_compare.py \
  --sdl build/output/ct_output_sdl --miniaudio build/output/ct_output_miniaudio \
  --output build/output/pipewire-evidence.json
```

Never run this with the real user session's server or a physical PCM;
the script uses its own private runtime and refuses physical devices.
It is a discovery harness: modified output, failed references and
candidate refusals stay unqualified even when the experiment ran
successfully. The earlier bare-PulseAudio monitor remains its own
independent regression.

### Android reference

Previous native arm64 API26 cross-build smoke remains. Actual owner
testing requires proper app/Activity bootstrapping for SDL JNI and
audio permission/lifecycle (no permission to record audio requested by
these playback probes); a standalone Android shell executable alone
is not sufficient for an app-level comparison. Use the same generated
PCM, explicit AAudio selection, same owned physical route and actual
granted AAudio sharing/format/rate/channel observations. SDL3 requests
I32 on API31+; pinned miniaudio AAudio requests I16 or FLOAT and exposes
requested sharing mode, not proof of granted exclusive. Expand native
Android test app/bootstrap and actual sharing mode/xrun observations
before claiming runtime qualification; Bluetooth codec and audio stack
may change data independently. Neither candidate gains credit for
unobserved high-resolution or exclusive behavior. No APK installation,
root modification, audio settings change or private music is included
in this checkpoint.
