import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";

import {adapt} from "../modules/web/static/stream-overlay/adapter.js";
import {connect, fetchJSON, mergeEncounters} from "../modules/web/static/stream-overlay/connection.js";

// Fixture fields come from the GB serializers with deterministic party and map data in
// disposable emulator memory. Statistics and encounter history use synthetic counts.
function sample(game) {
    return JSON.parse(readFileSync(new URL("./fixtures/stream-overlay/" + game + ".json", import.meta.url)));
}

const record = (value, species_name) => ({value, species_name});

// Adds the statistics a longer hunt has, which the emulator fixtures leave out.
function hunt(game) {
    const input = sample(game);
    const summary = (phase_encounters, total_encounters, shiny_encounters) =>
        ({phase_encounters, total_encounters, shiny_encounters});
    const [shiny] = input.shiny_log;
    return {
        ...input,
        stats: {
            pokemon: {
                Tangela: summary(841, 6204, 2),
                "Unown (A)": summary(10, 100, 0),
                "Unown (B)": summary(5, 50, 1),
            },
            totals: {...input.stats.totals, total_highest_iv_sum: record(74, "Ponyta")},
            current_phase: {
                encounters: 2783, start_time: "2026-01-03T00:00:00+00:00",
                longest_streak: record(8, "Tangela"),
            },
            longest_phase: record(4887, "Feraligatr"),
            shortest_phase: record(4887, "Feraligatr"),
            shiny_totals: {
                first_phase_start: "2026-01-01T00:00:00+00:00",
                species: {
                    Tangela: {index: 114, obtained: 1, missed: 1},
                    Unown: {index: 201, obtained: 1, missed: 0},
                    Hoothoot: {index: 163, obtained: 0, missed: 1},
                },
            },
        },
        shiny_log: [
            {
                phase: {encounters: 4887, start_time: "2026-01-02T00:00:00+00:00", end_time: "2026-01-02T05:00:00+00:00"},
                snapshot: {total_encounters: 9622},
                shiny_encounter: shiny.shiny_encounter,
            },
            {
                phase: {encounters: 100, start_time: "2026-01-01T00:00:00+00:00", end_time: "2026-01-02T00:00:00+00:00"},
                shiny_encounter: {
                    ...shiny.shiny_encounter, type: "land", outcome: "OpponentFled",
                    pokemon: {...shiny.shiny_encounter.pokemon, species: {name: "Tangela"}, species_name_for_stats: "Tangela"},
                },
            },
        ],
    };
}

const withType = (input, type) => ({...input, encounter_log: [{...input.encounter_log[0], type}]});

test("Yellow shows one table for all day, five DVs and the Kanto shiny dex", () => {
    const view = adapt(sample("yellow"));
    assert.equal(view.location, "Route 6");
    assert.equal(view.period, "");
    assert.equal(view.party[0].name, "Pikachu");
    assert.equal(view.party[0].level, 26);
    assert.deepEqual(view.log[0].dvs, [2, 8, 8, 15, 10]);
    assert.equal(view.log[0].dvSum, 43);
    // Special 10 is the only one a shiny could have. A shiny matches in all four.
    assert.deepEqual(view.log[0].dvMatches, [false, false, false, false, true]);
    assert.deepEqual(view.log[1].dvMatches, [false, true, true, true, true]);
    assert.equal(view.encounters.find(r => r.name === "Pidgey").rate.toFixed(2), "39.46");
    assert.equal(view.lifetime.dexSize, 151);
});

for (const game of ["gold", "crystal"]) {
    test(game + " lists the encounters of the current time of day", () => {
        const input = sample(game);
        const view = adapt(input);
        assert.equal(view.period, input.map_encounters.time_of_day);
        assert.equal(view.party.at(-1).name, "Egg");
        assert.equal(view.shinies[0].name, "Feraligatr");
        assert.equal(view.log.length, 3);
        assert.equal(view.phase.encounters, 2783);
        assert.equal(view.lifetime.dexSize, 251);
        const total = view.encounters.reduce((n, row) => n + row.rate, 0);
        assert(Math.abs(total - 100) < 0.1);
    });
}

test("the encounter list switches with the time of day", () => {
    const input = sample("crystal");
    assert(adapt(input).encounters.some(row => row.name === "Ponyta"));
    input.map_encounters.time_of_day = "night";
    assert(!adapt(input).encounters.some(row => row.name === "Ponyta"));
});

