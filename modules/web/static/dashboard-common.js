// Shared by the dashboard pages (live, history, shinies, guide, profiles, play, settings and about.)

const numberFormat = new Intl.NumberFormat();
const percentFormat = new Intl.NumberFormat(undefined, {style: "percent", maximumFractionDigits: 1});
const timeFormat = new Intl.DateTimeFormat(undefined, {hour: "2-digit", minute: "2-digit", second: "2-digit"});
const hourFormat = new Intl.DateTimeFormat(undefined, {hour: "2-digit", minute: "2-digit"});
const dateTimeFormat = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"});

function $(id) {
    return document.getElementById(id);
}

function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
}

function spritePath(speciesName, shiny = false) {
    const fileName = speciesName
        .replaceAll("♂", "_m")
        .replaceAll("♀", "_f")
        .replaceAll("!", "em")
        .replaceAll("?", "qm")
        .replaceAll(/[^-_.()' a-zA-Z0-9]/g, "_");
    return `/static/sprites/pokemon/${shiny ? "shiny" : "normal"}/${encodeURIComponent(fileName)}.png`;
}

function sprite(speciesName, shiny = false) {
    return `<img src="${spritePath(speciesName, shiny)}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">`;
}

function formatDuration(seconds) {
    seconds = Math.max(0, Math.floor(seconds));
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor((seconds % 86400) / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    if (days > 0) return `${days}d ${hours}h`;
    if (hours > 0) return `${hours}h ${minutes}m`;
    if (minutes > 0) return `${minutes}m ${seconds % 60}s`;
    return `${seconds}s`;
}

function ago(isoTime) {
    if (!isoTime) return "never";
    return `${formatDuration((Date.now() - new Date(isoTime).getTime()) / 1000)} ago`;
}

function niceMax(value) {
    if (value <= 5) return 5;
    const magnitude = Math.pow(10, Math.floor(Math.log10(value)));
    for (const step of [1, 1.2, 1.6, 2, 2.4, 3, 4, 5, 6, 8, 10]) {
        if (step * magnitude >= value) return step * magnitude;
    }
    return 10 * magnitude;
}

const TOOLTIP_SCREEN_MARGIN_PX = 8;

/**
 * Shows a chart's tooltip, centred above a point of the chart but never past the edge of the screen.
 *
 * @param centre  Where the point is across the chart, from 0 (left) to 1 (right)
 * @param top     The tooltip's lower edge, in pixels from the top of the chart
 */
function showTooltip(tooltip, html, centre, top) {
    tooltip.innerHTML = html;
    tooltip.style.display = "block";
    const chart = tooltip.offsetParent.getBoundingClientRect();
    const halfWidth = tooltip.offsetWidth / 2;
    const leftmost = TOOLTIP_SCREEN_MARGIN_PX + halfWidth - chart.left;
    const rightmost = document.documentElement.clientWidth - TOOLTIP_SCREEN_MARGIN_PX - halfWidth - chart.left;
    tooltip.style.left = `${Math.max(leftmost, Math.min(centre * chart.width, rightmost))}px`;
    tooltip.style.top = `${top}px`;
}

// An open tooltip's position only fits the screen it was opened on. Left open while a phone is turned
// upright, it would make the page wider than the screen.
window.addEventListener("resize", () => {
    document.querySelectorAll(".chart .tooltip").forEach(tooltip => tooltip.style.display = "none");
});

/**
 * Draws a bar chart into an <svg> (and hover tooltips into `tooltip`, a sibling element).
 *
 * @param bars       [{value, axisLabel (optional), tip (HTML)}]
 * @param options    {height, expected: [values] drawn as a dashed step line, markerIndex, markerLabel,
 *                    formatY: value => text, maxValue: a fixed top of the scale (to share it between charts)}
 */
function drawBarChart(svg, tooltip, bars, options = {}) {
    const width = svg.clientWidth || 600;
    const height = options.height || svg.clientHeight || 180;
    const left = 44, right = 4, top = 8, bottom = 22;
    const expected = options.expected || null;
    const formatY = options.formatY || (value => numberFormat.format(value));
    const maxValue = options.maxValue || niceMax(Math.max(...bars.map(b => b.value), ...(expected || [0]), 1));
    const plotWidth = width - left - right;
    const plotHeight = height - top - bottom;
    const slot = plotWidth / Math.max(1, bars.length);
    const gap = slot > 6 ? 2 : (slot > 3 ? 1 : 0);
    const barWidth = Math.min(48, Math.max(1, slot - gap));
    const y = value => top + plotHeight - (value / maxValue) * plotHeight;

    let html = "";
    for (let i = 0; i <= 4; i++) {
        const value = (maxValue / 4) * i;
        const yy = Math.round(y(value)) + 0.5;
        html += `<line class="grid-line" x1="${left}" x2="${width - right}" y1="${yy}" y2="${yy}"/>`;
        html += `<text class="axis-label" x="${left - 6}" y="${yy + 4}" text-anchor="end">${formatY(value)}</text>`;
    }

    bars.forEach((bar, i) => {
        const x = left + i * slot + (slot - barWidth) / 2;
        const barHeight = Math.max(0, (bar.value / maxValue) * plotHeight);
        if (bar.value > 0) {
            const r = Math.min(4, barWidth / 2, barHeight);
            const yTop = top + plotHeight - barHeight;
            const yBottom = top + plotHeight;
            html += `<path class="bar" data-index="${i}" d="M${x},${yBottom} L${x},${yTop + r} Q${x},${yTop} ${x + r},${yTop} L${x + barWidth - r},${yTop} Q${x + barWidth},${yTop} ${x + barWidth},${yTop + r} L${x + barWidth},${yBottom} Z"/>`;
        }
        if (bar.axisLabel !== undefined && bar.axisLabel !== null) {
            html += `<text class="axis-label" x="${x + barWidth / 2}" y="${height - 6}" text-anchor="middle">${escapeHtml(bar.axisLabel)}</text>`;
        }
    });

    if (expected) {
        let d = "";
        expected.forEach((value, i) => {
            const x0 = left + i * slot, x1 = x0 + slot, yy = y(value);
            d += `${i === 0 ? "M" : "L"}${x0},${yy} L${x1},${yy} `;
        });
        html += `<path class="expected" d="${d}"/>`;
    }

    if (options.markerIndex !== undefined && options.markerIndex !== null) {
        const x = Math.round(left + options.markerIndex * slot + slot / 2) + 0.5;
        html += `<line class="marker" x1="${x}" x2="${x}" y1="${top}" y2="${top + plotHeight}"/>`;
        if (options.markerLabel) {
            const anchor = x > width - 120 ? "end" : "start";
            html += `<text class="marker-label" x="${anchor === "end" ? x - 4 : x + 4}" y="${top + 10}" text-anchor="${anchor}">${escapeHtml(options.markerLabel)}</text>`;
        }
    }

    bars.forEach((bar, i) => {
        html += `<rect class="hit" data-index="${i}" x="${left + i * slot}" y="${top}" width="${slot}" height="${plotHeight}"/>`;
    });

    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.innerHTML = html;

    svg.querySelectorAll(".hit").forEach(rect => {
        rect.addEventListener("mouseenter", () => {
            const index = Number(rect.dataset.index);
            const bar = bars[index];
            showTooltip(tooltip, bar.tip, (left + index * slot + slot / 2) / width,
                Math.min(y(bar.value), y(expected ? expected[index] : 0)) - 6);
            svg.querySelectorAll(".bar").forEach(b => b.classList.toggle("hover", b.dataset.index === rect.dataset.index));
        });
        rect.addEventListener("mouseleave", () => {
            tooltip.style.display = "none";
            svg.querySelectorAll(".bar").forEach(b => b.classList.remove("hover"));
        });
    });
}

/**
 * A game picker for stats databases that several games write to (e.g. Yellow sharing Crystal's.)
 * It only shows up when the data names more than one game. The choice is kept in the page's URL
 * (`?game=Yellow`) and remembered per browser.
 *
 * @param emptyLabel  What "no game picked" means on this page ("Newest" or "All games").
 */
const GAME_STORAGE_KEY = "dashboard.game";

function selectedGame() {
    const fromUrl = new URLSearchParams(location.search).get("game");
    if (fromUrl !== null) return fromUrl;
    return localStorage.getItem(GAME_STORAGE_KEY) || "";
}

function withGame(url) {
    const game = selectedGame();
    return game ? `${url}?game=${encodeURIComponent(game)}` : url;
}

function renderGamePicker(data, emptyLabel, onChange) {
    const picker = $("game-picker");
    const games = data.games || [];
    picker.style.display = games.length > 1 ? "" : "none";
    if (games.length <= 1) return;
    const current = selectedGame();
    const options = [["", emptyLabel], ...games.map(game => [game, game])];
    const signature = options.map(o => o[0]).join("|");
    if (picker.dataset.signature !== signature) {
        picker.innerHTML = options.map(([value, label]) =>
            `<option value="${escapeHtml(value)}">${escapeHtml(label)}</option>`).join("");
        picker.dataset.signature = signature;
        picker.onchange = () => {
            localStorage.setItem(GAME_STORAGE_KEY, picker.value);
            const url = new URL(location.href);
            if (picker.value) url.searchParams.set("game", picker.value); else url.searchParams.delete("game");
            history.replaceState(null, "", url);
            document.querySelectorAll("#menu a[data-keep-game]").forEach(link => {
                const target = new URL(link.href);
                if (picker.value) target.searchParams.set("game", picker.value); else target.searchParams.delete("game");
                link.href = target.pathname + target.search;
            });
            onChange();
        };
    }
    picker.value = games.includes(current) ? current : "";
}

/**
 * The burger menu: a button at the start of the header's title row, and a drawer with the pages.
 *
 * @param activePage  "profiles", "live", "history", "shinies", "fights", "trainer", "guide", "play", "settings" or "about"
 */
const MENU_PAGES = [
    {section: "Data"},
    {page: "live", href: "/dashboard", label: "Live", icon: "●", keepGame: true},
    {page: "history", href: "/dashboard/history", label: "History", icon: "▤", keepGame: true},
    {page: "shinies", href: "/dashboard/shinies", label: "Shinies", icon: "★", keepGame: true},
    {page: "fights", href: "/dashboard/fights", label: "Fights", icon: "⚔", keepGame: true},
    {page: "trainer", href: "/dashboard/trainer", label: "Trainer", icon: "◓"},
    {page: "guide", href: "/dashboard/guide", label: "Guide", icon: "⚑"},
    {section: "Bot"},
    {page: "play", href: "/dashboard/play", label: "Play", icon: "▶"},
    {section: "Setup"},
    {page: "profiles", href: "/dashboard/profiles", label: "Profiles", icon: "◫"},
    {page: "settings", href: "/dashboard/settings", label: "Settings", icon: "⚙"},
    {page: "about", href: "/dashboard/about", label: "About", icon: "ⓘ"},
];

function initMenu(activePage) {
    const game = selectedGame();
    const links = MENU_PAGES.map(item => {
        if (item.section) return `<div class="menu-section">${escapeHtml(item.section)}</div>`;
        const href = item.keepGame && game ? `${item.href}?game=${encodeURIComponent(game)}` : item.href;
        const active = item.page === activePage;
        return `<a href="${escapeHtml(href)}"${item.keepGame ? " data-keep-game" : ""}${active ? ' class="active" aria-current="page"' : ""}>` +
            `<span class="icon" aria-hidden="true">${item.icon}</span>${escapeHtml(item.label)}</a>`;
    }).join("");

    const button = document.createElement("button");
    button.className = "menu-button";
    button.type = "button";
    button.setAttribute("aria-label", "Menu");
    button.setAttribute("aria-expanded", "false");
    button.setAttribute("aria-controls", "menu");
    button.innerHTML = '<svg viewBox="0 0 18 18" aria-hidden="true"><path d="M2 4.5h14M2 9h14M2 13.5h14" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
    document.querySelector("header .title-row").prepend(button);

    const backdrop = document.createElement("div");
    backdrop.className = "menu-backdrop";
    backdrop.hidden = true;
    const menu = document.createElement("nav");
    menu.className = "menu";
    menu.id = "menu";
    menu.setAttribute("aria-label", "Pages");
    menu.inert = true;
    menu.innerHTML = `<div class="menu-head"><span>PokéBot Gen2</span><button type="button" aria-label="Close menu">×</button></div>${links}<div class="menu-foot" id="menu-foot"></div>`;
    document.body.append(backdrop, menu);

    function setOpen(open) {
        menu.classList.toggle("open", open);
        menu.inert = !open;
        backdrop.hidden = !open;
        button.setAttribute("aria-expanded", String(open));
        if (open) menu.querySelector("a.active, a")?.focus();
        else if (menu.contains(document.activeElement)) button.focus();
    }
    button.addEventListener("click", () => setOpen(!menu.classList.contains("open")));
    // Hide "Play" for accounts that may not play (the server refuses them anyway).
    fetch("/dashboard_access", {cache: "no-store"}).then(r => r.ok ? r.json() : null).then(access => {
        if (access && access.play === false) menu.querySelector('a[href="/dashboard/play"]')?.remove();
    }).catch(() => {});
    // Every page's title says which profile it shows; pages that don't get it from their own data
    // (Trainer, Guide) take it from here.
    // With a password (dashboard.py's login), the menu also has "Log out".
    fetch("/dashboard_about", {cache: "no-store"}).then(r => r.ok ? r.json() : null).then(info => {
        const element = $("profile");
        if (info?.profile && element && !element.textContent) element.textContent = `· ${info.profile}`;
        if (info?.login) {
            const logout = document.createElement("a");
            logout.href = "/dashboard_login";
            logout.innerHTML = '<span class="icon" aria-hidden="true">⎋</span>Log out';
            logout.addEventListener("click", async event => {
                event.preventDefault();
                await fetch("/dashboard_logout", {method: "POST", headers: {"X-Dashboard": "1"}}).catch(() => {});
                location.href = "/dashboard_login";
            });
            $("menu-foot").before(logout);
        }
    }).catch(() => {});
    backdrop.addEventListener("click", () => setOpen(false));
    menu.querySelector(".menu-head button").addEventListener("click", () => setOpen(false));
    document.addEventListener("keydown", event => {
        if (event.key === "Escape" && menu.classList.contains("open")) setOpen(false);
    });

    initStatusBar();
}

/**
 * The note at the top of the Live, History, Shinies and Fights pages while the profile has no stats
 * database yet (the bot creates it at its first start.)
 */
function renderNoDatabaseNote(data) {
    let note = $("no-database");
    if (!data?.no_database) {
        if (note) note.style.display = "none";
        return;
    }
    if (!note) {
        note = document.createElement("div");
        note.className = "banner info";
        note.id = "no-database";
        note.innerHTML = "<strong>No statistics yet.</strong> The bot creates this profile's stats database " +
            "(<code>stats.db</code>) when it first starts. This page fills in by itself from then on.";
        document.querySelector("header").after(note);
    }
    note.style.display = "block";
}

/** What an empty encounter table or chart says: by default only shinies were stored before. */
const NO_LOGGED_ENCOUNTERS_HTML = 'No logged encounters yet. With <a href="/dashboard/settings#statistics">Log every ' +
    'encounter</a> off, only shinies are stored.';

/** A map name for people: "ROUTE_29" (stats database) and "Route29" (the bot's API) both become "Route 29". */
function prettyMap(name) {
    if (!name) return "";
    if (/[a-z]/.test(name) && !name.includes("_")) {
        return name.replace(/([a-z])([A-Z0-9])/g, "$1 $2").replace(/([A-Za-z])(\d)/g, "$1 $2");
    }
    return name.toLowerCase().split("_").map(word => word.charAt(0).toUpperCase() + word.slice(1)).join(" ");
}

/**
 * The status bar at the top of every page (built by initMenu()): what the bot is doing (its mode
 * and speed, from the bot's HTTP API), the newest encounter (from the stats database), and on the
 * right what this page has to say (the page's own `.status` line from its header is moved there.)
 *
 * Pages that change the bot's mode or speed call refreshStatusBar() afterwards.
 */
const STATUS_BAR_INTERVAL_MS = 5000;
// After this long without an encounter, the Live page and the status bar show it in yellow.
const NO_ENCOUNTER_AFTER_SECONDS = 5 * 60;

// What the coloured dots mean, on every page (their tooltip.)
const DOT_MEANING = {
    live: "Green: working and up to date.",
    idle: "Yellow: waiting (the bot is in Manual mode, or no encounter for a while), or showing what was there before.",
    error: "Red: something is wrong. The text next to it says what.",
};
const statusBar = {emulator: undefined, emulatorError: null, status: null, statusError: null, timer: null};

function initStatusBar() {
    const bar = document.createElement("div");
    bar.className = "botbar";
    bar.id = "botbar";
    bar.innerHTML = `
        <div class="botbar-item" id="botbar-bot" title="The bot's mode, from its HTTP API">
            <span class="dot" id="botbar-bot-dot"></span><span class="label">Mode</span><span class="value" id="botbar-mode">…</span>
        </div>
        <div class="botbar-item" title="Emulation speed. ${SPEED_TOOLTIP}">
            <span class="label">Speed</span><span class="value" id="botbar-speed">…</span>
        </div>
        <div class="botbar-item botbar-encounter" id="botbar-encounter">
            <span class="label">Last encounter</span><span class="value" id="botbar-last">…</span>
        </div>
        <div class="botbar-page" id="botbar-page"></div>`;
    const main = document.querySelector("main") || document.body;
    main.prepend(bar);
    // The page's own status line becomes the page's part of the bar.
    const pageStatus = document.querySelector("header .status");
    if (pageStatus) $("botbar-page").append(pageStatus);

    refreshStatusBar();
    setInterval(() => { if (!document.hidden) refreshStatusBar(); }, STATUS_BAR_INTERVAL_MS);
    setInterval(renderStatusBar, 1000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshStatusBar(); });
}

async function refreshStatusBar() {
    const [emulator, status] = await Promise.allSettled([
        botRequest("emulator"),
        fetch(withGame("/dashboard_status"), {cache: "no-store"}).then(response => {
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            return response.json();
        }),
    ]);
    // The bot answers `null` while its emulator is still starting.
    statusBar.emulator = emulator.status === "fulfilled" ? emulator.value : null;
    statusBar.emulatorError = emulator.status === "rejected" ? emulator.reason : null;
    statusBar.status = status.status === "fulfilled" ? status.value : statusBar.status;
    statusBar.statusError = status.status === "rejected" ? status.reason.message : null;
    renderStatusBar();
}

/**
 * Why the bot's HTTP API (/bot/...) didn't answer, for people: a short text for the status line,
 * a longer one for its tooltip (with the technical error last), and where to fix it.
 */
function botProblem(error) {
    if (error?.status === 503) {
        return {
            short: "Bot API off",
            long: "The bot's HTTP server is turned off, so the dashboard can't ask the bot anything. " +
                "Turn on Bot API on the Settings page, then restart the bot.",
            href: "/dashboard/settings#bot-api",
        };
    }
    return {
        short: "Bot offline",
        long: "The bot isn't answering: it isn't running, or is still starting. Start it under Services on the " +
            "Settings page (on a PC: python pokebot.py). If it is running, check that Bot API is on." +
            (error?.message ? `\n\n${error.message}` : ""),
        href: "/dashboard/settings",
    };
}

/** The one label for an emulation speed (a number, or the strings the run options use). 0 is unthrottled. */
function speedText(speed) {
    return Number(speed) === 0 ? "Max" : `${speed}×`;
}

const SPEED_TOOLTIP = "Max: as fast as the computer can emulate (unthrottled).";

/** Gives every dot on the page the tooltip of its colour. */
function explainDots() {
    document.querySelectorAll(".dot").forEach(dot => {
        const kind = ["live", "idle", "error"].find(name => dot.classList.contains(name));
        const title = kind ? DOT_MEANING[kind] : "";
        if (dot.title !== title) dot.title = title;
    });
}

/** The note at the top of every page after the bot has stopped by itself, until it hunts again. */
function renderStopAlert() {
    const alert = statusBar.status?.alert;
    let note = $("stop-alert");
    if (!alert || (statusBar.emulator && statusBar.emulator.bot_mode !== "Manual")) {
        if (note) note.style.display = "none";
        return;
    }
    if (!note) {
        note = document.createElement("div");
        note.className = "banner";
        note.id = "stop-alert";
        note.setAttribute("role", "status");
        document.querySelector("header")?.after(note);
    }
    const text = `<strong>The bot has stopped</strong> (${escapeHtml(ago(alert.at))}). ${escapeHtml(alert.reason)}` +
        (alert.is_waiting ? " The Discord message about this could not be sent yet." : "");
    if (note.dataset.text !== text) {
        note.dataset.text = text;
        note.innerHTML = text;
    }
    note.style.display = "block";
}

function renderStatusBar() {
    explainDots();
    renderStopAlert();
    if (!$("botbar")) return;
    const emulator = statusBar.emulator;
    if (emulator === undefined) return;
    const botDot = $("botbar-bot-dot");
    if (emulator) {
        botDot.className = emulator.bot_mode === "Manual" ? "dot idle" : "dot live";
        $("botbar-mode").textContent = emulator.bot_mode;
        $("botbar-speed").textContent = speedText(emulator.emulation_speed);
        $("botbar-bot").title = emulator.current_message
            ? `The bot's mode. Now: ${emulator.current_message}`
            : "The bot's mode";
    } else {
        $("botbar-speed").textContent = "–";
        if (statusBar.emulatorError) {
            const problem = botProblem(statusBar.emulatorError);
            botDot.className = "dot error";
            $("botbar-mode").innerHTML = `<a href="${problem.href}">${escapeHtml(problem.short)}</a>`;
            $("botbar-bot").title = problem.long;
        } else {
            botDot.className = "dot idle";
            $("botbar-mode").textContent = "Starting…";
            $("botbar-bot").title = "The bot is starting.";
        }
    }

    const last = statusBar.status?.last_encounter;
    const lastElement = $("botbar-last");
    const encounter = $("botbar-encounter");
    if (!statusBar.status) {
        lastElement.textContent = statusBar.statusError ? "Stats not readable" : "…";
        encounter.title = statusBar.statusError ? `Can't read the stats database: ${statusBar.statusError}` : "";
        return;
    }
    if (!last) {
        lastElement.textContent = "None yet";
        encounter.title = "";
        return;
    }
    const secondsSince = (Date.now() - new Date(last.time).getTime()) / 1000;
    const signature = `${last.encounter_id}`;
    if (lastElement.dataset.signature !== signature) {
        lastElement.dataset.signature = signature;
        lastElement.innerHTML = `${sprite(last.species_name, last.is_shiny)}` +
            `<span class="species${last.is_shiny ? " shiny" : ""}">${escapeHtml(last.species_name)}</span>` +
            `${last.is_shiny ? ' <span class="badge shiny">Shiny</span>' : ""}` +
            ` <span class="muted">Lv. ${last.level}</span>` +
            ` <span class="muted" id="botbar-ago"></span>`;
        const details = [
            `Encounter #${last.encounter_id}`,
            dateTimeFormat.format(new Date(last.time)),
            last.map ? prettyMap(last.map) : null,
            last.game,
            `DV sum ${last.dv_sum}`,
            statusBar.status.phase_encounters !== null ? `${numberFormat.format(statusBar.status.phase_encounters)} encounters this phase` : null,
        ].filter(Boolean);
        encounter.title = details.join(" · ");
    }
    const place = last.map ? ` · ${prettyMap(last.map)}` : "";
    $("botbar-ago").textContent = `· ${ago(last.time)}${place}`;
    encounter.classList.toggle("idle", secondsSince >= NO_ENCOUNTER_AFTER_SECONDS);
}

/**
 * Calls the control helper (through dashboard.py's /control/...), or with `prefix` "bot" the bot's
 * own HTTP API (/bot/...). Returns the JSON answer (null for an empty one), or throws an Error
 * with its message.
 */
async function controlRequest(path, body, prefix = "control") {
    const options = body === undefined ? {} : {
        method: "POST",
        // Both custom headers: X-Dashboard for dashboard.py, X-Pokebot for the bot's own server.
        headers: {"Content-Type": "application/json", "X-Dashboard": "1", "X-Pokebot": "1"},
        body: JSON.stringify(body),
    };
    const response = await fetch(`/${prefix}/${path}`, {cache: "no-store", ...options});
    let data = null;
    const text = await response.text();
    if (text) {
        try {
            data = JSON.parse(text);
        } catch (error) {
            if (response.ok) return text;
            throw requestError(response.status, response.status === 502
                ? "The web server in front of the dashboard answered with HTTP 502: the dashboard may be restarting, or not running."
                : (text.length < 300 && !text.includes("<") ? text : `The dashboard answered with HTTP ${response.status}.`));
        }
    }
    if (!response.ok || data?.ok === false) {
        throw requestError(response.status, data?.error || `HTTP ${response.status}`);
    }
    return data;
}

function requestError(status, message) {
    const error = new Error(message);
    error.status = status;
    return error;
}

/**
 * Whether a request may have reached the server although its answer got lost: the connection broke
 * (fetch() throws a TypeError without a status), or the web server in front answered 502/504.
 */
function isLostReply(error) {
    return !error.status || error.status === 502 || error.status === 504;
}

function dvText(dvs) {
    return `${dvs.hp}/${dvs.attack}/${dvs.defense}/${dvs.speed}/${dvs.special}`;
}

function recordHtml(label, record, valueText, detailText) {
    if (!record) {
        return `<div class="record"><div><div class="label">${label}</div><div class="value">–</div></div></div>`;
    }
    return `<div class="record" title="Encounter #${record.encounter_id}, ${dateTimeFormat.format(new Date(record.time))}">
        ${sprite(record.species_name)}
        <div style="min-width: 0">
            <div class="label">${label}</div>
            <div class="value">${valueText}</div>
            <div class="detail">${escapeHtml(record.species_name)} · ${detailText}</div>
        </div>
    </div>`;
}

// The record tiles for one set of records (the current phase's, or all of them.)
// `streak` is the phase's longest streak, if there is one to show.
function recordsHtml(records, streak = null) {
    const closest = records.closest_to_shiny;
    return [
        recordHtml("Best DV sum", records.best_dv_sum,
            records.best_dv_sum ? `${records.best_dv_sum.dv_sum} / 75` : "",
            records.best_dv_sum ? dvText(records.best_dv_sum.dvs) : ""),
        recordHtml("Closest to shiny", closest,
            closest ? `${closest.shiny_value} away` : "",
            closest ? `${closest.dvs_off} of 4 DVs off · ${dvText(closest.dvs)}` : ""),
        recordHtml("Worst DV sum", records.worst_dv_sum,
            records.worst_dv_sum ? `${records.worst_dv_sum.dv_sum} / 75` : "",
            records.worst_dv_sum ? dvText(records.worst_dv_sum.dvs) : ""),
        `<div class="record"><div><div class="label">Near misses (1 DV off)</div><div class="value">${numberFormat.format(records.near_misses)}</div>
            <div class="detail">${streak ? `Longest streak: ${numberFormat.format(streak.value)} ${escapeHtml(streak.species_name)}` : `of ${numberFormat.format(records.logged_encounters)} logged`}</div></div></div>`,
    ].join("");
}

/** Calls the bot's own HTTP API through the dashboard (/bot/...). */
function botRequest(path, body) {
    return controlRequest(path, body, "bot");
}

// --- Messages and the page's status line (shared by the Profiles, Play and Settings pages) -----

function showMessage(id, kind, text) {
    const element = $(id);
    if (!element) return;
    element.className = `message ${kind}`;
    element.textContent = text;
}

/** Like showMessage(), with HTML (only for text built here, with every value escaped). */
function showMessageHtml(id, kind, html) {
    const element = $(id);
    if (!element) return;
    element.className = `message ${kind}`;
    element.innerHTML = html;
}

function clearMessage(id) {
    const element = $(id);
    if (!element) return;
    element.className = "message";
    element.textContent = "";
}

/** The page's part of the status bar: one short line (`details`, such as an error, as its tooltip.) */
function setStatus(kind, text, details = "") {
    $("status-dot").className = `dot ${kind}`;
    $("status-text").textContent = text;
    $("status-text").title = details;
}

const sleep = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));

