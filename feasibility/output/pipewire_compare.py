#!/usr/bin/env python3
"""Private PipeWire graph comparison. No owner sound server, devices or DSP.

Native SDL3 vs miniaudio via PipeWire's PulseAudio server, with separate
pw-cat and paplay references, identical source PCM and common monitor.
A discovery experiment: a nonexact result is evidence of nonqualification,
not permission to reduce the exact comparator. Harness failures fail CI.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from device_qualification import STEREO, clean_env, enumerate_devices, native_geometry
from evaluate import WIDTH, capture_metrics, fixture, validate_capture_oracle
from pulse_compare import stop

SINK = "ct_test"
# Cross rate and precision independently. Reference evidence from run
# #18 establishes strict exact 48k/44.1k S16 and 96k effective-24 cases.
# Full 32-bit and the new 192k effective-24 remain discovery, not assumed.
CASE_SEQUENCE = (STEREO[1], STEREO[0], STEREO[2],
                 ("96k-full-32","s32",32,96000,2),
                 ("192k-effective-24","s32",24,192000,2),
                 STEREO[3], STEREO[1])
QUALIFIED_CASES = {"48k","cd","hi96"}
COMMANDS = ("pipewire", "pipewire-pulse", "wireplumber", "pw-cat", "pw-dump",
            "pw-metadata", "pactl", "paplay", "parec")


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def cmd(env, *args, timeout=10):
    p = subprocess.run(args, env=env, text=True, capture_output=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(f"{args[0]} failed: {p.stderr[-1600:]}")
    return p.stdout.strip()


def eventually(test, seconds, description):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = test()
        if result:
            return result
        time.sleep(.10)
    raise RuntimeError("timeout: " + description)


def graph(env):
    raw = json.loads(cmd(env, "pw-dump"))
    nodes, links = [], []
    for o in raw:
        info = o.get("info", {})
        props = info.get("props", {})
        if o.get("type", "").endswith(":Node"):
            nodes.append({"id": o["id"], "state": info.get("state"),
                          "props": {k: props[k] for k in (
                              "node.name", "node.description", "media.class", "application.name",
                              "client.api", "node.rate", "node.latency", "audio.rate", "audio.format",
                              "object.serial", "target.object", "node.target") if k in props},
                          "format": info.get("params", {}).get("Format", [])})
        elif o.get("type", "").endswith(":Link"):
            links.append({"id": o["id"], "output_node": info.get("output-node-id"),
                          "input_node": info.get("input-node-id"), "state": info.get("state")})
    return {"nodes": nodes, "links": links}


def sink_id(g):
    ids = [x["id"] for x in g["nodes"] if x["props"].get("node.name") == SINK]
    return ids[0] if len(ids) == 1 else None


def source_link(g):
    target = sink_id(g)
    return target is not None and any(l["input_node"] == target for l in g["links"])


def classify(row, reference):
    if row.get("returncode") != 0:
        return "probe-refused-or-failed"
    if not reference:
        return "unqualified-common-reference-not-exact"
    return ("exact-at-common-monitor" if row.get("capture", {}).get("exact_payload_once")
            else "nonexact-against-exact-reference")


def diagnose_s32(captured, expected):
    """Locate a near-match only for diagnosis; never changes exact result.

    In a full-S32 source lower bits may disappear in a float graph. Locate
    a 16-frame anchor to distinguish near-precision error from gross
    resampling/drop. Compare one continuous aligned window; no per-frame
    realignment and no acceptance tolerance. 128 container LSB is only
    an anchor search bound (not a proposed quality bound).
    """
    from array import array
    import sys
    dst=array("i");src=array("i")
    dst.frombytes(captured[:len(captured)//8*8])
    src.frombytes(expected[:len(expected)//8*8])
    if sys.byteorder!="little":dst.byteswap();src.byteswap()
    if len(src)<64 or len(dst)<64:
        return {"anchor_found":False}
    anchor=(len(src)//8)*2
    ref=src[anchor:anchor+32]
    if len(ref)<32:return {"anchor_found":False}
    offset=None
    for i in range(0,len(dst)-31,2):
        if abs(dst[i]-ref[0])>128 or abs(dst[i+1]-ref[1])>128:
            continue
        if all(abs(dst[i+j]-v)<=128 for j,v in enumerate(ref)):
            offset=i-anchor;break
    if offset is None:return {"anchor_found":False}
    first=max(0,-offset)
    end=min(len(src),len(dst)-offset)
    altered=maximum=total=0
    for i in range(first,end):
        delta=abs(src[i]-dst[i+offset]);altered+=delta!=0
        maximum=max(maximum,delta);total+=delta
    count=end-first
    return {"anchor_found":True,"anchor_search_bound_container_lsb":128,
            "frame_offset":offset//2,"missing_prefix_frames":first//2,
            "missing_suffix_frames":(len(src)-end)//2,
            "compared_samples":count,"altered_samples":altered,
            "maximum_abs_container_lsb":maximum,"mean_abs_container_lsb":total/max(1,count)}


def selftest():
    validate_capture_oracle()
    import struct
    original=struct.pack("<128i",*(100001+i*257 for i in range(128)))
    rounded=struct.pack("<128i",*(100000+i*257 for i in range(128)))
    result=diagnose_s32(bytes(16)+rounded+bytes(16),original)
    assert result["anchor_found"] and result["maximum_abs_container_lsb"]==1
    assert not capture_metrics(bytes(16)+rounded+bytes(16),original,8)["exact_payload_once"]
    assert classify({"returncode": 0, "capture": {"exact_payload_once": True}}, True) == "exact-at-common-monitor"
    assert classify({"returncode": 0, "capture": {"exact_payload_once": True}}, False).startswith("unqualified")
    assert classify({"returncode": 0, "capture": {"exact_payload_once": False}}, True).startswith("nonexact")
    assert classify({"returncode": 1, "capture": {"exact_payload_once": True}}, True).startswith("probe-refused")


def verify_private(env):
    check(Path(env["PIPEWIRE_RUNTIME_DIR"], "pipewire-0").is_socket(), "private PipeWire socket absent")
    check(Path(env["XDG_RUNTIME_DIR"], "pulse", "native").is_socket(), "private Pulse socket absent")
    server = cmd(env, "pactl", "info")
    check("PipeWire" in server, "Pulse server is not PipeWire")
    return server


def make_sink(env, case):
    _, fmt, _, rate, _ = case
    pulse_fmt = {"s16": "s16le", "s32": "s32le"}[fmt]
    cmd(env, "pw-metadata", "-n", "settings", "0", "clock.force-rate", str(rate))
    module = cmd(env, "pactl", "load-module", "module-null-sink", "sink_name="+SINK,
                 "sink_properties=device.description=CompleteTonePrivateSink",
                 f"format={pulse_fmt}", f"rate={rate}", "channels=2",
                 "channel_map=front-left,front-right")
    check(module.isdecimal(), "null sink module id not returned")
    def ready():
        sinks = cmd(env, "pactl", "list", "short", "sinks")
        names = [x.split()[1] for x in sinks.splitlines() if x.strip()]
        check(all(n in (SINK, "auto_null") for n in names), "unexpected non-test sink in private server")
        return sinks if SINK in names else None
    eventually(ready, 8, "private null sink")
    cmd(env, "pactl", "set-default-sink", SINK)
    eventually(lambda: SINK+".monitor" in cmd(env,"pactl","list","short","sources"),
               8,"private sink monitor")
    for action, target, value in (("set-sink-volume", SINK, "100%"),
                                   ("set-source-volume", SINK+".monitor", "100%"),
                                   ("set-sink-mute", SINK, "0"),
                                   ("set-source-mute", SINK+".monitor", "0")):
        cmd(env, "pactl", action, target, value)
    return module


def player_args(name, probe, case, first, second, raw):
    _, fmt, _, rate, channels = case
    if name == "paplay-reference":
        return ["paplay", "--raw", "--device="+SINK, f"--rate={rate}",
                "--channels=2", "--format="+fmt+"le", "--latency-msec=30", str(raw)], None
    if name == "pw-cat-reference":
        # WAV input with an integer PCM header is generated separately; no
        # sound-file decoder or resampling invoked by CompleteTone itself.
        return ["pw-cat", "--playback", "--target", SINK, str(raw.with_suffix(".wav"))], None
    return [str(probe), "pipewire" if name == "SDL3" else "pulseaudio", fmt,
            str(rate), str(channels), "256", str(first), str(second), "default"], None


def session(root, env, name, probe, case, pair, *, strict=False):
    _, fmt, _, rate, channels = case
    width = WIDTH[fmt] * channels
    first, second, expected, split, frames = pair
    # Startup guard separate from unchanged payload. Compare the entire
    # original PCM (including internal silence), with only zero outside.
    guard = bytes((rate * 3 // 4) * width)
    trailing = bytes((rate // 4) * width)
    guarded_first = root / "guard-first.raw"
    guarded_second = root / "guard-second.raw"
    raw = root / "playback.raw"
    guarded_first.write_bytes(guard+first.read_bytes())
    guarded_second.write_bytes(second.read_bytes()+trailing)
    raw.write_bytes(guard+expected+trailing)
    import wave
    with wave.open(str(raw.with_suffix(".wav")), "wb") as w:
        w.setparams((channels, WIDTH[fmt], rate, 0, "NONE", "not compressed"))
        w.writeframes(guard+expected+trailing)
    row = {"candidate": name, "strict": strict, "guard_frames": rate*3//4,
           "tail_guard_frames": rate//4, "source_frames": frames,
           "format": fmt, "rate": rate, "channels": channels}
    captured = root / "monitor.raw"
    with captured.open("wb") as pcm, (root/"monitor.log").open("wb") as err:
        monitor = subprocess.Popen(["parec", "--raw", "--device="+SINK+".monitor",
                                    f"--rate={rate}", "--channels=2", "--format="+fmt+"le",
                                    "--no-remix", "--no-remap", "--latency-msec=30"],
                                   env=env, stdout=pcm, stderr=err)
        process = None
        try:
            eventually(lambda: cmd(env, "pactl", "list", "short", "source-outputs"),
                       8, "monitor graph connection")
            time.sleep(.35)
            args, _ = player_args(name, probe, case, guarded_first, guarded_second, raw)
            child_env = dict(env, CT_OUTPUT_REQUIRE_NATIVE="1") if strict else env
            before = time.monotonic()
            process = subprocess.Popen(args, env=child_env, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True)
            time.sleep(.55)
            row["active_graph"] = graph(env)
            row["active_sink_inputs"] = cmd(env, "pactl", "list", "short", "sink-inputs")
            row["active_source_outputs"] = cmd(env, "pactl", "list", "short", "source-outputs")
            stdout, stderr = process.communicate(timeout=18)
            row.update(returncode=process.returncode, stderr=stderr[-2000:],
                       wall_ms=(time.monotonic()-before)*1000)
            if probe:
                row["cycles"] = [json.loads(line) for line in stdout.splitlines() if line.strip()]
                if process.returncode == 0:
                    check(len(row["cycles"]) == 1, "probe missing native statistics")
                    r = row["cycles"][0]
                    check(r["supplied_frames"] == frames + rate*3//4 + rate//4,
                          "unexpected submitted length")
                    row["native_geometry"] = native_geometry(r, case)
            time.sleep(.40)
            check(monitor.poll() is None, "private monitor exited")
        finally:
            if process is not None:
                stop(process)
            stop(monitor)
    data = captured.read_bytes()
    row["capture"] = capture_metrics(data, expected, width)
    if fmt=="s32" and row["returncode"]==0 and not row["capture"]["exact_payload_once"]:
        row["integer_diagnostic"]=diagnose_s32(data,expected)
    row["monitor_stderr"] = (root/"monitor.log").read_text(errors="replace")[-1200:]
    if row["returncode"] == 0:
        check(len(data) >= len(expected) and any(data), name + ": no valid monitor workload")
        # Independently verify that the sink was present (exact occurrence
        # provides endpoint evidence, graph snapshot provides routing context).
        check(sink_id(row["active_graph"]) is not None, "sink absent from active graph")
    return row


def removal(root, env, name, probe, case, module):
    # Only this private null sink is removed; never manipulate owner hardware.
    first, second, _, _, frames = fixture(root, case, 3.0)
    _, fmt, _, rate, channels = case
    args = [str(probe), "pipewire" if name=="SDL3" else "pulseaudio",
            fmt, str(rate), str(channels), "256", str(first), str(second), "default"]
    row = {"candidate": name, "source_frames": frames}
    process = subprocess.Popen(args, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        def linked():
            check(process.poll() is None, "player exited before device removal")
            g = graph(env)
            return g if source_link(g) else None
        try:
            row["before_removal"] = eventually(linked, 5, "running playback linked to private sink")
            row["linked_before_removal"]=True
        except RuntimeError as exc:
            row["linked_before_removal"]=False
            row["link_diagnostic"]=str(exc)
        cmd(env, "pactl", "unload-module", module)
        row["sink_removed"] = bool(eventually(lambda: sink_id(graph(env)) is None,
                                                8, "private sink removal"))
        before = time.monotonic()
        try:
            stdout, stderr = process.communicate(timeout=12)
            row["returncode"] = process.returncode
            row["stderr"] = stderr[-2000:]
            row["cycles"] = [json.loads(line) for line in stdout.splitlines() if line.strip()]
            row["classification"] = ("running-removal experiment unqualified: no confirmed link"
                                      if not row["linked_before_removal"] else
                                      "source callback completion after sink loss; NOT delivery evidence"
                                      if process.returncode == 0 else "controlled process refusal/failure")
        except subprocess.TimeoutExpired:
            row["classification"] = "unqualified backend did not return within bounded test window"
            row["timed_out"] = True
        row["after_removal"] = graph(env)
        row["time_after_removal_ms"] = (time.monotonic()-before)*1000
    finally:
        stop(process)
    return row


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--sdl", type=Path)
    p.add_argument("--miniaudio", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()
    selftest()
    if args.self_test:
        print("PipeWire comparator self-tests passed")
        return 0
    if not args.sdl or not args.miniaudio or not args.output:
        p.error("provide both probes and --output")
    report = {"scope": "private PipeWire software graph; no physical device or ViPER",
              "revision": os.getenv("GITHUB_SHA"), "cases": [], "recovery": [], "harness_failures": []}
    try:
        check(not any(Path("/dev/snd").glob("pcm*")),
              "refuse automated private graph experiment on a host with physical PCM devices")
        check(bool(os.getenv("DBUS_SESSION_BUS_ADDRESS")),"run with dbus-run-session -- python3 ...")
        check(all(shutil.which(name) for name in COMMANDS),
              "missing private graph prerequisites: "+", ".join(name for name in COMMANDS if not shutil.which(name)))
    except RuntimeError as exc:
        report["harness_failures"].append(str(exc))
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(report,indent=2)+"\n")
        print(report["harness_failures"])
        return 1
    with tempfile.TemporaryDirectory(prefix="ct-pw-") as directory:
        root = Path(directory)
        runtime = root/"runtime"
        runtime.mkdir(mode=0o700)
        config = root/"config"
        fragment = config/"pipewire"/"pipewire.conf.d"
        fragment.mkdir(parents=True, mode=0o700)
        (fragment/"90-completetone.conf").write_text(
            "context.properties = { default.clock.rate = 48000 default.clock.allowed-rates = [ 44100 48000 96000 192000 ] }\n")
        state = root/"state"
        state.mkdir(mode=0o700)
        env = clean_env()
        env.update(XDG_RUNTIME_DIR=str(runtime), PIPEWIRE_RUNTIME_DIR=str(runtime),
                   PIPEWIRE_REMOTE="pipewire-0", XDG_CONFIG_HOME=str(config), XDG_STATE_HOME=str(state),
                   PULSE_SERVER="unix:"+str(runtime/"pulse"/"native"), PULSE_SINK=SINK,
                   CT_OUTPUT_PULSE_MONITOR_TEST="1")
        for key in ("PIPEWIRE_CONFIG_DIR", "PIPEWIRE_CONFIG_NAME", "PIPEWIRE_CONFIG_PREFIX",
                    "PIPEWIRE_CORE", "PULSE_RUNTIME_PATH", "PULSE_CLIENTCONFIG"):
            env.pop(key, None)
        candidates = (("SDL3", args.sdl.resolve()), ("miniaudio", args.miniaudio.resolve()))
        procs, logs = [], []
        try:
            def start(name):
                f = (root/(name+".log")).open("wb")
                logs.append(f)
                procs.append(subprocess.Popen([name], env=env, stdout=f, stderr=f))
            start("pipewire")
            eventually(lambda: (runtime/"pipewire-0").is_socket(), 8, "PipeWire private socket")
            start("wireplumber")
            start("pipewire-pulse")
            eventually(lambda: (runtime/"pulse"/"native").is_socket(), 8, "PipeWire Pulse private socket")
            report["server"] = verify_private(env).replace(str(root), "<private>")
            report["versions"] = {k:cmd(env,k,"--version") for k in ("pipewire","pipewire-pulse","wireplumber")}
            for index, case in enumerate(CASE_SEQUENCE):
                module = make_sink(env, case)
                try:
                    pair = fixture(root, case, 1.1)
                    row = {"id": index+1, "source": case[0], "sink":cmd(env,"pactl","list","short","sinks"),
                           "settings":cmd(env,"pw-metadata","-n","settings","0"), "trials":[]}
                    report["cases"].append(row)
                    row["enumeration"] = {name:enumerate_devices(probe, "pipewire" if name=="SDL3" else "pulseaudio", env)
                                          for name,probe in candidates}
                    for name,probe in (("pw-cat-reference",None),("paplay-reference",None),*candidates):
                        trial = session(root,env,name,probe,case,pair)
                        row["trials"].append(trial)
                        # Refusals are a relevant candidate result, not proof of
                        # fidelity; independent reference must be a valid workload.
                        if probe is None:
                            check(trial["returncode"]==0, name+" failed")
                    reference = all(t["capture"]["exact_payload_once"] for t in row["trials"][:2])
                    row["common_references_exact"] = reference
                    for trial in row["trials"]:
                        trial["classification"] = classify(trial,reference)
                    # Explicitly separate strict preflight from the exploratory
                    # path that permits observed library/server conversions.
                    row["strict_trials"] = []
                    for name,probe in candidates:
                        trial = session(root,env,name,probe,case,pair,strict=True)
                        trial["classification"] = classify(trial,reference)
                        row["strict_trials"].append(trial)
                        if trial["returncode"]==0:
                            check(trial["native_geometry"],"strict candidate accepted different library geometry")
                    if case[0] in QUALIFIED_CASES:
                        row["regression_gate_passed"]=reference and all(
                            t["classification"]=="exact-at-common-monitor" and t.get("native_geometry",False)
                            for t in row["trials"][2:]+row["strict_trials"])
                        if not row["regression_gate_passed"]:
                            report["harness_failures"].append("previously qualified exact graph regression: "+case[0])
                    print("PipeWire",case[0],reference,
                          [(t["candidate"],t["classification"]) for t in row["trials"][2:]],flush=True)
                finally:
                    cmd(env,"pactl","unload-module",module)
            for name,probe in candidates:
                case = STEREO[1]
                module = make_sink(env, case)
                row = removal(root,env,name,probe,case,module)
                report["recovery"].append(row)
                module = make_sink(env,case)
                try:
                    pair=fixture(root,case,1.0)
                    row["fresh_session"] = session(root,env,name,probe,case,pair)
                    row["fresh_session_exact"] = (row["fresh_session"]["returncode"]==0 and
                                                   row["fresh_session"]["capture"]["exact_payload_once"])
                    if not row["fresh_session_exact"] or not row["linked_before_removal"] or not row["sink_removed"]:
                        report["harness_failures"].append("previously qualified virtual removal/fresh-session regression: "+name)
                finally:
                    cmd(env,"pactl","unload-module",module)
        except (OSError, RuntimeError, ValueError, AssertionError, subprocess.SubprocessError) as exc:
            report["harness_failures"].append(str(exc))
        finally:
            for proc in reversed(procs):
                stop(proc)
            for f in logs:
                f.close()
            report["logs"] = {name:(root/(name+".log")).read_text(errors="replace")[-4000:].replace(str(root),"<private>")
                              for name in ("pipewire","wireplumber","pipewire-pulse") if (root/(name+".log")).exists()}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2)+"\n")
    print("Private PipeWire harness failures:",report["harness_failures"])
    return 1 if report["harness_failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
