const SOURCES = [
    "player", "player_avatar", "party", "map_encounters",
    "stats", "encounter_rate", "encounter_log", "shiny_log", "guide",
];

// Several games can share a statistics database. The encounters have to be from this one.
const PARAMETERS = {encounter_log: "?current_game=true"};
const LOG_LENGTH = 10;

// How often to check whether something has to be loaded again.
const CHECK_MS = 10000;
// With a working event stream, everything is only loaded again every this many checks, for what has no
// event: the time of day, and anything an event got lost for.
const CHECKS_PER_RELOAD = 6;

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
    // Keys to load again as soon as the request that is on its way has been answered.
    const again = new Set();
    // Keys to load again with the next check.
    const later = new Set();
    let live = [];
    let shinyBattle = false;
    let lastEvent = -Infinity;
    let checks = 0;
    let frame;
    function set(key, value) {
        revisions[key] = (revisions[key] || 0) + 1;
        data[key] = value;
        if (!frame) frame = requestAnimationFrame(() => {
            frame = null;
            render(data);
        });
    }

    function load(key) {
        loading.add(key);
        const revision = revisions[key];
        fetchJSON(key).then(value => {
            loading.delete(key);
            if (key === "encounter_log" && value === null) {
                // The encounters shown so far stay, so nothing else would say that the log is missing.
                later.add(key);
            } else if (revision === revisions[key]) {
                // Do not overwrite an event received while this snapshot was in flight.
                set(key, key === "encounter_log" ? mergeEncounters(list(value), live) : value);
            }
            if (again.delete(key)) load(key);
        });
    }

    // Something has changed. An answer that is still on its way may be from before that.
    function refresh(keys) {
        for (const key of keys) {
            if (loading.has(key)) again.add(key);
            else load(key);
        }
    }

    // The bot sends an event every second, so without one the stream is broken, even if it looks open.
    function check() {
        checks += 1;
        const everything = checks >= CHECKS_PER_RELOAD || Date.now() - lastEvent > CHECK_MS;
        if (everything) checks = 0;
        // Something that couldn't be loaded, such as during a reset, is tried again soon.
        const keys = SOURCES.filter(key => everything || later.has(key) || data[key] == null);
        later.clear();
        for (const key of keys) if (!loading.has(key)) load(key);
    }

    refresh(SOURCES);
    setInterval(check, CHECK_MS);
    if (!window.EventSource) return;
    const topics = ["WildEncounter", "Party", "PlayerAvatar", "GameState", "PerformanceData"];
    const events = new EventSource("/stream_events?" + topics.map(t => "topic=" + t).join("&"));
    events.onopen = () => {
        checks = 0;
        refresh(SOURCES);
    };
    // After a restart, the bot can run another game.
    events.onerror = () => {
        live = [];
        lastEvent = -Infinity;
    };
    function subscribe(topic, handler) {
        events.addEventListener(topic, event => {
            let value;
            try { value = JSON.parse(event.data); } catch { return; }
            lastEvent = Date.now();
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
        if (state !== "OVERWORLD") return;
        refresh(["party"]);
        if (!shinyBattle) return;
        // Whether it was caught, and which shinies are still needed. The bot may only write that down
        // a moment after the battle, so the next check loads it once more.
        shinyBattle = false;
        for (const key of ["stats", "shiny_log", "guide"]) {
            refresh([key]);
            later.add(key);
        }
    });
    subscribe("WildEncounter", entry => {
        if (!entry?.pokemon) return;
        live = mergeEncounters([entry], live);
        set("encounter_log", mergeEncounters(live, list(data.encounter_log)));
        shinyBattle = entry.pokemon.is_shiny === true;
        refresh(shinyBattle ? ["stats", "shiny_log"] : ["stats"]);
    });
}
