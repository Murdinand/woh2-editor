"""Way of the Hunter 2 save editor (SaveData.nrgs).
Heals wounded animals and adds Woods Bison to existing herds on Map01 (New Laurentia).
Usage: python3 woh2edit.py IN.nrgs OUT.nrgs
"""
import sys, struct, zlib, random, math, collections
sys.path.insert(0, '/home/claude/tools')
import ooz
from nrgs import ue_decompress
from pmodel import model

POP = 0xcb8501e0      # population section inside a world chunk
NEXTID = 0xbde5d9da   # next animal id counter section
MAP_CHUNK = 'Game_0/World_0/Map01'
REC = 105
rng = random.Random(20261203)

u32 = lambda d, o: struct.unpack_from('<I', d, o)[0]
align8 = lambda x: (x + 7) & ~7

# ---------- container (top level) ----------
def read_top(d):
    cnt = u32(d, 0x1c); base = 0x20 + cnt * 16
    ents = [struct.unpack_from('<IIII', d, 0x20 + i * 16) for i in range(cnt)]
    eh, _, es, eo = ents[-1]
    names = [n.decode() for n in d[base + eo:base + eo + es].split(b'\0')[:cnt]]
    chunks = [d[base + o:base + o + s] for (_, _, s, o) in ents]
    return ents, names, chunks

def write_top(orig, ents, chunks):
    cnt = len(ents); base = 0x20 + cnt * 16
    body = bytearray(); table = bytearray()
    for (h, z, _, _), c in zip(ents, chunks):
        off = len(body)
        table += struct.pack('<IIII', h, z, len(c), off)
        body += c
        body += b'\0' * (align8(len(body)) - len(body))
    # trim alignment padding after last chunk
    last = ents[-1]; body = body[:len(body) - (align8(len(chunks[-1])) - len(chunks[-1]))]
    hdr = bytearray(orig[:0x20])
    out = hdr + table + body
    size = len(out) - 24
    struct.pack_into('<I', out, 12, size)
    struct.pack_into('<I', out, 4, zlib.crc32(out[8:24 + size]))
    out += b'\0' * ((-len(out)) % 4096)
    return bytes(out)

# ---------- one NRGS chunk with UE/Oodle compressed payload ----------
def chunk_unpack(c):
    assert c[:4] == b'NRGS' and u32(c, 8) == 2
    return ue_decompress(c, 32)

def oodle_stored(data):
    # Kraken stream made of uncompressed blocks (<=256KB each); header 0xCC 0x06
    assert len(data) <= 0x40000
    return b'\xcc\x06' + data

def chunk_pack(orig_chunk, data, blk=0x20000):
    parts = [data[i:i + blk] for i in range(0, len(data), blk)]
    comp = [oodle_stored(p) for p in parts]
    ue = struct.pack('<IIqBqq', 0x9E2A83C1, 0x22222222, blk, 2, sum(map(len, comp)), len(data))
    for c, p in zip(comp, parts): ue += struct.pack('<qq', len(c), len(p))
    ue += b''.join(comp)
    payload = struct.pack('<II', zlib.crc32(data), len(data)) + ue
    hdr = bytearray(orig_chunk[:24])
    struct.pack_into('<I', hdr, 12, len(payload))
    c = bytes(hdr) + payload
    c = c[:4] + struct.pack('<I', zlib.crc32(c[8:])) + c[8:]
    return c

# ---------- world chunk section table ----------
def read_sections(w):
    n = u32(w, 4); base = 8 + n * 16
    ents = [struct.unpack_from('<IIII', w, 8 + i * 16) for i in range(n)]
    return [(h, v, w[base + o:base + o + s]) for h, v, s, o in ents], w[:4]

def write_sections(secs, magic):
    n = len(secs); base = 8 + n * 16
    table = bytearray(); body = bytearray()
    for h, v, s in secs:
        body += b'\0' * (align8(len(body)) - len(body))
        table += struct.pack('<IIII', h, v, len(s), len(body))
        body += s
    return magic + struct.pack('<I', n) + bytes(table) + bytes(body)

# ---------- population edits ----------
HEALTHY_TAIL = b'\0' * 28

