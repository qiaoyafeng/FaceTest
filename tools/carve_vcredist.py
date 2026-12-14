"""Carve embedded CAB payloads out of a WixBurn bootstrapper and list them."""
import os
import struct
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
src = os.path.join(ROOT, ".tmp", "vcredist_x64_2013.exe")
outdir = os.path.join(ROOT, ".tmp", "vcredist_cabs")
os.makedirs(outdir, exist_ok=True)

data = open(src, "rb").read()
offsets = []
i = 0
while True:
    i = data.find(b"MSCF", i)
    if i < 0:
        break
    cb_cabinet = struct.unpack_from("<I", data, i + 8)[0]
    offsets.append((i, cb_cabinet))
    i += 4

print("cabinets:", offsets)
for idx, (off, size) in enumerate(offsets):
    cab = data[off:off + size]
    path = os.path.join(outdir, f"payload{idx}.cab")
    with open(path, "wb") as fh:
        fh.write(cab)
    print("wrote", path, len(cab))
    res = subprocess.run(["expand.exe", "-D", path], capture_output=True, text=True)
    print(res.stdout[:2000], res.stderr[:500])
