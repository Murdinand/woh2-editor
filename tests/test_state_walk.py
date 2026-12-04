"""The state-array walk on made-up bytes.  No real saves needed."""
import struct

from woh2save.population import _walk_state


def entry(animal_id: int, length: int) -> bytearray:
    e = bytearray(length)
    struct.pack_into("<I", e, 0, animal_id)
    struct.pack_into("<I", e, 18, 4)          # present in every real entry
    return e


def test_very_long_entry_and_an_id_look_alike_inside_data():
    ids = [7, 1024, 9]
    # With these bytes, offset 17 of the first entry reads as u32 1024, the next animal's id.
    entries = [entry(7, 40), entry(1024, 40), entry(9, 40 + 18 * 15)]
    entries[0][18] = 4
    assert struct.unpack_from("<I", entries[0], 17)[0] == 1024
    body = b"".join(entries)
    tail = struct.pack("<I", 0)               # empty removed-animal list
    offsets = _walk_state(body + tail, 0, ids, len(body) + len(tail))
    assert offsets == [0, 40, 80, len(body)]
