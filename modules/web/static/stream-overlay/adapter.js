// HTTP and WildEncounter events share the same Pokémon format. Keep the wire format here.
const SHINY_ODDS = 8192;
const DEX_SIZE = {1: 151, 2: 251};
const DV_NAMES = ["hp", "attack", "defense", "speed", "special"];
const OBTAINED_TYPES = ["gift", "hatched", "egg"];
// Encounter types that belong to a table in `/map_encounters`. Everything else (soft resets,
// gifts, eggs, ...) has no encounter rates.
const METHODS = {
    land: "land_encounters",
    surfing: "surf_encounters",
    rock_smash: "rock_smash_encounters",
    fishing_old_rod: "old_rod_encounters",
    fishing_good_rod: "good_rod_encounters",
    fishing_super_rod: "super_rod_encounters",
};

const list = value => Array.isArray(value) ? value : [];
const name = value => typeof value === "string" ? value.trim() : "";
const count = value => Number.isInteger(value) && value >= 0 ? value : null;
const time = value => {
    const parsed = Date.parse(name(value));
    return Number.isNaN(parsed) ? null : parsed;
};
// Statistics list each Unown letter, the route tables and the Pokédex only list Unown.
const baseSpecies = value => name(value).replace(/^Unown \(.\)$/, "Unown");

function formatMap(value) {
    return name(value).replaceAll("_", " ").replace(/\b[A-Z][A-Z]+\b/g, s => s[0] + s.slice(1).toLowerCase())
        .replace(/([a-z])([A-Z]|\d)/g, "$1 $2");
}

// Shiny DVs: Defense, Speed and Special 10, and Attack with bit 1 set. HP follows from those.
function shinyMatches([, attack, ...others]) {
    return [false, (attack & 2) !== 0, ...others.map(dv => dv === 10)];
}

function pokemon(mon) {
    if (mon?.is_egg) return {name: "Egg", egg: true};
    const species = name(mon?.species?.name);
    if (!species) return null;
    const dvs = DV_NAMES.map(key => count(mon.dvs?.[key]));
    const valid = dvs.every(n => n !== null && n <= 15);
    return {
        name: name(mon.species_name_for_stats) || species,
        shiny: mon.is_shiny === true,
        level: count(mon.level),
        dvs: valid ? dvs : null,
        dvMatches: valid ? shinyMatches(dvs) : null,
        dvSum: valid ? dvs.reduce((a, b) => a + b, 0) : null,
    };
}

function encounter(entry) {
    const mon = pokemon(entry?.pokemon);
    return mon && {...mon, id: entry.encounter_id ?? null, time: time(entry.encounter_time)};
}

function record(value) {
    const number = count(value?.value);
    return number === null ? null : {value: number, name: name(value.species_name) || null};
}

function shinyProbability(encounters) {
    return encounters === null ? null : 1 - (1 - 1 / SHINY_ODDS) ** encounters;
}

function shiny(entry) {
    const mon = encounter(entry?.shiny_encounter);
    if (!mon) return null;
    const {outcome, type} = entry.shiny_encounter;
    return {
        ...mon,
        // The outcome is empty until the battle ends.
        missed: Boolean(outcome) && outcome !== "Caught" && !OBTAINED_TYPES.includes(type),
        phase: count(entry.phase?.encounters),
        total: count(entry.snapshot?.total_encounters),
    };
}

// Adds up the statistics of all forms of a species.
function speciesStats(summaries) {
    const species = new Map();
    for (const [key, summary] of Object.entries(summaries ?? {})) {
        const id = baseSpecies(key);
        const row = species.get(id) ?? {phase: 0, total: 0, shinies: 0};
        species.set(id, {
            ...row,
            phase: row.phase + (count(summary?.phase_encounters) ?? 0),
            total: row.total + (count(summary?.total_encounters) ?? 0),
            shinies: row.shinies + (count(summary?.shiny_encounters) ?? 0),
        });
    }
    return species;
}

