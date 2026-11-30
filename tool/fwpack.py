#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""List / extract entries of an Amlogic "PACK" firmware file (h264_enc.bin,
video_ucode.bin). Layout as in media_modules firmware loader:
optional 256-byte signature, 256-byte package header ("KCAP"), then per entry
a 256-byte package_info (name[32], format[32], cpu[32], length at +96, ...)
followed by `length` bytes: a 512-byte firmware head (data size at +200)
and the ucode data.

    fwpack.py FILE                 list entries
    fwpack.py FILE NAME OUT        extract one entry's ucode data
"""
import hashlib
import struct
import sys


def entries(buf):
    if buf[256:260] == b'KCAP':
        buf = buf[256:]
    if buf[:4] != b'KCAP':
        raise ValueError('not an Amlogic PACK firmware')
    off, out = 256, []
    while off + 256 <= len(buf):
        info = buf[off:off + 256]
        length = struct.unpack_from('<i', info, 96)[0]
        if not length:
            break
        fw = buf[off + 256:off + 256 + length]
        size = struct.unpack_from('<i', fw, 200)[0]
        cstr = lambda b: b.split(b'\0')[0].decode(errors='replace')
        out.append(dict(name=cstr(info[:32]), fmt=cstr(info[32:64]), cpu=cstr(info[64:96]),
                        head=fw[:512], data=fw[512:512 + size]))
        off += 256 + length
    return out


def main():
    buf = open(sys.argv[1], 'rb').read()
    es = entries(buf)
    if len(sys.argv) == 2:
        for e in es:
            h = e['head']
            ver = h[:200].split(b'\0')
            strs = [s.decode(errors='replace') for s in h[:200].split(b'\0') if len(s) >= 3][:6]
            print('%-22s fmt=%-10s cpu=%-30s %6d B sha256 %s  head:%s' % (
                e['name'], e['fmt'], e['cpu'], len(e['data']),
                hashlib.sha256(e['data']).hexdigest()[:16], strs))
        return
    name, out = sys.argv[2], sys.argv[3]
    e = [e for e in es if e['name'] == name][0]
    open(out, 'wb').write(e['data'])
    print(name, len(e['data']), hashlib.sha256(e['data']).hexdigest())


if __name__ == '__main__':
    main()
