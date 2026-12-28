"""Run one JSON-emitting probe and annotate its results; no performance thresholds."""
import argparse
import datetime
import json
import math
import pathlib
import platform
import subprocess
import sys


def run(command, *, storage, access, cache, revision):
    # Exactly one child in a fresh runner process: Unix RUSAGE_CHILDREN then
    # refers to this probe, rather than a cumulative series of benchmarks.
    result = subprocess.run(command, check=True, text=True, capture_output=True)
    measurement = json.loads(result.stdout)
    for key in ("elapsed_seconds", "units", "units_per_second"):
        value = measurement[key]
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f"invalid measurement: {key}")
    peak = None
    cpu_user = cpu_system = input_blocks = output_blocks = None
    if sys.platform.startswith("linux") or sys.platform == "darwin":
        import resource
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        raw = usage.ru_maxrss
        cpu_user, cpu_system = usage.ru_utime, usage.ru_stime
        input_blocks, output_blocks = usage.ru_inblock, usage.ru_oublock
        peak = raw * (1024 if sys.platform.startswith("linux") else 1)
    return {
        "schema_version": 1,
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "revision": revision,
        "environment": {"system": platform.system(), "release": platform.release(),
                        "architecture": platform.machine(), "processor": platform.processor() or "unknown",
                        "storage": storage, "access": access, "cache": cache},
        "command": command,
        "measurement": measurement,
        "child_process_peak_rss_bytes": peak,
        "child_cpu_user_seconds": cpu_user,
        "child_cpu_system_seconds": cpu_system,
        "child_input_block_operations": input_blocks,
        "child_output_block_operations": output_blocks,
        "peak_rss_scope": "child process lifetime, not operation-specific" if peak is not None else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage", required=True)
    parser.add_argument("--access", required=True)
    parser.add_argument("--cache", required=True)
    parser.add_argument("--revision", default="not recorded")
    parser.add_argument("--output", type=pathlib.Path)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("missing probe command")
    try:
        report = run(command, storage=args.storage, access=args.access,
                     cache=args.cache, revision=args.revision)
        content = json.dumps(report, indent=2, allow_nan=False) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as f:
                f.write(content)
        else:
            print(content, end="")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"Benchmark failed: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr, file=sys.stderr, end="")
        sys.exit(1)
