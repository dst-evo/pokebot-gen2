import {adapt} from "./adapter.js";
import {connect} from "./connection.js";
import pokemonSprite from "./component/pokemon-sprite.js";
import config from "./config.js";

const ROWS_PER_PAGE = 7;
const LOG_ROWS = 10;
const LONG_LOCATION = 20;
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

const $ = id => document.getElementById(id);
const number = new Intl.NumberFormat("en-US", {maximumFractionDigits: 1});
const percent = new Intl.NumberFormat("en-US", {style: "percent", maximumFractionDigits: 1});
const clock = new Intl.DateTimeFormat("en-GB", {timeStyle: "medium"});
const hidden = new Set(Array.isArray(config.hide) ? config.hide : []);
const pageSeconds = Math.max(3, Number(config.pageSeconds) || 10);
let view;

function element(tag, className, ...children) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.append(...children);
    return node;
}

const span = (text, className) => element("span", className, text);
const show = (value, format = number) => value === null ? "–" : format.format(value);
const heading = title => element("h2", "", title);
const plural = (n, unit) => n + " " + unit + (n === 1 ? "" : "s");

function duration(ms) {
    if (ms === null) return "–";
    const minutes = Math.floor(Math.max(0, ms) / MINUTE);
    if (minutes < 60) return minutes + " min";
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return hours + " hr " + minutes % 60 + " min";
    return plural(Math.floor(hours / 24), "day") + ", " + hours % 24 + " hr";
}

function shortDuration(ms) {
    if (ms === null) return "–";
    if (ms < HOUR) return Math.max(0, Math.floor(ms / MINUTE)) + " min";
    if (ms < 2 * DAY) return Math.floor(ms / HOUR) + " hr";
    return number.format(Math.floor(ms / DAY * 10) / 10) + " d";
}

// Update only the panel that changed, so the clock doesn't reload the sprites in every row.
const rendered = new Map();
function panel(id, data, build) {
    const node = $(id);
    node.hidden = hidden.has(id);
    if (node.hidden) return;
    const key = JSON.stringify(data);
    if (rendered.get(id) === key) return;
    node.replaceChildren(...build(data));
    rendered.set(id, key);
}

function table(columns, rows) {
    return element("table", "",
        element("thead", "", element("tr", "", ...columns.map(c => element("th", "", c)))),
        element("tbody", "", ...rows.map(({className = "", cells}) =>
            element("tr", className, ...cells.map(cell => cell instanceof Element && cell.tagName === "TD"
                ? cell : element("td", "", cell))))));
}

function party(members) {
    return members.map(mon => element("div", "member", pokemonSprite(mon),
        ...(mon.level ? [span("L" + mon.level, "level")] : [])));
}

function encounterPage(rows) {
    const pages = Math.max(1, Math.ceil(rows.length / ROWS_PER_PAGE));
    const page = Math.floor(Date.now() / (1000 * pageSeconds)) % pages;
    return rows.slice(page * ROWS_PER_PAGE, (page + 1) * ROWS_PER_PAGE);
}

function encounters(rows) {
    const twoLines = (value, detail) => element("td", "", value, element("small", "", detail));
    const columns = ["", "Probability", "Phase encounters", "Total encounters", "✦ Shinies", "✦ Needed"];
    return [table(columns, rows.map(row => ({cells: [
        pokemonSprite(row),
        row.rate === null ? "–" : number.format(row.rate) + "%",
        twoLines(number.format(row.phase), row.share === null ? "" : percent.format(row.share)),
        twoLines(number.format(row.total), row.average ? "✦ 1/" + number.format(row.average) : ""),
        twoLines(number.format(row.shinies), row.missed ? "(" + row.missed + " missed)" : ""),
        show(row.needed),
    ]})))];
}

function shinies(rows) {
    return [heading("Last shinies"),
        table(["Ago", "", "Phase", "Total"], rows.map(mon => ({
            className: mon.missed ? "missed" : "",
            cells: [mon.ago, pokemonSprite(mon), show(mon.phase), show(mon.total)],
        })))];
}

// The same marks as on the dashboard: green for a DV that a shiny could have.
function dvCells({dvs, dvMatches}) {
    if (!dvs) return Array(5).fill("–");
    return dvs.map((dv, i) => span(String(dv), dvMatches[i] ? "dv hit" : "dv"));
}

function lastEncounters(rows) {
    return [heading("Last encounters"),
        table(["", "HP", "Atk", "Def", "Spd", "Spc", "Sum"], rows.map(mon => ({
            className: mon.shiny ? "shiny" : "",
            cells: [pokemonSprite(mon), ...dvCells(mon), show(mon.dvSum ?? null)],
        })))];
}

function stat(label, ...value) {
    return element("div", "stat", span(label), element("strong", "", ...value));
}

function withSprite(record, prefix = "") {
    if (!record) return ["–"];
    return [...(record.name ? [pokemonSprite({name: record.name})] : []), prefix + number.format(record.value)];
}

function phase(data) {
    return [heading("Phase"), element("div", "stats",
        stat("Time", data.time),
        stat("Encounters", show(data.encounters)),
        stat("Probability", show(data.probability, percent)),
        stat("Streak", ...withSprite(data.streak, "× ")),
        stat("Best DVs", ...withSprite(data.best)),
        stat("Worst DVs", ...withSprite(data.worst)))];
}

function lifetime(data) {
    return [heading("Lifetime"), element("div", "stats",
        stat("Dex", data.dex + (data.dexSize ? "/" + data.dexSize : "")),
        stat("Shinies", show(data.shinies)),
        stat("Total", show(data.encounters)),
        stat("Per hour", show(data.rate)),
        stat("Odds", data.average === null ? "–" : "1/" + number.format(data.average)),
        stat("Best DVs", ...withSprite(data.best)),
        stat("Longest", show(data.longest?.value ?? null)),
        stat("Shortest", show(data.shortest?.value ?? null)))];
}

// Everything that depends on the current time. Runs once a second and after new data.
function tick() {
    const now = Date.now();
    $("clock").textContent = clock.format(now);
    if (!view) return;
    const since = start => start === null ? null : now - start;
    $("hunting").hidden = hidden.has("hunting") || view.huntStart === null;
    $("hunt-time").textContent = duration(since(view.huntStart));
    panel("encounter-list", encounterPage(view.encounters), encounters);
    panel("shinies", view.shinies.slice(0, LOG_ROWS)
        .map(mon => ({...mon, ago: shortDuration(since(mon.time))})), shinies);
    panel("phase", view.phase && {...view.phase, time: duration(since(view.phase.start))},
        data => data ? phase(data) : [heading("Phase")]);
}

function render(data) {
    view = adapt(data);
    // Keep the last map and time of day while they are unknown, such as during a reset.
    if (view.period !== null) $("period").textContent = view.period;
    if (view.location) {
        $("location").textContent = view.location;
        $("location").classList.toggle("long", view.location.length > LONG_LOCATION);
    }
    $("party").hidden = !view.party.length;
    if (view.party.length) panel("party", view.party, party);
    panel("log", view.log.slice(0, LOG_ROWS), lastEncounters);
    panel("lifetime", view.lifetime, value => value ? lifetime(value) : [heading("Lifetime")]);
    tick();
}

function resize() {
    $("stage").style.transform = "translate(-50%, -50%) scale(" + Math.min(innerWidth / 1920, innerHeight / 1080) + ")";
}

$("time").hidden = hidden.has("clock");
$("encounters").hidden = hidden.has("encounters");
window.addEventListener("resize", resize);
resize();
render({});
setInterval(tick, 1000);
connect(render);