test("the encounter list follows the encounter method, and a roamer doesn't change it", () => {
    const input = sample("crystal");
    assert.equal(adapt(withType(input, "surfing")).encounters[0].name, "Poliwhirl");
    const fishing = withType(input, "fishing_old_rod");
    assert.equal(adapt(fishing).encounters[0].name, "Magikarp");
    fishing.encounter_log.unshift({...input.encounter_log[0], type: "roamer"});
    assert.equal(adapt(fishing).encounters[0].name, "Magikarp");
});

test("a soft reset hunt lists this phase's species without a chance", () => {
    const {encounters} = adapt(withType(hunt("crystal"), "gift"));
    // Both Unown letters are one row.
    assert.deepEqual(encounters.map(r => [r.name, r.rate, r.phase, r.total]),
        [["Tangela", null, 841, 6204], ["Unown", null, 15, 150]]);
});

test("encounter rows, phases and lifetime statistics add up", () => {
    const view = adapt(hunt("crystal"));
    const tangela = view.encounters.find(row => row.name === "Tangela");
    assert.equal(tangela.rate, 30);
    assert.equal(tangela.average, 3102);
    assert.equal(tangela.shinies, 1);
    assert.equal(tangela.missed, 1);
    assert.equal(tangela.share.toFixed(3), "0.302");

    const [caught, fled] = view.shinies;
    assert.equal(caught.phase, 4887);
    assert.equal(caught.total, 9622);
    assert.equal(caught.missed, false);
    assert.equal(fled.missed, true);

    assert.equal(view.huntStart, Date.parse("2026-01-01T00:00:00Z"));
    assert.equal(view.phase.probability.toFixed(3), "0.288");
    assert.deepEqual(view.phase.streak, {value: 8, name: "Tangela"});
    assert.equal(view.lifetime.dex, 2);
    assert.equal(view.lifetime.average, 6203);
    assert.equal(view.lifetime.longest.value, 4887);
});

test("a shiny counts as missed only once its battle is over", () => {
    const input = hunt("crystal");
    const fled = input.shiny_log[1].shiny_encounter;
    fled.outcome = null;
    assert.equal(adapt(input).shinies[1].missed, false);
    fled.outcome = "OpponentFled";
    assert.equal(adapt(input).shinies[1].missed, true);
});

test("lifetime statistics don't depend on the ten phases in the shiny log", () => {
    const input = hunt("crystal");
    input.shiny_log = [];
    const view = adapt(input);
    const tangela = view.encounters.find(row => row.name === "Tangela");
    assert.deepEqual([tangela.shinies, tangela.missed], [1, 1]);
    assert.equal(view.lifetime.dex, 2);
    assert.equal(view.lifetime.longest.value, 4887);
    assert.equal(view.huntStart, Date.parse("2026-01-01T00:00:00Z"));
    // Yellow can share the database, but its Pokédex ends before Unown.
    input.player.generation = 1;
    assert.equal(adapt(input).lifetime.dex, 1);
});

test("a refresh keeps live encounters that the bot doesn't log", () => {
    const at = (second, encounter_id = null, outcome = null) =>
        ({encounter_id, outcome, encounter_time: `2026-01-01T00:00:${String(second).padStart(2, "0")}+00:00`});
    const live = [at(30), at(20, 7), at(10)];
    // Encounter 7 is in both. The logged one is complete.
    const merged = mergeEncounters([at(20, 7, "Caught"), at(5, 6, "RanAway")], live);
    assert.deepEqual(merged, [at(30), at(20, 7, "Caught"), at(10), at(5, 6, "RanAway")]);
    assert.equal(mergeEncounters([], Array.from({length: 12}, (_, i) => at(i))).length, 10);
});

test("shinies needed come from the guide, and a missing number isn't zero", () => {
    const input = sample("crystal");
    const needed = () => adapt(input).encounters.slice(0, 3).map(row => [row.name, row.needed]);
    const unknown = [["Tangela", null], ["Ponyta", null], ["Arbok", null]];
    assert.deepEqual(needed(), unknown);
    input.guide = {available: false, reason: "Gen 2 only"};
    assert.deepEqual(needed(), unknown);
    input.guide = {available: true, progress: {living_dex: null}};
    assert.deepEqual(needed(), unknown);
    input.guide.progress.living_dex = {needed: {Tangela: 2, Ponyta: 0}};
    assert.deepEqual(needed(), [["Tangela", 2], ["Ponyta", 0], ["Arbok", null]]);
});

