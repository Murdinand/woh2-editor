# WoH2 save format (SaveData.nrgs) — what is known

All integers little-endian. Positions are Unreal units (cm), doubles. Verified on 5 real saves
(see `tests/conftest.py`, fixtures live outside git in `$WOH2_FIXTURES`).

Reference implementation from the discovery session: `legacy/` (nrgs.py, pmodel.py, woh2edit.py).
It works but is heuristic in places; the package must be cleaner and fully tested.

## 1. File (top level)

```
0x00 'NRGS'
0x04 u32 crc       = zlib.crc32(file[8 : 24 + size])
0x08 u32 version   = 1
0x0C u32 size      = bytes after offset 24 that belong to the body
0x10 8 bytes       zero
0x18 u32 tag       = 0x3619636b ("kc.6" — same tag starts every section table)
0x1C u32 count     = number of chunks (13 so far)
0x20 count * 16    table entries: u32 name_hash, u32 zero, u32 size, u32 offset
       offset is relative to base = 0x20 + count*16
       chunk i placed at align8(end of previous chunk); last chunk is NOT padded
file is zero-padded to a multiple of 4096 after 24+size
```
The LAST entry is the string table (raw, not NRGS-wrapped): NUL-separated chunk names in table
order, e.g. `Profile, LastReadGameSlot, Game_0/MetaData, Game_0/GameData, ..., Game_0/World_0/Map01,
..., SaveFile::StringTable`. Name hashes are opaque (not crc32/fnv) — copy them, never compute.

## 2. Chunk (NRGS-wrapped entry)

```
0x00 'NRGS'
0x04 u32 crc       = zlib.crc32(chunk[8:])          (chunk = exactly the table entry's bytes)
0x08 u32 kind      = 2 compressed, 1 raw/uncompressed payload
0x0C u32 size      = len(chunk) - 24
0x10 8 bytes       zero (copy from original)
0x18 payload (size bytes)
```
kind 1: payload is the raw data (e.g. LastReadGameSlot, 8 bytes).
kind 2: payload = u32 crc32(uncompressed) + u32 uncompressed_len + UE compressed archive:
```
u32 0x9E2A83C1, u32 0x22222222, i64 block_size (0x20000), u8 compressor (2 = Oodle),
i64 total_compressed, i64 total_uncompressed,
then per block: i64 compressed, i64 uncompressed   (until sum(uncompressed) == total)
then the blocks' bytes back to back. Each block is an Oodle Kraken stream.
```
Writing: we do not need a compressor. A Kraken stream may consist of "stored" blocks:
header bytes `0xCC 0x06` followed by up to 0x40000 raw bytes. With block_size 0x20000 each UE
block = b'\xCC\x06' + raw. The game accepted this (tested 2026-12-03) and recompresses on its next save.

## 3. World chunk (Game_0/World_0/MapNN, Hub, MainMenu01) — section table

```
u32 tag 0x3619636b, u32 count, count * (u32 hash, u32 version, u32 size, u32 offset)
offsets relative to base = 8 + count*16; sections placed at align8; no trailing padding
```
Known sections: `0xcb8501e0` population (version 12), `0xbde5d9da` next-animal-id (8 bytes:
u32 next_id, u32 1), `0xa8c98c16` live per-animal traits (game regenerates), `0x197e791f` kill log.
Animal IDs are per map. next_id must always exceed every ID in use.

## 4. Population section 0xcb8501e0 (layout in order)

1. `u32 group_count`, then group records. Each record: FTransform (10 doubles: quat xyzw,
   location xyz, scale xyz) followed by `u32 N`, `N * u32 member_id`, `u32 leader (== members[0]
   when N>0)`, `u32 extra`, then an opaque variable-length body (GUIDs, timestamps, behaviour
   state). The body grammar is NOT decoded. Today's parser finds herds by scanning for the
   scale triple (1.0,1.0,1.0) followed by a member list whose IDs are all valid animal IDs;
   everything between is opaque and must be preserved byte for byte. Empty groups (N=0) exist.
   No field in a herd record depends on N except the list itself (checked).
2. `u32 n`, then n animal records of 105 bytes:
   `10 doubles transform (80) | i32 id | f32 q (unknown 0..1) | i32 age | i32 c (=1) | u32 seed
   (unknown, random-looking) | u16 config_idx | u16 subspecies_idx | u8 flag`
   flag: 1 adult, 0 juvenile, rare 3/4 (unknown). config/subspecies index into the asset table (6).
