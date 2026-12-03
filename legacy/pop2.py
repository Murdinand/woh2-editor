import sys,struct,re,collections; sys.path.insert(0,'/home/claude/tools')
from sect import *
from pop import names_of
REC=105
def parse_pop(b):
    _,pairs=names_of(b)
    # locate array: find u32 count N followed by N*105 records whose stats look sane
    one=b'\x00\x00\x00\x00\x00\x00\xf0\x3f'*3
    for m in re.finditer(re.escape(one),b):
        s=m.start()-56
        if s<4: continue
        n=struct.unpack_from('<I',b,s-4)[0]
        if not (0<n<200000) or s+n*REC>len(b): continue
        ok=all(struct.unpack_from('<i',b,s+i*REC+92)[0]==1 and struct.unpack_from('<H',b,s+i*REC+100)[0]<len(pairs) for i in range(min(n,50)))
        if ok: break
    recs=[]
    for i in range(n):
        o=s+i*REC
        q=struct.unpack_from('<4d',b,o); loc=struct.unpack_from('<3d',b,o+32); sc=struct.unpack_from('<3d',b,o+56)
        A,F,B,C,H,cfg,sub,flag=struct.unpack_from('<ifiiIHHB',b,o+80)
        recs.append(dict(i=i,off=o,id=A,F=F,B=B,C=C,H=H,cfg=pairs[cfg][16:],sub=sub,flag=flag,loc=loc,scale=sc))
    return s-4,n,recs,s+n*REC
if __name__=='__main__':
    d,t=table(sys.argv[1]); b=t[0xcb8501e0][1]
    cntoff,n,recs,end=parse_pop(b)
    print('count',n,'at',hex(cntoff),'end',hex(end), 'next u32',struct.unpack_from('<I',b,end)[0])
    print(collections.Counter(r['flag'] for r in recs), collections.Counter(r['C'] for r in recs))
    ids=[r['id'] for r in recs]; print('unique ids',len(set(ids)))
    # health array
    p=end+4; pos=[]
    for r in recs:
        k=b.find(struct.pack('<I',r['id']),p)
        pos.append(k); p=k+4
    lens=collections.Counter(pos[i+1]-pos[i] for i in range(len(pos)-1))
    print('health entry lens',lens.most_common(10))
    print('health array end ~',hex(pos[-1]))
    for r in recs[:5]: print(r['id'],r['cfg'],round(r['F'],3),r['B'],r['flag'])
