#!/usr/bin/env python3
"""Optional real-time software sink/monitor experiment on an isolated PulseAudio server."""
import argparse
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from evaluate import capture_metrics, fixture, run

CASE = ("pulse-48k", "s16", 16, 48000, 2)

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
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    report={"endpoint":"private PulseAudio null sink monitored with parec, no physical output",
            "case":list(CASE),"cases":[],"failures":[]}
    output=args.output.resolve()
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ct-pulse-") as path:
        root=Path(path)
        runtime=root/"runtime"
        runtime.mkdir(mode=0o700)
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
                     "--load=module-null-sink sink_name=ct_test rate=48000 channels=2 format=s16le"]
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
                pair=fixture(root,CASE,1.0)
                source=root/"reference.raw"
                source.write_bytes(pair[2])
                for name,probe in (("paplay-reference",None),("SDL3",args.sdl),("miniaudio",args.miniaudio)):
                    row={"candidate":name}
                    report["cases"].append(row)
                    capture=root/"capture.raw"
                    with capture.open("wb") as pcm, (root/"record.log").open("wb") as err:
                        monitor=subprocess.Popen(["parec","--raw","--device=ct_test.monitor","--rate=48000",
                                                  "--channels=2","--format=s16le","--no-remix",
                                                  "--latency-msec=30"],env=env,stdout=pcm,stderr=err)
                        try:
                            # Give the monitor real time to connect before a
                            # source is started. All waits belong to this test.
                            time.sleep(.25)
                            if monitor.poll() is not None:
                                raise RuntimeError("monitor exited before playback")
                            before=time.monotonic()
                            if probe is None:
                                p=subprocess.run(["paplay","--raw","--device=ct_test","--rate=48000",
                                                  "--channels=2","--format=s16le","--latency-msec=30",str(source)],
                                                 env=env,capture_output=True,text=True,timeout=15)
                                row.update(returncode=p.returncode,stderr=p.stderr)
                            else:
                                row.update(run(probe.resolve(),"pulseaudio",CASE,pair,env=env))
                            row["playback_wall_ms"]=(time.monotonic()-before)*1000
                            time.sleep(.25)
                            if monitor.poll() is not None:
                                raise RuntimeError("monitor exited during playback")
                        finally:
                            stop(monitor)
                    data=capture.read_bytes()
                    row["capture"]=capture_metrics(data,pair[2],4)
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
    output.write_text(json.dumps(report,indent=2)+"\n")
    for row in report["cases"]:
        print(row["candidate"],row.get("capture",{}).get("exact_payload_once","not captured"))
    if report["failures"]:
        print(report["failures"])
        raise SystemExit(1)

if __name__=="__main__":
    main()