// Regular rates are percentages per slot. A species can occupy multiple slots at different
// levels. Effective rates are fractions after Repel, and must not be mixed with these.
function routeRates(data, mapKey, method) {
    const regular = data?.regular;
    if (!regular || (mapKey && (mapKey[0] !== data.map_group || mapKey[1] !== data.map_number))) return [];
    const byTime = method === "land" ? data.land_encounters_by_time_of_day?.[data.time_of_day] : null;
    const rates = new Map();
    for (const slot of list(byTime ?? regular[METHODS[method]])) {
        const species = name(slot?.species_name);
        if (!species || !(slot.encounter_rate > 0) || !Number.isFinite(slot.encounter_rate)) continue;
        rates.set(species, (rates.get(species) ?? 0) + slot.encounter_rate);
    }
    return [...rates].map(([species, rate]) => ({name: species, rate})).sort((a, b) => b.rate - a.rate);
}

function encounterList(data, phaseEncounters) {
    const stats = speciesStats(data.stats?.pokemon);
    // Follow what the bot is doing: fishing shows the rod's table, a soft reset hunt shows
    // the Pokémon of this phase. A roamer interrupts the hunt, but doesn't change its method.
    const type = name(list(data.encounter_log).find(entry => entry?.type !== "roamer")?.type) || "land";
    const rates = METHODS[type]
        ? routeRates(data.map_encounters, data.player_avatar?.map_group_and_number, type) : [];
    const rows = rates.length ? rates
        : [...stats].filter(([, s]) => s.phase > 0).sort(([, a], [, b]) => b.phase - a.phase)
            .map(([species]) => ({name: species, rate: null}));
    return rows.map(row => {
        const {phase = 0, total = 0, shinies = 0} = stats.get(row.name) ?? {};
        const {obtained, missed} = data.stats?.shiny_totals?.species?.[row.name] ?? {};
        return {
            ...row, phase, total,
            share: phaseEncounters ? phase / phaseEncounters : null,
            shinies: count(obtained) ?? 0,
            missed: count(missed) ?? 0,
            // Shinies missing before the next badge. The guide already takes off the ones the player has.
            needed: count(data.guide?.progress?.living_dex?.needed?.[row.name]),
            average: shinies ? Math.round(total / shinies) : null,
        };
    });
}

function phaseStats(phase) {
    const encounters = count(phase?.encounters);
    return encounters === null ? null : {
        start: time(phase.start_time),
        encounters,
        probability: shinyProbability(encounters),
        streak: record(phase.longest_streak),
        best: record(phase.highest_iv_sum),
        worst: record(phase.lowest_iv_sum),
    };
}

function lifetimeStats(data) {
    const totals = data.stats?.totals;
    const encounters = count(totals?.total_encounters);
    if (encounters === null) return null;
    const found = count(totals.shiny_encounters);
    const dexSize = DEX_SIZE[data.player?.generation] ?? null;
    // A database that several games share can have shinies this game doesn't.
    const inDex = species => species.obtained > 0 && (dexSize === null || species.index <= dexSize);
    return {
        encounters,
        shinies: found,
        average: found ? Math.round(encounters / found) : null,
        rate: count(data.encounter_rate?.encounter_rate),
        dex: Object.values(data.stats.shiny_totals?.species ?? {}).filter(inDex).length,
        dexSize,
        best: record(totals.total_highest_iv_sum),
        longest: found ? record(data.stats.longest_phase) : null,
        shortest: found ? record(data.stats.shortest_phase) : null,
    };
}

export function adapt(data) {
    const phase = phaseStats(data.stats?.current_phase);
    return {
        location: formatMap(data.player_avatar?.map_name),
        // Gen 1 has no time of day. `null` means unknown, such as during a reset or a map change.
        period: data.player?.generation === 1 ? "" : name(data.map_encounters?.time_of_day) || null,
        // The first phase starts with the hunt.
        huntStart: time(data.stats?.shiny_totals?.first_phase_start),
        party: list(data.party).map(pokemon).filter(Boolean).slice(0, 6),
        encounters: encounterList(data, phase?.encounters),
        log: list(data.encounter_log).map(encounter).filter(Boolean),
        shinies: list(data.shiny_log).map(shiny).filter(Boolean),
        phase,
        lifetime: lifetimeStats(data),
    };
}
