# 0.11.7 integrated signal-path feasibility

This is an opt-in experiment, not the production playback API. It combines
the same FFmpeg native decoder and SDL3/miniaudio low-level output adapters
used in 0.11.5 and 0.11.6. The default output-only build, including its
Android cross-build, does not depend on FFmpeg. No real recordings or default
physical device are accessed by the automated suite.

Build against the pinned decoder (see `../decoder/README.md`) and the pinned
output sources (see `../output/README.md`):

```sh
bash feasibility/decoder/build-pinned.sh /tmp/ct-pinned
export PKG_CONFIG_PATH=/tmp/ct-pinned/install/lib/pkgconfig
cmake -S feasibility/output -B build/integrated -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DCT_OUTPUT_INTEGRATED=ON \
  -DCT_OUTPUT_ALSA_TEST=ON -DCT_OUTPUT_EXTENDED=ON \
  -DCT_INTEGRATED_RUNTIME_DIR=/tmp/ct-pinned/install/lib
cmake --build build/integrated --parallel 4
ctest --test-dir build/integrated --output-on-failure
```

Use the existing exact-timescale AAC fixture CLI option
`-DCT_INTEGRATED_AAC_FFMPEG=/path/to/ffmpeg` when the system fixture CLI
lacks `-movie_timescale`. Do not export pinned FFmpeg's library path into
the independent system CLI's process. A GPL-configured system FFmpeg may
be used only as a non-distributed comparison with
`-DCT_DECODER_ALLOW_GPL_TEST=ON`. Use the existing output pin/offline options.
Reports are `evidence.json` and `integrated-evidence.json` in the build
directory; the prior decoder oracle test is also enabled. The extended
lane adds 20-second seek fixtures and ten seconds of bounded high-rate
streaming. Testing a single candidate remains possible via CT_OUTPUT_SDL
or CT_OUTPUT_MINIAUDIO.

Both probes accept a marked disposable fixture directory, an explicit
backend/device, requested period, ring capacity, optional injected worker
stall, and one or more test groups:

```text
ROOT BACKEND DEVICE PERIOD RING STALL_MS MODE FORMAT RATE CHANNELS TRACK... [--next MODE FORMAT RATE CHANNELS TRACK...]
TRACK = filename:expected-presented-frames[:origin-seek-offset]
MODE  = strict | widen | duplicate-mono | refuse
```

The track's expected length is the oracle's declared count **after** the
optional offset, not an estimate from timestamps or silence. 'widen'
permits only exact S16-to-left-aligned-S32. 'duplicate-mono' explicitly
allows the tested SDL mono-to-stereo adaptation. 'refuse' requires a
failed session, with its diagnostic checked by the suite. Each --next
group creates a new device/session (not a gapless rate/layout switch).
The clocked null output test never uses an actual sound card. A separate
ALSA file/null test endpoint is isolated by the harness; do not point the
test at a personal music directory. Its capture is an untimed independent
PCM oracle, not an actual DAC. The integrated probes additionally expose
`--ring-selftest` for concurrent wrap/refused-delivery integrity.

The private real-time PulseAudio test is separately invoked on the extended
Linux CI lane. It adds test-owned leading zero guard frames to qualify
monitor startup without exempting any frame of the actual comparison
payload. It exercises raw and decoded FLAC sequences and independently
references paplay. See checkpoint report for how exactness is classified.
