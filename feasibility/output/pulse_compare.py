#!/usr/bin/env python3
"""Optional real-time software sink/monitor experiment on an isolated PulseAudio server."""
import argparse
import json
import os
import subprocess
import struct
import tempfile
import time
from pathlib import Path

from evaluate import capture_metrics, fixture, run

CASE = ("pulse-48k", "s16", 16, 48000, 2)

def diagnose_s16(captured, expected):
    """Diagnostic alignment only: never upgrades the exact comparator."""
    frames=list(struct.iter_unpack("<hh",captured[:len(captured)//4*4]))
    src=list(struct.iter_unpack("<hh",expected))
    offsets=[]
    for anchor in (0,len(src)//4,len(src)//2+32,3*len(src)//4,len(src)-32):
        marker=src[anchor:anchor+16]
        # Check exact/near-exact reproducible anchors; a ±2 LSB bound here
        # locates likely alignment, it is NOT a fidelity acceptance tolerance.
        for i,left in enumerate(frames[:-15]):
            if abs(left[0]-marker[0][0])>2 or abs(left[1]-marker[0][1])>2:
                continue
            if all(abs(a-b)<=2 for u,v in zip(marker,frames[i:i+16]) for a,b in zip(u,v)):
                offsets.append({"source_frame":anchor,"capture_frame":i,"offset":i-anchor})
                break
    result={"near_exact_anchors":offsets,"captured_frames":len(frames),
            "expected_frames":len(src)}
    if offsets:
        offset=offsets[0]["offset"]
        first=max(0,-offset)
        end=min(len(src),len(frames)-offset)
        if end>first:
            delta=[a-b for i in range(first,end) for a,b in zip(src[i],frames[i+offset])]
            result.update(overlap_frames=end-first, missing_prefix_frames=first,
                          missing_suffix_frames=len(src)-end,
                          max_abs_s16_lsb=max(map(abs,delta)),
                          altered_samples=sum(v!=0 for v in delta),
                          compared_samples=len(delta))
    return result

def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--sdl",required=True,type=Path)
    parser.add_argument("--miniaudio",required=True,type=Path)
    parser.add_argument("--integrated-sdl",type=Path)
    parser.add_argument("--integrated-miniaudio",type=Path)
    parser.add_argument("--library-dir",type=Path,help="Isolate pinned FFmpeg runtime for integrated native probes only")
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--capture-dir",type=Path,help="Retain only generated virtual PCM fixtures/captures as test artifacts")
    args=parser.parse_args()
    if bool(args.integrated_sdl)!=bool(args.integrated_miniaudio):
        parser.error("provide both integrated candidates")
    report={"endpoint":"private PulseAudio null sink monitored with parec, no physical output",
            "case":list(CASE),"cases":[],"failures":[]}
    output=args.output.resolve()
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ct-pulse-") as path:
        root=Path(path)
        runtime=root/"runtime"
        runtime.mkdir(mode=0o700)
        config=root/"config"/"pulse"
        config.mkdir(mode=0o700,parents=True)
        (root/"state").mkdir(mode=0o700)
        (config/"daemon.conf").write_text(
            "default-sample-format = s16le\n"
            "default-sample-rate = 48000\n"
            "alternate-sample-rate = 48000\n"
            "default-sample-channels = 2\n"
            "avoid-resampling = no\n"
            "flat-volumes = no\n")
        report["daemon_config"]=(config/"daemon.conf").read_text()
        env=os.environ.copy()
        env.update(XDG_RUNTIME_DIR=str(runtime),XDG_CONFIG_HOME=str(root/"config"),PULSE_RUNTIME_PATH=str(runtime),
                   PULSE_STATE_PATH=str(root/"state"),PULSE_SERVER="unix:"+str(root/"socket"),
                   PULSE_SINK="ct_test",CT_OUTPUT_PULSE_MONITOR_TEST="1")
        # Explicit private socket in a mode-0700 temporary directory, no
        # hardware modules, no default config or existing server.
        daemon_args=["pulseaudio","-n","--daemonize=no","--use-pid-file=no",
                     "--exit-idle-time=-1","--realtime=no","--high-priority=no",
                     "--disable-shm=yes","--log-target=stderr",
                     "--load=module-native-protocol-unix socket="+str(root/"socket")+" auth-anonymous=1",
                     "--load=module-null-sink sink_name=ct_test rate=48000 channels=2 format=s16le channel_map=front-left,front-right"]
        with (root/"server.log").open("wb") as log:
            daemon=None
            try:
                daemon=subprocess.Popen(daemon_args,env=env,stdout=log,stderr=log)
                for _ in range(50):
                    if daemon.poll() is not None:
                        raise RuntimeError("private PulseAudio server exited")
                    p=subprocess.run(["pactl","info"],env=env,capture_output=True,text=True,timeout=3)
                    if p.returncode==0:
                        report["server_info"]=p.stdout.replace(str(root),"<private-temp>")
                        break
                    time.sleep(.1)
                else:
                    raise RuntimeError("private PulseAudio server unavailable")
                subprocess.run(["pactl","set-default-sink","ct_test"],env=env,check=True,timeout=5)
                subprocess.run(["pactl","set-sink-volume","ct_test","100%"],env=env,check=True,timeout=5)
                subprocess.run(["pactl","set-source-volume","ct_test.monitor","100%"],env=env,check=True,timeout=5)
                subprocess.run(["pactl","set-sink-mute","ct_test","0"],env=env,check=True,timeout=5)
                subprocess.run(["pactl","set-source-mute","ct_test.monitor","0"],env=env,check=True,timeout=5)
                report["sink_spec"]=subprocess.check_output(["pactl","list","short","sinks"],env=env,text=True,timeout=5)
                report["monitor_spec"]=subprocess.check_output(["pactl","list","short","sources"],env=env,text=True,timeout=5)
                pair=fixture(root,CASE,1.0)
                source=root/"reference.raw"
                # Guard is *test-owned* silence, not part of the source under
                # comparison. Run #15 had zero alterations in the overlap but
                # missed 63/360 initial frames, including paplay. Give capture
                # startup a guard interval; still require the ENTIRE unmodified
                # original payload and only zero outside it.
                guard_frames=12000
                guard=bytes(guard_frames*4)
                report["test_guard_frames"]=guard_frames
                source.write_bytes(guard+pair[2])
                first,second,expected,split,frames=pair
                guard_file=root/"guard.raw";guard_file.write_bytes(guard)
                guarded_first=root/"guarded-first.raw";guarded_first.write_bytes(guard+first.read_bytes())
                guarded_pair=(guarded_first,second,guard+expected,split+guard_frames,frames+guard_frames)
                integrated_tracks=[]
                if args.integrated_sdl:
                    (root/".ct-decoder-fixture").write_text("CompleteTone synthetic decoder fixtures only\n")
                    for raw,count in ((guard_file,guard_frames),(first,split),(second,frames-split)):
                        dest=raw.with_suffix(".flac")
                        subprocess.run(["ffmpeg","-nostdin","-hide_banner","-loglevel","error","-f","s16le","-ar","48000","-ac","2","-i",str(raw),"-c:a","flac",str(dest)],check=True,timeout=15)
                        integrated_tracks.append(f"{dest.name}:{count}")
                if args.capture_dir:
                    args.capture_dir.mkdir(parents=True,exist_ok=True)
                    (args.capture_dir/"generated-reference.raw").write_bytes(pair[2])
                candidates=[("paplay-reference",None),("SDL3",args.sdl),("miniaudio",args.miniaudio)]
                if args.integrated_sdl:
                    candidates.extend([("integrated-SDL3",args.integrated_sdl),("integrated-miniaudio",args.integrated_miniaudio)])
                for name,probe in candidates:
                    row={"candidate":name}
                    report["cases"].append(row)
                    capture=root/"capture.raw"
                    with capture.open("wb") as pcm, (root/"record.log").open("wb") as err:
                        monitor=subprocess.Popen(["parec","--raw","--device=ct_test.monitor","--rate=48000",
                                                  "--channels=2","--format=s16le","--no-remix","--no-remap",
                                                  "--latency-msec=30"],env=env,stdout=pcm,stderr=err)
                        try:
                            # Give the monitor real time to connect before a
                            # source is started. All waits belong to this test.
                            for _ in range(40):
                                if monitor.poll() is not None:
                                    raise RuntimeError("monitor exited before playback")
                                ready=subprocess.check_output(["pactl","list","short","source-outputs"],env=env,text=True,timeout=3)
                                if ready.strip():
                                    row["source_output"]=ready
                                    break
                                time.sleep(.05)
                            else:
                                raise RuntimeError("monitor did not connect")
                            # Warm the shared virtual clock before submission.
                            time.sleep(.40)
                            row["sink_before"]=subprocess.check_output(["pactl","list","short","sinks"],env=env,text=True,timeout=5)
                            row["source_before"]=subprocess.check_output(["pactl","list","short","sources"],env=env,text=True,timeout=5)
                            before=time.monotonic()
                            if probe is None:
                                p=subprocess.run(["paplay","--raw","--device=ct_test","--rate=48000",
                                                  "--channels=2","--format=s16le","--latency-msec=30",str(source)],
                                                 env=env,capture_output=True,text=True,timeout=15)
                                row.update(returncode=p.returncode,stderr=p.stderr)
                            elif name.startswith("integrated-"):
                                native_env=env.copy()
                                if args.library_dir:
                                    native_env["LD_LIBRARY_PATH"]=str(args.library_dir.resolve())+os.pathsep+native_env.get("LD_LIBRARY_PATH","")
                                p=subprocess.run([str(probe.resolve()),str(root),"pulseaudio","default","256","32768","0","strict","s16","48000","2",*integrated_tracks],
                                                 env=native_env,capture_output=True,text=True,timeout=20)
                                row.update(returncode=p.returncode,stderr=p.stderr)
                                row["groups"]=[json.loads(line) for line in p.stdout.splitlines() if line.strip()]
                                stream=next((r for r in row["groups"] if r.get("kind")=="stream"),{})
                                if not stream.get("success") or stream.get("starvation_frames")!=0 or stream.get("submitted_frames")!=frames+guard_frames:
                                    report["failures"].append(name+": integrated submission failed")
                            else:
                                row.update(run(probe.resolve(),"pulseaudio",CASE,guarded_pair,env=env))
                            row["playback_wall_ms"]=(time.monotonic()-before)*1000
                            time.sleep(.50)
                            if monitor.poll() is not None:
                                raise RuntimeError("monitor exited during playback")
                        finally:
                            stop(monitor)
                    data=capture.read_bytes()
                    row["capture"]=capture_metrics(data,pair[2],4)
                    if not row["capture"]["exact_payload_once"]:
                        row["diagnostic_alignment"]=diagnose_s16(data,pair[2])
                    if args.capture_dir:
                        (args.capture_dir/(name.lower()+"-monitor.raw")).write_bytes(data)
                    row["monitor_stderr"]=(root/"record.log").read_text(errors="replace")[-2000:]
                    if row["returncode"]!=0 or len(data)<len(pair[2]) or not any(data):
                        report["failures"].append(name+": virtual monitor did not record a valid workload")
                    # Exact continuous PCM is an observable result, not a timing
                    # gate on a shared CI scheduler. Failed comparisons retain
                    # evidence and are not claimed as qualified.
            except (OSError,RuntimeError,subprocess.SubprocessError,AssertionError) as exc:
                report["failures"].append(str(exc))
            finally:
                if daemon is not None: stop(daemon)
        report["server_log_tail"]=(root/"server.log").read_text(errors="replace")[-6000:].replace(str(root),"<private-temp>")
    report["reference_exact"]=next((r.get("capture",{}).get("exact_payload_once",False)
                                    for r in report["cases"] if r["candidate"]=="paplay-reference"),False)
    report["classification"]="Common monitor reference exact" if report["reference_exact"] else "Shared-path reference not exact; not an isolated library fidelity oracle"
    if report["reference_exact"]:
        for row in report["cases"]:
            if row["candidate"]!="paplay-reference" and not row.get("capture",{}).get("exact_payload_once"):
                report["failures"].append(row["candidate"]+": exact common reference but candidate payload not exact")
    output.write_text(json.dumps(report,indent=2)+"\n")
    for row in report["cases"]:
        print(row["candidate"],row.get("capture",{}).get("exact_payload_once","not captured"))
    if report["failures"]:
        print(report["failures"])
        raise SystemExit(1)

if __name__=="__main__":
    main()
