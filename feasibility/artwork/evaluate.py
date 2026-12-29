"""Generated artwork-only quality, resource and refusal evidence. No user media."""
import argparse
import io
import json
import math
import random
import struct
import subprocess
import tempfile
import time
import sys
import zlib
from pathlib import Path

from PIL import Image, ImageDraw, ImageCms, ImageChops, ImageOps


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def encode(image, format, **options):
    b = io.BytesIO()
    image.save(b, format=format, **options)
    return b.getvalue()


def decode(data):
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


def run(probe, path, w=800, h=800, quality=85, fail=False, max_bytes=None):
    start = time.perf_counter()
    command=[probe, str(path), str(w), str(h), str(quality)]
    if max_bytes is not None: command.append(str(max_bytes))
    p = subprocess.run(command,
                       capture_output=True, timeout=30)
    seconds = time.perf_counter()-start
    if fail:
        check(p.returncode != 0 and not p.stdout, f"accepted {path.name}: {p.stderr!r}")
        return p.stderr.decode(errors="replace").strip()
    check(p.returncode == 0, f"{path.name}: {p.stderr!r}")
    return p.stdout, seconds


def pattern(w=1600, h=1600):
    # Synthetic cover-like gradients, lines, edges and text.
    im = Image.new("RGB", (w,h))
    im.paste(Image.linear_gradient("L").resize((w,h)).convert("RGB"))
    d = ImageDraw.Draw(im)
    for i in range(9):
        d.ellipse((i*w//20,i*h//20,w-i*w//20-1,h-i*h//20-1),
                  outline=(15*i,235-13*i,40+20*i),width=max(1,w//150))
    d.rectangle((w//8, h//3,7*w//8,2*h//3),fill=(29,68,109))
    d.text((w//4,h//2),"COMPLETE TONE / TEST",fill="white",stroke_width=1)
    return im


def quality_score(reference, actual):
    diff = ImageChops.difference(reference.convert("RGB"), actual.convert("RGB"))
    hist = diff.histogram()
    mse = sum((i%256)**2 * n for i,n in enumerate(hist))/(reference.width*reference.height*3)
    return 99.0 if mse==0 else round(10*math.log10(255**2/mse),2)


def png_chunk(name, data):
    return struct.pack(">I",len(data))+name+data+struct.pack(">I",zlib.crc32(name+data)&0xffffffff)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe",required=True,type=lambda v:str(Path(v).resolve()))
    p.add_argument("--output",type=Path)
    p.add_argument("--profiles",required=True,type=lambda v:str(Path(v).resolve()))
    args=p.parse_args()
    with tempfile.TemporaryDirectory(prefix="ct-art-") as tmp:
        root=Path(tmp)
        def file(name,data):
            path=root/name; path.write_bytes(data); return path
        square=pattern()
        rng=random.Random(554)
        noise=Image.frombytes("RGB",(1600,1000),rng.randbytes(1600*1000*3) if hasattr(rng,"randbytes")
                              else rng.getrandbits(1600*1000*24).to_bytes(1600*1000*3,"little"))
        alpha=Image.new("RGBA",(1500,800),(255,0,0,0))
        ImageDraw.Draw(alpha).rectangle((250,200,1200,600),fill=(10,70,230,180))
        palette=Image.new("P",(321,123),0); palette.putpalette([255,0,0, 0,255,0]+[0]*762)
        ImageDraw.Draw(palette).rectangle((15,15,100,100),fill=1)
        cases={
          "cover_png":(encode(square,"PNG"),(800,800),"JPEG"),
          "cover_jpeg":(encode(square,"JPEG",quality=97),(800,800),"JPEG"),
          "noise":(encode(noise,"PNG"),(800,500),"JPEG"),
          "portrait_progressive":(encode(pattern(900,1800),"JPEG",progressive=True),(400,800),"JPEG"),
          "wide":(encode(pattern(2000,100),"PNG"),(800,40),"JPEG"),
          "small":(encode(pattern(127,95),"PNG"),(127,95),"JPEG"),
          "gray":(encode(square.convert("L"),"JPEG"),(800,800),"JPEG"),
          "alpha":(encode(alpha,"PNG"),(800,427),"PNG"),
          "palette_alpha":(encode(palette,"PNG",transparency=0),(321,123),"PNG"),
        }
        results={}
        for name,(data,expected_size,fmt) in cases.items():
            src=file(name,data); record=[]
            ref=decode(data).resize(expected_size,Image.Resampling.LANCZOS if hasattr(Image,"Resampling") else Image.LANCZOS)
            for q in ((75,85,90,95) if name in ("cover_png","cover_jpeg","noise") else (85,)):
                out,sec=run(args.probe,src,quality=q)
                im=decode(out)
                check(im.size==expected_size and im.format==fmt,f"{name}: output geometry or codec")
                check(src.read_bytes()==data,"input changed")
                row={"quality":q,"input_bytes":len(data),"output_bytes":len(out),
                     "dimensions":list(im.size),"format":fmt,"seconds":round(sec,5)}
                if fmt=="PNG":
                    check(im.mode=="RGBA" and im.getchannel("A").getextrema()[0]==0,"alpha lost")
                    if name=="alpha":
                        check(im.getpixel((400,215))[3]==180 and im.getpixel((5,5))[3]==0,"alpha values changed")
                    else:
                        check(im.tobytes()==decode(data).convert("RGBA").tobytes(),"palette transparency changed")
                else:
                    row["reference_psnr_db"]=quality_score(ref,im)
                    # Descriptive metric, not an arbitrary production threshold.
                record.append(row)
            if len(record)>1 and name!="noise":
                check(record[-1]["reference_psnr_db"]>record[0]["reference_psnr_db"],
                      "higher quality did not improve synthetic cover")
            results[name]=record
        # A real accepted maximum-pixel input, not just an oversized header.
        boundary=file("boundary",encode(Image.new("RGB",(4000,4000),(28,48,68)),"PNG"))
        boundary_out,boundary_seconds=run(args.probe,boundary)
        check(decode(boundary_out).size==(800,800),"valid pixel boundary rejected")
        custom,_=run(args.probe,file("custom",cases["cover_png"][0]),300,500,90)
        check(decode(custom).size==(300,300),"custom dimensions")
        # Native generated wide-gamut/gray profiles; Pillow independently
        # extracts and checks rendered output and performs reference transforms.
        profile=ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        wide=subprocess.check_output([args.profiles,"wide"])
        gray=subprocess.check_output([args.profiles,"gray"])
        display=ImageCms.ImageCmsProfile(io.BytesIO(profile))
        # Large profile exercises multi-segment JPEG ICC assembly.
        long_wide=bytearray(wide)+bytes(100000-len(wide))
        long_wide[:4]=struct.pack(">I",len(long_wide))
        colors=Image.new("RGBA",(96,64),(64,100,200,155))
        d=ImageDraw.Draw(colors); d.rectangle((0,0,35,63),fill=(160,80,130,200)); d.rectangle((70,45,89,60),fill=(35,210,18,77))
        color_results={}
        def reference(rgb,icc):
            mode="L" if rgb.mode in ("L","LA") else "RGB"
            return ImageCms.profileToProfile(rgb.convert(mode),io.BytesIO(icc),display,outputMode="RGB",
                                              renderingIntent=1,flags=8192)
        for name,im,fmt,icc in (
           ("srgb_jpeg",colors.convert("RGB"),"JPEG",profile),
           ("srgb_png",colors,"PNG",profile),
           ("wide_png",colors,"PNG",wide),
           ("wide_multisegment_jpeg",colors.convert("RGB"),"JPEG",bytes(long_wide)),
           ("gray_png",colors.convert("L"),"PNG",gray)):
            data=encode(im,fmt,icc_profile=icc)
            actual=decode(run(args.probe,file(name,data),quality=100)[0])
            ref=reference(decode(data),icc)
            # LCMS reference is the independently installed Pillow version;
            # JPEG re-encoding introduces small flat-patch quantization error.
            points=[(12,24),(72,24)]
            delta=max(abs(a-b) for xy in points for a,b in zip(ref.getpixel(xy),actual.convert("RGB").getpixel(xy)))
            check(delta<=(2 if fmt=="PNG" and im.mode=="RGBA" else 6),f"{name}: color error {delta}")
            if im.mode=="RGBA":
                check(actual.getchannel("A").tobytes()==im.getchannel("A").tobytes(),"alpha changed during color conversion")
            check("icc_profile" in actual.info or "srgb" in actual.info,"output lacks sRGB declaration")
            color_results[name]={"max_flat_patch_channel_delta":delta,"source_profile_bytes":len(icc)}
        # Analytic gamma fixture: linear 128 maps to ~188 in sRGB.
        raw=encode(Image.new("RGBA",(16,16),(128,128,128,180)),"PNG")
        gamma=raw[:33]+png_chunk(b"gAMA",struct.pack(">I",100000))+raw[33:]
        actual=decode(run(args.probe,file("linear_gamma",gamma))[0])
        check(all(abs(v-188)<=2 for v in actual.getpixel((8,8))[:3]) and actual.getpixel((8,8))[3]==180,
              "PNG linear gamma conversion not accurate")
        color_results["linear_gamma"]={"rgba":list(actual.getpixel((8,8)))}
        chroma=png_chunk(b"cHRM",struct.pack(">8I",31270,32900,64000,33000,30000,60000,15000,6000))
        actual=decode(run(args.probe,file("gamma_chroma",gamma[:33]+chroma+gamma[33:]))[0])
        check(all(abs(v-188)<=2 for v in actual.getpixel((8,8))[:3]),"PNG chromaticity conversion")
        srgb=raw[:33]+png_chunk(b"sRGB",b"\x01")+raw[33:]
        check(decode(run(args.probe,file("explicit_srgb",srgb))[0]).getpixel((8,8))==(128,128,128,180),
              "explicit sRGB incorrectly transformed")
        orientations={}
        for o in range(1,9):
            exif=Image.Exif();exif[274]=o
            data=encode(colors,"PNG",exif=exif)
            result=decode(run(args.probe,file(f"orientation_{o}",data))[0])
            expected=ImageOps.exif_transpose(decode(data))
            check(result.size==expected.size and result.tobytes()==expected.tobytes(),f"orientation {o}")
            check(not result.getexif().get(274),"stale EXIF orientation")
            orientations[str(o)]=list(result.size)
        exif=Image.Exif();exif[274]=6
        jpeg=encode(colors.convert("RGB"),"JPEG",exif=exif,quality=100)
        result=decode(run(args.probe,file("jpeg_orient",jpeg),40,80,100)[0])
        check(result.size==(40,60),"JPEG orientation must precede fit")
        # Exact output byte cap includes ICC/sRGB markers, preserves settings.
        capped,_=run(args.probe,root/"noise",quality=90,max_bytes=50000)
        capped_im=decode(capped)
        check(len(capped)<=50000 and capped_im.width<800 and abs(capped_im.width*1000-capped_im.height*1600)<=1600,
              "JPEG byte cap/fit")
        capped_alpha,_=run(args.probe,root/"alpha",max_bytes=3000)
        check(len(capped_alpha)<=3000 and decode(capped_alpha).mode=="RGBA","PNG byte cap/alpha")
        cap_results={"jpeg":{"bytes":len(capped),"size":list(capped_im.size)},
                     "png":{"bytes":len(capped_alpha),"size":list(decode(capped_alpha).size)}}
        # Re-optimize our own explicitly tagged output.
        check(decode(run(args.probe,file("roundtrip",capped))[0]).size==capped_im.size,"own ICC output refused")
        valid_png=cases["cover_png"][0]
        bomb=b"\x89PNG\r\n\x1a\n"+png_chunk(b"IHDR",struct.pack(">IIBBBBB",8192,8192,8,2,0,0,0))+png_chunk(b"IDAT",b"")+png_chunk(b"IEND",b"")
        rejected={
         "invalid_icc_jpeg":encode(square,"JPEG",icc_profile=b"invalid profile"),
         "invalid_icc_png":encode(square,"PNG",icc_profile=b"invalid profile"),
         "profile_color_mismatch":encode(square,"PNG",icc_profile=gray),
         "oversized_icc":encode(square,"PNG",icc_profile=bytes(4*1024*1024+1)),
         "malformed_exif":encode(square,"JPEG",exif=b"Exif\x00\x00II"),
         "invalid_orientation":encode(square,"JPEG",exif=b"Exif\x00\x00"+b"II"+struct.pack("<HIHHHII",42,8,1,274,3,1,9)+bytes(4)),
         "cmyk":encode(square.convert("CMYK"),"JPEG"),
         "gif":encode(square,"GIF"),
         "png_16bit":encode(Image.new("I;16",(20,20),500),"PNG"),
         "png_truncated":valid_png[:-8],
         "jpeg_truncated":cases["cover_jpeg"][0][:-5],
         "png_crc":valid_png[:40]+bytes([valid_png[40]^1])+valid_png[41:],
         "png_critical":valid_png[:33]+png_chunk(b"ABCD",b"")+valid_png[33:],
         "apng":valid_png[:33]+png_chunk(b"acTL",struct.pack(">II",2,0))+valid_png[33:],
         "pixel_limit":bomb,
         "junk":b"not an image",
        }
        refusals={name:run(args.probe,file(name,data),fail=True) for name,data in rejected.items()}
        check("pixel limit" in refusals["pixel_limit"],"pixel limit not reached")
        huge=root/"oversize"; huge.touch()
        with huge.open("r+b") as f:f.truncate(32*1024*1024+1)
        refusals["encoded_limit"]=run(args.probe,huge,fail=True)
        refusals["impossible_byte_limit"]=run(args.probe,root/"small",max_bytes=1,fail=True)
        refusals["invalid_quality"]=run(args.probe,root/"cover_png",quality=0,fail=True)
        refusals["invalid_dimension"]=run(args.probe,root/"cover_png",w=4097,fail=True)
        # Repeated requests in a single subprocess are not modeled here. This
        # is a sequential bounded-input workload measuring child process RSS.
        start=time.perf_counter()
        for _ in range(8):
            out,_=run(args.probe,root/"cover_png")
            check(decode(out).size==(800,800),"batch request failure")
        batch={"requests":8,"seconds":round(time.perf_counter()-start,4)}
        if sys.platform.startswith("linux"):
            import resource
            batch["peak_child_maxrss_kib"]=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        evidence={"cases":results,"refusals":refusals,"sequential_process_batch":batch,"valid_pixel_limit_seconds":round(boundary_seconds,5),"color":color_results,"orientations":orientations,"byte_caps":cap_results}
        if args.output:
            args.output.mkdir(parents=True,exist_ok=False)
            (args.output/"artwork.json").write_text(json.dumps(evidence,indent=2))
        print(json.dumps(evidence,indent=2))
        print("Artwork feasibility passed")
if __name__=="__main__":
    main()
