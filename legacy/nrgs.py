import struct, sys, os, ooz
def u32(d,o): return struct.unpack_from('<I',d,o)[0]
def i64(d,o): return struct.unpack_from('<q',d,o)[0]
def ue_decompress(d,o):
    assert u32(d,o)==0x9E2A83C1 and u32(d,o+4)==0x22222222, hex(o)
    blk=i64(d,o+8); comp=d[o+16]; csz=i64(d,o+17); usz=i64(d,o+25)
    p=o+33; chunks=[]; tot=0
    while tot<usz:
        c=i64(d,p); u=i64(d,p+8); chunks.append((c,u)); tot+=u; p+=16
    out=b''
    for c,u in chunks:
        out+=ooz.decompress(d[p:p+c],u); p+=c
    return out
def parse(d):
    assert d[:4]==b'NRGS'
    cnt=u32(d,0x1c); base=0x20+cnt*16
    ents=[struct.unpack_from('<IIII',d,0x20+i*16) for i in range(cnt)]
    # last entry = string table (raw)
    eh,_,es,eo=ents[-1]
    names=d[base+eo:base+eo+es].split(b'\0')[:cnt]
    out=[]
    for (h,_,sz,off),nm in zip(ents,names):
        o=base+off
        if d[o:o+4]==b'NRGS':
            ver=u32(d,o+8)
            data=ue_decompress(d,o+32) if ver==2 else d[o+32:o+32+u32(d,o+12)]
        else:
            data=d[o:o+sz]; ver=0
        out.append((nm.decode(),h,ver,data))
    return out
if __name__=='__main__':
    d=open(sys.argv[1],'rb').read(); od=sys.argv[2]; os.makedirs(od,exist_ok=True)
    for nm,h,ver,data in parse(d):
        print(f'{h:08x} v{ver} {len(data):>9} {nm}')
        open(os.path.join(od,nm.replace('/','__').replace(':','_')+'.bin'),'wb').write(data)