// --- Things more than one page needs -----------------------------------------------------------

/** Save games and mGBA save states, as the Profiles page accepts them (`accept` of a file input). */
const SAVE_FILE_ACCEPT = ".sav,.ss0,.ss1,.ss2,.ss3,.ss4,.ss5,.ss6,.ss7,.ss8,.ss9,.png";

/** A file from an <input type="file">, as base64 (for the control helper's uploads). */
function readFileAsBase64(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result.split(",", 2)[1] || "");
        reader.onerror = () => reject(new Error(`Could not read ${file.name}.`));
        reader.readAsDataURL(file);
    });
}

const SERVICE_LABELS = {
    "pokebot": "Bot",
    "pokebot-dashboard": "Dashboard",
    "pokebot-control": "Control helper",
};

/** Where the Settings page shows a service's log. */
function serviceLogLink(service) {
    return `<a href="/dashboard/settings?log=${encodeURIComponent(service)}">${escapeHtml(SERVICE_LABELS[service] || service)} log</a>`;
}

/**
 * The card a page shows when the control helper can't be reached, so nothing can be changed.
 *
 * @param what  "Settings" or "Profiles"
 */
function renderUnavailableCard(card, what, reason) {
    card.innerHTML = `<h2>${escapeHtml(what)} can't be changed from here</h2>
        <p class="muted">${escapeHtml(reason)}</p>
        <p class="muted">The dashboard itself only reads. Changes go through its control helper
            (<code>control.py</code>), which runs as a separate service on the Raspberry Pi
            (<code>pokebot-control</code>). On a PC, start it with
            <code>python control.py &lt;profile&gt; --port 8890</code> and the dashboard with
            <code>--control http://127.0.0.1:8890</code>.</p>`;
    card.style.display = "";
}

