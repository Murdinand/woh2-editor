// Stateful in-browser mock of the M2 EditorApi (mock mode only: index.html?mock=1).
// Mirrors the return shapes of docs/CONTRACTS.md; the Python side is the source of truth.
// Flags (query string): readonly=1, notnewest=1, gamerunning=1 (save fails), stale=1 is not needed
// (a stale rev is reproduced by tests calling the API with an old rev).

const HANDLED = new Set([
  'open_save', 'get_map', 'get_herd', 'get_state', 'heal', 'quick_add', 'add_animals', 'remove_animals',
  'set_leader', 'move_herd', 'undo', 'redo', 'discard_all', 'save', 'list_backups', 'restore_backup',
  'preview_grow', 'grow_species', 'get_player', 'set_stats', 'set_herd_fitness',
]);
const clone = (o) => structuredClone(o);
const SAVE_PATH = 'C:/Users/Mock/AppData/Local/WOTH2/Saved/SaveGames/Account_0/SaveData.nrgs';
const PLAYER = { x_m: 1906.0, y_m: 2955.0, z_m: 120.5, yaw_deg: -18.0 };
const BACKUP_DIR = 'C:/Users/Mock/.woh2-editor/backups/Account_0/';

export function createMockApi(loadJson, flags = new URLSearchParams()) {
  let rev = 0;
  let nextChangeId = 1;
  let nextAnimalId = 900100;
  let nextBackup = 3;
  let ready = null;
  let cur = null;       // { map, herds: {index: herd detail} }
  let saved = null;     // snapshot at open / last save
  let applied = [];     // batches {id,label,chunk,counts,before,after}
  let redoStack = [];
  let backups = [
    { id: 'b2', path: `${BACKUP_DIR}20261201-214500_before-bison-edit.nrgs`, created: '2026-12-01 21:45:00', size: 12582912, label: 'before-bison-edit' },
    { id: 'b1', path: `${BACKUP_DIR}20261128-190210.nrgs`, created: '2026-11-28 19:02:10', size: 12451840, label: '' },
  ];
  const rnd = (a, b) => a + Math.random() * (b - a);

  async function init() {
    if (!ready) {
      ready = (async () => {
        const map = await loadJson('get_map');
        const herds = {};
        for (const hd of map.herds) {
          herds[hd.index] = await loadJson(`get_herd_${hd.index}`);
          for (const m of herds[hd.index].members) if (m.fitness == null) m.fitness = m.quality;
        }
        for (const hd of map.herds) {
          const ms = herds[hd.index].members;
          hd.mean_fitness = herds[hd.index].mean_fitness = ms.reduce((t, m) => t + m.fitness, 0) / ms.length;
        }
        cur = { map, herds };
        saved = clone(cur);
      })();
    }
    return ready;
  }

  const chunkOf = () => cur.map.chunk;
  const readOnly = () => flags.has('readonly');

  // ---- derived data ---------------------------------------------------
  function herdType(members) {
    if (members.length === 1) return 'single';
    return members.every((m) => m.sex === 'M') ? 'bachelor' : 'mixed';
  }
  // renumber (a fresh parse in the real app), recompute map summaries
  function canonicalise() {
    const old = Object.values(cur.herds).sort((a, b) => a.index - b.index);
    const herds = {};
    old.forEach((d, i) => { d.index = i; herds[i] = d; });
    cur.herds = herds;
    const names = new Map(cur.map.species.map((s) => [s.key, s.name]));
    const mapHerds = [];
    const sp = new Map();
    for (const d of old) {
      const ms = d.members;
      const juv = ms.filter((m) => m.juvenile).length;
      const F = ms.filter((m) => !m.juvenile && m.sex === 'F').length;
      const M = ms.filter((m) => !m.juvenile && m.sex === 'M').length;
      d.type = herdType(ms);
      d.mean_fitness = ms.reduce((a, m) => a + m.fitness, 0) / ms.length;
      d.leader = ms[0].id;
      ms.forEach((m, i) => { m.leader = i === 0; });
      const prev = cur.map.herds.find((x) => x.x_m === d.x_m && x.y_m === d.y_m && x.species === d.species);
      const img = prev ? prev.img : null;
      mapHerds.push({ index: d.index, species: d.species, name: d.name, size: ms.length, F, M, juvenile: juv,
        type: d.type, mean_fitness: d.mean_fitness, x_m: d.x_m, y_m: d.y_m, img });
      const t = sp.get(d.species) || { key: d.species, name: names.get(d.species) || d.name, F: 0, M: 0, juvenile: 0, total: 0, herds: 0 };
      t.F += F; t.M += M; t.juvenile += juv; t.total += ms.length; t.herds += 1;
      sp.set(d.species, t);
    }
    // keep the species order of the original list (species with no animals left drop out, like a re-parse)
    cur.map.herds = mapHerds;
    cur.map.species = [...sp.values()];
  }
  const speciesName = (key) => cur.map.species.find((s) => s.key === key)?.name || key;

  // ---- batches ---------------------------------------------------------
  function checkRev(r) {
    if (r !== rev) throw new Error('The map changed in the meantime (stale revision) - refresh and try again.');
  }
  function commit(label, counts, herdIndexAfter, mutate) {
    const before = clone(cur);
    mutate();
    canonicalise();
    const batch = { id: nextChangeId++, label, chunk: chunkOf(), counts: { added: 0, removed: 0, healed: 0, moved: 0, ...counts },
      before, after: clone(cur), undone: false };
    applied.push(batch);
    redoStack = [];
    rev += 1;
    return result(batch, typeof herdIndexAfter === 'function' ? herdIndexAfter() : herdIndexAfter);
  }
  const publicChange = (b) => ({ id: b.id, label: b.label, chunk: b.chunk, counts: b.counts, undone: b.undone });
  function result(change, herdIndex) {
    const out = { rev, map: clone(cur.map), change: change ? publicChange(change) : null };
    if (herdIndex != null && cur.herds[herdIndex]) out.herd = clone(cur.herds[herdIndex]);
    return out;
  }
  const allChanges = () => [...applied, ...redoStack.slice().reverse()].map((b) => ({ ...publicChange(b), undone: redoStack.includes(b) }));

  function need(herdIdx) {
    const d = cur.herds[herdIdx];
    if (!d) throw new Error(`There is no herd #${herdIdx} on this map.`);
    return d;
  }

  function makeAnimal(d, spec) {
    const adult = spec.adult !== false;
    const same = d.members.filter((m) => m.sex === spec.sex && m.juvenile === !adult);
    let tpl = spec.template_id != null ? d.members.find((m) => m.id === spec.template_id) : same[0];
    if (spec.template_id != null && !tpl) throw new Error(`Template animal ${spec.template_id} is not in this herd.`);
    if (!tpl) tpl = d.members.find((m) => m.juvenile === !adult) || d.members[0];
    let age = spec.age;
    if (age == null) age = adult ? Math.max(3, tpl.age + Math.round(rnd(-2, 2))) : tpl.age;
    const ang = rnd(0, Math.PI * 2);
    const dist = rnd(2.5, 9);
    const q = Math.min(0.95, Math.max(0.05, tpl.quality + rnd(-0.08, 0.08)));
    return { id: nextAnimalId++, sex: spec.sex, juvenile: !adult, flag: adult ? 1 : 0, age, quality: Math.round(q * 100) / 100, fitness: Math.round(q * 100) / 100,
      seed: Math.floor(rnd(0, 2 ** 31)), wounded: false, min_health: 1.0,
      x_m: spec.x_m ?? Math.round((d.x_m + Math.cos(ang) * dist) * 10) / 10,
      y_m: spec.y_m ?? Math.round((d.y_m + Math.sin(ang) * dist) * 10) / 10,
      z_m: spec.z_m ?? tpl.z_m, leader: false };
  }
  function insertAnimal(d, a) {
    if (a.juvenile) { d.members.push(a); return; }
    let i = 1;
    while (i < d.members.length && !d.members[i].juvenile && d.members[i].age >= a.age) i++;
    d.members.splice(i, 0, a);
  }

  function addSpecs(chunk, r, herdIdx, specs) {
    checkRev(r);
    if (!specs.length) throw new Error('Nothing to add: choose at least one animal.');
    if (specs.length > 200) throw new Error('Add at most 200 animals at a time.');
    const d = need(herdIdx);
    for (const s of specs) {
      if (s.sex !== 'F' && s.sex !== 'M') throw new Error(`Sex must be F or M, not "${s.sex}".`);
    }
    const label = `+${specs.length} ${d.name} to herd #${herdIdx}`;
    return commit(label, { added: specs.length }, herdIdx, () => {
      for (const s of specs) insertAnimal(d, makeAnimal(d, s));
    });
  }

  // ---- public API --------------------------------------------------------
  const api = {
    async open_save() {
      await init();
      cur = clone(saved);
      applied = []; redoStack = []; rev = 0;
      const m = cur.map;
      return { path: SAVE_PATH, maps: [{ chunk: m.chunk, display_name: m.display_name,
        animals: m.species.reduce((a, s) => a + s.total, 0), herds: m.herds.length, calibrated: true }] };
    },
    async get_map(chunk) { await init(); void chunk; return clone(cur.map); },
    async get_herd(chunk, index) { await init(); void chunk; return clone(need(index)); },
    async get_player(chunk) {
      await init(); void chunk;
      const cp = cur.map.calibration;
      const img = cp ? [Math.round((PLAYER.x_m * 100 / cp.cm_per_px + cp.origin_px[0]) * 10) / 10,
        Math.round((PLAYER.y_m * 100 / cp.cm_per_px + cp.origin_px[1]) * 10) / 10] : null;
      return { ...PLAYER, img };
    },
    async set_stats(chunk, r, ids, fitness = null, age = null) {
      await init(); checkRev(r); ro();
      if (!ids || !ids.length) throw new Error('Pick at least one animal');
      if (fitness == null && age == null) throw new Error('Enter a fitness and/or an age');
      if (fitness != null && !(fitness >= 0.01 && fitness <= 1)) throw new Error(`Fitness must be a number between 0.01 and 1.00, got ${fitness}`);
      if (age != null && !(Number.isInteger(age) && age >= 0 && age <= 60)) throw new Error(`Age must be a whole number between 0 and 60, got ${age}`);
      const set = new Set(ids);
      const ms = Object.values(cur.herds).flatMap((d) => d.members).filter((m) => set.has(m.id));
      if (ms.length !== set.size) throw new Error('Unknown animal ids');
      if (age != null && age > 3) {
        const kid = ms.find((m) => m.juvenile);
        if (kid) throw new Error(`A juvenile cannot be older than 3 (animal ${kid.id}); pick adults or an age of 3 or less`);
      }
      const owner = Object.values(cur.herds).find((d) => d.members.some((m) => set.has(m.id)));
      let label;
      if (ms.length === 1) label = age != null && fitness == null ? `Age of #${ms[0].id} \u2192 ${age}` : fitness != null && age == null ? `Fitness of #${ms[0].id} \u2192 ${fitness.toFixed(2)}` : null;
      if (!label) {
        const parts = [];
        if (fitness != null) parts.push(`fitness ${fitness.toFixed(2)}`);
        if (age != null) parts.push(`age ${age}`);
        label = `Set ${parts.join(' and ')} on ${ms.length} ${ms.length === 1 ? owner.name : 'animals'}`;
      }
      return commit(label, { edited: ms.length }, owner.index, () => {
        for (const m of ms) { if (fitness != null) { m.fitness = fitness; m.quality = fitness; } if (age != null) m.age = age; }
      });
    },
    async set_herd_fitness(chunk, r, herd, value = null, low = null, high = null, ids = null) {
      await init(); checkRev(r); ro();
      const d = need(herd);
      const okf = (v) => typeof v === 'number' && v >= 0.01 && v <= 1;
      if (value != null) { if (!okf(value)) throw new Error(`Fitness must be a number between 0.01 and 1.00, got ${value}`); }
      else if (low == null || high == null) throw new Error('Give a value, or both a low and a high fitness');
      else if (!okf(low) || !okf(high)) throw new Error('Fitness must be a number between 0.01 and 1.00');
      else if (low > high) throw new Error(`Low fitness (${low}) must not exceed high fitness (${high})`);
      const set = ids ? new Set(ids) : null;
      const ms = d.members.filter((m) => !set || set.has(m.id));
      if (!ms.length || (set && ms.length !== set.size)) throw new Error('Pick animals from this herd');
      const what = value != null ? value.toFixed(2) : `${low.toFixed(2)}-${high.toFixed(2)}`;
      return commit(`Set fitness ${what} on ${ms.length} ${ms.length === 1 ? d.name : d.name}`, { edited: ms.length }, herd, () => {
        for (const m of ms) { m.fitness = value != null ? value : rnd(low, high); m.quality = m.fitness; }
      });
    },
    async get_state() {
      await init();
      return { path: SAVE_PATH, rev, dirty: applied.length > 0, read_only: readOnly(),
        read_only_reason: readOnly() ? 'This save has an unknown file layout (mock: ?readonly=1), so editing is disabled.' : '',
        can_undo: applied.length > 0, can_redo: redoStack.length > 0, changes: allChanges(),
        is_newest_save: !flags.has('notnewest'),
        newest_save_path: flags.has('notnewest') ? 'C:/Users/Mock/AppData/Local/WOTH2/Saved/SaveGames/Account_1/SaveData.nrgs' : null };
    },
    async heal(chunk, r, scope, target) {
      await init(); checkRev(r); ro();
      let herdIdx = null;
      let pool;
      let label;
      if (scope === 'map') { pool = Object.values(cur.herds).flatMap((d) => d.members); label = 'Healed %n animals on the map'; }
      else if (scope === 'herd') {
        herdIdx = target; pool = need(target).members;
        label = `Healed %n animals in herd #${target}`;
      } else if (scope === 'animals') {
        const ids = new Set(target || []);
        pool = Object.values(cur.herds).flatMap((d) => d.members).filter((m) => ids.has(m.id));
        label = 'Healed %n animals';
      } else throw new Error(`Unknown heal scope "${scope}".`);
      const wounded = pool.filter((m) => m.wounded || m.min_health < 1);
      if (!wounded.length) throw new Error('Nothing to heal: no wounded animals in that selection.');
      const n = wounded.length;
      return commit(label.replace('%n', String(n)), { healed: n }, herdIdx, () => {
        for (const m of wounded) { m.wounded = false; m.min_health = 1.0; }
      });
    },
    async add_animals(chunk, r, herd, specs) { await init(); ro(); return addSpecs(chunk, r, herd, specs); },
    async quick_add(chunk, r, herd, females, males, juveniles) {
      await init(); ro();
      const specs = [];
      for (let i = 0; i < females; i++) specs.push({ sex: 'F', adult: true });
      for (let i = 0; i < males; i++) specs.push({ sex: 'M', adult: true });
      for (let i = 0; i < juveniles; i++) specs.push({ sex: i % 2 ? 'M' : 'F', adult: false });
      return addSpecs(chunk, r, herd, specs);
    },
    async remove_animals(chunk, r, ids) {
      await init(); checkRev(r); ro();
      const set = new Set(ids);
      if (!set.size) throw new Error('Select at least one animal to remove.');
      const owners = new Set();
      for (const d of Object.values(cur.herds)) {
        const hit = d.members.filter((m) => set.has(m.id));
        if (!hit.length) continue;
        owners.add(d.index);
        if (set.has(d.members[0].id) && hit.length < d.members.length) {
          throw new Error(`Cannot remove the leader (${d.members[0].id}) of herd #${d.index} unless the whole herd goes. Make another animal the leader first.`);
        }
      }
      if (owners.size !== 1) throw new Error('Select animals from one herd.');
      const idx = [...owners][0];
      const d = cur.herds[idx];
      const whole = d.members.every((m) => set.has(m.id));
      return commit(`-${set.size} ${d.name} from herd #${idx}${whole ? ' (herd removed)' : ''}`, { removed: set.size },
        whole ? null : idx, () => {
          if (whole) delete cur.herds[idx];
          else d.members = d.members.filter((m) => !set.has(m.id));
        });
    },
    async set_leader(chunk, r, herd, animalId) {
      await init(); checkRev(r); ro();
      const d = need(herd);
      const i = d.members.findIndex((m) => m.id === animalId);
      if (i < 0) throw new Error(`Animal ${animalId} is not in herd #${herd}.`);
      if (i === 0) throw new Error(`Animal ${animalId} already leads herd #${herd}.`);
      return commit(`Leader of herd #${herd} is now ${animalId}`, {}, herd, () => {
        const [m] = d.members.splice(i, 1);
        d.members.unshift(m);
      });
    },
    async move_herd(chunk, r, herd, dx, dy, dz = 0) {
      await init(); checkRev(r); ro();
      const d = need(herd);
      const dist = Math.hypot(dx, dy, dz);
      if (dist < 0.05) throw new Error('The herd did not move.');
      return commit(`Moved herd #${herd} by ${Math.round(dist)} m`, { moved: d.members.length }, herd, () => {
        d.x_m = Math.round((d.x_m + dx) * 10) / 10; d.y_m = Math.round((d.y_m + dy) * 10) / 10;
        d.z_m = Math.round((d.z_m + dz) * 10) / 10;
        for (const m of d.members) {
          m.x_m = Math.round((m.x_m + dx) * 10) / 10; m.y_m = Math.round((m.y_m + dy) * 10) / 10;
          m.z_m = Math.round((m.z_m + dz) * 10) / 10;
        }
      });
    },
    async undo(r) {
      await init(); checkRev(r);
      const b = applied.pop();
      if (!b) throw new Error('Nothing to undo.');
      cur = clone(b.before); redoStack.push(b); rev += 1;
      return result(b, null);
    },
    async redo(r) {
      await init(); checkRev(r);
      const b = redoStack.pop();
      if (!b) throw new Error('Nothing to redo.');
      cur = clone(b.after); applied.push(b); rev += 1;
      return result(b, null);
    },
    async discard_all(r) {
      await init(); checkRev(r);
      cur = clone(saved); applied = []; redoStack = []; rev += 1;
      return result(null, null);
    },
    async save(r) {
      await init(); checkRev(r); ro();
      if (flags.has('gamerunning')) throw new Error('Way of the Hunter 2 is running. Close the game and try again.');
      const id = `b${nextBackup++}`;
      const stamp = '20261203-1015' + String(10 + nextBackup).slice(-2);
      const backup = `${BACKUP_DIR}${stamp}.nrgs`;
      backups.unshift({ id, path: backup, created: '2026-12-03 10:15:' + String(10 + nextBackup).slice(-2), size: 12582912, label: '' });
      saved = clone(cur);
      applied = []; redoStack = [];
      return { ok: true, path: SAVE_PATH, backup, bytes_written: 12582912, problems: [] };
    },
    async list_backups() { await init(); return clone(backups); },
    async restore_backup(id) {
      await init(); ro();
      const b = backups.find((x) => x.id === id);
      if (!b) throw new Error('That backup no longer exists.');
      const safety = { id: `b${nextBackup++}`, path: `${BACKUP_DIR}20261203-101900_before-restore.nrgs`, created: '2026-12-03 10:19:00',
        size: 12582912, label: 'before-restore' };
      backups.unshift(safety);
      cur = clone(saved); applied = []; redoStack = []; rev += 1;
      return { ok: true, restored_from: b.path, safety_backup: safety.path };
    },
    async preview_grow(chunk, species, mode, value) {
      await init(); void chunk;
      const herds = Object.values(cur.herds).filter((d) => d.species === species);
      const total = herds.reduce((a, d) => a + d.members.length, 0);
      const sp = cur.map.species.find((s) => s.key === species);
      if (!sp) throw new Error(`No ${species} on this map.`);
      const plan = [];
      let extra = 0;
      if (mode === 'to_range') {
        for (const d of herds) {
          if (d.members.length < value[0]) {
            const add = Math.round((value[0] + value[1]) / 2) - d.members.length;
            plan.push({ d, add });
            extra += add;
          }
        }
      } else {
        extra = mode === 'by_percent' ? Math.round(total * value / 100) : value;
        let left = extra;
        herds.forEach((d, i) => {
          const share = i === herds.length - 1 ? left : Math.max(1, Math.round(extra * d.members.length / total));
          const n = Math.min(left, share);
          left -= n;
          if (n > 0) plan.push({ d, add: n });
        });
      }
      const out = plan.map(({ d, add }) => {
        const f = d.members.filter((m) => !m.juvenile && m.sex === 'F').length;
        const j = d.members.filter((m) => m.juvenile).length;
        const ratio = (f + j) / d.members.length;
        const jj = Math.round(add * (j / d.members.length));
        const ff = Math.round(add * (f / d.members.length));
        void ratio;
        return { index: d.index, add: { F: ff, M: Math.max(0, add - ff - jj), juvenile: jj } };
      });
      const sum = out.reduce((a, h) => ({ F: a.F + h.add.F, M: a.M + h.add.M, juvenile: a.juvenile + h.add.juvenile }), { F: 0, M: 0, juvenile: 0 });
      const before = { F: sp.F, M: sp.M, juvenile: sp.juvenile, total: sp.total };
      const after = { F: sp.F + sum.F, M: sp.M + sum.M, juvenile: sp.juvenile + sum.juvenile,
        total: sp.total + sum.F + sum.M + sum.juvenile };
      return { herds: out, before, after };
    },
    async grow_species() { throw new Error('Growing species is not available yet (M3).'); },
  };
  function ro() { if (readOnly()) throw new Error('This save is read-only; editing is disabled.'); }

  return {
    handles: (m) => HANDLED.has(m),
    call: (method, args) => api[method](...args),
  };
}
