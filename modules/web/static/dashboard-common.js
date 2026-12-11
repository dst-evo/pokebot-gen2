// Shared by the dashboard pages (dashboard.html and dashboard-history.html.)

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
            tooltip.innerHTML = bar.tip;
            tooltip.style.left = `${(left + index * slot + slot / 2) / width * 100}%`;
            tooltip.style.top = `${Math.min(y(bar.value), y(expected ? expected[index] : 0)) - 6}px`;
            tooltip.style.display = "block";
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
            document.querySelectorAll("nav.pages a").forEach(link => {
                const target = new URL(link.href);
                if (picker.value) target.searchParams.set("game", picker.value); else target.searchParams.delete("game");
                link.href = target.pathname + target.search;
            });
            onChange();
        };
    }
    picker.value = games.includes(current) ? current : "";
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