// --- The popup: the one way the pages ask before doing something --------------------------------

function popupElement() {
    let popup = $("popup");
    if (popup) return popup;
    popup = document.createElement("dialog");
    popup.className = "popup";
    popup.id = "popup";
    popup.setAttribute("aria-labelledby", "popup-title");
    popup.innerHTML = `<div class="popup-head"><h2 id="popup-title"></h2>
            <button type="button" class="popup-close" aria-label="Close">×</button></div>
        <div id="popup-body"></div>
        <div class="actions" id="popup-actions" style="margin-top: 12px"></div>
        <div class="message" id="popup-message"></div>`;
    document.body.append(popup);
    popup.querySelector(".popup-close").addEventListener("click", () => popup.close());
    return popup;
}

/**
 * Opens the popup with a title, a body (HTML; escape every value) and buttons
 * ([{label, kind ("primary", "confirm" for something that can't be undone), action}]). A button's
 * action runs with all buttons disabled; what it throws is shown in the popup. A Cancel (or Close)
 * button is added.
 */
function openPopup(title, bodyHtml, buttons) {
    const popup = popupElement();
    $("popup-title").textContent = title;
    $("popup-body").innerHTML = bodyHtml;
    clearMessage("popup-message");
    $("popup-actions").innerHTML = "";
    for (const {label, kind, action} of buttons) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `action ${kind || ""}`;
        button.textContent = label;
        button.addEventListener("click", async () => {
            const all = $("popup-actions").querySelectorAll("button");
            all.forEach(b => b.disabled = true);
            try {
                await action();
            } catch (error) {
                showMessage("popup-message", "error", error.message);
            } finally {
                all.forEach(b => b.disabled = false);
            }
        });
        $("popup-actions").append(button);
    }
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "action";
    cancel.textContent = buttons.length ? "Cancel" : "Close";
    cancel.addEventListener("click", () => popup.close());
    $("popup-actions").append(cancel);
    if (!popup.open) popup.showModal();
    $("popup-body").querySelector("input")?.focus();
}

