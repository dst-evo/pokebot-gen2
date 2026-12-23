const SOURCES = [
    "player", "player_avatar", "party", "map_encounters",
    "stats", "encounter_rate", "encounter_log", "shiny_log", "guide",
];

// Several games can share a statistics database. The encounters have to be from this one.
const PARAMETERS = {encounter_log: "?current_game=true"};
const LOG_LENGTH = 10;

const list = value => Array.isArray(value) ? value : [];
const sameEncounter = (a, b) => a?.encounter_id === b?.encounter_id
    && Date.parse(a?.encounter_time) === Date.parse(b?.encounter_time);

// With `log_encounters` off, the bot's log leaves out most encounters, so the ones from the event
// stream stay. If an encounter is in both, the logged one also has the outcome.
export function mergeEncounters(logged, live) {
    const unlogged = live.filter(entry => !logged.some(other => sameEncounter(entry, other)));
    return [...logged, ...unlogged]
        .sort((a, b) => Date.parse(b?.encounter_time) - Date.parse(a?.encounter_time))
        .slice(0, LOG_LENGTH);
}

export async function fetchJSON(key, request = fetch) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 4500);
    try {
        const url = "/" + key + (PARAMETERS[key] ?? "");
        const response = await request(url, {cache: "no-store", signal: controller.signal});
        return response.ok ? await response.json() : null;
    } catch {
        // A reset can leave a single route unavailable. Other panels still have useful data.
        return null;
    } finally {
        clearTimeout(timer);
    }
}

export function connect(render) {
    const data = {};
    const revisions = {};
    const loading = new Set();
    let live = [];
    let frame;
    function set(key, value) {
        revisions[key] = (revisions[key] || 0) + 1;
        data[key] = value;
        if (!frame) frame = requestAnimationFrame(() => {
            frame = null;
            render(data);
        });
    }

    function refresh(keys) {
        for (const key of keys) {
            if (loading.has(key)) continue;
            loading.add(key);
            const revision = revisions[key];
            fetchJSON(key).then(value => {
                loading.delete(key);
                // Do not overwrite an event received while this snapshot was in flight.
                if (revision === revisions[key]) {
                    set(key, key === "encounter_log" ? mergeEncounters(list(value), live) : value);
                } else if (key === "map_encounters" && data.player_avatar) {
                    // A warp can invalidate this table while its request is still running.
                    refresh([key]);
                }
            });
        }
    }

    refresh(SOURCES);
    // Poll even with a working event stream. This restores state on reconnect and refreshes
    // the period-specific route tables, which have no equivalent GB event.
    setInterval(() => refresh(SOURCES), 10000);
    if (!window.EventSource) return;
    const topics = ["WildEncounter", "Party", "PlayerAvatar", "GameState", "PerformanceData"];
    const events = new EventSource("/stream_events?" + topics.map(t => "topic=" + t).join("&"));
    events.onopen = () => refresh(SOURCES);
    // After a restart, the bot can run another game.
    events.onerror = () => { live = []; };
    function subscribe(topic, handler) {
        events.addEventListener(topic, event => {
            let value;
            try { value = JSON.parse(event.data); } catch { return; }
            handler(value);
        });
    }
    subscribe("Party", value => set("party", value));
    subscribe("PerformanceData", value => set("encounter_rate", value));
    subscribe("PlayerAvatar", value => {
        const previous = data.player_avatar?.map_name;
        if (previous !== value?.map_name) {
            set("player_avatar", value);
            set("map_encounters", null);
            if (value) refresh(["map_encounters"]);
        }
    });
    subscribe("GameState", state => {
        if (state === "OVERWORLD") refresh(["party"]);
    });
    subscribe("WildEncounter", entry => {
        if (!entry?.pokemon) return;
        live = mergeEncounters([entry], live);
        set("encounter_log", mergeEncounters(live, list(data.encounter_log)));
        refresh(entry.pokemon.is_shiny ? ["stats", "shiny_log"] : ["stats"]);
    });
}
