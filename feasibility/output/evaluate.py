#!/usr/bin/env python3
"""Reproducible, non-musical PCM output experiments; no default physical audio."""
import argparse
import hashlib
import json
import os
import platform
import random
import struct
import subprocess
import tempfile
import time
from pathlib import Path

RATE_CASES = [
    # name, storage format, effective bits, rate, channels
    ("cd", "s16", 16, 44100, 2),
    ("mono", "s16", 16, 48000, 1),
    ("24-in-32", "s32", 24, 96000, 2),
    ("32-full", "s32", 32, 192000, 2),
    ("float", "f32", 32, 48000, 2),
    ("surround", "s32", 24, 48000, 6),
]
WIDTH = {"s16": 2, "s24": 3, "s32": 4, "f32": 4}
PERIOD = 256
MAX_CAPTURE = 64 * 1024 * 1024


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fixture(root, case, seconds):
    name, fmt, bits, rate, channels = case
    frames = max(19, int(rate * seconds) + 7)
    split = frames // 2
    if split % 2 == 0:
        split += 1
    rng = random.Random(0x43544F55)
    data = bytearray()
    # Different low-amplitude deterministic values in every channel, including
    # significant low bits and deliberate source silence straddling the split.
    # This is not music. Stay well below full scale for optional user testing.
    for i in range(frames):
        for ch in range(channels):
            silence = split - 13 <= i < split + 17
            v = 0 if silence else rng.randrange(-(1 << (bits-5)), 1 << (bits-5)) | 1
            if fmt == "f32":
                data.extend(struct.pack("<f", v / (1 << 31)))
            else:
                if fmt == "s32" and bits == 24:
                    v <<= 8
                data.extend(v.to_bytes(WIDTH[fmt], "little", signed=True))
    frame_bytes = WIDTH[fmt]*channels
    first, second = root / (name+"-a.raw"), root / (name+"-b.raw")
    first.write_bytes(data[:split * frame_bytes])
    second.write_bytes(data[split * frame_bytes:])
    return first, second, bytes(data), split, frames


def bounded_file():
    # Only the isolated Linux file/null child; keep accidental endless
    # writes bounded, no changes to process-wide limits in parent.
    import resource
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_CAPTURE, MAX_CAPTURE))


def run(probe, driver, case, pair, cycles=1, *, env=None, device="default", capture=False):
    _, fmt, _, rate, channels = case
    first, second, data, split, frames = pair
    args = [str(probe), driver, fmt, str(rate), str(channels), str(PERIOD),
            str(first), str(second), device, str(cycles)]
    started = time.monotonic()
    p = subprocess.run(args, capture_output=True, text=True, env=env,
                       timeout=max(15, cycles*(int(frames/rate)+8)),
                       preexec_fn=bounded_file if capture else None)
    result = {"returncode": p.returncode, "wall_ms": (time.monotonic()-started)*1000,
              "stderr": p.stderr[-4000:]}
    try:
        result["cycles"] = [json.loads(line) for line in p.stdout.splitlines() if line.strip()]
    except json.JSONDecodeError:
        result["unparsed_stdout"] = p.stdout[-4000:]
        result["cycles"] = []
    if p.returncode == 0:
        assert len(result["cycles"]) == cycles, result
        for r in result["cycles"]:
            assert r["supplied_frames"] == frames == r["source_frames"], r
            assert r["client"]["format"] == fmt and r["client"]["rate"] == rate, r
            assert r["client"]["channels"] == channels and r["callbacks"] > 0, r
            assert r["negotiated"]["period_frames"] > 0, r
            assert r["requested_client_frames"] >= frames, r
            assert r["backend"] == ("dummy" if r["candidate"]=="SDL3" and driver=="null" else driver), r
    return result


