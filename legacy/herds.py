import sys,struct,collections,re; sys.path.insert(0,'/home/claude/tools')
from sect import *
from pop2 import parse_pop
ONE3=re.compile(re.escape(b'\x00\x00\x00\x00\x00\x00\xf0\x3f'*3))
def parse_herds(b,co,ids):
    herds=[]
    for m in ONE3.finditer(b,0,co):
        p=m.end(); N=struct.unpack_from('<I',b,p)[0]
        if not 0<N<200: continue
        mem=list(struct.unpack_from(f'<{N}I',b,p+4))
        if all(x in ids for x in mem):
            lead=struct.unpack_from('<2I',b,p+4+4*N)
            loc=struct.unpack_from('<3d',b,m.start()-24)
            herds.append(dict(off=p,members=mem,extra=lead,loc=loc))
    return herds
if __name__=='__main__':
    d,t=table(sys.argv[1]); b=t[0xcb8501e0][1]
    co,n,recs,end=parse_pop(b); byid={r['id']:r for r in recs}
    herds=parse_herds(b,co,set(byid))
    print('herds',len(herds))
    inh=collections.Counter(); 
    for h in herds:
        for x in h['members']: inh[x]+=1
    print('animals in herds',len(inh),'multi',sum(1 for v in inh.values() if v>1))
    print('flag of herd members',collections.Counter(byid[x]['flag'] for x in inh))
    print('flag of non-members',collections.Counter(r['flag'] for r in recs if r['id'] not in inh))
    print('herd size dist',collections.Counter(len(h['members']) for h in herds).most_common(12))
    for h in herds[:8]:
        print(h['extra'],[ (byid[x]['cfg'][:14],byid[x]['B'],byid[x]['flag']) for x in h['members']])
    # extra ids
    print('extra[1] in ids?',collections.Counter(h['extra'][1] in byid for h in herds), 'extra0==first?',collections.Counter(h['extra'][0]==h['members'][0] for h in herds))