def edit_population(b, next_id, report):
    M = model(b)
    recs, H, A3, herds = M['recs'], M['H'], M['A3'], M['herds']
    byid = {r['id']: r for r in recs}
    idx = {r['id']: i for i, r in enumerate(recs)}
    rec_bytes = [b[r['off']:r['off'] + REC] for r in recs]
    health = []
    healed = 0
    for (p, q, k) in H:
        blk = b[p:q]; tail = b[q:k]
        if tail[4:] != b'\0' * 24:          # bytes 0-3: per-animal state, keep
            tail = tail[:4] + b'\0' * 24; healed += 1
        # restore any body-part value below 1.0
        blk = bytearray(blk)
        pat = b'\x01\x01\x09\x00\x00\x00\x01\x04\x00\x00\x00'
        j = blk.find(pat)
        while j != -1:
            v = struct.unpack_from('<f', blk, j + len(pat))[0]
            if v < 1.0: struct.pack_into('<f', blk, j + len(pat), 1.0); healed += 0
            j = blk.find(pat, j + 1)
        health.append(bytes(blk) + tail)
    a3 = [b[a:e] for a, e in A3]
    std_a3 = b'\0' * 14 + struct.pack('<I', 4) + b'\0' * 18   # most common 36-byte body
    report['healed'] = healed

    bison = [r for r in recs if 'BisonBisonAthabascae' in r['cfg']]
    tmpl = {
        ('F', 1): [r for r in bison if r['cfg'].endswith('_F') and r['flag'] == 1],
        ('M', 1): [r for r in bison if r['cfg'].endswith('_M') and r['flag'] == 1],
        ('F', 0): [r for r in bison if r['cfg'].endswith('_F') and r['flag'] == 0],
        ('M', 0): [r for r in bison if r['cfg'].endswith('_M') and r['flag'] == 0],
    }
    new_members = {}   # herd off -> list of new ids (in insert order)
    added = collections.Counter()
    for h in herds:
        ms = [byid[x] for x in h['members']]
        if not all('BisonBisonAthabascae' in r['cfg'] for r in ms): continue
        has_f = any(r['cfg'].endswith('_F') for r in ms)
        plan = [('F', 1)] * 5 + [('M', 1)] + [('F', 0), ('M', 0)] if has_f else [('M', 1)] * 2
        new = []
        for sex, adult in plan:
            local = [r for r in ms if r['cfg'].endswith('_' + sex) and r['flag'] == adult]
            t = rng.choice(local or tmpl[(sex, adult)])
            # position: near a random adult herd member (fallback template)
            anchor = rng.choice([r for r in ms if r['flag'] == 1] or ms)
            rb = bytearray(rec_bytes[idx[t['id']]])
            ax, ay, az = struct.unpack_from('<3d', rec_bytes[idx[anchor['id']]], 32)
            ang = rng.uniform(0, 2 * math.pi); dist = rng.uniform(250, 900)   # 2.5-9 m
            struct.pack_into('<3d', rb, 32, ax + dist * math.cos(ang), ay + dist * math.sin(ang), az)
            # stats: id, F(quality?), age, C, seed
            F = min(0.95, max(0.05, t['F'] + rng.uniform(-0.08, 0.08)))
            age = t['B'] if adult == 0 else max(3, t['B'] + rng.randint(-2, 2))
            struct.pack_into('<ifiiI', rb, 80, next_id, F, age, 1, rng.getrandbits(32))
            src = idx[t['id']]
            rec_bytes.append(bytes(rb))
            hb = bytearray(health[src]); struct.pack_into('<I', hb, 0, next_id)
            health.append(bytes(hb))
            a3.append(struct.pack('<I', next_id) + std_a3)
            new.append((next_id, adult, age))
            added[(sex, adult)] += 1
            next_id += 1
        new_members[h['off']] = new
    report['added'] = dict(added); report['herds_touched'] = len(new_members)

    # ---- rebuild section bytes ----
    out = bytearray()
    cur = 0
    for h in herds:
        if h['off'] not in new_members: continue
        N = len(h['members']); lst = list(h['members'])
        ages = {x: byid[x]['B'] for x in lst}
        for nid, adult, age in new_members[h['off']]:
            if adult:
                # insert among adults by age (after leader), before juveniles
                pos = 1
                while pos < len(lst) and (byid.get(lst[pos]) or {'flag': 1})['flag'] == 1 and ages.get(lst[pos], 0) <= age: pos += 1
                lst.insert(pos, nid)
            else:
                lst.append(nid)
            byid[nid] = {'flag': adult}; ages[nid] = age
        out += b[cur:h['off']]
        out += struct.pack('<I', len(lst)) + struct.pack(f'<{len(lst)}I', *lst)
        cur = h['off'] + 4 + 4 * N
    out += b[cur:M['co']]
    total = len(rec_bytes)
    out += struct.pack('<I', total) + b''.join(rec_bytes)
    out += struct.pack('<I', total) + b''.join(health)
    out += struct.pack('<I', total) + b''.join(a3)
    out += b[M['tail']:]
    report['animals_before'] = len(recs); report['animals_after'] = total
    return bytes(out), next_id

def main(inp, outp):
    d = open(inp, 'rb').read()
    ents, names, chunks = read_top(d)
    i = names.index(MAP_CHUNK)
    world = chunk_unpack(chunks[i])
    secs, magic = read_sections(world)
    sd = {h: k for k, (h, v, s) in enumerate(secs)}
    nid_sec = secs[sd[NEXTID]][2]
    next_id = u32(nid_sec, 0)
    report = {'next_id_before': next_id}
    newpop, next_id = edit_population(secs[sd[POP]][2], next_id, report)
    h, v, _ = secs[sd[POP]]; secs[sd[POP]] = (h, v, newpop)
    h, v, s = secs[sd[NEXTID]]; secs[sd[NEXTID]] = (h, v, struct.pack('<I', next_id) + s[4:])
    report['next_id_after'] = next_id
    neww = write_sections(secs, magic)
    chunks[i] = chunk_pack(chunks[i], neww)
    out = write_top(d, ents, chunks)
    open(outp, 'wb').write(out)
    return report

if __name__ == '__main__':
    print(main(sys.argv[1], sys.argv[2]))
