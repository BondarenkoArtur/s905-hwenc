#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# Fetch a stock GX-family H.264 encoder ucode from its public source and check
# its sha256. Nothing Amlogic-made ships with these tools; this is how a user
# gets the exact blob a patch was made against.
#
#   getblob.py --list
#   getblob.py NAME OUTFILE        e.g. getblob.py gxl h264_enc_mc_gxl.bin
#   getblob.py NAME OUTFILE --from LOCALFILE   (convert an already downloaded source)
import argparse, hashlib, re, struct, sys, urllib.request

KHADAS = ('https://raw.githubusercontent.com/khadas/linux/1bd6972cd0093725c0b1dc87f6546648bbb22452/'
          'drivers/amlogic/amports/arch/ucode/h264_enc/h264_enc_%s.h')
CE = 'https://raw.githubusercontent.com/CoreELEC/media_modules-aml/%s/firmware/%s'

# name: (url, kind, entry in a PACK file or None, sha256 of the blob, note)
SOURCES = {
    'gxl': (KHADAS % 'gxl', 'carray', None,
            '9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684',
            'h264_enc_mc_gxl: the 3.14 kernel ucode, identical to the stock Android eMMC copy (live on the stick)'),
    'gx': (KHADAS % 'gx', 'carray', None,
           '0b33a732edc0a2f8303e2b66a4aa8f30c6fd06d0a0a7da633e369fec9b5bfd3b', 'h264_enc_mc_gx'),
    'gxtv': (KHADAS % 'gxtv', 'carray', None,
             'be74b635b7a28382a4b0f85c5df349204ffbbb066e6c171ede0dca7a4427c8ad', 'h264_enc_mc_gxtv'),
    'txl': (KHADAS % 'txl', 'carray', None,
            '5ef2a2c3b3c861c5eee24cda358f939afcf7b5704088e27cae2caed2a8881589', 'h264_enc_mc_txl'),
    'ce_gxl': (CE % ('a4ceeb2ff0ac5613220b6b9fd807d16eac894a2c', 'h264_enc.bin'), 'pack', 'gxl_h264_enc.bin',
               'edc596f81d0ff334595ed84172c5cce92769d0572999f1f735c0ef6269a909f6',
               'ucode A (FIRMWARE2.md), 24576 bytes'),
    'ce_txl': (CE % ('9dbcd93ea37788c3f689b8ec80792c0ee55b6c82', 'video_ucode.bin'), 'pack', 'txl_h264_enc_cavlc.bin',
               '47f66437ea1dbc10a67f8b33f8454d5595451b67a1d4b00280628cd4278e8b56',
               'ucode B (FIRMWARE2.md), 24576 bytes; needs the 4.9 host interface'),
}


def from_carray(text):
    """const u32 MicroCode[] = { 0x..., ... }; -> little-endian bytes."""
    body = text[text.index('{'):text.index('}')]
    v = [int(x, 16) for x in re.findall(r'0x([0-9a-fA-F]+)', body)]
    return struct.pack('<%dI' % len(v), *v)


def from_pack(buf, name):
    """Entry `name` of an Amlogic PACK/KCAP firmware file (layout: FIRMWARE2.md)."""
    if buf[256:260] == b'KCAP': buf = buf[256:]
    if buf[:4] != b'KCAP': raise ValueError('not an Amlogic PACK file')
    off = 256
    while off + 256 <= len(buf):
        info = buf[off:off + 256]
        length = struct.unpack_from('<i', info, 96)[0]
        if not length: break
        fw = buf[off + 256:off + 256 + length]
        if info[:32].split(b'\0')[0].decode() == name:
            return fw[512:512 + struct.unpack_from('<i', fw, 200)[0]]
        off += 256 + length
    raise ValueError('entry %s not found' % name)


def get(name, local=None):
    url, kind, entry, sha, _ = SOURCES[name]
    raw = open(local, 'rb').read() if local else urllib.request.urlopen(url, timeout=60).read()
    data = from_carray(raw.decode('latin-1')) if kind == 'carray' else from_pack(raw, entry)
    got = hashlib.sha256(data).hexdigest()
    if got != sha: raise ValueError('%s: sha256 %s, expected %s' % (name, got, sha))
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('name', nargs='?'); ap.add_argument('out', nargs='?')
    ap.add_argument('--from', dest='local'); ap.add_argument('--list', action='store_true')
    a = ap.parse_args()
    if a.list or not a.name:
        for n, (url, kind, entry, sha, note) in SOURCES.items():
            print('%-7s %s\n        %s%s\n        sha256 %s' % (n, note, url, ' entry ' + entry if entry else '', sha))
        return
    try:
        data = get(a.name, a.local)
    except Exception as e:
        sys.exit('getblob.py: %s' % e)
    open(a.out, 'wb').write(data)
    print('%s: %d bytes, sha256 %s (matches)' % (a.out, len(data), hashlib.sha256(data).hexdigest()))


if __name__ == '__main__':
    main()
