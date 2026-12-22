import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";

import {adapt} from "../modules/web/static/stream-overlay/adapter.js";
import {connect, fetchJSON} from "../modules/web/static/stream-overlay/connection.js";

// Fixture fields come from the GB serializers with deterministic party and map data in
// disposable emulator memory. Statistics and encounter history use synthetic counts.
function sample(game) {
    return JSON.parse(readFileSync(new URL("./fixtures/stream-overlay/" + game + ".json", import.meta.url)));
}

test("Yellow shows four DVs, Kanto badges, one Day Care slot and no egg", () => {
    const input = sample("yellow");
    const view = adapt(input);
    assert.equal(view.location, "Route 6");
    assert.equal(view.party[0].name, "Pikachu");
    assert.deepEqual(view.current.dvs, [8, 8, 15, 10]);
    assert.equal(view.badges.length, 8);
    assert.equal(view.badges.filter(b => b.earned).length, 5);
    assert.deepEqual(view.daycare.map(p => p.name), ["Pikachu"]);
    assert.equal(view.routes[0].columns.length, 1);
    assert.equal(view.routes[0].rows.find(r => r.name === "Pidgey").rates[0].toFixed(2), "39.46");
    assert.equal(view.routes.find(r => r.title === "Fishing").columns.length, 3);
    assert(!view.checklist.includes("Pidgey"));
});

for (const game of ["gold", "crystal"]) {
    test(game + " uses all three times of day, both badge sets and the egg", () => {
        const input = sample(game);
        const view = adapt(input);
        assert.equal(view.badges.length, 16);
        assert.equal(view.badges.filter(b => b.earned).length, 11);
        assert.deepEqual(view.daycare.map(p => p.name), ["Ditto", "Eevee", "Egg"]);
        assert.equal(view.party.at(-1).name, "Egg");
        assert.equal(view.shinies[0].name, "Feraligatr");
        assert.equal(view.shinies[0].shiny, true);
        assert.equal(view.log.length, 3);
        assert.deepEqual(view.routes[0].columns, ["Morning", "Day", "Night"]);
        for (const table of view.routes) {
            table.columns.forEach((_, column) => {
                const total = table.rows.reduce((n, row) => n + row.rates[column], 0);
                assert(Math.abs(total - 100) < 0.1);
            });
        }
        assert.equal(view.routes.some(t => t.title === "Fishing"), game === "crystal");
        assert.equal(view.totals.phase, 2783);
    });
}

test("custom targets and empty responses are independent of the rest of the overlay", () => {
    const input = sample("crystal");
    input.party = null;
    input.map_encounters = null;
    input.opponent = {};
    input.stats = {};
    input.shiny_log = [null, {shiny_encounter: null}];
    input.encounter_log = [];
    const view = adapt(input, {targets: ["Eevee", "Tangela", "Eevee"]});
    assert.deepEqual(view.checklist, ["Eevee"]);
    assert.deepEqual(view.shinies, []);
    assert.deepEqual(view.routes, []);
    assert.equal(view.totals, null);
    assert.equal(view.current, null);
    assert.equal(view.badges.length, 16);
    assert.equal(adapt({}).daycare.length, 0);
    assert.equal(adapt({}).game, null);
});

test("never pair a new map with an old route table or an invalid DV", () => {
    const input = sample("yellow");
    input.player_avatar.map_group_and_number = [0, 22];
    input.opponent.dvs.special = 16;
    assert.deepEqual(adapt(input).routes, []);
    assert.equal(adapt(input).current.dvs, null);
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
    let interval, observed, requests = 0;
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
        if (path === "/map_encounters" && ++requests === 1) return oldMap.promise;
        return {ok: true, json: () => next[path.slice(1)]};
    });
    connect(data => { observed = adapt(data); });
    stream.dispatchEvent(new MessageEvent("PlayerAvatar", {data: JSON.stringify(next.player_avatar)}));
    oldMap.resolve({ok: true, json: () => original.map_encounters});
    await new Promise(resolve => setImmediate(() => setImmediate(resolve)));
    assert.equal(requests, 2);
    assert.equal(observed.location, "Silver Cave Outside");
    assert.equal(observed.routes[0].columns.length, 3);

    // A dropped stream clears the opponent until a successful poll refreshes the panel.
    stream.onerror();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(observed.current, null);
    interval();
    await new Promise(resolve => setImmediate(() => setImmediate(resolve)));
    assert.equal(observed.current.name, "Ampharos");
});
