"""End to end through the real package: container -> world -> population -> back."""
import pytest

from woh2save.container import SaveFile
from woh2save.population import Population
from woh2save.world import POPULATION, WorldChunk


def _worlds(sf):
    for name in sf.names():
        if "/World_0/" in name:
            w = WorldChunk.parse(sf.read(name))
            try:
                w.get(POPULATION)
            except KeyError:
                continue
            yield name, w


def test_full_stack_roundtrip(save_bytes):
    sf = SaveFile.load(save_bytes)
    seen = 0
    for name, w in _worlds(sf):
        pop_bytes = w.get(POPULATION).data
        assert Population.parse(pop_bytes).to_bytes() == pop_bytes, name
        seen += 1
    assert seen >= 3


def test_full_stack_heal_and_add_writes_valid_save(save_bytes):
    sf = SaveFile.load(save_bytes)
    name = "Game_0/World_0/Map01"
    w = WorldChunk.parse(sf.read(name))
    pop = Population.parse(w.get(POPULATION).data)
    pop.health = [h.healed() for h in pop.health]
    herd = max(pop.herds, key=lambda h: len(h.members))
    src = pop.animals[[a.id for a in pop.animals].index(herd.members[-1])]
    i = pop.animals.index(src)
    new_id = w.next_animal_id
    import dataclasses
    pop.animals.append(dataclasses.replace(src, id=new_id))
    pop.health.append(pop.health[i].with_id(new_id))
    pop.state.append(dataclasses.replace(pop.state[i], animal_id=new_id))
    herd.members.append(new_id)
    w.set(POPULATION, pop.to_bytes())
    w.next_animal_id = new_id + 1
    sf.write(name, w.to_bytes())
    out = sf.to_bytes()
    re = SaveFile.load(out)
    assert re.verify() == []
    w2 = WorldChunk.parse(re.read(name))
    p2 = Population.parse(w2.get(POPULATION).data)
    assert w2.next_animal_id == new_id + 1
    assert p2.herd_of(new_id) is not None
    assert not any(h.wounded for h in p2.health)
