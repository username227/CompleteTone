#!/usr/bin/env python3
"""Opt-in Linux direct ALSA evidence, never run by CI.

No music, no root, no settings changes; uses only low-amplitude generated
PCM. The owner chooses one numeric hw:CARD,DEVICE and explicitly agrees
to audible playback. An observed hw_params is not independent DAC PCM.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile
import time

from device_qualification import STEREO, clean_env, native_geometry
from evaluate import fixture, sha

FORMATS = {"s16":"S16_LE","s32":"S32_LE","f32":"FLOAT_LE"}


def sample_hw(card, device):
    root = Path(f"/proc/asound/card{card}/pcm{device}p")
    observations = []
    for params in sorted(root.glob("sub*/hw_params")):
        try:
            observations.append({"substream":params.parent.name, "hw_params":params.read_text().strip(),
                                 "status":(params.parent/"status").read_text().strip()})
        except OSError as exc:
            observations.append({"substream":params.parent.name,"error":str(exc)})
    return observations


def exact_hw(rows, case):
    _, fmt, _, rate, channels = case
    for row in rows:
        text = row.get("hw_params","")
        if (re.search(r"(?m)^format:\s*"+FORMATS[fmt]+r"\s*$",text)
            and re.search(r"(?m)^rate:\s*"+str(rate)+r"(?:\s|$)",text)
            and re.search(r"(?m)^channels:\s*"+str(channels)+r"\s*$",text)):
            return True
    return False


def silence_open(env, device, case):
    _, fmt, _, rate, channels = case
    p = subprocess.run(["aplay","-q","-D",device,"-t","raw","-f",FORMATS[fmt],
                        "-r",str(rate),"-c",str(channels),"-d","1","/dev/zero"],
                       env=env,capture_output=True,text=True,timeout=5)
    return {"returncode":p.returncode,"stderr":p.stderr[-1500:],
            "busy_reported":"resource busy" in p.stderr.lower()}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sdl",type=Path,required=True)
    p.add_argument("--miniaudio",type=Path,required=True)
    p.add_argument("--device",required=True,help="numeric hw:CARD,DEVICE from aplay -l")
    p.add_argument("--case",choices=[x[0] for x in STEREO],action="append")
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--confirm-physical-output",action="store_true")
    p.add_argument("--test-contention",action="store_true",help="also attempt a one-second silent second open and post-close reference")
    args=p.parse_args()
    if not args.confirm_physical_output:
        p.error("this test produces low-amplitude synthetic noise; set safe listening levels, choose the target and explicitly confirm")
    m=re.fullmatch(r"hw:([0-9]{1,3}),([0-9]{1,3})",args.device)
    if not m or platform.system()!="Linux":
        p.error("requires Linux numeric hw:CARD,DEVICE")
    card,device=map(int,m.groups())
    if not Path(f"/dev/snd/pcmC{card}D{device}p").exists():
        p.error("selected playback PCM not present")
    if args.output.exists():
        p.error("choose a new evidence filename")
    if args.test_contention and not shutil.which("aplay"):
        p.error("aplay is required for optional contention control")
    cases=[x for x in STEREO if not args.case or x[0] in args.case]
    candidates=(("SDL3",args.sdl.resolve()),("miniaudio",args.miniaudio.resolve()))
    # No server or kernel changes. Only this exact selected hw PCM.
    env=dict(clean_env(),CT_OUTPUT_REQUIRE_NATIVE="1",CT_OUTPUT_DIRECT_HW_TEST="1",LC_ALL="C")
    report={"scope":"owner direct ALSA hardware observation, not DAC PCM fidelity",
            "platform":platform.platform(),"target":args.device,"cases":[]}
    with tempfile.TemporaryDirectory(prefix="ct-hardware-") as d:
        root=Path(d)
        for case in cases:
            # Eight seconds leaves time to observe OS hardware and optional
            # second open. The fixture is deterministic, low-amplitude noise.
            first,second,data,_,frames=fixture(root,case,8.0)
            _,fmt,_,rate,channels=case
            for name,probe in candidates:
                row={"candidate":name,"case":case[0],"format":fmt,"rate":rate,"channels":channels,
                     "source_frames":frames,"sha256":sha(data),"before":sample_hw(card,device)}
                report["cases"].append(row)
                proc=None
                try:
                    proc=subprocess.Popen([str(probe),"alsa",fmt,str(rate),str(channels),"256",
                                           str(first),str(second),args.device],env=env,
                                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                    until=time.monotonic()+4
                    observations=[]
                    while proc.poll() is None and time.monotonic()<until:
                        obs=sample_hw(card,device)
                        if obs and any(x.get("hw_params","closed")!="closed" for x in obs):
                            observations=obs
                            # sample a second time while playback is active
                            time.sleep(.20)
                            observations+=sample_hw(card,device)
                            break
                        time.sleep(.10)
                    row["active_hardware"]=observations
                    row["requested_hardware_geometry_observed"]=exact_hw(observations,case)
                    # Do not attribute a pre-existing stream to the candidate;
                    # owner PID is independently provided by ALSA when exposed.
                    owned=[x for x in observations if re.search(
                        r"(?m)^owner_pid\s*:\s*"+str(proc.pid)+r"\s*$",x.get("status",""))]
                    row["candidate_pid"]=proc.pid
                    row["hardware_geometry_attributed_to_candidate"]=exact_hw(owned,case)
                    if args.test_contention and proc.poll() is None and row["hardware_geometry_attributed_to_candidate"]:
                        row["concurrent_second_open"]=silence_open(env,args.device,case)
                    out,err=proc.communicate(timeout=18)
                    row.update(returncode=proc.returncode,stderr=err[-3000:],
                               cycles=[json.loads(line) for line in out.splitlines() if line.strip()])
                    row["library_geometry_observed"]=bool(row["returncode"]==0 and row["cycles"] and
                                                           native_geometry(row["cycles"][0],case))
                except (OSError,subprocess.SubprocessError,ValueError) as exc:
                    row["error"]=str(exc)
                finally:
                    if proc is not None and proc.poll() is None:
                        proc.terminate()
                        try:proc.wait(timeout=4)
                        except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=4)
                    row["after"]=sample_hw(card,device)
                if args.test_contention and "concurrent_second_open" in row:
                    try:row["postclose_silent_reference_open"]=silence_open(env,args.device,case)
                    except (OSError,subprocess.SubprocessError) as exc:row["reference_error"]=str(exc)
                row["exclusive_contention_observed"]=bool(
                    row.get("concurrent_second_open",{}).get("busy_reported") and
                    row.get("postclose_silent_reference_open",{}).get("returncode")==0 and
                    row.get("hardware_geometry_attributed_to_candidate"))
                print(name,case[0],row.get("library_geometry_observed"),
                      row.get("requested_hardware_geometry_observed"),flush=True)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x") as f:
        json.dump(report,f,indent=2)
        f.write("\n")


if __name__=="__main__":
    main()
