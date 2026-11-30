#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Download the stock Amlogic encoder ucode from its pinned public source and
check its sha256. This repository ships no Amlogic binary; this is how you get
the exact bytes the module and the patches were made for.

    firmware/fetch-and-verify.py                 fetch gxl (the one the module loads)
    firmware/fetch-and-verify.py NAME [NAME...]  fetch these
    firmware/fetch-and-verify.py --all           fetch and check every known source
    firmware/fetch-and-verify.py --list          show names, URLs and sha256
    options: --dir DIR (default: this script's directory), --from FILE (convert a
             file you already downloaded instead; one NAME only)

Each file is written as NAME.bin only if its sha256 matches; the exit status is
the number of mismatches or download errors. Downloading the files is your own
decision: Amlogic publishes them without a stated licence, see firmware/README.md.
"""
import hashlib, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 're', 'tools'))
import getblob  # noqa: E402  (re/tools/getblob.py: URLs, C-array and PACK converters)

CE_PACK = getblob.CE % ('9dbcd93ea37788c3f689b8ec80792c0ee55b6c82', 'video_ucode.bin')
# Extra public variants that getblob.py does not list (same pinned CoreELEC pack as ce_txl).
EXTRA = {
    'ce_cabac': (CE_PACK, 'pack', 'ga_h264_enc_cabac.bin',
                 'b3f1c3c8e3d26b1b1a549ce51627ad9313c7f57d96fa23fdbc6484d976d2deab',
                 'ucode C: G12A CABAC encoder, 24576 bytes (does not work on GXL, CABAC-TEST.md)'),
    'ce_jpeg': (CE_PACK, 'pack', 'gxl_jpeg_enc.bin',
                '4cbb8a9c25038d5d968f2e79de544a469aec820b470d91f0d3cd24d1e210223f',
                'GXL JPEG encoder ucode, 16384 bytes'),
}
for k, v in EXTRA.items():
    getblob.SOURCES.setdefault(k, v)
# File names the module expects (amvenc fw_name defaults to amvenc/h264_enc_mc_gxl.bin)
FILENAME = {'gxl': 'h264_enc_mc_gxl.bin', 'gx': 'h264_enc_mc_gx.bin', 'gxtv': 'h264_enc_mc_gxtv.bin',
            'txl': 'h264_enc_mc_txl.bin',  # the next two are the names re/tools/test_asm.py expects
            'ce_gxl': 'ce_gxl_h264_enc_edc596f8.bin', 'ce_txl': 'ce_txl_h264_enc_cavlc_47f66437.bin',
            'ce_cabac': 'ga_h264_enc_cabac.bin', 'ce_jpeg': 'gxl_jpeg_enc.bin'}


def main(argv):
    out_dir, local, names = HERE, None, []
    it = iter(argv)
    for a in it:
        if a == '--dir': out_dir = next(it)
        elif a == '--from': local = next(it)
        elif a == '--all': names = list(getblob.SOURCES)
        elif a == '--list':
            for n, (url, kind, entry, sha, note) in getblob.SOURCES.items():
                print('%-9s %s\n          %s%s\n          sha256 %s'
                      % (n, note, url, ' entry ' + entry if entry else '', sha))
            return 0
        elif a in ('-h', '--help'): print(__doc__); return 0
        elif a in getblob.SOURCES: names.append(a)
        else: sys.exit('fetch-and-verify.py: unknown name or option %r (try --list)' % a)
    names = names or ['gxl']
    if local and len(names) != 1: sys.exit('fetch-and-verify.py: --from takes exactly one NAME')
    bad, cache = 0, {}
    for n in names:
        url, kind, entry, sha, _ = getblob.SOURCES[n]
        try:
            if local:
                data = getblob.get(n, local)
            elif kind == 'pack':                            # one download per pack file
                if url not in cache: cache[url] = getblob.urllib.request.urlopen(url, timeout=120).read()
                data = getblob.from_pack(cache[url], entry)
                got = hashlib.sha256(data).hexdigest()
                if got != sha: raise ValueError('sha256 %s, expected %s' % (got, sha))
            else:
                data = getblob.get(n)
        except Exception as e:
            print('FAIL %-9s %s' % (n, e)); bad += 1; continue
        path = os.path.join(out_dir, FILENAME.get(n, n + '.bin'))
        with open(path, 'wb') as f: f.write(data)
        print('OK   %-9s %6d bytes sha256 %s -> %s' % (n, len(data), sha, os.path.relpath(path)))
    return bad


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
