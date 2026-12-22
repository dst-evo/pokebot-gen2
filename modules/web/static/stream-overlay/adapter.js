// HTTP and WildEncounter events share the same Pokémon format. Keep the wire format here.
const KANTO = ["Boulder", "Cascade", "Thunder", "Rainbow", "Soul", "Marsh", "Volcano", "Earth"];
const JOHTO = ["Zephyr", "Hive", "Plain", "Fog", "Storm", "Mineral", "Glacier", "Rising"];
const list = value => Array.isArray(value) ? value : [];
const name = value => typeof value === "string" ? value.trim() : "";
const count = value => Number.isInteger(value) && value >= 0 ? value : null;

function formatMap(value) {
    return name(value).replaceAll("_", " ").replace(/\b[A-Z][A-Z]+\b/g, s => s[0] + s.slice(1).toLowerCase())
        .replace(/([a-z])([A-Z]|\d)/g, "$1 $2");
}

function pokemon(mon) {
    if (mon?.is_egg) return {name: "Egg", egg: true};
    const species = name(mon?.species?.name);
    if (!species) return null;
    const dvs = ["attack", "defense", "speed", "special"].map(key => count(mon.dvs?.[key]));
    return {
        name: name(mon.species_name_for_stats) || species,
        level: count(mon.level),
        shiny: mon.is_shiny === true,
        hp: count(mon.current_hp),
        maxHp: count(mon.stats?.hp),
        dvs: dvs.every(n => n !== null && n <= 15) ? dvs : null,
    };
}

function encounter(entry) {
    const mon = pokemon(entry?.pokemon);
    return mon && {...mon, location: formatMap(entry.map), id: entry.encounter_id};
}

// Regular rates are percentages per slot. A species can occupy multiple slots at different
// levels. Effective rates are fractions after Repel, and must not be mixed with these.
function table(title, sources, active = "") {
    const groups = Object.entries(sources).filter(([, slots]) => list(slots).length);
    const rows = new Map();
    groups.forEach(([, slots], column) => {
        for (const slot of slots) {
            const species = name(slot?.species_name);
            if (!species || !(slot.encounter_rate > 0) || !Number.isFinite(slot.encounter_rate)) continue;
            if (!rows.has(species)) rows.set(species, {name: species, rates: Array(groups.length).fill(0)});
            rows.get(species).rates[column] += slot.encounter_rate;
        }
    });
    const columns = groups.map(([label]) => label);
    const focus = columns.indexOf(active);
    const peak = row => row.rates[focus] ?? Math.max(...row.rates);
    const sorted = [...rows.values()].sort((a, b) => peak(b) - peak(a));
    return sorted.length ? {title, columns, focus, rows: sorted} : null;
}

function routeTables(data, key) {
    if (!data?.regular || (key && (key[0] !== data.map_group || key[1] !== data.map_number))) return [];
    const base = data.regular;
    const land = data.land_encounters_by_time_of_day;
    return [
        table("Grass & caves", land ? {Morning: land.morning, Day: land.day, Night: land.night}
            : {Chance: base.land_encounters}, name(data.time_of_day).replace(/^./, c => c.toUpperCase())),
        table("Surf", {Chance: base.surf_encounters}),
        table("Fishing", {Old: base.old_rod_encounters, Good: base.good_rod_encounters, Super: base.super_rod_encounters}),
    ].filter(Boolean);
}

function checklist(routes, pokedex, targets) {
    if (!Array.isArray(pokedex?.owned)) return [];
    const owned = new Set(pokedex.owned.map(entry => name(entry?.name).toLowerCase()));
    const species = list(targets).length ? targets.map(name) : routes.flatMap(t => t.rows.map(row => row.name));
    return [...new Set(species)].filter(s => s && !owned.has(s.toLowerCase()));
}

export function adapt(data, config = {}) {
    const player = data.player;
    const gen2 = player?.generation === 2;
    const regions = gen2 ? [...JOHTO, ...KANTO] : KANTO;
    const badges = Array.isArray(player?.badges) && player.generation
        ? regions.map(name => ({name, earned: player.badges.includes(name)})) : [];
    const daycare = data.daycare;
    const parents = [pokemon(daycare?.pokemon1), gen2 && pokemon(daycare?.pokemon2)].filter(Boolean);
    if (gen2 && daycare?.has_egg) parents.push({name: "Egg", egg: true});
    const routes = routeTables(data.map_encounters, data.player_avatar?.map_group_and_number);
    const totals = data.stats?.totals;
    const clock = player?.play_time;
    return {
        game: name(data.emulator?.game?.name).replace(/\s+\([A-Z]\)$/, "") || null,
        mode: name(data.emulator?.bot_mode),
        time: clock && [clock.hours, clock.minutes].every(Number.isInteger)
            ? [clock.hours, clock.minutes].map(n => String(n).padStart(2, "0")).join(":") : null,
        location: formatMap(data.player_avatar?.map_name),
        period: routes.length ? name(data.map_encounters?.time_of_day) : "",
        party: list(data.party).map(pokemon).filter(Boolean).slice(0, 6),
        current: pokemon(data.opponent),
        log: list(data.encounter_log).map(encounter).filter(Boolean),
        shinies: list(data.shiny_log).map(entry => {
            const mon = encounter(entry?.shiny_encounter);
            return mon && {...mon, phase: count(entry.phase?.encounters)};
        }).filter(Boolean),
        totals: count(totals?.total_encounters) === null ? null : {
            all: totals.total_encounters,
            phase: count(data.stats.current_phase?.encounters),
            shinies: count(totals.shiny_encounters),
            rate: count(data.encounter_rate?.encounter_rate),
        },
        badges, routes, daycare: parents,
        checklist: checklist(routes, data.pokedex, config.targets),
    };
}