test("missing or empty responses leave the other panels intact", () => {
    const input = sample("crystal");
    input.party = null;
    input.map_encounters = null;
    input.stats = {};
    input.shiny_log = [null, {shiny_encounter: null}];
    input.encounter_log = [];
    const view = adapt(input);
    assert.equal(view.location, "Silver Cave Outside");
    assert.deepEqual(view.party, []);
    assert.deepEqual(view.shinies, []);
    assert.deepEqual(view.encounters, []);
    assert.equal(view.phase, null);
    assert.equal(view.period, null);
    assert.equal(view.lifetime, null);
    assert.equal(view.huntStart, null);
    assert.equal(adapt({}).location, "");
});

test("never pair a new map with an old route table or an invalid DV", () => {
    const input = sample("yellow");
    input.player_avatar.map_group_and_number = [0, 22];
    input.encounter_log[0].pokemon.dvs.special = 16;
    assert.deepEqual(adapt(input).encounters, []);
    assert.equal(adapt(input).log[0].dvs, null);
});

test("individual request failures are isolated and clear on recovery", async () => {
    for (const failure of [
        () => Promise.reject(new Error("offline")),
        () => ({ok: false}),
        () => ({ok: true, json: () => { throw new Error("bad JSON"); }}),
    ]) {
        assert.equal(await fetchJSON("party", failure), null);
    }
    assert.deepEqual(await fetchJSON("party", () => ({ok: true, json: () => [1]})), [1]);
});

test("a live map change beats an in-flight snapshot and immediately fetches the new table", async t => {
    const original = sample("yellow");
    const next = sample("crystal");
    const oldMap = Promise.withResolvers();
    const stream = new EventTarget();
    let observed, requests = 0;
    t.after(() => {
        delete globalThis.window;
        delete globalThis.EventSource;
        delete globalThis.requestAnimationFrame;
    });
    globalThis.window = globalThis;
    globalThis.EventSource = function () { return stream; };
    globalThis.requestAnimationFrame = callback => setImmediate(callback);
    t.mock.method(globalThis, "setInterval", () => {});
    t.mock.method(globalThis, "fetch", async path => {
        if (path === "/map_encounters" && ++requests === 1) return oldMap.promise;
        return {ok: true, json: () => next[path.slice(1).split("?")[0]]};
    });
    connect(data => { observed = adapt(data); });
    stream.dispatchEvent(new MessageEvent("PlayerAvatar", {data: JSON.stringify(next.player_avatar)}));
    oldMap.resolve({ok: true, json: () => original.map_encounters});
    await new Promise(resolve => setImmediate(() => setImmediate(resolve)));
    assert.equal(requests, 2);
    assert.equal(observed.location, "Silver Cave Outside");
    assert.equal(observed.encounters[0].name, "Tangela");
});

test("the periodic refresh keeps the live fishing encounter and its table", async t => {
    const input = sample("crystal");
    const stream = new EventTarget();
    const paths = new Set();
    let interval, observed;
    t.after(() => {
        delete globalThis.window;
        delete globalThis.EventSource;
        delete globalThis.requestAnimationFrame;
    });
    globalThis.window = globalThis;
    globalThis.EventSource = function () { return stream; };
    globalThis.requestAnimationFrame = callback => setImmediate(callback);
    t.mock.method(globalThis, "setInterval", callback => { interval = callback; });
    t.mock.method(globalThis, "fetch", async path => {
        paths.add(path);
        return {ok: true, json: () => input[path.slice(1).split("?")[0]]};
    });
    const settle = () => new Promise(resolve => setImmediate(() => setImmediate(resolve)));
    connect(data => { observed = adapt(data); });
    await settle();
    assert.equal(observed.encounters[0].name, "Tangela");

    const [grass] = input.encounter_log;
    const fishing = {
        ...grass, encounter_id: null, type: "fishing_old_rod", encounter_time: "2026-01-02T00:00:00+00:00",
        pokemon: {...grass.pokemon, species: {name: "Magikarp"}, species_name_for_stats: "Magikarp"},
    };
    stream.dispatchEvent(new MessageEvent("WildEncounter", {data: JSON.stringify(fishing)}));
    await settle();
    interval();
    await settle();
    assert.equal(observed.log[0].name, "Magikarp");
    assert.equal(observed.log.length, 4);
    assert.equal(observed.encounters[0].name, "Magikarp");
    // Other games in a shared database must not decide the method.
    assert(paths.has("/encounter_log?current_game=true"));
});

