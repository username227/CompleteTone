#!/usr/bin/env python3
"""0.11.9: strict native preflight, explicit routes, and owner fixtures.

Automated experiments only use null/dummy and isolated file/null ALSA.
The fixture preparation command does NOT play audio or touch OS settings.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile

from evaluate import RATE_CASES, WIDTH, alsa_environment, capture_metrics, fixture, run, sha

STEREO = [
    ("cd", "s16", 16, 44100, 2),
    ("48k", "s16", 16, 48000, 2),
    ("hi96", "s32", 24, 96000, 2),
    ("hi192", "s32", 32, 192000, 2),
    ("float", "f32", 32, 48000, 2),
]
ENV_KEYS = ("CT_OUTPUT_REQUIRE_NATIVE", "CT_OUTPUT_DIRECT_HW_TEST",
            "CT_OUTPUT_EXCLUSIVE_REQUEST", "CT_OUTPUT_ALSA_FILE_TEST",
            "CT_OUTPUT_MA_PREPERMUTE_ALSA_TEST", "CT_OUTPUT_MA_DEFAULT_MAP_TEST",
            "CT_OUTPUT_PULSE_MONITOR_TEST", "SDL_AUDIO_ALSA_DEFAULT_PLAYBACK_DEVICE",
            "SDL_AUDIO_ALSA_DEFAULT_DEVICE", "ALSA_CONFIG_PATH")


def clean_env():
    env = os.environ.copy()
    for key in ENV_KEYS:
        env.pop(key, None)
    return env


def enumerate_devices(probe, driver, env):
    p = subprocess.run([str(probe), driver, "--list"], env=env, capture_output=True,
                       text=True, timeout=12)
    if p.returncode != 0:
        raise RuntimeError("device enumeration failed: " + p.stderr[-2000:])
    rows = [json.loads(line) for line in p.stdout.splitlines() if line.strip()]
    if any(not isinstance(row.get("name"), str) for row in rows):
        raise RuntimeError("invalid device enumeration response")
    return rows


def native_geometry(row, case):
    _, fmt, _, rate, channels = case
    return all((row[k]["format"], row[k]["rate"], row[k]["channels"]) ==
               (fmt, rate, channels) for k in ("client", "negotiated")) and row["native_geometry_at_close"]


def refusal(row, contains):
    return row["returncode"] != 0 and not row["cycles"] and contains in row["stderr"]


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def quick(candidates, use_alsa, output):
    report = {"scope": "strict software device qualification only", "platform": platform.platform(),
              "revision": os.getenv("GITHUB_SHA"), "enumeration": {}, "cases": [], "failures": []}
    base = clean_env()
    with tempfile.TemporaryDirectory(prefix="ct-native-") as directory:
        root = Path(directory)
        for name, probe in candidates.items():
            try:
                devices = enumerate_devices(probe, "null", base)
                report["enumeration"][name] = devices
                check(bool(devices),"null playback enumeration was empty")
                case = STEREO[0]
                pair = fixture(root, case, .12)
                strict = dict(base, CT_OUTPUT_REQUIRE_NATIVE="1")
                positive = run(probe, "null", case, pair, cycles=2, env=strict)
                report["cases"].append({"candidate": name, "test": "strict repeated native null", **positive})
                check(positive["returncode"] == 0 and
                      all(native_geometry(r, case) for r in positive["cycles"]),
                      "native null negotiation failed")
                if name == "SDL3":
                    # Explicit nonexistent driver must not silently fall back;
                    # preserve the actual/expected/compiled identity on refusal.
                    check(all(r["native_backend_name"] == "dummy" for r in positive["cycles"]),
                          "SDL raw backend identity missing")
                    invalid_driver = "ct-nonexistent-audio-driver"
                    invalid = run(probe, invalid_driver, case, pair, env=strict)
                    report["cases"].append({"candidate": name, "test": "unknown driver refusal with diagnostic", **invalid})
                    check(refusal(invalid, "requested=" + invalid_driver) and
                          "expected=" + invalid_driver in invalid["stderr"] and
                          "selected=<none>" in invalid["stderr"] and
                          "compiled=[" in invalid["stderr"] and "dummy" in invalid["stderr"],
                          "SDL unknown backend not refused with identifying diagnostic")
                # Raw hardware name cannot fall through to default; these
                # negative controls must not attempt to open any physical PCM.
                for device, env, diagnostic in [
                    ("hw:999,999", strict, "direct ALSA hw requires explicit owner opt-in"),
                    ("hw:0,0,0", dict(strict, CT_OUTPUT_DIRECT_HW_TEST="1"),
                     "use numeric hw:CARD,DEVICE"),
                    ("hw:0,0", dict(strict, CT_OUTPUT_DIRECT_HW_TEST="1"),
                     "direct ALSA hw requires explicit owner opt-in"),
                ]:
                    driver = "null" if device == "hw:0,0" else "alsa"
                    row = run(probe, driver, case, pair, env=env, device=device)
                    report["cases"].append({"candidate": name, "test": "unsafe direct path refusal", **row})
                    check(refusal(row, diagnostic), "unapproved direct path not refused")
                exclusive = run(probe, "alsa", case, pair,
                                env=dict(strict, CT_OUTPUT_EXCLUSIVE_REQUEST="1"))
                report["cases"].append({"candidate": name, "test": "generic ALSA exclusive request refused", **exclusive})
                check(refusal(exclusive,"SDL has no generic exclusive" if name=="SDL3" else "needs explicit direct hw"),
                      "unverified generic exclusive request attempted")
                no_device = run(probe, "null", case, pair, env=strict, device="__ct_absent__")
                report["cases"].append({"candidate": name, "test": "absent device refusal", **no_device})
                check(refusal(no_device, "absent or ambiguous"), "absent device fell back")
                six = RATE_CASES[-1]
                row = run(probe, "null", six, fixture(root, six, .1), env=strict)
                report["cases"].append({"candidate": name, "test": "unqualified strict multichannel refusal", **row})
                check(row["returncode"] != 0 and not row["cycles"] and
                      ("refused" in row["stderr"] or "not qualified" in row["stderr"]),
                      "unqualified strict multichannel accepted")
                if use_alsa:
                    # New test uses the same private, nonphysical PCM as 0.11.6.
                    # Compare complete independent bytes after every reopen and
                    # change of source rate or precision.
                    for case in STEREO[:4] + [STEREO[0]]:
                        capture = root / "capture.raw"
                        capture.unlink(missing_ok=True)
                        env = alsa_environment(root, capture)
                        # Don't inherit owner opt-in or adaptation test flags.
                        for key in ENV_KEYS:
                            if key not in ("ALSA_CONFIG_PATH","CT_OUTPUT_ALSA_FILE_TEST",
                                           "SDL_AUDIO_ALSA_DEFAULT_PLAYBACK_DEVICE"):
                                env.pop(key,None)
                        env["CT_OUTPUT_REQUIRE_NATIVE"]="1"
                        pair = fixture(root, case, .13)
                        row = run(probe, "alsa", case, pair, env=env, capture=True)
                        report["cases"].append({"candidate": name, "test": "strict ALSA reopen",
                                                "source": case[0], **row})
                        check(row["returncode"] == 0 and native_geometry(row["cycles"][0], case),
                              "strict virtual ALSA stereo geometry changed")
                        metric = capture_metrics(capture.read_bytes(), pair[2], WIDTH[case[1]] * case[4])
                        report["cases"][-1]["capture"] = metric
                        check(metric["exact_payload_once"], "strict virtual ALSA capture differs")
                    # Negative control: an ALSA plug converts a known rate and
                    # bit depth below the library. A matching client/opened PCM
                    # geometry, if reported, is NOT end-to-end proof.
                    capture = root / "forced-conversion.raw"
                    capture.unlink(missing_ok=True)
                    config = root/"forced-conversion.conf"
                    # Self-contained like alsa_environment(): system ALSA
                    # defaults must not override this negative control.
                    config.write_text(f"""