3. `u32 n`, then n health entries, SAME ORDER as animals:
   `u32 id | u32 s | s bytes block | tail`. Inside the block: `+0 u32 1, +4 u8 1, +5 u8 1,
   +6 u32 s-10, +10 u8 1, +11 u32 s-15, ...` then body-part items, each
   `01 01 09 00 00 00 01 04 00 00 00 <f32 value>` (1.0 = intact).
   tail: healthy = u32 state + 24 zero bytes (28). Wounded tails are longer (46 seen) and hold
   wound records. Heal = keep tail[0:4], replace rest with 24 zeros, set every part value to 1.0.
   Tail grammar beyond that is unknown; parse by locating the next entry (validate next id AND
   its size fields) rather than by scanning for the id alone (ids can appear inside data).
4. `u32 n`, then n per-animal state entries, SAME ORDER: `u32 id | 36 bytes` usually
   (= 14 zero, u32 4, 18 zero); some are 54 bytes after the id. Same caution about locating.
5. Opaque tail: a small list `u32 k, k * (u32 id, u32 ?, u32 ?)` of recently removed animals,
   then the asset name table, then an FName table. Preserve as bytes.
6. Asset name table (inside 5): `u32 pairs`, then pairs*2 length-prefixed strings
   (`i32 len incl NUL, bytes`): path, short name. Pair index = config_idx / subspecies_idx.
   Short names look like `DA_AnimalConfig_BisonBisonAthabascae_F`,
   `DA_AnimalSubspecies_BisonBisonAthabascae`, `DA_GroupConfig_...`.

## 5. Proven edits (2026-12-03)
- Heal (above). Add animals: clone a same-species/sex record, new id from next_id, append to
  animals/health/state arrays, append id to the herd member list, bump next_id. Game kept them.
- After the edit the game's own re-save kept everything; it later split newborns into new groups.

## 6. Findings from M0 (packets A/B)
- Group region: first group at offset 4; group count == number of (1,1,1) scale triples in the
  region. Record = transform(80) | u32 N | N ids | u32 leader | u32 extra | opaque body.
  Empty groups have N=0, leader=0. Map01 s1: 691 groups, 659 with members; Hub: 98, all populated.
- Herds are only editable when every member id is a live animal (others stay opaque).
- Flag 3 seen once (an old CervusCanadensisNelsoni bull); flag 4 never seen.
- State entries are 4 + 36 + 18k bytes (k = extra items, 15 seen); u32 4 at id+14 in every entry.
  Extended items contain a float and `03 ff ff ff ff`.
- Health tails seen: 28 (healthy) and 46 (one wound record).
- Asset table: ~16 DA_GroupConfig pairs first, then AnimalConfig/Subspecies pairs; it can
  change size between saves (Map01 62 pairs, 61 in s5) so never cache indices across saves.
- Species name comes from the subspecies asset (DA_AnimalSubspecies_X), not the config name.
- The removed-animals list is not updated by our edits (no problem seen so far).

## 7. Player and fitness (2026-12-03, from saves s4/s5/s6)
- Player pawn: world-chunk section `0xa1900fef` (version 1, 95 bytes):
  `u32 1 | u8 1 | u8 1 | u32 0x55 | u8 1 | u32 0x50 | FTransform (10 doubles at offset 15:
  quat xyzw, location xyz, scale xyz)`. Rotation is yaw-only (standing character):
  yaw = 2*atan2(qz, qw); yaw 0 = +X (east on our maps), positive = toward +Y (south).
  Moved between every save: s4 (2999 m, 3906 m), s5 (2930, 2256), s6 (1906, 2955).
- `0x60be78f0` (98 bytes in s4, 15 bytes = empty in s6): location + rotator (pitch/yaw/roll
  doubles), 3.5 m from the player in s4. Probably the vehicle; unconfirmed.
- Animal `quality` (f32 after the id): range 0.10–1.00 (mean 0.54), FIXED per animal (0 of 2715
  survivors changed between s2 and s6), weakly related to age (r = -0.12). Working name:
  **fitness** (user observation: fitness is a 0.01–1.00 decimal). Unconfirmed until an in-game
  analysis value is matched to a save value.
