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