// Runs the overlay's connection with a fake server, clock and event stream.
async function overlay(t, input, {events = true} = {}) {
    let now = 1_000_000;
    let check;
    const requests = [];
    const failing = new Set();
    const stream = new EventTarget();
    t.after(() => {
        delete globalThis.window;
        delete globalThis.EventSource;
        delete globalThis.requestAnimationFrame;
    });
    globalThis.window = globalThis;
    if (events) globalThis.EventSource = function () { return stream; };
    globalThis.requestAnimationFrame = callback => setImmediate(callback);
    t.mock.method(Date, "now", () => now);
    t.mock.method(globalThis, "setInterval", callback => { check = callback; });
    t.mock.method(globalThis, "fetch", async path => {
        const key = path.slice(1).split("?")[0];
        requests.push(key);
        return {ok: !failing.has(key), json: () => input[key] ?? {}};
    });
    const settle = () => new Promise(resolve => setImmediate(() => setImmediate(resolve)));
    const send = (topic, value) => stream.dispatchEvent(new MessageEvent(topic, {data: JSON.stringify(value)}));
    let shown;
    connect(data => { shown = data; });
    await settle();
    requests.length = 0;
    return {
        requests, failing, send, settle, stream,
        data: () => shown,
        // Lets time pass, with or without the event that the bot sends every second.
        async pass(seconds, alive) {
            for (let second = 1; second <= seconds; second++) {
                now += 1000;
                if (alive) send("PerformanceData", {encounter_rate: 60});
                if (second % 10 === 0) check();
                await settle();
            }
            return requests.splice(0);
        },
    };
}

test("with working events, everything is loaded once a minute instead of every ten seconds", async t => {
    const {pass} = await overlay(t, sample("crystal"));
    const requests = await pass(600, true);
    assert.equal(requests.length, 90);
    assert.equal(new Set(requests).size, 9);
});

test("a silent or missing event stream brings back the refresh every ten seconds", async t => {
    const connected = await overlay(t, sample("crystal"));
    await connected.pass(60, true);
    // The first check comes when the last event is only ten seconds old.
    assert.equal((await connected.pass(70, false)).length, 54);
    assert.equal((await connected.pass(10, true)).length, 0);
    connected.stream.onerror();
    assert.equal((await connected.pass(10, false)).length, 9);
});

test("a browser without event streams still refreshes every ten seconds", async t => {
    const {pass} = await overlay(t, sample("crystal"), {events: false});
    assert.equal((await pass(60, false)).length, 54);
});

test("what could not be loaded is tried again within ten seconds", async t => {
    const {pass, failing} = await overlay(t, sample("crystal"));
    failing.add("stats");
    await pass(60, true);
    assert.deepEqual(await pass(20, true), ["stats", "stats"]);
    failing.clear();
    assert.deepEqual(await pass(20, true), ["stats"]);
});

test("a failed encounter log keeps the encounters and is tried again within ten seconds", async t => {
    const {pass, failing, data} = await overlay(t, sample("crystal"));
    const shown = data().encounter_log;
    assert(shown.length > 0);
    failing.add("encounter_log");
    await pass(60, true);
    assert.deepEqual(data().encounter_log, shown);
    assert.deepEqual(await pass(20, true), ["encounter_log", "encounter_log"]);
    failing.clear();
    assert.deepEqual(await pass(20, true), ["encounter_log"]);
    assert.deepEqual(await pass(10, true), []);
});

test("a reconnect loads everything at once", async t => {
    const {requests, settle, stream} = await overlay(t, sample("crystal"));
    stream.onopen();
    await settle();
    assert.equal(requests.length, 9);
});

test("the end of a shiny battle loads its outcome, also if the bot writes it down later", async t => {
    const input = sample("crystal");
    const {pass, requests, send, settle} = await overlay(t, input);
    await pass(10, true);
    const [entry] = input.encounter_log;
    send("WildEncounter", {...entry, pokemon: {...entry.pokemon, is_shiny: true}});
    await settle();
    assert.deepEqual(requests.splice(0), ["stats", "shiny_log"]);
    send("GameState", "OVERWORLD");
    await settle();
    assert.deepEqual(requests.splice(0), ["party", "stats", "shiny_log", "guide"]);
    assert.deepEqual(await pass(10, true), ["stats", "shiny_log", "guide"]);
    // The next battle is a normal one.
    send("WildEncounter", {...entry, pokemon: {...entry.pokemon, is_shiny: false}});
    send("GameState", "OVERWORLD");
    await settle();
    assert.deepEqual(requests.splice(0), ["stats", "party"]);
});

test("a change while an answer is on its way is not lost", async t => {
    const input = sample("crystal");
    const {requests, send, settle} = await overlay(t, input);
    const [entry] = input.encounter_log;
    for (let i = 0; i < 5; i++) send("WildEncounter", entry);
    await settle();
    await settle();
    assert.deepEqual(requests, ["stats", "stats"]);
});
