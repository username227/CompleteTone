"""Exercise explicit picture replacement through task 1's validated write path."""
import argparse
import copy
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageCms
from mutagen.flac import Picture
from mutagen.id3 import ID3

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"taglib"))
from advanced import (snapshot, semantic, sha, make_inputs, flac_layout,
                      rewrite_fixture_layout, audio_signature, disposable)
from evaluate import check
from generate_fixtures import block
from write_policy import edit
from io_safety import hash_file

DESC="secondary-cover"
TYPE=3


def picture_bytes(data, mime, size, depth):
    p=Picture()
    p.type=TYPE; p.desc=DESC; p.mime=mime; p.width,p.height=size
    p.depth=depth; p.colors=0; p.data=data
    return p.write()


def populate(path, image):
    # Fixture construction only: embed the generated source picture.
    im=Image.open(io.BytesIO(image))
    if path.suffix==".flac":
        chunks,_,audio=flac_layout(path)
        data=picture_bytes(image,"image/png",im.size,24)
        result=[]
        for k,b in chunks:
            if k==6 and Picture(b).desc==DESC:
                b=data
            result.append((k,b))
        path.write_bytes(b"fLaC"+b"".join(block(k,b,i==len(result)-1) for i,(k,b) in enumerate(result))+audio)
        rewrite_fixture_layout(path,0)
    else:
        tags=ID3(path,translate=False)
        tags["APIC:"+DESC].data=image
        tags["APIC:"+DESC].mime="image/png"
        tags.save(path,v2_version=tags.version[1],padding=lambda _:0)


def extracted(path):
    if path.suffix==".flac":
        return next(Picture(b).data for k,b in flac_layout(path)[0] if k==6 and Picture(b).desc==DESC)
    return ID3(path,translate=False)["APIC:"+DESC].data


def expectation(before,path,data,mime,size,depth):
    out=copy.deepcopy(semantic(before))
    selected=[p for p in out["pictures"] if p["description"]==DESC]
    check(len(selected)==1,"ambiguous fixture")
    pic=selected[0]
    if path.suffix==".flac":
        pic["block_sha256"]=sha(picture_bytes(data,mime,size,depth))
    else:
        pic.update(mime=mime,data_sha256=sha(data))
    return out


