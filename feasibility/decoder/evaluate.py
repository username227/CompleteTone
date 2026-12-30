"""Deterministic non-musical PCM fixtures, native decoder and reference evidence."""
import argparse
import ctypes
import ctypes.util
import array
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile
import time

PROBE_ENV = None
MARKER = "CompleteTone synthetic decoder fixtures only\n"
FORMATS = {"u8": ("u8", "pcm_u8", 1, "B"), "s16": ("s16le", "pcm_s16le", 2, "h"),
           "s32": ("s32le", "pcm_s32le", 4, "i"), "flt": ("f32le", "pcm_f32le", 4, "f"),
           "dbl": ("f64le", "pcm_f64le", 8, "d")}


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def call(args, ok=True, timeout=90, env=None):
    p = subprocess.run([str(x) for x in args], capture_output=True, timeout=timeout, env=env)
    if ok and p.returncode:
        raise RuntimeError(f"{args}: {p.stderr.decode(errors='replace')[-4000:]}")
    return p


def ffmpeg(ff, *args):
    return call([ff, "-nostdin", "-hide_banner", "-loglevel", "error", *args])


def raw_pcm(rate, channels, fmt, bits, frames, offset=0):
    """Integer PRNG and sparse impulses, no melody or recorded audio."""
    _, _, _, code = FORMATS[fmt]
    values = array.array(code)
    state = 0x6af03a8d
    for i in range(offset + frames):
        for ch in range(channels):
            state = (1664525 * state + 1013904223) & 0xffffffff
            if i < offset:
                continue
            # Distinct channel pulses plus bounded broadband non-musical test data.
            v = ((state >> 8) & 0xffff) - 32768
            v = 0 if i < 23 or (i % 997 < 17) else v // 5
            if i % 4093 == ch * 31 + 29:
                v = 28000 - 1000 * ch
            if fmt == "s16":
                values.append(v)
            elif fmt == "s32":
                # Inject genuinely significant low bits for 24/32-bit precision.
                low = (state & 255) if v else 0
                if bits == 24:
                    values.append((v * 256 + low) * 256)
                else:
                    values.append(v * 65536 + (state & 65535 if v else 0))
            elif fmt == "u8":
                values.append(max(0, min(255, 128 + v // 256)))
            else:
                # IEEE float PCM may legitimately exceed full scale. The
                # decoder must not silently clip it (nor quantize double).
                if i==29+ch:
                    values.append(1.125 if ch==0 else -1.125)
                elif i==31+ch:
                    values.append(-0.0)
                else:
                    values.append(v / 32768.0 + ((state & 255) / 2**40 if fmt == "dbl" and v else 0))
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def source(root, name, rate, channels, fmt, bits, frames, layout=None):
    filename = name + ".raw"
    data = raw_pcm(rate, channels, fmt, bits, frames)
    (root / filename).write_bytes(data)
    return {"source": filename, "rate": rate, "channels": channels, "fmt": fmt,
            "bits": bits, "frames": frames, "layout": layout or ("mono" if channels == 1 else "stereo"),
            "source_sha256": hashlib.sha256(data).hexdigest()}


def encode(ff, root, record, name, codec, *opts):
    f, _, _, _ = FORMATS[record["fmt"]]
    ffmpeg(ff, "-f", f, "-ar", record["rate"], "-ac", record["channels"],
           "-channel_layout", record["layout"], "-i", root / record["source"],
           "-map", "0:a:0", "-c:a", codec, *opts, root / name)
    return {**record, "file": name, "encoder": codec, "encoder_options": list(opts),
            "encoded_sha256": hashlib.sha256((root/name).read_bytes()).hexdigest()}


def native(probe, root, name, output, *args, ok=True, raw=False):
    p = call([probe, "seek" if args else "raw" if raw else "decode", root, name, output, *args], ok=ok, env=PROBE_ENV)
    if p.returncode:
        return None, p.stderr.decode(errors="replace")[-1000:]
    return json.loads(p.stdout), p.stderr.decode(errors="replace")[-1000:]


def values(data, fmt):
    arr = array.array(FORMATS[fmt][3]); arr.frombytes(data)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr


def compare(a, b, fmt):
    x, y = values(a, fmt), values(b, fmt)
    if len(x) != len(y):
        return {"same_length": False, "samples_a": len(x), "samples_b": len(y)}
    if a == b:
        return {"same_length": True, "exact": True, "max_abs_difference": 0, "rms_difference": 0}
    scale = {"u8": 128, "s16": 32768, "s32": 2**31, "flt": 1, "dbl": 1}[fmt]
    peak, squared, changed = 0., 0., 0
    for u, v in zip(x, y):
        check(math.isfinite(u) and math.isfinite(v), "non-finite reference data")
        delta = abs(float(u) - float(v)) / scale
        peak = max(peak, delta); squared += delta*delta; changed += u != v
    return {"same_length": True, "exact": False, "max_abs_difference": peak,
            "rms_difference": math.sqrt(squared/max(1,len(x))), "different_samples": changed}


def cli_ref(ff, root, rec, fmt, name, decoder=None, scalar=False):
    f, codec, _, _ = FORMATS[fmt]
    args = (["-cpuflags", "0"] if scalar else []) + (["-threads", "1", "-c:a", decoder] if decoder else [])
    ffmpeg(ff, *args, "-i", root / rec["file"], "-map", "0:a:0", "-c:a", codec, "-f", f, root / name)
    return (root / name).read_bytes()


def vorbis_reference(path):
    """Independent Ogg demux + Vorbis decode via libsndfile/libvorbisfile.
    Test-only; SF_INFO and sf_readf_float use the public libsndfile ABI.
    No FFmpeg demuxer, decoder or tag/audio production dependency here.
    """
    libname=ctypes.util.find_library("sndfile")
    check(bool(libname),"test-only libsndfile runtime unavailable")
    lib=ctypes.CDLL(libname)
    class Info(ctypes.Structure):
        _fields_=[("frames",ctypes.c_int64),("samplerate",ctypes.c_int),
                  ("channels",ctypes.c_int),("format",ctypes.c_int),
                  ("sections",ctypes.c_int),("seekable",ctypes.c_int)]
    P=ctypes.c_void_p; L=ctypes.c_int64; I=ctypes.c_int
    signatures={"sf_open":([ctypes.c_char_p,I,ctypes.POINTER(Info)],P),
        "sf_readf_float":([P,ctypes.POINTER(ctypes.c_float),L],L),
        "sf_error":([P],I),"sf_close":([P],I),"sf_version_string":([],ctypes.c_char_p)}
    for name,(args,result) in signatures.items():
        fn=getattr(lib,name);fn.argtypes=args;fn.restype=result
    info=Info();handle=lib.sf_open(os.fsencode(path),0x10,ctypes.byref(info))
    check(bool(handle),"independent Vorbis open failed")
    try:
        check(1<=info.channels<=64 and info.samplerate>0 and info.format==0x200060,
              "independent reference not Ogg Vorbis")
        buf=(ctypes.c_float*(4096*info.channels))();data=bytearray()
        while True:
            n=lib.sf_readf_float(handle,buf,4096)
            check(0<=n<=4096,"independent Vorbis read")
            if not n:break
            data.extend(ctypes.string_at(buf,n*info.channels*4))
        check(lib.sf_error(handle)==0,"independent Vorbis read error")
        check(len(data)//(4*info.channels)==info.frames,"independent Vorbis extent mismatch")
        if sys.byteorder!="little":
            a=array.array("f");a.frombytes(data);a.byteswap();data=a.tobytes()
        return bytes(data),{"frames":info.frames,"rate":info.samplerate,"channels":info.channels,
                            "sections":info.sections,"implementation":lib.sf_version_string().decode()}
    finally:
        lib.sf_close(handle)


def mpg123_reference(path, rate, channels):
    # Independent system mpg123 decoder, optional test-only dependency.
    libname=ctypes.util.find_library("mpg123")
    if not libname:
        raise RuntimeError("libmpg123 unavailable")
    lib=ctypes.CDLL(libname)
    P=ctypes.c_void_p; I=ctypes.c_int; L=ctypes.c_long; Z=ctypes.c_size_t
    signatures={"mpg123_init":([],I),"mpg123_exit":([],None),
        "mpg123_new":([ctypes.c_char_p,ctypes.POINTER(I)],P),
        "mpg123_delete":([P],None),"mpg123_format_none":([P],I),
        "mpg123_format":([P,L,I,I],I),"mpg123_open":([P,ctypes.c_char_p],I),
        "mpg123_getformat":([P,ctypes.POINTER(L),ctypes.POINTER(I),ctypes.POINTER(I)],I),
        "mpg123_read":([P,P,Z,ctypes.POINTER(Z)],I),"mpg123_close":([P],I)}
    for name,(args,result) in signatures.items():
        fn=getattr(lib,name);fn.argtypes=args;fn.restype=result
    check(lib.mpg123_init()==0,"mpg123 initialization")
    handle=None
    try:
        err=I();handle=lib.mpg123_new(None,ctypes.byref(err))
        check(bool(handle),"mpg123 handle")
        check(lib.mpg123_format_none(handle)==0 and lib.mpg123_format(handle,rate,channels,0x200)==0,"mpg123 float format")
        check(lib.mpg123_open(handle,os.fsencode(path))==0,"mpg123 open")
        r=L();ch=I();enc=I()
        check(lib.mpg123_getformat(handle,ctypes.byref(r),ctypes.byref(ch),ctypes.byref(enc))==0 and (r.value,ch.value,enc.value)==(rate,channels,0x200),"mpg123 native format")
        buf=ctypes.create_string_buffer(65536);out=bytearray()
        while True:
            done=Z();rc=lib.mpg123_read(handle,buf,len(buf),ctypes.byref(done))
            out.extend(buf.raw[:done.value])
            if rc==-12:break  # MPG123_DONE
            check(rc in (0,-11),"mpg123 decode error")
        if sys.byteorder!="little":
            a=array.array("f");a.frombytes(out);a.byteswap();return a.tobytes()
        return bytes(out)
    finally:
        if handle:
            lib.mpg123_close(handle);lib.mpg123_delete(handle)
        lib.mpg123_exit()


def check_fixture(probe, ff, root, rec, lossy, quick, cli_version, require_native):
    tag = rec["file"]
    output = tag+".decoded"
    meta, diagnostics = native(probe, root, tag, output)
    data = (root/output).read_bytes()
    fmt = meta["packed_format"]
    check(fmt in FORMATS, f"{tag}: unsupported sample format {fmt}")
    width = FORMATS[fmt][2]*rec["channels"]
    check(meta["rate"]==rec["rate"] and meta["channels"]==rec["channels"], f"{tag}: properties {meta}")
    check(len(data)==meta["frames"]*width, f"{tag}: frame count inconsistent")
    if rec["channels"] > 2:
        check(meta["layout"]==rec["layout"], f"{tag}: channel mapping {meta['layout']}")
    result = {"fixture":rec,"native":meta,"decoded_sha256":hashlib.sha256(data).hexdigest(),
              "decoded_minus_source_frames":meta["frames"]-rec["frames"],"diagnostics":diagnostics}
    if not lossy:
        expected=(root/rec["source"]).read_bytes()
        check(fmt==rec["fmt"], f"{tag}: lossless representation changed: {fmt} != {rec['fmt']}")
        declared_bits=rec["bits"]
        if rec["encoder"]=="wavpack":
            # WavPack block header bytes 24..27 store flags; low two
            # bits encode sample storage width in bytes minus one. Older
            # FFmpeg fixture encoders can store 24-bit-effective input as
            # 32-bit WavPack. Check the actual header independently, not
            # the requested encoder option or the candidate decoder.
            with (root/tag).open("rb") as f:
                header=f.read(32)
            check(len(header)==32 and header[:4]==b"wvpk","invalid WavPack fixture header")
            declared_bits=((int.from_bytes(header[24:28],"little")&3)+1)*8
            check(declared_bits>=rec["bits"],"WavPack fixture lost declared precision")
        check(meta["source_bits_reported"]==declared_bits,
              f"{tag}: reported source precision {meta['source_bits_reported']} != encoded {declared_bits}")
        result["encoded_source_bits"]=declared_bits
        check(data==expected, f"{tag}: lossless PCM differs from independent source")
        check(meta["frames"]==rec["frames"], f"{tag}: incorrect sample count")
        result["exact_source_pcm"]=True
    else:
        reference=cli_ref(ff,root,rec,fmt,tag+".cli",meta["codec"],scalar="--disable-x86asm" in meta["configuration"])
        if meta["declared_presentation_frames"]>=0 and meta["codec"]=="aac":
            # Comparison to the decoder's raw output before applying explicit
            # MP4 presentation extent; the CLI often writes padded final frames.
            rawmeta,_=native(probe,root,tag,tag+".raw-decoded",raw=True)
            rawdata=(root/(tag+".raw-decoded")).read_bytes()
            result["raw_frames"]=rawmeta["frames"]
            check(data==rawdata[:len(data)],f"{tag}: trim altered valid samples")
            check(meta["frames"]==meta["declared_presentation_frames"],f"{tag}: declared extent not honored")
            check(len(reference)>=len(data),f"{tag}: short CLI reference")
            reference=reference[:len(data)]
        if meta["codec"]=="vorbis" and meta["declared_presentation_frames"]>=0:
            # FFmpeg CLI shares the affected uncorrected demux path. Use
            # independent native Ogg+Vorbis reference for the corrected scope.
            independent, details=vorbis_reference(root/tag)
            cli_difference=compare(data,reference,fmt)
            result["uncorrected_ffmpeg_cli_comparison"]=cli_difference
            reference=independent
            result["independent_vorbis_reference"]=details
        delta=compare(data,reference,fmt)
        same_release=meta["version"].split("-")[0]==cli_version.split("-")[0]
        if same_release:
            check(delta["same_length"], f"{tag}: same-release CLI/native count mismatch {delta}")
        # A one-LSB-at-16-bit-full-scale comparison sentinel for lossy float
        # reference integration, not a codec conformance tolerance. Different
        # optimized kernels/releases may legitimately vary; larger deviations
        # must remain visible and unresolved rather than be silently accepted.
        delta["within_one_s16_lsb"] = delta.get("max_abs_difference",float("inf")) <= 2**-15
        if same_release:
            check(delta["within_one_s16_lsb"], f"{tag}: same-release integration difference {delta}")
        result["ffmpeg_cli_comparison"]=delta
        # Independently implemented codec decoder, invoked through the CLI.
        independent={"opus":"libopus","vorbis":"libvorbis"}.get(meta["codec"])
        if independent:
            try:
                other=cli_ref(ff,root,rec,fmt,tag+".independent",independent)
                result["independent_decoder"]={"name":independent,**compare(data,other,fmt)}
            except RuntimeError as e:
                result["independent_decoder"]={"name":independent,"unavailable":str(e)[-500:]}
        if tag.startswith("mp3-"):
            try:
                other=mpg123_reference(root/tag,rec["rate"],rec["channels"])
                result["independent_decoder"]={"name":"mpg123",**compare(data,other,fmt)}
            except (RuntimeError,AssertionError,OSError) as e:
                result["independent_decoder"]={"name":"mpg123","unavailable":str(e)}
        if tag.startswith(("mp3-","opus-","vorbis-","aac-exact-")):
            # Encoders store delay/granule information; exact frame count required.
            check(meta["frames"]==rec["frames"],f"{tag}: gapless sample count")
    # Same instance, repeated forward/backward seeks. Restart mode is exact
    # from origin, not claimed efficient. Native seeks separately qualified.
    count=min(257,meta["frames"]//8)
    targets=[meta["frames"]//2+13,0,meta["frames"]-count,131]
    want=b"".join(data[t*width:(t+count)*width] for t in targets)
    for method in ("restart","native"):
        seekout=tag+"."+method
        sm,err=native(probe,root,tag,seekout,method,count,*targets,ok=False)
        exact=bool(sm and (root/seekout).read_bytes()==want)
        result[method+"_seek"]={"exact":exact,"targets":targets,"frames_per_target":count,"report":sm,"error":err if not sm else ""}
        if method=="restart" or (method=="native" and require_native):
            check(exact,f"{tag}: {method} seek failed {err}")
    return result


def run_suite(probe,ff,root,quick,aac_ff=None):
    cli_version=call([ff,"-version"]).stdout.decode().splitlines()[0].split()[2]
    aac_ff=aac_ff or ff
    aac_cli_version=call([aac_ff,"-version"]).stdout.decode().splitlines()[0].split()[2]
    muxer_help=call([aac_ff,"-hide_banner","-h","muxer=mp4"]).stdout
    check(b"-movie_timescale" in muxer_help,
          "Exact AAC fixtures require MP4 movie_timescale support; supply --aac-ffmpeg with a compatible CLI")
    info=json.loads(call([probe,"version"],env=PROBE_ENV).stdout)
    n=44100+137 if quick else 44100*3+137
    base=source(root,"s16",44100,2,"s16",16,n)
    hi=source(root,"s24",96000,2,"s32",24,96000+113 if quick else 96000*3+113)
    mono=source(root,"mono",48000,1,"s16",16,48000+73)
    surround=source(root,"surround",48000,6,"s32",24,48000+29,"5.1")
    float32=source(root,"float32",48000,2,"flt",32,48000+19)
    float64=source(root,"float64",48000,2,"dbl",64,48000+17)
    high32=source(root,"32bit384k",384000,2,"s32",32,384000+19)
    opus=source(root,"opus48",48000,2,"s16",16,48000+137 if quick else 48000*3+137)
    specs=[
        (base,"flac-16.flac","flac",["-compression_level","0"],False,True),
        (hi,"flac-24.flac","flac",["-compression_level","8","-bits_per_raw_sample","24"],False,True),
        (base,"wav16.wav","pcm_s16le",[],False,True),
        (hi,"wav24.wav","pcm_s24le",[],False,True),
        (surround,"flac-51.flac","flac",["-bits_per_raw_sample","24"],False,True),
        (mono,"wav-mono.wav","pcm_s16le",[],False,True),
        (hi,"alac24.m4a","alac",["-bits_per_raw_sample","24"],False,False),
        (base,"aiff16.aiff","pcm_s16be",[],False,True),
        (hi,"aiff24.aiff","pcm_s24be",[],False,True),
        (hi,"wavpack24.wv","wavpack",["-bits_per_raw_sample","24"],False,False),
        (base,"tta16.tta","tta",[],False,False),
        (float32,"float32.wav","pcm_f32le",[],False,True),
        (float64,"float64.wav","pcm_f64le",[],False,True),
        (high32,"wav32-384k.wav","pcm_s32le",[],False,True),
        (hi,"rf64.wav","pcm_s24le",["-rf64","always"],False,True),
        (base,"mp3-cbr.mp3","libmp3lame",["-b:a","192k"],True,False),
        (base,"mp3-vbr.mp3","libmp3lame",["-q:a","2"],True,False),
        (base,"aac-lc.m4a","aac",["-b:a","192k"],True,False),
        (base,"aac-exact-timescale.m4a","aac",["-b:a","192k","-movie_timescale","44100","-f","mp4"],True,False),
        (base,"aac-raw.aac","aac",["-b:a","192k"],True,False),
        (base,"vorbis-44.ogg","libvorbis",["-q:a","5"],True,False),
        (opus,"opus-48.opus","libopus",["-b:a","128k"],True,False),
    ]
    results=[]
    for rec,name,enc,opts,lossy,fast in specs:
        exact_aac=name.startswith("aac-exact-")
        fixture=encode(aac_ff if exact_aac else ff,root,rec,name,enc,*opts)
        fixture["encoder_cli_version"]=aac_cli_version if exact_aac else cli_version
        results.append(check_fixture(probe,ff,root,fixture,lossy,quick,cli_version,fast))
        print(f"checked {name}",file=sys.stderr,flush=True)
    # Sustained high-resolution baseline: generated 192 kHz 24-bit stereo,
    # separate fixture, repeated processes, no real audio output.
    if not quick:
        long=source(root,"long-192",192000,2,"s32",24,192000*15+17)
        fixture=encode(ff,root,long,"long-192.flac","flac","-bits_per_raw_sample","24")
        original=(root/long["source"]).read_bytes();runs=[]
        for i in range(3):
            out=f"long-{i}.pcm";m,_=native(probe,root,fixture["file"],out)
            check((root/out).read_bytes()==original,"long high resolution PCM mismatch")
            runs.append(m);(root/out).unlink()
        sustained={"fixture":fixture,"runs":runs}
    else:
        sustained=None
    # Exact concatenation of independently encoded contiguous PCM segments, including silence.
    split=base["frames"]//2+7; raw=(root/base["source"]).read_bytes()
    halves=[]
    for i,(a,b) in enumerate([(0,split),(split,base["frames"])]):
        part={**base,"source":f"part{i}.raw","frames":b-a}
        (root/part["source"]).write_bytes(raw[a*4:b*4])
        fixture=encode(ff,root,part,f"split{i}.flac","flac")
        meta,_=native(probe,root,fixture["file"],f"split{i}.pcm")
        check(meta["frames"]==b-a,"split frame count");halves.append((root/f"split{i}.pcm").read_bytes())
    check(b"".join(halves)==raw,"split lossless continuity")
    # Separate lossy encodes cannot equal original PCM, but the number of
    # presented frames must match each segment when the carrier supports trim.
    split_lossy={}
    for label,extension,codec,opts in (
        ("mp3","mp3","libmp3lame",["-b:a","192k"]),
        ("aac","m4a","aac",["-b:a","192k","-movie_timescale","44100","-f","mp4"])):
        counts=[]
        for i,(a,b) in enumerate([(0,split),(split,base["frames"])]):
            part={**base,"source":f"part{i}.raw","frames":b-a}
            fixture=encode(aac_ff if label=="aac" else ff,root,part,f"{label}-split{i}.{extension}",codec,*opts)
            m,_=native(probe,root,fixture["file"],f"{label}-split{i}.pcm")
            check(m["frames"]==b-a,f"{label}: split presentation count")
            counts.append(m["frames"])
        split_lossy[label]={"source_frames":base["frames"],"presented_frames":counts,"exact_total_count":sum(counts)==base["frames"]}
    # A valid codec outside the reduced pinned build is a capability test,
    # not a blanket restriction on system FFmpeg or production scope.
    mulaw=encode(ff,root,mono,"optional-mulaw.wav","pcm_mulaw")
    m,err=native(probe,root,mulaw["file"],"optional-mulaw.pcm",ok=False)
    optional={"codec":"pcm_mulaw","accepted":m is not None,"diagnostic":err}
    # Invalid inputs and partial source loss. EOF may be indistinguishable from
    # clean short audio without external known source length; do not claim otherwise.
    src=(root/"flac-24.flac").read_bytes()
    (root/"truncated.flac").write_bytes(src[:len(src)//2])
    bad=bytearray(src);idx=len(bad)//2;bad[idx:idx+32]=b"\xff"*32
    (root/"damaged.flac").write_bytes(bad)
    (root/"nonaudio.bin").write_bytes(b"not an audio stream\0"*200)
    (root/"empty.wav").write_bytes(b"")
    errors={}
    for name in ("truncated.flac","damaged.flac","nonaudio.bin","empty.wav","absent.flac"):
        m,err=native(probe,root,name,name+".out",ok=False)
        if name in ("nonaudio.bin","empty.wav","absent.flac"):
            check(m is None,f"{name}: invalid source accepted")
        else:
            expected=results[1]["decoded_sha256"]
            if m:
                check(hashlib.sha256((root/(name+".out")).read_bytes()).hexdigest()!=expected,"damage fixture ineffective")
        errors[name]={"rejected":m is None,"diagnostic":err,"partial_decode":m}
    # Fresh decoder should still succeed after malformed input.
    m,_=native(probe,root,"flac-16.flac","after-error.pcm")
    check((root/"after-error.pcm").read_bytes()==raw,"valid source failed after error")
    # Configuration is identical in each native subprocess; keep one copy.
    for e in results:
        e["native"].pop("configuration",None)
        for method in ("native_seek","restart_seek"):
            if e[method]["report"]:
                e[method]["report"].pop("configuration",None)
    if sustained:
        for m in sustained["runs"]: m.pop("configuration",None)
    return {"native_build":info,"cli_version":cli_version,"aac_exact_fixture_cli_version":aac_cli_version,"platform":platform.platform(),
            "storage":"disposable local workspace; medium/cache uncontrolled",
            "fixtures":results,"sustained":sustained,"lossless_split_exact":True,"lossy_split_counts":split_lossy,"optional_codec":optional,"error_cases":errors,"reopen_after_error":True}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe",required=True,type=lambda x:str(Path(x).resolve()))
    p.add_argument("--ffmpeg",default="ffmpeg")
    p.add_argument("--aac-ffmpeg",help="Optional separate CLI for creating exact-timescale AAC fixtures only")
    p.add_argument("--quick",action="store_true")
    p.add_argument("--library-dir",type=Path,help="isolated native probe runtime directory (Linux); not applied to reference CLI")
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    global PROBE_ENV
    if a.library_dir:
        PROBE_ENV=os.environ.copy()
        PROBE_ENV["LD_LIBRARY_PATH"]=str(a.library_dir.resolve())+os.pathsep+PROBE_ENV.get("LD_LIBRARY_PATH","")
    with tempfile.TemporaryDirectory(prefix="ct-decoder-") as d:
        root=Path(d);(root/".ct-decoder-fixture").write_text(MARKER)
        report=run_suite(a.probe,a.ffmpeg,root,a.quick,a.aac_ffmpeg)
    report["quick"]=a.quick
    if a.output:
        a.output.parent.mkdir(parents=True,exist_ok=True)
        with a.output.open("x") as f:json.dump(report,f,indent=2);f.write("\n")
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()

