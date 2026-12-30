#!/usr/bin/env python3
"""Integrated FFmpeg -> bounded PCM ring -> actual candidate output adapters."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile
import time

def module(name, path):
    spec=importlib.util.spec_from_file_location(name,path)
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
    return result

here=Path(__file__).resolve().parent
dec=module("decoder_evidence",here.parent/"decoder"/"evaluate.py")
out=module("output_evidence",here.parent/"output"/"evaluate.py")
check=dec.check
PERIOD=256

def encode_pair(ff,aac,root,key,fmt,rate,ch,bits,codec,ext,opts,seconds=.22):
    fixture=(key,fmt,bits,rate,ch)
    first,second,pcm,split,frames=out.fixture(root,fixture,seconds)
    tracks=[]
    for i,source in enumerate((first,second)):
        rec={"fmt":"flt" if fmt=="f32" else fmt,"rate":rate,"channels":ch,"bits":bits,
             "layout":"5.1" if ch==6 else "mono" if ch==1 else "stereo",
             "source":source.name,"frames":split if i==0 else frames-split}
        tracks.append(dec.encode(aac if codec=="aac" else ff,root,rec,key+str(i)+ext,codec,*opts))
    return tracks,pcm

def decode_ref(probe,ff,root,tracks,is_lossy,require_count=True):
    expected=[];meta=[]
    for rec in tracks:
        name=rec["file"]
        m,_=dec.native(probe,root,name,name+".integrated-reference")
        data=(root/(name+".integrated-reference")).read_bytes()
        if require_count:check(m["frames"]==rec["frames"],f"{name}: presentation count {m['frames']} != fixture count {rec['frames']}")
        fmt=m["packed_format"]
        check(m["rate"]==rec["rate"] and m["channels"]==rec["channels"],f"{name}: native properties")
        if not is_lossy:
            check(data==(root/rec["source"]).read_bytes(),f"{name}: standalone decoder differs from synthetic source")
            independent={"exact_source":True}
        else:
            other=dec.cli_ref(ff,root,rec,fmt,name+".cli-reference",m["codec"],scalar="--disable-x86asm" in m["configuration"])
            # AAC's explicit sample-unit MP4 presentation extent is separately
            # qualified in 0.11.5. This is not a tolerance for transport.
            if m["declared_presentation_frames"]>=0 and m["codec"]=="aac":
                check(len(other)>=len(data),"short AAC CLI reference")
                other=other[:len(data)]
            vorbis_reference=None
            if m["declared_presentation_frames"]>=0 and m["codec"]=="vorbis":
                original=dec.compare(data,other,fmt)
                other,vorbis_reference=dec.vorbis_reference(root/name)
                vorbis_reference["uncorrected_cli_comparison"]=original
            independent=dec.compare(data,other,fmt)
            independent["reference"]="independent libsndfile/libvorbisfile" if vorbis_reference else "separate FFmpeg CLI; may differ by version/implementation"
            if vorbis_reference:
                independent["details"]=vorbis_reference
                check(independent.get("same_length") and independent.get("max_abs_difference",1)<=2**-15,"independent corrected Vorbis reference")
            if m["version"].split("-")[0]==dec.call([ff,"-version"]).stdout.decode().splitlines()[0].split()[2].split("-")[0]:
                check(independent.get("same_length") and independent.get("max_abs_difference",1)<=2**-15,"same-release decoder comparison")
        expected.append(data)
        meta.append({"file":name,"frames":m["frames"],"source_frames":rec["frames"],"format":fmt,"layout":m["layout"],"source_bits":m["source_bits_reported"],"sha256":out.sha(data),"independent":independent})
    return expected,meta

def spec_group(mode,fmt,rate,ch,tracks,offsets=None):
    offsets=offsets or [0]*len(tracks)
    return [mode,fmt,str(rate),str(ch)]+[f"{t['file']}:{t['frames']-o}:{o}" for t,o in zip(tracks,offsets)]

def launch(probe,root,backend,groups,capacity,*,env=None,stall=0,device="default",capture=False,timeout=45):
    args=[str(probe),str(root),backend,device,str(PERIOD),str(capacity),str(stall)]
    for i,g in enumerate(groups):
        if i:args.append("--next")
        args.extend(g)
    env=(env or os.environ).copy()
    if dec.PROBE_ENV:
        env["LD_LIBRARY_PATH"]=dec.PROBE_ENV["LD_LIBRARY_PATH"]
    started=time.monotonic()
    p=subprocess.run(args,env=env,text=True,capture_output=True,timeout=timeout,
                     preexec_fn=out.bounded_file if capture else None)
    rows=[json.loads(line) for line in p.stdout.splitlines() if line.strip()]
    result={"returncode":p.returncode,"stderr":p.stderr[-2500:],"wall_ms":(time.monotonic()-started)*1000,
            "groups":rows}
    check(p.returncode==0,f"{probe.name} {groups}: {result}")
    streams=[r for r in rows if r.get("kind")=="stream"]
    playback=[r for r in rows if r.get("candidate")]
    check(len(streams)==len(groups),f"missing stream events {result}")
    check(len(playback)==sum(g[0]!="refuse" for g in groups),"missing/extra playback events")
    for g,s in zip(groups,streams):
        check(s["success"]==(g[0]!="refuse"),"group outcome")
        if s["success"]:
            check(s["starvation_frames"]==0 and s["expected_frames"]==s["produced_frames"]==s["submitted_frames"],"submission/count invariant")
    return result

def fixed_capture(probe,root,key,group,expected,fmt,channels,*,permute=False,extra_group=None):
    path=root/(key+".capture")
    env=out.alsa_environment(root,path)
    env.pop("CT_OUTPUT_MA_DEFAULT_MAP_TEST",None)
    env.pop("CT_OUTPUT_MA_PREPERMUTE_ALSA_TEST",None)
    if permute:env["CT_OUTPUT_MA_PREPERMUTE_ALSA_TEST"]="1"
    groups=([extra_group] if extra_group else [])+[group]
    frames=len(expected)//(out.WIDTH[fmt]*channels)
    result=launch(probe,root,"alsa",groups,max(512,frames+256),env=env,capture=True)
    got=path.read_bytes()
    result["capture"]=out.capture_metrics(got,expected,out.WIDTH[fmt]*channels)
    check(result["capture"]["exact_payload_once"],f"{probe.name} {key}: {result['capture']}")
    path.unlink()
    return result

def seek_study(probe,ff,aac,root,extended):
    evidence={}
    for fmt,ext,codec,rate,opts in (
        ("mp3-cbr",".mp3","libmp3lame",44100,["-b:a","192k"]),
        ("mp3-vbr",".mp3","libmp3lame",44100,["-q:a","2"]),
        ("aac-exact",".m4a","aac",44100,["-movie_timescale","44100","-f","mp4","-b:a","192k"]),
        ("opus",".opus","libopus",48000,["-b:a","128k"])):
        n=rate*(20 if extended else 7)+137
        rec=dec.source(root,"seek-"+fmt,rate,2,"s16",16,n)
        rec=dec.encode(aac if codec=="aac" else ff,root,rec,"seek-"+fmt+ext,codec,*opts)
        name=rec["file"];m,_=dec.native(probe,root,name,name+".full")
        data=(root/(name+".full")).read_bytes()
        check(m["frames"]==n,f"{name}: exact presentation count")
        width=dec.FORMATS[m["packed_format"]][2]*2;count=257
        targets=[n//2+13,0,n-count,rate+131,rate*3+7]
        strategies=["restart","native"]+[f"preroll:{rate*j//4}" for j in (1,4,8)]
        rows=[]
        for method in strategies:
            # Separate seeks make failures at one position visible without
            # invalidating results at the remaining positions.
            tests=[]
            for i,target in enumerate(targets):
                dest=name+"."+method.replace(":","-")+"-"+str(i)
                sm,err=dec.native(probe,root,name,dest,method,count,target,ok=False)
                actual=(root/dest).read_bytes() if sm else b""
                want=data[target*width:(target+count)*width]
                exact=bool(sm and actual==want)
                row={"target":target,"exact":exact,"error":err if not sm else "",
                     "seek_ms":sm["seek_ms"] if sm else None,
                     "decoded_frames":sm["raw_decoded_frames"] if sm else None}
                if sm and not exact:row["difference"]=dec.compare(actual,want,m["packed_format"])
                tests.append(row)
                check(method!="restart" or exact,f"{name}: restart oracle failed")
            combined=name+"."+method.replace(":","-")+"-repeated"
            repeated,err=dec.native(probe,root,name,combined,method,count,*targets,ok=False)
            want=b"".join(data[target*width:(target+count)*width] for target in targets)
            repeated_exact=bool(repeated and (root/combined).read_bytes()==want)
            check(method!="restart" or repeated_exact,"restart repeated seek oracle failed")
            rows.append({"strategy":method,"all_exact":all(x["exact"] for x in tests) and repeated_exact,"cases":tests,
                         "repeated":{"exact":repeated_exact,"seek_ms":repeated["seek_ms"] if repeated else None,"error":err if not repeated else ""}})
        evidence[fmt]={"frames":n,"rate":rate,"strategies":rows,"qualification":"experimental; even a fully exact fixture set is not a generic fast-seek approval"}
    return evidence

def ogg_eos_granule(path):
    # Independent structural verification for generated single-stream Ogg
    # fixtures. This is NOT a production parser or gapless trim policy.
    data=path.read_bytes();pos=0;serial=None;sequence=0;last=None
    while pos<len(data):
        check(len(data)-pos>=27 and data[pos:pos+5]==b"OggS\0","invalid Ogg header")
        n=data[pos+26];check(pos+27+n<=len(data),"truncated lacing")
        end=pos+27+n+sum(data[pos+27:pos+27+n]);check(end<=len(data),"truncated page")
        page=bytearray(data[pos:end]);flags=page[5]
        ident=int.from_bytes(page[14:18],"little");seq=int.from_bytes(page[18:22],"little")
        if serial is None:
            serial=ident;check(flags&2 and seq==0,"missing BOS")
        check(ident==serial and seq==sequence and last is None,"not a single logical complete stream")
        expected_crc=int.from_bytes(page[22:26],"little");page[22:26]=bytes(4)
        crc=0
        for value in page:
            crc^=value<<24
            for bit in range(8):crc=((crc<<1)^(0x04c11db7 if crc&0x80000000 else 0))&0xffffffff
        check(crc==expected_crc,"invalid Ogg CRC")
        if flags&4:last=int.from_bytes(page[6:14],"little")
        pos=end;sequence+=1
    check(last is not None and last<2**63,"missing valid EOS granule")
    return last

def suite(a,root):
    ff=a.ffmpeg;aac=a.aac_ffmpeg or ff
    (root/".ct-decoder-fixture").write_text(dec.MARKER)
    out.validate_capture_oracle()
    matrix=[
        ("cd","s16",44100,2,16,"flac",".flac",[],False),
        ("hi24","s32",96000,2,24,"flac",".flac",["-bits_per_raw_sample","24"],False),
        ("hi32","s32",192000,2,32,"pcm_s32le",".wav",[],False),
        ("float","f32",48000,2,32,"pcm_f32le",".wav",[],False),
        ("mono","s16",44100,1,16,"pcm_s16le",".wav",[],False),
        ("surround","s32",48000,6,24,"flac",".flac",["-bits_per_raw_sample","24"],False),
        ("mp3","s16",44100,2,16,"libmp3lame",".mp3",["-b:a","192k"],True),
        ("aac","s16",44100,2,16,"aac",".m4a",["-movie_timescale","44100","-f","mp4","-b:a","192k"],True),
        ("opus","s16",48000,2,16,"libopus",".opus",["-b:a","128k"],True),
        ("vorbis","s16",44100,2,16,"libvorbis",".ogg",["-q:a","5"],True),
    ]
    fixtures={};results={}
    for key,fmt,rate,ch,bits,codec,ext,opts,lossy in matrix:
        tracks,original=encode_pair(ff,aac,root,key,fmt,rate,ch,bits,codec,ext,opts,seconds=2.0 if key=="vorbis" else .22)
        reference,meta=decode_ref(a.decoder,ff,root,tracks,lossy)
        fmt="f32" if lossy else fmt
        check(not lossy or all(x["format"]=="flt" for x in meta),"expected FFmpeg float decoded PCM")
        check(lossy or b"".join(reference)==original,"split fixture source equality")
        fixtures[key]=(tracks,reference,fmt,rate,ch)
        results[key]={"native_reference":meta,"lossy":lossy,"total_frames":sum(t["frames"] for t in tracks),"capture":{}}
    # Regression for the previously broken first-and-EOS-page Vorbis
    # split. Corrected presentation must match an independent Ogg Vorbis
    # reference; both output candidates must capture that entire sequence.
    short_vorbis,_=encode_pair(ff,aac,root,"vorbis-short","s16",44100,2,16,"libvorbis",".ogg",["-q:a","5"])
    short_vorbis_ref,short_vorbis_meta=decode_ref(a.decoder,ff,root,short_vorbis,True)
    for record,meta in zip(short_vorbis,short_vorbis_meta):
        meta["ogg_eos_granule"]=ogg_eos_granule(root/record["file"])
        check(meta["ogg_eos_granule"]==record["frames"],"generated Vorbis EOS granule disagrees with original")
        try:
            other=dec.cli_ref(ff,root,record,"flt",record["file"]+".libvorbis","libvorbis")
            meta["libvorbis_cli_frames"]=len(other)//8
        except RuntimeError as e:
            meta["libvorbis_cli_unavailable"]=str(e)[-500:]
    # Different bit depth at the same rate: explicitly widen first track,
    # preserving every 16-bit source bit in the 32-bit output representation.
    cd,cd_pcm,_,_,_=fixtures["cd"]
    wide,wide_pcm=encode_pair(ff,aac,root,"wide","s32",44100,2,32,"pcm_s32le",".wav",[])
    wide_ref,meta=decode_ref(a.decoder,ff,root,wide,False)
    widen=lambda data:b"".join(b"\0\0"+data[i:i+2] for i in range(0,len(data),2))
    mixed_tracks=[cd[0],wide[1]]
    mixed_expected=widen(cd_pcm[0])+wide_ref[1]
    long,long_pcm=encode_pair(ff,aac,root,"sustained","s32",192000,2,24,"flac",".flac",["-bits_per_raw_sample","24"],seconds=10 if a.extended else 2)
    # Only the untimed short fixture comparison can observe complete PCM
    # here; timed dummy/null exercises bounded streaming, not a real DAC.
    long_ref,long_meta=decode_ref(a.decoder,ff,root,long,False)
    check(b"".join(long_ref)==long_pcm,"sustained source")
    candidates={k:v for k,v in (("SDL3",a.sdl),("miniaudio",a.miniaudio)) if v}
    details={}
    for name,probe in candidates.items():
        ring_check=json.loads(dec.call([probe,"--ring-selftest"],env=dec.PROBE_ENV).stdout)
        check(ring_check["ring_wrap_exact"] and ring_check["refused_delivery_preserved"],"ring wrap invariant")
        short={}
        if a.alsa:
            for key,(tracks,refs,fmt,rate,ch) in fixtures.items():
                expected=b"".join(refs)
                if name=="SDL3" and ch==1:
                    expected=b"".join(expected[i:i+2]*2 for i in range(0,len(expected),2));ch_capture=2
                else:ch_capture=ch
                if name=="miniaudio" and ch==6:
                    width=out.WIDTH[fmt];step=width*ch
                    expected=b"".join(expected[i+c*width:i+(c+1)*width] for i in range(0,len(expected),step) for c in (0,1,4,5,2,3))
                r=fixed_capture(probe,root,name+"-"+key,spec_group("duplicate-mono" if name=="SDL3" and ch==1 else "strict",fmt,rate,ch,tracks),expected,fmt,ch_capture,permute=ch==6 and name=="miniaudio")
                results[key]["capture"][name]=r
                print(f"{name}: exact integrated {key}",file=sys.stderr,flush=True)
            short["mixed_width"]=fixed_capture(probe,root,name+"-mixed-width",spec_group("widen","s32",44100,2,mixed_tracks),mixed_expected,"s32",2)
            check(short["mixed_width"]["groups"][-1]["widened_tracks"]==1,"explicit widening not exercised")
            # Seek into both tracks from origin, maintaining exact suffixes.
            offsets=[137,211]
            desired=b"".join(x[o*4:] for x,o in zip(cd_pcm,offsets))
            short["seek_suffix"]=fixed_capture(probe,root,name+"-seek-suffix",spec_group("strict","s16",44100,2,cd,offsets),desired,"s16",2)
            for codec in ("mp3","aac","opus"):
                tracks,refs,fmt,rate,ch=fixtures[codec]
                desired=b"".join(x[o*8:] for x,o in zip(refs,offsets))
                short["seek_suffix_"+codec]=fixed_capture(probe,root,name+"-seek-"+codec,spec_group("strict",fmt,rate,ch,tracks,offsets),desired,fmt,ch)
        if a.alsa:
            short["short_vorbis_exact"]=fixed_capture(probe,root,name+"-short-vorbis",spec_group("strict","f32",44100,2,short_vorbis),b"".join(short_vorbis_ref),"f32",2)
            offsets=[137,211]
            desired=b"".join(x[o*8:] for x,o in zip(short_vorbis_ref,offsets))
            short["short_vorbis_seek_suffix"]=fixed_capture(probe,root,name+"-short-vorbis-seek",
                spec_group("strict","f32",44100,2,short_vorbis,offsets),desired,"f32",2)
        timed_group=spec_group("strict","s32",192000,2,long)
        timed=launch(probe,root,"null",[timed_group]*(2 if a.extended else 1),32768,timeout=50)
        for stream in (x for x in timed["groups"] if x.get("kind")=="stream"):
            check(stream["produced_frames"]>stream["ring_capacity_frames"] and stream["full_waits"]>0,"bounded streaming not exercised")
        hi=fixtures["hi24"][0];mono=fixtures["mono"][0]
        # Mixed rate / channels are explicit reopen boundaries, never claimed
        # gapless or silently converted. A strict continuous session refuses.
        invalid=spec_group("refuse","s16",44100,2,[cd[0],hi[1]])
        reopen=launch(probe,root,"null",[invalid,spec_group("strict","s16",44100,2,cd),spec_group("strict","s32",96000,2,hi)],32768)
        check("incompatible rate or layout" in reopen["groups"][0]["producer_error"],"mixed rate not rejected for correct reason")
        bad_layout=launch(probe,root,"null",[spec_group("refuse","s16",44100,2,[cd[0],mono[1]]),spec_group("strict","s16",44100,2,cd),spec_group("duplicate-mono" if name=="SDL3" else "strict","s16",44100,1,mono)],32768)
        check("incompatible rate or layout" in bad_layout["groups"][0]["producer_error"],"mixed layout not rejected")
        bad_format=launch(probe,root,"null",[spec_group("refuse","s16",44100,2,mixed_tracks),spec_group("strict","s16",44100,2,cd)],32768)
        check("incompatible sample format" in bad_format["groups"][0]["producer_error"],"mixed format not rejected")
        missing={**cd[1],"file":"missing-fixture.flac"}
        # First source exceeds the 512-frame buffer, so the failure occurs
        # after some PCM has been submitted. No false successful EOF.
        recovery=launch(probe,root,"null",[spec_group("refuse","s16",44100,2,[cd[0],missing]),spec_group("strict","s16",44100,2,[cd[0]])],4096)
        check("missing fixture" in recovery["groups"][0]["producer_error"] and recovery["groups"][0]["submitted_frames"]>0,"midstream source failure not observed")
        damaged=bytearray((root/cd[1]["file"]).read_bytes());damaged[len(damaged)//2:len(damaged)//2+64]=b"\xff"*64
        (root/"damaged.flac").write_bytes(damaged)
        corrupt={**cd[1],"file":"damaged.flac"}
        corrupt_recovery=launch(probe,root,"null",[spec_group("refuse","s16",44100,2,[cd[0],corrupt]),spec_group("strict","s16",44100,2,[cd[0]])],32768)
        check(bool(corrupt_recovery["groups"][0]["producer_error"]),"corruption not refused by producer")
        starvation=launch(probe,root,"null",[spec_group("refuse","s16",44100,2,cd),spec_group("strict","s16",44100,2,[cd[0]])],4096,stall=900)
        check(starvation["groups"][0]["starvation_frames"]>0 and starvation["groups"][0]["submitted_frames"]>0,"starvation not exercised")
        unavailable=launch(probe,root,"null",[spec_group("refuse","s16",44100,2,cd)],32768,device="CompleteTone unavailable device")
        check("device absent or ambiguous" in unavailable["groups"][0]["error"],"unavailable device not tested")
        details[name]={"ring_selftest":ring_check,"additional_captures":short,"bounded_timed":timed,"mixed_rate_reopen":reopen,"mixed_layout_refusal":bad_layout,
                       "mixed_width_refusal":bad_format,"source_loss_recovery":recovery,"corrupt_recovery":corrupt_recovery,
                       "starvation_recovery":starvation,"unavailable_device":unavailable}
        print(f"{name}: timed buffering and recovery checked",file=sys.stderr,flush=True)
    return {"environment":{"platform":platform.platform(),"ffmpeg_cli":dec.call([ff,"-version"]).stdout.decode().splitlines()[0],
                            "decoder":json.loads(dec.call([a.decoder,"version"],env=dec.PROBE_ENV).stdout),"revision":os.getenv("GITHUB_SHA"),
                            "endpoints":"isolated untimed ALSA file/null; separate simulated dummy/null clocks"},
            "cases":results,"candidates":details,"sustained_fixture":long_meta,"short_vorbis_count_diagnostic":short_vorbis_meta,"seek":seek_study(a.decoder,ff,aac,root,a.extended)}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sdl",type=Path);p.add_argument("--miniaudio",type=Path);p.add_argument("--decoder",required=True,type=Path)
    p.add_argument("--ffmpeg",default="ffmpeg");p.add_argument("--aac-ffmpeg");p.add_argument("--library-dir",type=Path)
    p.add_argument("--alsa",action="store_true");p.add_argument("--extended",action="store_true");p.add_argument("--output",required=True,type=Path)
    a=p.parse_args()
    check(a.sdl or a.miniaudio,"select at least one")
    a.decoder=a.decoder.resolve()
    if a.sdl:a.sdl=a.sdl.resolve()
    if a.miniaudio:a.miniaudio=a.miniaudio.resolve()
    if a.library_dir:
        dec.PROBE_ENV=os.environ.copy()
        dec.PROBE_ENV["LD_LIBRARY_PATH"]=str(a.library_dir.resolve())+os.pathsep+dec.PROBE_ENV.get("LD_LIBRARY_PATH","")
    with tempfile.TemporaryDirectory(prefix="ct-integrated-") as d:
        report=suite(a,Path(d))
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(report,indent=2)+"\n")
    print(f"Integrated qualification report: {a.output}")

if __name__=="__main__":main()