function closePopup() {
    $("popup")?.close();
}

/** Asks in the popup; resolves to true if `label` was clicked, false if it was cancelled. */
function confirmAction(title, bodyHtml, label, kind = "primary") {
    return new Promise(resolve => {
        let answered = false;
        openPopup(title, bodyHtml, [{label, kind, action: async () => {
            answered = true;
            closePopup();
            resolve(true);
        }}]);
        $("popup").addEventListener("close", () => { if (!answered) resolve(false); }, {once: true});
    });
}

// --- Restarting: the same question, messages and reconnect polling on every page ---------------

/** The services' state from the control helper (null if it can't be reached). */
async function serviceStates() {
    try {
        const status = await controlRequest("status");
        return Object.fromEntries((status.services || []).map(service => [service.name, service]));
    } catch (error) {
        return null;
    }
}

/**
 * Restarts the bot (after asking), and waits until it runs again. The bot saves its state when it
 * stops, and resumes the mode and speed it had.
 *
 * @param messageId  Where to say what is going on.
 * @param reason     Why it should restart (HTML), shown in the question.
 * @return Whether the bot was restarted and came back.
 */
async function restartBot(messageId, reason = "") {
    const sure = await confirmAction("Restart the bot?",
        `${reason ? `<p>${reason}</p>` : ""}<p>The bot saves its state when it stops, and carries on with the same
            mode and speed. This takes a few seconds.</p>`,
        "Restart the bot");
    if (!sure) return false;
    const before = (await serviceStates())?.pokebot;
    showMessage(messageId, "warn", "The bot is restarting…");
    try {
        await controlRequest("service/pokebot/restart", {});
    } catch (error) {
        showMessage(messageId, "error", error.message);
        return false;
    }
    const started = Date.now();
    while (Date.now() - started < 120000) {
        await sleep(2000);
        const now = (await serviceStates())?.pokebot;
        // A new start time: it really restarted (and isn't the old process, still stopping).
        if (now && now.active === "active" && (!before || now.since !== before.since)) {
            showMessage(messageId, "ok", "The bot has restarted.");
            refreshStatusBar();
            return true;
        }
        if (now && now.active === "failed") break;
    }
    showMessageHtml(messageId, "error", `The bot hasn't come back. See the ${serviceLogLink("pokebot")}.`);
    refreshStatusBar();
    return false;
}

