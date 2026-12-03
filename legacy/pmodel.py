import sys,struct,re,collections; sys.path.insert(0,'/home/claude/tools')
from sect import table, dump
from pop2 import parse_pop
from herds import parse_herds
FP=re.compile(re.escape(b'\x01\x01\x09\x00\x00\x00\x01\x04\x00\x00\x00')+b'(....)',re.S)
def model(b):
    co,n,recs,end=parse_pop(b); ids=[r['id'] for r in recs]
    herds=parse_herds(b,co,set(ids))
    # health
    p=end+4; H=[]
    for i,idv in enumerate(ids):
        assert struct.unpack_from('<I',b,p)[0]==idv
        sz=struct.unpack_from('<I',b,p+4)[0]; q=p+8+sz
        nxt=struct.pack('<I',ids[i+1]) if i+1<n else struct.pack('<I',n)+struct.pack('<I',ids[0])
        k=b.find(nxt,q); H.append((p,q,k)); p=k
    a3=p; assert struct.unpack_from('<I',b,a3)[0]==n
    p=a3+4; A3=[]
    for i,idv in enumerate(ids):
        assert struct.unpack_from('<I',b,p)[0]==idv,(i,hex(p))
        if i+1<n: k=b.find(struct.pack('<I',ids[i+1]),p+4)
        else:
            # last entry: assume same len as typical 40 unless trailing list doesn't parse
            k=p+40
        A3.append((p,k)); p=k
    return dict(co=co,n=n,ids=ids,recs=recs,end=end,herds=herds,H=H,a3=a3,A3=A3,tail=p)
