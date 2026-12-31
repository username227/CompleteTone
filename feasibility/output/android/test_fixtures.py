#!/usr/bin/env python3
"""Host-side package fixture assertions, no audio or Android runtime."""
import hashlib
import json
import struct
import sys
from pathlib import Path
from fixtures import CASES

def verify(root):
    rows=json.loads((root/"manifest.json").read_text())
    assert len(rows)==len(CASES)
    for row,(name,fmt,bits,rate,channels,seconds) in zip(rows,CASES):
        assert (row["name"],row["format"],row["bits"],row["rate"],row["channels"],row["seconds"]) == (name,fmt,bits,rate,channels,seconds)
        a,b=(root/row["first"]).read_bytes(),(root/row["second"]).read_bytes()
        data=a+b
        width=2 if fmt=="s16" else 4
        fb=width*channels
        assert len(data)==row["frames"]*fb==(rate*seconds+7)*fb
        assert len(a)==row["split"]*fb and row["split"]%2
        assert hashlib.sha256(data).hexdigest()==row["sha256"]
        assert data[(row["split"]-13)*fb:(row["split"]+17)*fb]==bytes(30*fb)
        samples=struct.iter_unpack({"s16":"<h","s32":"<i","f32":"<f"}[fmt],data[:4096*fb])
        values=[v for v, in samples]
        bound=1/16 if fmt=="f32" else (1<<((16 if fmt=="s16" else 32)-5))
        assert 0<max(abs(v) for v in values)<=bound
        if fmt=="s32":
            assert all(v%256==0 for v in values) if bits==24 else any(v%256!=0 for v in values)
    print("Verified all",len(rows),"deterministic Android fixtures")

if __name__=="__main__":verify(Path(sys.argv[1]))
