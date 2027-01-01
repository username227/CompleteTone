# 0.11.10 — storage/access qualification (initial infrastructure)

This is a test-only experiment, not a production storage API, scanner or playback engine.
No existing music, permissions, mounts, cache settings or system services are changed.
Each run exclusively creates a UUID-named child under an explicitly selected existing
parent directory. Reports are exclusively created, never overwritten. Fixtures are
left in place for owner inspection; only remove the specific generated directory
once its report has been collected. The Python runner is dependency-free for raw I/O.

## Desktop and NAS

From the repository root, run an equivalent workload separately on every selected
filesystem, with a new output filename each time:

```sh
python3 feasibility/storage/qualify.py --parent "$HOME" --access local-ssd \
  --mib 32 --files 1000 --output storage-local.json
python3 feasibility/storage/qualify.py --parent "$HOME/QNAPSSH/share" --access sshfs \
  --mib 32 --files 1000 --output storage-sshfs.json
```

Use an actually writable dedicated test parent rather than the example QNAP mount
if appropriate. To run directly on the NAS (no compiler required for raw tests),
copy **only** qualify.py to the NAS and run with its Python 3.8+ interpreter and
an existing writable test parent. Use access label `qnap-direct`. The generated
raw payload is identical across platforms and runs of the same size. The
report records the supplied access label, not verified mount or hardware identity.
Run the same options on SMB/NFS if available; do not configure new services for this
test. The two self-tests run with `python3 feasibility/storage/test_qualify.py`.

The raw test covers 4 KiB, 64 KiB and 256 KiB sequential reads, SHA-256 integrity,
128 deterministic random 64 KiB seeks, EOF, repeated opens, 1,000 small-file
enumeration/stat, scan/read concurrency, file fsync and same-directory replacement
with optional directory fsync. Max read stall and nominal PCM chunk duration at
192 kHz stereo 32-bit are reported as observations, not underrun proof. No cache
flushing or artificially imposed throughput thresholds. The fresh writes and
repeat reads can be cached. The benchmark uses a bounded corpus, not real scanning
of 40k tracks. Report sizes are adjustable within explicit limits.

## Native metadata and decode bridge (Linux)

Use existing TagLib build and the pinned or explicitly local FFmpeg environment
from earlier checkpoints. Build the additional standalone read-only POSIX descriptor
probe (requires TagLib >=2.0.2 and FFmpeg development libraries).

```sh
cmake -S feasibility/storage -B build/storage -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DCT_STORAGE_NATIVE=ON
cmake --build build/storage
ctest --test-dir build/storage --output-on-failure
python3 feasibility/storage/qualify.py --parent "$HOME" --access local-ssd \
  --ffmpeg ffmpeg --taglib build/feasibility/ct_taglib_probe \
  --native build/feasibility/ct_taglib_native_probe \
  --provider build/storage/ct_storage_provider --output storage-media-local.json
```

Use the same runtime library environment for native probes as in 0.11.3/0.11.8.
The optional FFmpeg CLI produces synthetic 48 kHz stereo PCM, a lossless FLAC
with fixed title/artist/album and generated PNG artwork, and compares decoded
PCM against the WAV source. TagLib inspection validates known fields and artwork,
then separately measures four read modes over sixteen copies. The optional native
TagLib edit changes only the title of a newly copied FLAC and checks unrelated
fields, artwork, technical geometry, decoded PCM and original file digest.
This is a qualification operation, not evidence that arbitrary in-place writing is
safe; the 0.11.3 checked-write/preservation policy remains binding.

The C++ probe gives FFmpeg custom AVIO and TagLib a read-only IOStream backed by
independent cursors over one regular, read-only POSIX file descriptor using
pread; no full-file staging, no pathname reopening by either library, bounded
requests, refusal of writes and checked EOF/seek. It decodes exactly 480,000
native stereo S16 samples per channel, produces a canonical SHA-256 compared by
the Python harness, and checks demux origin seek after EOF. This narrow FLAC
fixture does not replace previous codec/seek qualification; native provider
writes, subranges, nonseekable descriptors, Android JNI and other formats remain
open. The probe intentionally is not the full existing decoder.

## Android non-root storage APK

CI builds `CompleteTone-storage-qualification.apk` as a separate debug-only
test application (the prior audio qualification APK is unchanged). It uses no
storage permission, root, audio playback, or SDK/NDK native library. It creates
its own unique directory in each app-private or explicitly chosen SAF tree, writes
the same deterministic raw fixture (8 MiB), measures 3 chunk sizes and SHA-256
verification, tests actual ParcelFileDescriptor positional reads/EOF and
rename/readback. Provider refusals are reported, not hidden by copying the
input to app-private storage. App-specific external volumes are distinguished by
removability; primary emulated storage is not necessarily a microSD.

```sh
adb install -r CompleteTone-storage-qualification.apk
adb shell am start -n org.completetone.storage/.StorageActivity
adb exec-out run-as org.completetone.storage cat files/storage-results.jsonl > storage-android.jsonl
```

Run internal, app-specific external, and choose an existing **test-only**
folder on the removable microSD through the system folder picker. The app creates
a new child, never uses existing music. It reports capability failures (e.g.
ESPIPE, refusal of rename or sync), including the provider authority but not
selected URI/path. The generated payload remains for inspection. The report is
append-only and can contain repeated trials. APK build/signature verification
is not a device run. Debug key is build-local; if switching builds with different
keys, Android may require uninstalling **only this test application**, which
deletes its app-private reports, so collect them first.

This is the storage transport portion of Android qualification, not proof of
native FFmpeg or TagLib using Android-provided descriptors. JNI/native cross
build, provider-backed metadata mutation and transactional replacement/refusal
policy require additional testing before closing 0.11.10. Do not treat native
filesystem rename or SAF rename as an atomic durable replacement guarantee.
