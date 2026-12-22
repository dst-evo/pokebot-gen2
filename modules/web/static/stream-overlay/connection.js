const SOURCES = [
    "emulator", "player", "player_avatar", "party", "opponent", "map_encounters",
    "pokedex", "daycare", "stats", "encounter_rate", "encounter_log", "shiny_log",
];

export async function fetchJSON(key, request = fetch) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 4500);
    try {
        const response = await request("/" + key, {cache: "no-store", signal: controller.signal});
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
                    set(key, value);
                } else if (key === "map_encounters" && data.player_avatar) {
                    // A warp can invalidate this table while its request is still running.
                    refresh([key]);
                }
            });
        }
    }

    refresh(SOURCES);
    // Poll even with a working event stream. This restores state on reconnect and refreshes
    // Day Care, the clock and period-specific route tables that have no equivalent GB event.
    setInterval(() => refresh(SOURCES), 10000);
    if (!window.EventSource) return;
    const topics = ["WildEncounter", "Opponent", "Party", "PlayerAvatar", "GameState", "PerformanceData"];
    const events = new EventSource("/stream_events?" + topics.map(t => "topic=" + t).join("&"));
    events.onopen = () => refresh(SOURCES);
    events.onerror = () => set("opponent", null);
    function subscribe(topic, handler) {
        events.addEventListener(topic, event => {
            let value;
            try { value = JSON.parse(event.data); } catch { return; }
            handler(value);
        });
    }
    subscribe("Opponent", value => set("opponent", value));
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
        if (state !== "BATTLE") set("opponent", null);
        if (state === "OVERWORLD") refresh(["party", "daycare", "pokedex"]);
    });
    subscribe("WildEncounter", entry => {
        if (!entry?.pokemon) return;
        const recent = Array.isArray(data.encounter_log) ? data.encounter_log : [];
        // Unlogged encounters have a null ID, but still have a timestamp.
        const others = recent.filter(e =>
            e?.encounter_id !== entry.encounter_id || e?.encounter_time !== entry.encounter_time);
        set("encounter_log", [entry, ...others].slice(0, 10));
        refresh(entry.pokemon.is_shiny ? ["stats", "shiny_log"] : ["stats"]);
    });
}
