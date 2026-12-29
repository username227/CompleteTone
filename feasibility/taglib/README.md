# TagLib feasibility (0.11.2)

Experimental standalone probe; no engine API or final backend selection.
Requires TagLib >= 2.0.2 (reference 2.0.2) with pkg-config metadata, C++20,
CMake 3.22+, Python 3.8+, FFmpeg/FFprobe with FLAC, LAME MP3, AAC, Vorbis and
Opus encoders. On Arch, install `taglib pkgconf ffmpeg` alongside the 0.11.1
prerequisites. Ubuntu 22.04's older system package is not assumed compatible;
the CI workflow demonstrates a pinned reference source build with utf8cpp
and zlib. An installed alternative 2.x version is experimental until tested.

From repository root (fresh build or reconfigure an existing feasibility build):

```sh
cmake -S feasibility -B build/taglib -DCMAKE_BUILD_TYPE=Release -DCT_FEASIBILITY_TAGLIB=ON
cmake --build build/taglib --parallel
ctest --test-dir build/taglib --output-on-failure
python3 feasibility/taglib/evaluate.py --probe build/taglib/ct_taglib_probe \
  --output build/taglib/evidence --count 20 --storage 'record actual storage' \
  --access 'local path' --revision "$(git rev-parse HEAD)"
```

The evaluator generates its own audio, creates temporary writable copies and
removes them at exit. The report directory must be new. It includes integrity
evidence and separate per-format/per-operation JSON reports. For NAS execution,
use a suitable native toolchain and choose a disposable temporary directory on
the intended storage (e.g. set TMPDIR to an empty, authorized test location).
Record the actual access method and hardware; remote mounts aren't equivalent
to native NAS execution. No real music is read or modified.

Reports contain elapsed throughput, per-file latency estimates and resource
counters from the common benchmark wrapper. Copy preparation and verification
are outside timed probes; write-probe safety checks are within total time
but outside per-file latency. Fresh copies may be cached; no cache-flushing
or performance threshold. Compare equivalent workloads and repeat as needed.
The seven fixture kinds are not a full support or compatibility matrix.

**Known limitation:** TagLib 2.0.2's PropertyMap omits an empty native FLAC
comment and a full-map edit removes it. The test allows this exact, explicitly
recorded exploratory limitation only; unrelated nonempty raw values,
embedded pictures and encoded/decoded audio must remain unchanged. This is
not a waiver of the production integrity requirement. See the
[checkpoint record](../../docs/checkpoints/0.11.2-taglib-feasibility.md).

## 0.11.3 advanced experiments

Install **Mutagen** as a test-only Python dependency (Arch `python-mutagen`,
Ubuntu `python3-mutagen`; local reference 1.47.0). This is an independent
fixture/read/write reference and is not an engine dependency. The advanced
test needs it when TagLib feasibility tests are enabled.

```sh
ctest --test-dir build/taglib --output-on-failure
python3 feasibility/taglib/advanced.py --native build/taglib/ct_taglib_native_probe \
  --output build/taglib/advanced-evidence --padding-seconds 180
```

Default padding fixtures use 2 seconds, the 180-second version generates about
35 MB of encoded FLAC technical noise per file (several temporary copies;
allow sufficient storage and memory). Tests create and remove their own
temporary directories. The exported evidence includes small generated FLAC
and MP3 v2.3/v2.4 fixtures and a read-only oracle manifest.

Experimental TagLib source correction:
`patches/taglib-2.0.2-retain-empty-xiph.patch` applies only to the
checksum-verified 2.0.2 release source. It changes parsing of existing empty
Xiph comments, not explicit edit semantics or disk serialization. Build and
install that source separately (see the CI workflow), point pkg-config and
the runtime linker to that build, and configure a fresh feasibility build with
`-DCT_FEASIBILITY_TAGLIB=ON -DCT_FEASIBILITY_EXPECT_EMPTY_PATCH=ON`.
Run the advanced evaluator with `--expect-empty-patched`. Do **not** assume
the patch is in an ordinary system TagLib install or the production selection.

### Manual external applications (Mp3tag qualification completed)

On separate copies of the exported `interop-fixtures` (keep originals and
`expected.json` untouched), use Mp3tag or Picard to change only TITLE to
`External edit`; preserve existing tags/pictures, turn off clearing tags,
artwork downloads and other unrelated transformations. Record program version,
settings, tag format and any warning. Do not use a real library or submit a
recording to a service. Test each program separately:

```sh
python3 feasibility/taglib/verify_interop.py \
  build/taglib/advanced-evidence/interop-fixtures /path/to/disposable/edited-copies
```

The verifier reports exact semantic/raw-value and audio differences and
returns nonzero on loss. The owner subsequently tested Mp3tag 3.37.1 via Wine
on Arch Linux; see the [completion and interoperability record](../../docs/checkpoints/0.11.3-completion-and-mp3tag-interoperability.md). The actual edit was `External Edit`, so supply `--title 'External Edit'` for those copies. All checked nonempty tags, embedded pictures, audio and portable associations survived; empty FLAC occurrences were removed. A native ID3v2.4 retest passed after the initial version conversion. The strict oracle remains unchanged; it does not waive raw empty-value loss, legacy-tag additions or version changes. Picard application behavior remains untested. The Mutagen library round-trip is separate evidence.

Production handoff: reusable native, checked I/O, padding/reconstruction, and optional artwork implementation candidates require integration and qualification. Python fixture generators/verification/benchmarks are test infrastructure, not production runtime dependencies.

## Checked writes and retained padding (0.11.3 follow-up)

The experimental CI variant applies all three patches to the same
checksum-verified release: empty Xiph fields, checked FileStream I/O and
preserved padding. Configure an isolated build with
`-DCT_FEASIBILITY_EXPECT_EMPTY_PATCH=ON -DCT_FEASIBILITY_EXPECT_CHECKED_IO=ON`
in addition to enabling TagLib. These flags assert the tested behavior;
they do not apply the patches themselves.

```sh
python3 feasibility/taglib/io_safety.py --native build/taglib/ct_taglib_native_probe \
  --output build/taglib/io-safety-evidence --padding-seconds 180
```

Linux-only fixture experiment: obtain a single insertion plan from TagLib,
verify its metadata, journal and overwrite equal-length metadata, or stream
a new layout once if the metadata length changes. Test actual OS short writes,
recovery of a retained undo record, injected allocation/stream failures and
independent metadata/audio checks. Ordinary edits do not copy encoded audio.
The fallback for growth needs temporary space for the replacement; it does
not first copy the entire original. Keep all tests on newly generated files.
The implementation is not production storage code. See the
[write safety follow-up](../../docs/checkpoints/0.11.3-write-safety-followup.md)
for evidence and outstanding qualification.

## Agreed interim write policy (0.11.3 task 1)

The previous journal experiment remains historical regression evidence; it is
not the chosen normal-edit policy. The new Linux-only fixture harness uses
a memory-only old metadata region on fixed-size writes, and a single direct
candidate reconstruction before atomic replacement on growth.

```sh
python3 feasibility/taglib/write_policy.py --native build/taglib/ct_taglib_native_probe \
  --output build/taglib/write-policy-evidence --padding-seconds 180
```

The patched CI lane also qualifies actual ENOSPC on a dedicated bounded
tmpfs. See [write policy qualification](../../docs/checkpoints/0.11.3-write-policy-qualification.md)
for observed results, interruption limitations and the explicit distinction
between this feasibility experiment and production file/provider safety.
