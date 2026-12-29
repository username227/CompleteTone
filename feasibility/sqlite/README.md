# SQLite feasibility (0.11.4)

This private C++20 experiment uses only generated records inside disposable
fixture directories. It is not a production library, scanner, queue or API.
Build independently (CMake 3.22+, compiler, C/C++ toolchain, Python 3.8+ for
the POSIX test harness):

```sh
cmake -S feasibility/sqlite -B build/sqlite-standalone -DCMAKE_BUILD_TYPE=Release
cmake --build build/sqlite-standalone --parallel
ctest --test-dir build/sqlite-standalone --output-on-failure
python3 feasibility/sqlite/evaluate.py \
  --probe build/sqlite-standalone/ct_sqlite_probe \
  --sizes 10000 40000 100000 250000 \
  --storage 'describe actual local storage' --revision "$(git rev-parse HEAD)" \
  --output build/sqlite-report
```

Alternatively enable `CT_FEASIBILITY_SQLITE=ON` in the parent feasibility
project. CMake downloads the official SQLite 3.55.0 amalgamation (public
domain), pinned with SHA-256. An already downloaded, exact verified archive
can be supplied using `-DCT_SQLITE_ARCHIVE=/absolute/path/to/archive.zip`.
No system SQLite, FFmpeg, TagLib, artwork library or DuckDB dependency is
needed for the standalone probe. Enable testing on POSIX for the actual
process termination harness; not yet a Windows or Android qualification.

The evaluator uses fresh temporary directories automatically removed after
the run; the optional output directory must not already exist. Native probe
requires a harness-owned synthetic marker. Do not point the probe at an
actual collection or production database. `--quick` omits alternative
benchmark configurations but still runs independent checks at requested
sizes, recovery, transaction rollback and concurrency. Timings are
observations, not pass/fail thresholds. No background timer or monitoring is
implemented. Python uses its own SQLite driver as an independent inspection
and concurrency client; the native writer always uses the pinned build.

For the optional comparative experiment, install DuckDB in an isolated
Python environment (tested with 1.4.4), then:

```sh
python3 feasibility/sqlite/compare.py \
  --probe build/sqlite-standalone/ct_sqlite_probe \
  --sizes 40000 100000 --output build/duckdb-comparison.json
```

This measures comparable Python query calls and row materialization on
the same generated logical data. It does not test equal physical schemas,
import, writes, database durability, full integrity or platform support.
DuckDB is not a CI or engine dependency.

See [the checkpoint evidence](../../docs/checkpoints/0.11.4-sqlite-feasibility.md)
for results, design rationale and unqualified conditions.