def optimized(probe, image):
    p=subprocess.run([probe,str(image),"800","800","85"],capture_output=True,timeout=30)
    check(p.returncode==0,f"optimizer failed: {p.stderr!r}")
    im=Image.open(io.BytesIO(p.stdout)); im.load()
    return p.stdout, "image/"+im.format.lower(), im.size, 32 if im.mode=="RGBA" else 24


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe",required=True,type=lambda v:str(Path(v).resolve()))
    p.add_argument("--native",required=True,type=lambda v:str(Path(v).resolve()))
    p.add_argument("--ffmpeg",default="ffmpeg")
    p.add_argument("--ffprobe",default="ffprobe")
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    results={}
    with tempfile.TemporaryDirectory(prefix="ct-picture-") as d:
        root=Path(d); inp=root/"inputs";inp.mkdir()
        sources=make_inputs(inp,args.ffmpeg)
        im=Image.new("RGB",(1600,1000),(23,56,89))
        ImageDraw.Draw(im).ellipse((100,100,1500,900),fill=(243,199,80))
        # Include texture so the selected cover really shrinks.
        texture=Image.effect_noise((1600,1000),35).convert("RGB")
        im=Image.blend(im,texture,.4)
        icc=ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        b=io.BytesIO(); im.save(b,format="PNG",icc_profile=icc); image=b.getvalue()
        for name,src in sources.items():
            folder=disposable(root/name); path=folder/src.name;shutil.copyfile(src,path)
            populate(path,image)
            before=snapshot(path); audio=audio_signature(args.ffmpeg,args.ffprobe,path)
            # Ordinary text edits must leave both embedded pictures exact.
            plain=edit(args,path,["Ordinary text edit"])
            check(plain["committed"] and snapshot(path)["pictures"]==before["pictures"],"ordinary edit altered pictures")
            before=snapshot(path)
            source_pic=folder/"source.png";source_pic.write_bytes(extracted(path))
            data,mime,size,depth=optimized(args.probe,source_pic)
            check(size==(800,500) and len(data)<len(image),"selected optimization did not shrink")
            new_pic=folder/"selected.jpg";new_pic.write_bytes(data)
            def render(target,desc=DESC,reclaim=True):
                out=subprocess.run([args.native,"--plan-picture",str(target.parent),str(target),desc,
                                    str(TYPE),mime,str(size[0]),str(size[1]),str(depth),str(new_pic)]+(["--reclaim"] if reclaim else []),
                                   check=True,capture_output=True)
                line,payload=out.stdout.split(b"\n",1)
                start,replace,length=map(int,line.split())
                check(length==len(payload) and start>=0 and replace>=0,"invalid native picture plan")
                return start,replace,payload
            def expect(old):return expectation(old,path,data,mime,size,depth)
            original_hash=hash_file(path)
            original_size=path.stat().st_size
            missing=edit(args,path,[],render_plan=lambda target:render(target,"not-present"),expected_snapshot=expect)
            check(not missing["committed"] and hash_file(path)==original_hash,"missing selection mutated original")
            # A failed optimizer yields no candidate or native edit.
            bad=folder/"profile.png"
            im.save(bad,icc_profile=b"invalid profile")
            rejected=subprocess.run([args.probe,str(bad),"800","800","85"],capture_output=True)
            check(rejected.returncode!=0 and not rejected.stdout and hash_file(path)==original_hash,"profile refusal changed file")
            fault=edit(args,path,[],render_plan=render,expected_snapshot=expect,fault="sync")
            check(not fault["committed"] and hash_file(path)==original_hash,"fault damaged original")
            result=edit(args,path,[],render_plan=render,expected_snapshot=expect)
            check(result["committed"] and result["strategy"]=="replace",f"{name}: {result}")
            check(semantic(snapshot(path))==expect(before),"unexpected picture or tag change")
            check(extracted(path)==data and audio_signature(args.ffmpeg,args.ffprobe,path)==audio,"payload changed")
            remaining=(snapshot(path)["padding_bytes"] if name=="flac" else ID3(path,translate=False)._padding)
            check(remaining==(4096 if name=="flac" else 1024),"incorrect retained reserve")
            check(path.stat().st_size<original_size and original_size-path.stat().st_size>len(image)-len(data)-8192,
                  "explicit optimization failed to reclaim file space")
            compacted_size=path.stat().st_size
            stable=edit(args,path,["After compaction"])
            check(stable["committed"] and stable["strategy"]=="in_place" and path.stat().st_size==compacted_size,
                  "reasonable buffer failed subsequent normal edit")
            # No picture change on ordinary edit after compaction.
            check(extracted(path)==data and audio_signature(args.ffmpeg,args.ffprobe,path)==audio,
                  "post-compaction edit altered picture/audio")
            results[name]={"original_image_bytes":len(image),"optimized_image_bytes":len(data),
                           "ordinary_edit_preserved_pictures":True,"other_tags_and_pictures_preserved":True,
                           "audio_preserved":True,"failure_preserved_original":True,
                           "strategy":result["strategy"],"missing_selection_refused":True,
                           "file_bytes_before":original_size,"file_bytes_after":compacted_size,
                           "padding_bytes":remaining,"subsequent_normal_edit_in_place":True}
            # A newly supplied transparent cover grows an initially tiny
            # selected picture. Exercise direct reconstruction rather than
            # just shrinking inside retained padding.
            grow=disposable(root/(name+"-growth"))
            target=grow/src.name;shutil.copyfile(src,target)
            if target.suffix==".flac":
                rewrite_fixture_layout(target,0)
            rgba=Image.new("RGBA",(1300,900),(0,0,0,0))
            overlay=Image.effect_noise(rgba.size,80).convert("RGB").convert("RGBA")
            overlay.putalpha(160);rgba.paste(overlay,(0,0))
            ImageDraw.Draw(rgba).rectangle((0,0,100,100),fill=(0,0,0,0))
            new_source=grow/"alpha-input.png";rgba.save(new_source)
            data,mime,size,depth=optimized(args.probe,new_source)
            check(mime=="image/png" and depth==32,"transparent encoding")
            new_pic=grow/"optimized.png";new_pic.write_bytes(data)
            prior=snapshot(target); original_hash=hash_file(target)
            audio=audio_signature(args.ffmpeg,args.ffprobe,target)
            def grow_expect(old):return expectation(old,target,data,mime,size,depth)
            # A growth request cannot accidentally engage shrink-only compaction.
            refuse=edit(args,target,[],render_plan=render,expected_snapshot=grow_expect)
            check(not refuse["committed"] and hash_file(target)==original_hash,"reclaim accepted growing picture")
            grow_render=lambda p:render(p,reclaim=False)
            fault=edit(args,target,[],render_plan=grow_render,expected_snapshot=grow_expect,fault="publish")
            check(not fault["committed"] and hash_file(target)==original_hash,"growth failure changed source")
            result=edit(args,target,[],render_plan=grow_render,expected_snapshot=grow_expect)
            check(result["committed"] and result["strategy"]=="replace",f"growth path failed: {result}")
            check(semantic(snapshot(target))==grow_expect(prior) and extracted(target)==data
                  and audio_signature(args.ffmpeg,args.ffprobe,target)==audio,"growth metadata/audio changed")
            results[name]["transparent_growth"]={"strategy":result["strategy"],"bytes":len(data),
                "failure_preserved_original":True,"other_metadata_and_audio_preserved":True}
    if args.output:
        args.output.mkdir(parents=True,exist_ok=False)
        (args.output/"embedding.json").write_text(json.dumps(results,indent=2))
    print(json.dumps(results,indent=2))
    print("Embedded artwork qualification passed")
if __name__=="__main__":
    main()
