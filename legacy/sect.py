import struct,sys
def table(fn):
    d=open(fn,'rb').read()
    n=struct.unpack_from('<I',d,4)[0]; base=8+n*16
    return d,{h:(v,d[base+o:base+o+s]) for h,v,s,o in (struct.unpack_from('<IIII',d,8+i*16) for i in range(n))}
def dump(b,o=0,n=512):
    for i in range(o,min(o+n,len(b)),16):
        x=b[i:i+16]; print(f'{i:06x} '+x.hex(' ')+'  '+''.join(chr(c) if 32<=c<127 else '.' for c in x))
