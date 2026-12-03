import sys,re,struct,collections; sys.path.insert(0,'/home/claude/tools')
from sect import *
ONE=struct.pack('<d',1.0)
def names_of(b):
    o=b.find(b'/Game/BASE/Animals'); p=o-4
    cnt=struct.unpack_from('<i',b,p-4)[0]; names=[]
    for i in range(cnt*2):
        n=struct.unpack_from('<i',b,p)[0]; names.append(b[p+4:p+3+n].decode()); p+=4+n
    pairs=[names[2*i+1] for i in range(cnt)]
    return o-8,pairs
def records(b):
    tbl,pairs=names_of(b)
    out=[]
    for m in re.finditer(re.escape(ONE*0)+re.escape(b'\x00\x00\x00\x00\x00\x00\xf0\x3f'*1),b):
        pass
    i=0
    pat=re.compile(re.escape(b'\x00\x00\x00\x00\x00\x00\xf0\x3f')*3,re.S)
    for m in pat.finditer(b):
        p=m.start()-81
        if p<0: continue
        A,F,B,C,H,cfg,sub,flag=struct.unpack_from('<ifiiIHHB',b,p)
        if cfg<len(pairs) and sub<len(pairs) and 'AnimalConfig' in pairs[cfg] and 'Subspecies' in pairs[sub]:
            q=struct.unpack_from('<4d',b,p+25); loc=struct.unpack_from('<3d',b,p+57)
            out.append(dict(off=p,A=A,F=F,B=B,C=C,H=H,cfg=pairs[cfg][16:],flag=flag,loc=loc))
    return pairs,out
if __name__=='__main__':
    d,t=table(sys.argv[1]); b=t[0xcb8501e0][1]
    pairs,recs=records(b)
    print(len(recs),'records', hex(recs[0]['off']), hex(recs[-1]['off']))
    gaps=collections.Counter(recs[i+1]['off']-recs[i]['off'] for i in range(len(recs)-1)); print(gaps.most_common(8))
    c=collections.Counter(r['cfg'] for r in recs)
    for k,v in sorted(c.items()): print(f'{v:5} {k}')
    for r in recs[:12]: print(r)
    print('C values',collections.Counter(r['C'] for r in recs).most_common(5),'B',collections.Counter(r['B'] for r in recs).most_common(10),'flag',collections.Counter(r['flag'] for r in recs))