/** The profile in profiles/_service.env, as the dashboard reads it (null if it can't be reached.) */
async function activeProfile() {
    try {
        const about = await (await fetch("/dashboard_about", {cache: "no-store"})).json();
        return about.active_profile ?? null;
    } catch (error) {
        return null;
    }
}

/**
 * Makes `name` the active profile and restarts the bot, the dashboard and the control helper, then
 * waits for all three to come back with it and reloads the page. The answer can get lost while they
 * restart: then the dashboard is asked whether the profile was switched before saying it failed.
 *
 * @return {restarting: [...]} as /profiles/activate answers. Throws if it didn't switch.
 */
async function restartAll(name, restart, messageId) {
    let result;
    try {
        result = await controlRequest("profiles/activate", {name, restart});
    } catch (error) {
        if (!isLostReply(error)) throw error;
        showMessage(messageId, "warn", "No answer: checking whether the profile was switched…");
        let active = null;
        for (let i = 0; i < 10 && active === null; i++) {
            active = await activeProfile();
            if (active === null) await sleep(1500);
        }
        if (active !== name) throw error;
        result = {restarting: restart ? ["pokebot", "pokebot-dashboard", "pokebot-control"] : []};
    }
    if (result.restarting.length) await waitForProfile(name, result.restarting, messageId);
    return result;
}