def capture_metrics(capture, expected, frame_bytes):
    # Search for a complete *frame-aligned* occurrence; unknown startup and
    # EOF padding are allowed only if zero. Do not align individual chunks
    # independently, which could mask dropped/duplicated boundary samples.
    i = capture.find(expected)
    exact = i >= 0 and i % frame_bytes == 0
    padding_zero = exact and not any(capture[:i]) and not any(capture[i+len(expected):])
    result = {"capture_bytes": len(capture), "capture_sha256": sha(capture),
              "expected_sha256": sha(expected), "frame_aligned_capture": len(capture)%frame_bytes==0,
              "exact_contiguous_pcm": exact, "only_zero_outside_payload": padding_zero,
              "exact_payload_once": exact and padding_zero and len(capture)%frame_bytes==0,
              "leading_frames": i//frame_bytes if exact else None,
              "trailing_frames": (len(capture)-i-len(expected))//frame_bytes if exact else None}
    # If an unchanged initial block is identifiable, diagnose positional
    # mismatches including the split instead of hiding them in a tolerance.
    if not exact:
        marker = expected[:16*frame_bytes]
        j = capture.find(marker)
        if j >= 0 and j % frame_bytes == 0:
            observed = capture[j:j+len(expected)]
            result["aligned_prefix_frames"] = j//frame_bytes
            result["first_differing_byte"] = next((k for k,(a,b) in enumerate(zip(expected,observed)) if a!=b), len(observed))
            result["different_bytes_in_aligned_window"] = sum(a!=b for a,b in zip(expected,observed))+max(0,len(expected)-len(observed))
    return result


def validate_capture_oracle():
    # Deliberate corruption negative controls, independent of output backend.
    frame_bytes=4
    pcm=struct.pack("<12i",1,2,3,4,0,0,7,8,9,10,11,12)
    def passed(data):
        return capture_metrics(data,pcm,frame_bytes)["exact_payload_once"]
    assert passed(bytes(8)+pcm+bytes(12))
    assert not passed(pcm[:8]+pcm[12:])  # missing frame
    assert not passed(pcm[:8]+pcm[4:8]+pcm[8:])  # duplicated frame
    assert not passed(pcm[:16]+pcm[24:])  # stripped intentional silence
    assert not passed(pcm[:4]+bytes([pcm[4]^1])+pcm[5:])  # precision loss
    assert not passed(bytes([1])+pcm)  # misalignment/nonzero prefix
    assert not passed(pcm+pcm)  # repeated whole payload
    assert not passed(pcm+bytes(1))  # partial trailing frame


def alsa_environment(root, filename):
    # A private config; neither candidate can reach a physical sound card.
    # 'file' captures what ALSA receives and 'null' discards it. There is no
    # real-time clock/DAC; this is a software PCM transport test only.
    # Do not import the system ALSA config: distribution hooks can replace
    # pcm.!default (e.g. with PipeWire), bypassing the independent capture.
    config = root / "alsa.conf"
    config.write_text(f"""
pcm.!default {{
  type file
  slave.pcm {{ type null }}
  file "{filename}"
  format "raw"
  hint {{ show on description "CompleteTone isolated file/null" }}
}}
""")
    env = os.environ.copy()
    env.update(ALSA_CONFIG_PATH=str(config), CT_OUTPUT_ALSA_FILE_TEST="1",
               SDL_AUDIO_ALSA_DEFAULT_PLAYBACK_DEVICE="default")
    return env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sdl", type=Path)
    parser.add_argument("--miniaudio", type=Path)
    parser.add_argument("--alsa", action="store_true")
    parser.add_argument("--extended", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    validate_capture_oracle()
    candidates = {name: path.resolve() for name,path in
                  (("SDL3", args.sdl), ("miniaudio", args.miniaudio)) if path}
    if not candidates:
        parser.error("select at least one probe")
    if args.alsa and platform.system() != "Linux":
        parser.error("ALSA virtual capture is Linux only")
    report = {"schema": 1, "environment": {"platform": platform.platform(),
              "machine": platform.machine(), "python": platform.python_version(),
              "cpu_count": os.cpu_count(), "revision": os.getenv("GITHUB_SHA"),
              "audio_endpoint": "dummy/null timing; optional isolated ALSA file/null (untimed)"},
              "cases": [], "failures": [], "executables": {}}
    failures = report["failures"]
    for name, path in candidates.items():
        report["executables"][name] = {"size_bytes": path.stat().st_size,
                                       "sha256": sha(path.read_bytes())}
        if platform.system() == "Linux":
            ldd = subprocess.run(["ldd",str(path)], capture_output=True,text=True)
            report["executables"][name]["ldd"] = ldd.stdout + ldd.stderr
            if ldd.returncode != 0 or any(dep in ldd.stdout.lower() for dep in ("libavcodec", "libavformat", "libtag", "libsqlite", "libswresample")):
                failures.append(name+": failed standalone dependency check")
    def record(root, case, seconds, driver, *, cycles=1, repetition=1, expected_refusal=False):
        pair=fixture(root,case,seconds)
        _,fmt,bits,rate,channels=case
        for name, path in candidates.items():
            if (fmt=="s24" or case[0] in ("surround-default-map","surround-library-map")) and name=="SDL3":
                continue
            for rep in range(repetition):
                row={"case":case[0], "candidate":name, "requested_backend":driver,
                     "format":fmt,"effective_bits":bits,"rate":rate,"channels":channels,
                     "period_hint_frames":PERIOD,"frames":pair[4],"split_frame":pair[3],
                     "input_sha256":sha(pair[2]),"repeat":rep+1}
                report["cases"].append(row)
                capture_path=root/"captured.raw"
                try:
                    env=None
                    if driver=="alsa":
                        capture_path.unlink(missing_ok=True)
                        env=alsa_environment(root,capture_path)
                        if case[0]=="surround-default-map":
                            env["CT_OUTPUT_MA_DEFAULT_MAP_TEST"]="1"
                        elif case[0]=="surround" and name=="miniaudio":
                            env["CT_OUTPUT_MA_PREPERMUTE_ALSA_TEST"]="1"
                    res=run(path,driver,case,pair,cycles,env=env,
                            device="__ct_nonexistent_device__" if expected_refusal else "default",
                            capture=driver=="alsa")
                    row.update(res)
                    if expected_refusal:
                        row["expected_refusal"]=True
                        if res["returncode"]==0 or res["cycles"] or "absent or ambiguous" not in res["stderr"]:
                            failures.append(name+": nonexistent device was not explicitly refused")
                        continue
                    if res["returncode"]!=0:
                        failures.append(f"{name}/{driver}/{case[0]}: probe failed")
                        continue
                    if driver=="alsa":
                        actual=res["cycles"][0]["negotiated"]
                        row["matched_device_format"]=(actual["format"],actual["rate"],actual["channels"])==(fmt,rate,channels)
                        if not capture_path.is_file():
                            failures.append(f"{name}/{case[0]}: ALSA output capture unavailable")
                            continue
                        if capture_path.stat().st_size>MAX_CAPTURE:
                            failures.append(f"{name}/{case[0]}: capture exceeded limit")
                            continue
                        captured=capture_path.read_bytes()
                        frame_bytes=WIDTH[fmt]*actual["channels"] if actual["format"]==fmt else WIDTH[fmt]*channels
                        row["capture"]=capture_metrics(captured,pair[2],frame_bytes)
                        # Independent expected conversions, NOT arbitrary matching
                        # or guessed channel maps. Mono duplication changes data
                        # layout but is lossless in each channel. ALSA's documented
                        # 5.1 order differs from the common source order.
                        if (name=="SDL3" and case[0]=="mono" and
                            (actual["format"],actual["rate"],actual["channels"])==("s16",rate,2)):
                            converted=b"".join(pair[2][i:i+2]*2 for i in range(0,len(pair[2]),2))
                            row["adaptation"]="mono duplicated into stereo"
                            row["adapted_capture"]=capture_metrics(captured,converted,4)
                        elif name=="miniaudio" and case[0] in ("surround","surround-default-map","surround-library-map"):
                            m=res["cycles"][0]
                            if m["device_channel_map"]==[2,3,6,7,4,5]:
                                converted=b"".join(b"".join(pair[2][i+k*4:i+k*4+4] for k in (0,1,4,5,2,3))
                                                    for i in range(0,len(pair[2]),24))
                                row["adaptation"]="canonical back-surround 5.1 to ALSA channel order"
                                row["adapted_capture"]=capture_metrics(captured,converted,24)
                                # Raw signed integer error for the known untimed
                                # ALSA prefix, at common start. No tolerance and
                                # no claim of alignment elsewhere if it differs.
                                if len(captured)>=len(converted):
                                    differences=[b[0]-a[0] for a,b in zip(struct.iter_unpack("<i",converted),
                                        struct.iter_unpack("<i",captured[:len(converted)]))]
                                    row["start_aligned_integer_difference"]={
                                        "maximum_abs_container_lsb":max(map(abs,differences)),
                                        "different_samples":sum(v!=0 for v in differences),
                                        "compared_samples":len(differences),
                                        "first_expected_frame":list(struct.unpack("<6i",converted[:24])),
                                        "first_observed_frame":list(struct.unpack("<6i",captured[:24]))}
                        if case[0] in ("surround-default-map","surround-library-map"):
                            # Source positions were intentionally mislabeled by
                            # default (SL/SR vs BL/BR); report the negative
                            # control separately, never qualify it as native.
                            row["diagnostic_only"]=True
                            continue
                        # Require exact data for every previously qualified
                        # direct layout or explicitly predicted adaptation.
                        passed=row["capture"]["exact_payload_once"] and row["matched_device_format"]
                        adapted=row.get("adapted_capture",{}).get("exact_payload_once",False)
                        if not (passed or adapted):
                            failures.append(f"{name}/{case[0]}: neither exact native nor validated channel adaptation")
                except (subprocess.TimeoutExpired, AssertionError, OSError, ValueError) as exc:
                    row["harness_error"]=str(exc)
                    failures.append(f"{name}/{driver}/{case[0]}: {exc}")
    with tempfile.TemporaryDirectory(prefix="ct-output-") as temp:
        root=Path(temp)
        # Timing: three repeats of the same 1-second periodic workload, plus
        # same-process teardown/reopen and other rates/layouts. No inference
        # of real underruns from callback counters or wall clock alone.
        record(root,RATE_CASES[0],1.0,"null",repetition=3)
        record(root,RATE_CASES[0],0.15,"null",expected_refusal=True)
        record(root,RATE_CASES[0],0.18,"null",cycles=2)
        for case in RATE_CASES[1:]:
            record(root,case,0.18,"null")
        packed=("packed-24","s24",24,96000,2)
        record(root,packed,0.18,"null")
        if args.alsa:
            for case in RATE_CASES+[packed,("surround-default-map","s32",24,48000,6),("surround-library-map","s32",24,48000,6)]:
                record(root,case,0.13,"alsa")
        if args.extended:
            record(root,("sustained-192k","s32",24,192000,2),8.0,"null")
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2)+"\n")
    for row in report["cases"]:
        capture=row.get("adapted_capture",row.get("capture"))
        result="exact" if capture and capture["exact_payload_once"] else "not exact" if capture else "submitted" if row.get("returncode")==0 else "refused/failed"
        print(row["candidate"],row["requested_backend"],row["case"],result)
    for f in failures:
        print("FAIL:",f)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
