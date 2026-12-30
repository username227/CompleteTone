#!/usr/bin/env python3
"""0.11.8: independent Vorbis extent regression and exact-seek study.
All media are ephemeral deterministic non-musical PCM fixtures.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import evaluate as d

check = d.check
SENTINEL = 2**-15  # prior feasibility integration sentinel, not codec tolerance


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pages(data):
    result = []
    at = 0
    while at < len(data):
        check(len(data)-at >= 27 and data[at:at+5] == b"OggS\0", "Ogg page header")
        n = data[at+26]
        check(at+27+n <= len(data), "Ogg page lacing")
        lacing = data[at+27:at+27+n]
        end = at+27+n+sum(lacing)
        check(end <= len(data), "Ogg page bounds")
        result.append({"offset": at, "end": end, "flags": data[at+5],
                       "granule": int.from_bytes(data[at+6:at+14], "little", signed=True),
                       "serial": int.from_bytes(data[at+14:at+18], "little"),
                       "seq": int.from_bytes(data[at+18:at+22], "little"),
                       "completed_packets": sum(x < 255 for x in lacing)})
        at = end
    return result


def crc(data):
    value = 0
    for byte in data:
        value ^= byte << 24
        for _ in range(8):
            value = ((value << 1) ^ (0x04c11db7 if value & 0x80000000 else 0)) & 0xffffffff
    return value


def rewrite_granule(data, page, granule):
    out = bytearray(data)
    off, end = page["offset"], page["end"]
    out[off+6:off+14] = granule.to_bytes(8, "little", signed=True)
    out[off+22:off+26] = bytes(4)
    out[off+22:off+26] = crc(out[off:end]).to_bytes(4, "little")
    return bytes(out)


def verified_pages(data):
    rows = pages(data)
    for i, row in enumerate(rows):
        off, end = row["offset"], row["end"]
        page = bytearray(data[off:end])
        expected = int.from_bytes(page[22:26], "little")
        page[22:26] = bytes(4)
        check(crc(page) == expected, "Ogg page CRC")
        check(row["seq"] == i and row["serial"] == rows[0]["serial"], "Ogg stream sequence")
    check(rows[0]["flags"] == 2 and rows[-1]["flags"] & 4, "Ogg BOS/EOS")
    return rows


def decoded(probe, root, name, destination, raw=False, ok=True):
    report, err = d.native(probe, root, name, destination, raw=raw, ok=ok)
    return report, (root/destination).read_bytes() if report else None, err


def vorbis_case(probe, ff, root, name, expected, rate, channels):
    data = (root/name).read_bytes()
    page_info = verified_pages(data)
    check(page_info[-1]["granule"] == expected, "fixture EOS granule")
    m, actual, err = decoded(probe, root, name, name+".pcm")
    ref, info = d.vorbis_reference(root/name)
    check((m["frames"], m["rate"], m["channels"]) == (expected, rate, channels),
          f"{name}: incorrect Vorbis presentation")
    check((info["frames"], info["rate"], info["channels"]) == (expected, rate, channels),
          f"{name}: independent Vorbis properties")
    delta = d.compare(actual, ref, "flt")
    check(delta.get("same_length") and delta.get("max_abs_difference",1) <= SENTINEL,
          f"{name}: wrong Vorbis sample alignment: {delta}")
    row = {"file":name,"frames":expected,"rate":rate,"channels":channels,
           "encoded_sha256":sha(data),"decoded_sha256":sha(actual),"pages":page_info,
           "single_eos_page":m["vorbis_single_eos_page"],"nominal_pcm_frames":m["vorbis_nominal_pcm_frames"],
           "decoded_before_extent":m["raw_decoded_frames"],"reference":info,"difference":delta,
           "diagnostic":err}
    if m["vorbis_single_eos_page"]:
        check(m["declared_presentation_frames"]==expected and m["vorbis_nominal_pcm_frames"]==m["raw_decoded_frames"],
              "single EOS extent/packet geometry invariant")
        rawmeta, raw, _ = decoded(probe,root,name,name+".untrimmed",raw=True)
        check(rawmeta["frames"]==m["raw_decoded_frames"] and actual==raw[:len(actual)], "corrected Vorbis changed PCM")
        cli=d.cli_ref(ff,root,{"file":name},"flt",name+".cli")
        row["uncorrected_cli_frames"]=len(cli)//(4*channels)
        row["uncorrected_cli_difference"]=d.compare(actual,cli,"flt")
    else:
        check(m["declared_presentation_frames"]<0,"unexpected general Vorbis trim policy")
    count=min(257,expected)
    targets=[max(0,expected-count),0,max(0,(expected-count)//2)]
    seek, se=d.native(probe,root,name,name+".restart","restart",count,*targets,ok=False)
    width=channels*4
    want=b"".join(actual[t*width:(t+count)*width] for t in targets)
    check(seek and (root/(name+".restart")).read_bytes()==want, f"{name}: Vorbis exact restart failed: {se}")
    row["restart_seek_exact"]=True
    return row


def vorbis_study(probe, ff, root, extended):
    specs=[(44100,2,5,n,[]) for n in (1,17,127,128,129,255,256,257,511,512,513,1023,1024,1025,2049,4854,4855,10001,22051,44103)]
    specs += [(22050,1,3,1001,[]),(48000,1,0,777,[]),(48000,2,9,4001,[]),(96000,2,5,6001,[])]
    if extended:
        specs += [(32000,2,1,7041,[]),(44100,1,8,12347,[]),(48000,2,2,51199,[]),
                  (48000,2,5,48017,["-page_duration","10000"]),
                  (44100,2,5,22051,["-page_duration","10000"]),
                  (44100,2,5,132311,[])]
    result=[]
    for i,(rate,ch,q,n,opts) in enumerate(specs):
        name=f"vb-{i}-{n}"
        rec=d.source(root,name,rate,ch,"s16",16,n)
        rec=d.encode(ff,root,rec,name+".ogg","libvorbis","-q:a",str(q),*opts)
        row=vorbis_case(probe,ff,root,rec["file"],n,rate,ch)
        row["encoder_options"]=rec["encoder_options"];result.append(row)
    check(sum(row["single_eos_page"] for row in result)>=10,"single EOS fixtures ineffective")
    selected=next(r for r in result if r["frames"]==4855)
    base=(root/selected["file"]).read_bytes();last=selected["pages"][-1];rate=selected["rate"];ch=selected["channels"]
    check(selected["single_eos_page"],"regression fixture not single-page")
    # A valid CRC-correct end edit is not the original encoder input count.
    # The decoded prefix and independent reference must follow the file's
    # explicit granule, not a test manifest or guessed silence.
    edited=selected["frames"]-3
    (root/"valid-tail-edit.ogg").write_bytes(rewrite_granule(base,last,edited))
    edited_result=vorbis_case(probe,ff,root,"valid-tail-edit.ogg",edited,rate,ch)
    check((root/"valid-tail-edit.ogg.pcm").read_bytes()==(root/(selected["file"]+".pcm")).read_bytes()[:edited*ch*4],
          "valid EOS edit changed retained samples")
    corrupt=bytearray(base);corrupt[-1]^=1
    cases={"crc-error.ogg":bytes(corrupt),"missing-eos-bytes.ogg":base[:-1],
           "oversized-granule.ogg":rewrite_granule(base,last,selected["nominal_pcm_frames"]+1),
           "too-early-granule.ogg":rewrite_granule(base,last,1),
           "trailing-data.ogg":base+b"unqualified trailing data"}
    refused={}
    for name,data in cases.items():
        (root/name).write_bytes(data)
        m,_,err=decoded(probe,root,name,name+".out",ok=False)
        check(m is None,f"{name}: malformed/unsupported source accepted")
        refused[name]={"rejected":True,"diagnostic":err}
    # Chained links are allowed by Ogg Vorbis but not within this narrow
    # single-EOS correction; don't let the first link masquerade as the file.
    chain=base+(root/next(r["file"] for r in result if r["frames"]==4854)).read_bytes()
    (root/"two-links.ogg").write_bytes(chain)
    m,_,err=decoded(probe,root,"two-links.ogg","two-links.out",ok=False)
    check(m is None,"chained short Vorbis unexpectedly accepted by narrow correction")
    refused["two-links.ogg"]={"rejected":True,"diagnostic":err,"valid_but_unqualified":True}
    return {"fixtures":result,"valid_granule_edit":edited_result,"negative_controls":refused}


def windows(data,width,count,targets):
    return b"".join(data[t*width:(t+count)*width] for t in targets)


def seek_case(probe, root, rec, strategies, exact_length, extended):
    name=rec["file"];m,data,err=decoded(probe,root,name,name+".sequential")
    fmt=m["packed_format"];n=m["frames"];rate=m["rate"];ch=m["channels"];width=d.FORMATS[fmt][2]*ch
    check((rate,ch)==(rec["rate"],rec["channels"]) and len(data)==n*width, "seek fixture properties")
    if exact_length:check(n==rec["frames"], f"{name}: encoded extent {n} != {rec['frames']}")
    count=min(257,n//10)
    # Deliberate same-frame/adjacent, distant forward, backward, near EOF,
    # repeated positions and return to start. Extended targets exceed all
    # tested preroll durations rather than accidentally restarting.
    targets=[0,rate+131,n//3+13,n//3+13+count,n*3//4+7,n-count,rate//2+1,n//3+13,0]
    want=windows(data,width,count,targets)
    rows=[]
    for strategy in strategies:
        fn=name+"."+strategy.replace(":","-")
        s,e=d.native(probe,root,name,fn,strategy,count,*targets,ok=False)
        got=(root/fn).read_bytes() if s else b""
        individual=[]
        for i,target in enumerate(targets):
            if s:
                piece=got[i*count*width:(i+1)*count*width];ref=want[i*count*width:(i+1)*count*width]
                delta=d.compare(piece,ref,fmt)
                individual.append({"target":target,"exact":piece==ref,
                    "difference":None if piece==ref else delta})
            else:individual.append({"target":target,"exact":None})
        # Separate late target exposes persistent-state vs fresh-process
        # behavior, even if combined sequence aborts at an earlier position.
        late=n*3//4+7
        l,le=d.native(probe,root,name,fn+".late",strategy,count,late,ok=False)
        lp=(root/(fn+".late")).read_bytes() if l else b""
        lw=windows(data,width,count,[late])
        late_exact=bool(l and lp==lw);exact=bool(s and got==want)
        if strategy in ("restart","advance"):
            check(exact and late_exact,f"{name}: {strategy} exact seek failed {e} {le}")
        rows.append({"strategy":strategy,"exact_repeated":exact,"targets":individual,
                     "seek_ms":s["seek_ms"] if s else None,"decoded_frames":s["raw_decoded_frames"] if s else None,
                     "error":e if not s else "","late_target":{"target":late,"exact":late_exact,
                         "seek_ms":l["seek_ms"] if l else None,"decoded_frames":l["raw_decoded_frames"] if l else None,
                         "difference":d.compare(lp,lw,fmt) if l and not late_exact else None,
                         "error":le if not l else ""}})
    return {"fixture":rec,"native_frames":n,"native_format":fmt,"decoded_sha256":sha(data),
            "declared_frames":m["declared_presentation_frames"],"raw_decoded_frames":m["raw_decoded_frames"],
            "delta_from_input_count":n-rec["frames"],"window_frames":count,"strategies":rows}


def seek_study(probe, ff, aac, root, extended):
    sec=60 if extended else 12
    specs=[
        ("mp3-cbr",44100,2,sec,"libmp3lame","mp3",["-b:a","192k"],True),
        ("mp3-vbr",44100,2,sec,"libmp3lame","mp3",["-q:a","2"],True),
        ("mp3-mpeg2-mono",22050,1,sec,"libmp3lame","mp3",["-b:a","48k"],True),
        ("mp3-no-xing",48000,2,sec,"libmp3lame","mp3",["-b:a","128k","-write_xing","0"],False),
        ("opus-default",48000,2,sec,"libopus","opus",["-b:a","128k"],True),
        ("opus-short-frame",48000,1,sec,"libopus","opus",["-b:a","48k","-frame_duration","5"],True),
        ("opus-long-frame",48000,2,sec,"libopus","opus",["-b:a","96k","-frame_duration","60","-vbr","constrained"],True),
        ("aac-pns-on",44100,2,sec,"aac","m4a",["-b:a","64k","-aac_pns","1"],True),
        ("aac-pns-off",44100,2,sec,"aac","m4a",["-b:a","64k","-aac_pns","0"],True),
        ("aac-mono-pns-on",48000,1,sec,"aac","m4a",["-b:a","32k","-aac_pns","1"],True),
    ]
    if extended:
        specs += [("mp3-abr",48000,2,sec,"libmp3lame","mp3",["-abr","1","-b:a","160k"],True),
                  ("opus-voip",48000,1,sec,"libopus","opus",["-application","voip","-b:a","32k","-frame_duration","10"],True),
                  ("aac-mono-pns-off",48000,1,sec,"aac","m4a",["-b:a","32k","-aac_pns","0"],True),
                  ("aac-pns-mid-bitrate",44100,2,sec,"aac","m4a",["-b:a","128k","-aac_pns","1"],True)]
        if "libshine" in d.call([ff,"-hide_banner","-encoders"]).stdout.decode():
            specs.append(("mp3-shine",44100,2,sec,"libshine","mp3",["-b:a","128k"],False))
    sources={};results={}
    for name,rate,ch,seconds,encoder,ext,opts,exact_length in specs:
        key=(rate,ch,seconds)
        if key not in sources:sources[key]=d.source(root,f"seek-source-{rate}-{ch}-{seconds}",rate,ch,"s16",16,rate*seconds+137)
        if encoder=="aac":opts=[*opts,"-movie_timescale",str(rate),"-f","mp4"]
        rec=d.encode(aac if encoder=="aac" else ff,root,sources[key],name+"."+ext,encoder,*opts)
        methods=["restart","advance","native",f"preroll:{rate//4}",f"preroll:{rate}",f"preroll:{rate*2}"]
        if encoder=="libopus":methods.insert(3,f"preroll:{rate*80//1000}")
        if encoder=="aac":methods.extend([f"preroll:{rate*5}",f"fresh-preroll:{rate}"])
        results[name]=seek_case(probe,root,rec,methods,exact_length,extended)
        print("seek",name,[(r["strategy"],r["exact_repeated"],r["late_target"]["exact"]) for r in results[name]["strategies"]],file=sys.stderr,flush=True)
    return results


def generated_xing_extent(path):
    # Test-only parser for the generated MPEG-1 Layer III CBR/Xing
    # fixture. Count/delay/padding are stored in the Info/Xing extension,
    # not inferred from audio silence. Validate header and bounds first.
    data=path.read_bytes();at=0
    if data[:3]==b"ID3":
        check(len(data)>=10 and all(x<128 for x in data[6:10]) and not(data[5]&0x10),"unexpected ID3 header")
        size=0
        for v in data[6:10]:size=(size<<7)|v
        at=10+size
    check(at+4<len(data),"missing MP3 header")
    h=int.from_bytes(data[at:at+4],"big")
    check((h>>21)==0x7ff and (h>>19)&3==3 and (h>>17)&3==1,"fixture is not MPEG-1 Layer III")
    # side-information size: MPEG-1 stereo 32, mono 17.
    pos=at+4+(0 if h&(1<<16) else 2)+(17 if (h>>6)&3==3 else 32)
    check(data[pos:pos+4] in (b"Xing",b"Info"),"fixture has no Xing/Info")
    flags=int.from_bytes(data[pos+4:pos+8],"big");i=pos+8
    check(flags&1,"missing Xing frame count")
    count=int.from_bytes(data[i:i+4],"big");i+=4
    if flags&2:i+=4
    if flags&4:i+=100
    if flags&8:i+=4
    check(i+24<=len(data) and data[i:i+4] in (b"LAME",b"Lavc",b"Lavf"),"unexpected gapless encoder tag")
    trim=int.from_bytes(data[i+21:i+24],"big")
    delay=trim>>12;padding=trim&4095
    check(count>0 and count*1152>delay+padding,"invalid generated Xing extent")
    return {"mpeg_frames":count,"samples_per_frame":1152,"encoder_delay":delay,
            "encoder_padding":padding,"declared_frames":count*1152-delay-padding}


def tiny_boundaries(probe,ff,aac,root,extended):
    rows={}
    # Watch the small-presentation corner case discovered during 0.11.8:
    # FFmpeg/libmp3lame can write a tag with a minimum declared presentation.
    # A decoder must honor that tag, not reconstruct unknown original length.
    for n in (1,17,46,47,48,575,576,577,1151,1152,1153,1198,1199,1200):
        key=f"tiny-mp3-{n}"
        src=d.source(root,key,44100,2,"s16",16,n)
        rec=d.encode(ff,root,src,key+".mp3","libmp3lame","-b:a","128k")
        tag=generated_xing_extent(root/rec["file"])
        m,actual,_=decoded(probe,root,rec["file"],key+".pcm")
        ref=d.mpg123_reference(root/rec["file"],44100,2)
        check(m["frames"]==tag["declared_frames"]==len(ref)//8,
              f"{key}: MP3 decoder does not honor stored gapless tag")
        rows[key]={"original_frames":n,"presented_frames":m["frames"],"tag":tag,
                   "independent_mpg123_frames":len(ref)//8,"independent_difference":d.compare(actual,ref,"flt"),
                   "source_extent_preserved":m["frames"]==n}
    for n in (1,119,120,121,959,960,961,2049):
        key=f"tiny-opus-{n}"
        src=d.source(root,key,48000,2,"s16",16,n)
        rec=d.encode(ff,root,src,key+".opus","libopus","-frame_duration","20")
        data=(root/rec["file"]).read_bytes();page_info=verified_pages(data)
        at=27+data[26]
        check(data[at:at+8]==b"OpusHead","missing OpusHead")
        pre=int.from_bytes(data[at+10:at+12],"little")
        eos=page_info[-1]["granule"]
        m,_,_=decoded(probe,root,rec["file"],key+".pcm")
        check(n==eos-pre==m["frames"],f"{key}: Opus pre-skip/EOS extent")
        rows[key]={"original_frames":n,"presented_frames":m["frames"],"pre_skip":pre,"eos_granule":eos}
    for n in (1,127,1023,1024,1025,2047,2048,2049):
        key=f"tiny-aac-{n}"
        src=d.source(root,key,44100,2,"s16",16,n)
        rec=d.encode(aac,root,src,key+".m4a","aac","-movie_timescale","44100","-f","mp4")
        m,actual,_=decoded(probe,root,rec["file"],key+".pcm")
        rm,raw,_=decoded(probe,root,rec["file"],key+".untrimmed",raw=True)
        check(n==m["frames"]==m["declared_presentation_frames"] and actual==raw[:len(actual)],f"{key}: AAC extent")
        rows[key]={"original_frames":n,"presented_frames":m["frames"],"raw_frames":rm["frames"],
                   "declared_frames":m["declared_presentation_frames"]}
    return rows


def boundary_study(probe,ff,aac,root,extended):
    rows={}
    for rate,ch,n in [(44100,2,44137),(48000,1,2049),(44100,2,1025)]:
        src=d.source(root,f"boundary-{rate}-{ch}-{n}",rate,ch,"s16",16,n)
        for key,enc,ext,opts,exact in (
            ("aac-exact","aac","m4a",["-movie_timescale",str(rate),"-f","mp4"],True),
            ("aac-rounded","aac","m4a",["-movie_timescale","1000","-f","mp4"],False),
            ("aac-adts","aac","aac",["-f","adts"],False),
            ("mp3-xing","libmp3lame","mp3",["-b:a","128k"],True),
            ("mp3-no-xing","libmp3lame","mp3",["-b:a","128k","-write_xing","0"],False),
            *([("opus","libopus","opus",["-frame_duration","20"],True)] if rate==48000 else [])):
            name=f"{key}-{rate}-{ch}-{n}.{ext}"
            rec=d.encode(aac if enc=="aac" and key!="aac-adts" else ff,root,src,name,enc,*opts)
            m,actual,_=decoded(probe,root,name,name+".boundary")
            width=ch*d.FORMATS[m["packed_format"]][2]
            check(m["rate"]==rate and m["channels"]==ch and len(actual)==m["frames"]*width,"boundary native properties")
            if exact:check(m["frames"]==n,f"{name}: gapless extent")
            if key in ("aac-adts","mp3-no-xing"):check(m["declared_presentation_frames"]<0,"inferred extent for raw/missing metadata")
            if key.startswith("aac") and key!="aac-adts":
                rm,raw,_=decoded(probe,root,name,name+".raw-boundary",raw=True)
                check(actual==raw[:len(actual)] and m["frames"]==m["declared_presentation_frames"],"AAC declared trim changed samples")
            rows[name]={"original_frames":n,"presented_frames":m["frames"],"raw_frames":m["raw_decoded_frames"],
                        "declared_frames":m["declared_presentation_frames"],"exact_original_extent":m["frames"]==n,
                        "source_exactness_required":exact,"sha256":sha(actual)}
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe",required=True,type=Path);p.add_argument("--ffmpeg",default="ffmpeg")
    p.add_argument("--aac-ffmpeg");p.add_argument("--library-dir",type=Path)
    p.add_argument("--extended",action="store_true");p.add_argument("--output",required=True,type=Path)
    a=p.parse_args();probe=a.probe.resolve();aac=a.aac_ffmpeg or a.ffmpeg
    if a.library_dir:d.PROBE_ENV={**os.environ,"LD_LIBRARY_PATH":str(a.library_dir.resolve())+os.pathsep+os.getenv("LD_LIBRARY_PATH","")}
    info=json.loads(d.call([probe,"version"],env=d.PROBE_ENV).stdout)
    with tempfile.TemporaryDirectory(prefix="ct-decoder-qualification-") as tmp:
        root=Path(tmp);(root/".ct-decoder-fixture").write_text(d.MARKER)
        report={"environment":{"platform":platform.platform(),"decoder":info,
            "ffmpeg_cli":d.call([a.ffmpeg,"-version"]).stdout.decode().splitlines()[0],
            "aac_fixture_cli":d.call([aac,"-version"]).stdout.decode().splitlines()[0],
            "revision":os.getenv("GITHUB_SHA"),"extended":a.extended},
            "vorbis":vorbis_study(probe,a.ffmpeg,root,a.extended),
            "seek":seek_study(probe,a.ffmpeg,aac,root,a.extended),
            "boundaries":boundary_study(probe,a.ffmpeg,aac,root,a.extended),
            "tiny_boundaries":tiny_boundaries(probe,a.ffmpeg,aac,root,a.extended)}
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(report,indent=2)+"\n")
    print("Remaining decoder qualification:",a.output)

if __name__=="__main__":main()
