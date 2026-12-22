import {adapt} from "./adapter.js";
import {connect} from "./connection.js";
import pokemonSprite from "./component/pokemon-sprite.js";
import config from "./config.js";

const $ = id => document.getElementById(id);
const format = new Intl.NumberFormat("en-US", {maximumFractionDigits: 1});
const hidden = new Set(Array.isArray(config.hide) ? config.hide : []);
const pageSeconds = Math.max(3, Number(config.pageSeconds) || 10);
const start = Date.now();
const cycle = () => Math.floor((Date.now() - start) / (1000 * pageSeconds));
let view;

function element(tag, className, ...children) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.append(...children);
    return node;
}

const span = (text, cls) => element("span", cls, text);
const label = text => span(text, "label");
const heading = (title, note) => element("h2", "", title, span(note || ""));
const level = mon => mon.level ? "Lv. " + mon.level : "";
const monName = mon => span(mon.shiny ? "✦ " + mon.name : mon.name, mon.shiny ? "name shiny" : "name");

// Update only the panel that changed. In particular the clock and rate must not restart
// an encounter's entrance animation or reload sprites in every row.
const rendered = new Map();
function panel(id, data, build) {
    const node = $(id);
    node.hidden = hidden.has(id) || !data || data.length === 0;
    if (node.hidden) {
        rendered.delete(id);
        return;
    }
    const key = JSON.stringify(data);
    if (rendered.get(id) === key) return;
    node.replaceChildren(...build(data));
    rendered.set(id, key);
}

function party(members) {
    return members.map(mon => {
        const stat = element("div", "member", pokemonSprite(mon), span(mon.egg ? "Egg" : level(mon)));
        if (mon.maxHp && mon.hp !== null) {
            const meter = element("meter");
            meter.max = mon.maxHp;
            meter.low = mon.maxHp * 0.2;
            meter.high = mon.maxHp * 0.5;
            meter.optimum = mon.maxHp;
            meter.value = mon.hp;
            meter.setAttribute("aria-label", mon.name + " HP");
            stat.append(meter);
        }
        stat.classList.toggle("shiny", !!mon.shiny);
        return stat;
    });
}

function totals(stats) {
    return [["This phase", stats.phase], ["Encounters", stats.all], ["Per hour", stats.rate], ["Shinies", stats.shinies]]
        .filter(([, value]) => value !== null)
        .map(([title, value]) => element("div", "", label(title), element("strong", "", format.format(value))));
}

function current(mon) {
    const info = element("div", "focus", label("Opponent"), monName(mon), span(level(mon)));
    const labels = ["Atk", "Def", "Speed", "Special"];
    const values = (mon.dvs || []).map((n, i) =>
        element("div", "dv", label(labels[i]), element("strong", "", String(n))));
    return [pokemonSprite(mon, config.animate !== false), info, ...values];
}

function recent(rows, shiny = false) {
    const log = rows.slice(0, shiny ? 3 : 5).map(mon =>
        element("li", "", pokemonSprite(mon), monName(mon), span(level(mon)),
            span(shiny && mon.phase !== null ? format.format(mon.phase) : mon.location, "detail")));
    return [heading(shiny ? "✦ Shiny log" : "Recent encounters", shiny ? "Phase" : "Location"), element("ul", "", ...log)];
}

function routePage(tables) {
    const pages = tables.flatMap(table => {
        const chunks = [];
        for (let i = 0; i < table.rows.length; i += 7) {
            chunks.push({...table, rows: table.rows.slice(i, i + 7)});
        }
        return chunks;
    });
    if (!pages.length) return null;
    const page = cycle() % pages.length;
    return {...pages[page], counter: pages.length > 1 ? (page + 1) + " / " + pages.length : ""};
}

function routeTable({title, columns, rows, focus, counter}) {
    const head = element("tr", "", element("th", "", "Species"),
        ...columns.map((c, i) => element("th", i === focus ? "now" : "", c)));
    const body = rows.map(row => element("tr", "",
        element("td", "", pokemonSprite(row), span(row.name)),
        ...row.rates.map((rate, i) => element("td", i === focus ? "now" : "", rate ? format.format(rate) + "%" : "–"))));
    const note = title === "Fishing" ? "Per bite" : "Base rates";
    return [heading(title, [note, counter].filter(Boolean).join("  ·  ")),
        element("table", "", element("thead", "", head), element("tbody", "", ...body))];
}

function checklist({names, total}) {
    return [heading("Missing from Pokédex", format.format(total)),
        element("div", "targets", ...names.map(name => pokemonSprite({name})))];
}

function badges(rows) {
    const icons = rows.map(badge => {
        const img = element("img", badge.earned ? "" : "locked");
        img.src = "/static/sprites/badges/" + badge.name + ".png";
        img.alt = badge.name + (badge.earned ? " earned" : " missing");
        return img;
    });
    return [heading("Gym badges", rows.filter(b => b.earned).length + " / " + rows.length),
        element("div", "badges", ...icons)];
}

function daycare(mons) {
    const rows = mons.map(mon => element("div", "", pokemonSprite(mon), monName(mon)));
    return [heading("Day Care", mons.some(m => m.egg) ? "Egg ready" : ""), element("div", "parents", ...rows)];
}

function rotate() {
    if (!view) return;
    panel("routes", routePage(view.routes), routeTable);
    const targets = view.checklist;
    const from = targets.length ? 7 * (cycle() % Math.ceil(targets.length / 7)) : 0;
    panel("checklist", targets.length && {names: targets.slice(from, from + 7), total: targets.length}, checklist);
}

function render(data) {
    view = adapt(data, config);
    $("game").textContent = view.game || "Pokébot";
    $("location").textContent = view.location;
    $("period").textContent = view.period;
    $("mode").textContent = view.mode || "Connecting…";
    $("status").classList.toggle("offline", !view.mode);
    $("play-time").textContent = view.time ? "Play time  " + view.time : "";
    panel("party", view.party, party);
    panel("totals", view.totals, totals);
    panel("current", view.current, current);
    panel("encounters", view.log, rows => recent(rows));
    panel("shinies", view.shinies, rows => recent(rows, true));
    panel("badges", view.badges, badges);
    panel("daycare", view.daycare, daycare);
    rotate();
}

function resize() {
    $("stage").style.transform = "translate(-50%, -50%) scale(" + Math.min(innerWidth / 1920, innerHeight / 1080) + ")";
}

const clock = new Intl.DateTimeFormat("en-GB", {timeStyle: "medium"});
function updateTime() {
    $("clock").textContent = clock.format(Date.now());
    rotate();
}

$("clock").hidden = hidden.has("clock");
window.addEventListener("resize", resize);
resize();
updateTime();
setInterval(updateTime, 1000);
render({});
connect(render);
