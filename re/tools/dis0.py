#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# First-pass AMRISC dumper: raw fields + hypotheses. Opcode = bits 27:22.
import struct, sys, os
HERE=os.path.dirname(os.path.abspath(__file__))
names={}
for l in open(os.path.join(HERE,'..','hcodec_regmap.txt')):
    a,n=l.split(); names[int(a,16)]=n[7:]
def sx(v,b): return v-(1<<b) if v&(1<<(b-1)) else v
def dis(x,i):
    op=(x>>22)&0x3f
    a12=(x>>8)&0xfff; r=x&63; r2=(x>>6)&63; r3=(x>>12)&63
    if x==0: return 'nop'
    if op==24: return 'mtsp  %-22s <- r%d'%(names.get(a12,'0x%03x'%a12),r)
    if op==25: return 'mfsp  r%d <- %s'%(r,names.get(a12,'0x%03x'%a12))
    if op==32: return 'mtspi %-22s <- #0x%02x'%(names.get(a12,'0x%03x'%a12),x&0xff)
    if op in(48,49):
        t=sx((x>>6)&0x1fff,13)
        return '%s %d (rel %+d) c=%x'%('op48' if op==48 else 'op49',i+t,t,(x>>19)&0xf)
    if op==26: return 'movi  r%d, #0x%04x'%(r,(x>>6)&0xffff)
    return 'op%-2d  [21:18]=%x r3=%d r2=%d r=%d  imm12=0x%03x imm16=0x%04x'%(op,(x>>18)&0xf,r3,r2,r,(x>>6)&0xfff,(x>>6)&0xffff)
if __name__=='__main__':
    w=struct.unpack('<%dI'%(os.path.getsize(sys.argv[1])//4),open(sys.argv[1],'rb').read())
    a=int(sys.argv[2]) if len(sys.argv)>2 else 0; b=int(sys.argv[3]) if len(sys.argv)>3 else len(w)
    for i in range(a,b): print('%4d: %07x  %s'%(i,w[i],dis(w[i],i)))
