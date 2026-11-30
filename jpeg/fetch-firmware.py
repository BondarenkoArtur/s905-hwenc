#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fetch the GXL JPEG encoder ucode from its public source, verify it, and
write it out. The blob is not in this repository: it has no redistribution
licence (see JPEG.md, "Firmware"), so every user downloads it from the
public tree below.

    fetch-firmware.py                    -> jpeg/firmware/gxl_jpeg_enc.bin
    fetch-firmware.py --pack FILE        use an already downloaded video_ucode.bin
    sudo fetch-firmware.py --install     -> /lib/firmware/amvjpeg/gxl_jpeg_enc.bin

Source: CoreELEC media_modules-aml, commit 60561618 (branch amlogic-4.9.269),
firmware/video_ucode.bin, an Amlogic "PACK" file. Entry gxl_jpeg_enc.bin
(format jpeg_enc, cpu gxl, version v0.3.20.Ia2ce17b.f942075, 2021-11-13).
"""
import argparse
import hashlib
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True  # do not leave __pycache__ in ../tool
sys.path.insert(0, os.path.join(HERE, '..', 'tool'))
from fwpack import entries  # noqa: E402

REV = '60561618f2bf154c1438d3c790b625ff01f215c3'
URL = 'https://raw.githubusercontent.com/CoreELEC/media_modules-aml/%s/firmware/video_ucode.bin' % REV
PACK_SHA256 = '44c660960ba330ccd7f077f92fdc1b7e4f785c97e6eacaa3651e08911e24756b'
NAME = 'gxl_jpeg_enc.bin'
UCODE_SHA256 = '4cbb8a9c25038d5d968f2e79de544a469aec820b470d91f0d3cd24d1e210223f'
INSTALL = '/lib/firmware/amvjpeg/gxl_jpeg_enc.bin'


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pack', help='local copy of video_ucode.bin (else download)')
    ap.add_argument('--out', default=os.path.join(HERE, 'firmware', NAME))
    ap.add_argument('--install', action='store_true', help='write to ' + INSTALL)
    a = ap.parse_args()
    if a.pack:
        pack = open(a.pack, 'rb').read()
    else:
        print('downloading', URL)
        with urllib.request.urlopen(URL, timeout=60) as r:
            pack = r.read()
    if sha(pack) != PACK_SHA256:
        sys.exit('video_ucode.bin sha256 %s, want %s' % (sha(pack), PACK_SHA256))
    found = [e for e in entries(pack) if e['name'] == NAME]
    if len(found) != 1:
        sys.exit('%s: %d entries in the pack' % (NAME, len(found)))
    data = found[0]['data']
    if sha(data) != UCODE_SHA256:
        sys.exit('%s sha256 %s, want %s' % (NAME, sha(data), UCODE_SHA256))
    out = INSTALL if a.install else a.out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'wb') as f:
        f.write(data)
    os.chmod(out, 0o644)
    print('%s: %d bytes, sha256 %s' % (out, len(data), UCODE_SHA256))


if __name__ == '__main__':
    main()