pcm.!default {{
  type plug
  slave {{
    pcm {{ type file slave.pcm {{ type null }} file "{capture}" format "raw" }}
    rate 48000
    format S16_LE
    channels 2
  }}
  hint {{ show on description "CompleteTone intentionally converting PCM" }}
}}
""")
                    case = ("forced-conversion","s32",32,44100,2)
                    pair = fixture(root,case,.13)
                    env = dict(base, ALSA_CONFIG_PATH=str(config),
                               CT_OUTPUT_ALSA_FILE_TEST="1", CT_OUTPUT_REQUIRE_NATIVE="1",
                               SDL_AUDIO_ALSA_DEFAULT_PLAYBACK_DEVICE="default")
                    row = run(probe,"alsa",case,pair,env=env,capture=True)
                    result = {"candidate":name,"test":"forced converting ALSA PCM negative control",**row}
                    report["cases"].append(result)
                    if row["returncode"]==0:
                        check(capture.is_file() and capture.stat().st_size>0,"converting PCM captured nothing")
                        result["capture"] = capture_metrics(capture.read_bytes(),pair[2],8)
                        check(not result["capture"]["exact_payload_once"],
                              "intentionally converting route was unexpectedly exact")
                        result["classification"]="library geometry alone did not establish downstream fidelity"
                    else:
                        check(not row["cycles"],"conversion refusal unexpectedly reported a successful cycle")
                        result["classification"]="explicit conversion/open refused; no native qualification"

            except (OSError, RuntimeError, ValueError, AssertionError, subprocess.SubprocessError) as exc:
                report["failures"].append(f"{name}: {exc}")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"cases": len(report["cases"]), "failures": report["failures"]}))
    return 1 if report["failures"] else 0


def prepare(root):
    if root.exists():
        raise RuntimeError("choose a new fixture directory; will not overwrite files")
    root.mkdir(mode=0o700, parents=True)
    items = []
    for case in STEREO + [RATE_CASES[1], RATE_CASES[-1]]:
        first, second, data, split, frames = fixture(root, case, 3.0)
        items.append({"name": case[0], "format": case[1], "effective_bits": case[2],
                      "rate": case[3], "channels": case[4], "period_hint": 256,
                      "first": first.name, "second": second.name, "frames": frames,
                      "split": split, "sha256": sha(data)})
    (root / "manifest.json").write_text(json.dumps({"generated_only": True, "cases": items}, indent=2)+"\n")
    print("Synthetic fixtures only; no audio playback or device settings changed:", root)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--sdl", type=Path)
    p.add_argument("--miniaudio", type=Path)
    p.add_argument("--alsa", action="store_true")
    p.add_argument("--output", type=Path)
    p.add_argument("--prepare", type=Path, help="generate owner-only synthetic fixture files, never play")
    args = p.parse_args()
    if args.prepare:
        if args.sdl or args.miniaudio or args.alsa or args.output:
            p.error("--prepare is a separate non-playing operation")
        prepare(args.prepare)
        return 0
    candidates = {k: v.resolve() for k, v in (("SDL3", args.sdl), ("miniaudio", args.miniaudio)) if v}
    if not candidates or not args.output:
        p.error("provide at least one probe and --output")
    return quick(candidates, args.alsa, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