/** Waits until the services in `services` run with profile `name`, then reloads the page. */
async function waitForProfile(name, services, messageId) {
    const back = {};
    const checks = {
        "pokebot-dashboard": async () => (await (await fetch("/dashboard_about", {cache: "no-store"})).json()).profile === name,
        "pokebot-control": async () => (await controlRequest("status")).profile === name,
        "pokebot": async () => {
            try {
                const emulator = await botRequest("emulator");
                return emulator?.profile?.name === name;
            } catch (error) {
                // Without the bot's HTTP API, systemd's word has to do.
                if (error.status !== 503) throw error;
                return (await serviceStates())?.pokebot?.active === "active";
            }
        },
    };
    const progress = () => services.map(service =>
        `${SERVICE_LABELS[service] || service}: ${back[service] ? "back" : "restarting…"}`).join(" · ");
    showMessage(messageId, "warn", progress());
    await sleep(3000);
    const started = Date.now();
    while (Date.now() - started < 120000) {
        for (const service of services) {
            if (back[service] || !checks[service]) {
                back[service] = true;
                continue;
            }
            try {
                back[service] = await checks[service]();
            } catch (error) {
                back[service] = false;
            }
        }
        showMessage(messageId, "warn", progress());
        if (services.every(service => back[service])) {
            location.reload();
            return;
        }
        await sleep(2000);
    }
    const missing = services.filter(service => !back[service]);
    showMessageHtml(messageId, "error",
        `${missing.map(service => escapeHtml(SERVICE_LABELS[service] || service)).join(", ")} `
        + `${missing.length === 1 ? "hasn't" : "haven't"} come back with ${escapeHtml(name)} after two minutes. `
        + `See the ${missing.map(serviceLogLink).join(", ")} on the Settings page.`);
}
