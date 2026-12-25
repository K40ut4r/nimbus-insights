import { LineChart } from "./chart.js";
import { HOUR, hourly, nextSeries, pressureTrend, timeTicks, trendArrow, wetPeriods } from "./data.js";
import { ago, duration, texts } from "./i18n.js";
import { isReplay, viewAt, weekErrors } from "./replay.js";
import { animated } from "./spring.js";

const REFRESH_MS = 15_000;
const STEP_MS = 900; // one recorded hour, when replaying
const replaying = isReplay(location);
const $ = (id) => document.getElementById(id);

const state = { lang: firstLanguage(), quantity: "temperature", hours: 24, data: null, lost: false, empty: false };
let t = texts[state.lang];
let request = 0;
let recording = null;
let playing = 0;

function firstLanguage() {
  try {
    const saved = localStorage.getItem("nimbus-lang");
    if (saved in texts) return saved;
  } catch {
    // storage can be blocked: use the browser's language
  }
  return navigator.language.toLowerCase().startsWith("fr") ? "fr" : "en";
}

// ---------------------------------------------------------------- formatting
const number = (v, digits) =>
  v.toLocaleString(state.lang, { minimumFractionDigits: digits, maximumFractionDigits: digits });
const signed = (v) =>
  v.toLocaleString(state.lang, { minimumFractionDigits: 1, maximumFractionDigits: 1, signDisplay: "exceptZero" });
// "en" alone would give "23 Wed"
const locale = () => (state.lang === "en" ? "en-GB" : "fr-FR");
const time = (ts) =>
  new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit", hour12: false });
const day = (ts) => new Date(ts * 1000).toLocaleDateString(locale(), { weekday: "short", day: "numeric" });
const moment = (ts) => `${day(ts)} ${time(ts)}`;
const units = { temperature: "°C", pressure: "hPa", humidity: "%" };
const withUnit = (quantity) => (v) => `${number(v, 1)} ${units[quantity]}`;

// ---------------------------------------------------------------- data
async function get(path, optional = false) {
  const response = await fetch(path, { cache: "no-cache", headers: { Accept: "application/json" } });
  if (optional && response.status === 404) return null;
  if (!response.ok) throw Object.assign(new Error(`${path}: ${response.status}`), { status: response.status });
  return response.json();
}

async function refresh() {
  if (replaying) return loadReplay();
  const mine = ++request; // a slow, older answer must not replace a newer one
  try {
    const now = await get("now");
    const station = `station=${encodeURIComponent(now.station)}`;
    const [history, recent, prediction, forecast, alerts] = await Promise.all([
      get(`history?${station}&hours=${state.hours}`),
      get(`history?${station}&hours=6`), // same detail whatever the period shown
      get(`predict?${station}`),
      get("forecast?hours=6", true),
      get(`alerts?${station}`),
    ]);
    if (mine !== request) return;
    state.data = { now, history, recent, prediction, forecast, alerts: alerts.alerts, at: Date.now() / 1000 };
    state.lost = state.empty = false;
  } catch (error) {
    if (mine !== request) return;
    state.empty = error.status === 404;
    state.lost = !state.empty;
  }
  render();
}

async function loadReplay() {
  try {
    recording ??= await get("replay.json");
    $("moment").max = recording.predictions.length - 1;
    state.lost = false;
    state.data = viewAt(recording, Number($("moment").value), state.hours);
  } catch {
    state.lost = true;
  }
  render();
}

// ---------------------------------------------------------------- page
const charts = { t: new LineChart($("chart-t")), h: new LineChart($("chart-h")), p: new LineChart($("chart-p")) };
const nextChart = new LineChart($("next-chart"));

function text(id, value) {
  if ($(id).textContent !== value) $(id).textContent = value;
}

function render() {
  document.documentElement.lang = state.lang;
  for (const el of document.querySelectorAll("[data-i18n]")) el.textContent = t[el.dataset.i18n];
  text("lang", state.lang === "fr" ? "EN" : "FR");
  $("lang").setAttribute("aria-label", t.other);
  $("lang").lang = state.lang === "fr" ? "en" : "fr";

  text("past-title", replaying ? t.replayPast : t.past); // ERA5 is not a measurement
  text("measured-name", replaying ? t.replayMeasured : t.measured);

  const d = state.data;
  // The data ages between two refreshes, and while the connection is lost
  const age = d && !d.replay ? d.now.age_s + (Date.now() / 1000 - d.at) : 0; // a recording has no age
  const stale = d && age > 15 * 60;
  const banner = state.lost ? t.lost : state.empty ? t.empty : stale ? t.staleBanner(ago(age, state.lang)) : "";
  text("banner", banner);
  $("banner").hidden = !banner;
  $("past-body").hidden = !d;
  if (!d) {
    $("next-body").hidden = true;
    return;
  }

  const offline = d.now.status?.status === "offline";
  text("station", d.now.station);
  $("simulated").hidden = !d.replay && !d.now.station.startsWith("sim-");
  text("simulated", d.replay ? t.replay : t.simulated);
  text("now-title", d.replay ? moment(d.prediction.made_at) : t.now);
  const status = state.lost ? "unknown" : offline ? "offline" : stale ? "stale" : "online";
  text("status", d.replay && !state.lost ? "" : t[status]);
  $("status").dataset.state = status;

  const r = d.now.reading;
  text("temperature", `${number(r.t, 1)}°`);
  const [wet, dry] = d.replay ? [t.rainFell, t.replayNoRain] : [t.raining, t.dry];
  text("rain", r.rain_wet ? wet : dry);
  text("humidity", `${number(r.h, 0)} %`);
  text("pressure", `${number(r.p, 1)} hPa`);
  const trend = pressureTrend(d.recent.points);
  text("trend", trend == null ? "–" : `${trendArrow(trend)} ${signed(trend)} hPa`);
  $("light-fact").hidden = r.light == null;
  text("light", r.light == null ? "–" : `${number(r.light * 100, 0)} %`);
  text("updated", d.replay ? "" : t.updated(ago(age, state.lang)));
  if (d.replay) renderPlayer(d);

  renderAlerts(d.alerts ?? []); // a replay has none
  renderNext(d, stale);
  renderPast(d);
}

function renderAlerts(alerts) {
  $("alerts").hidden = !alerts.length;
  const key = JSON.stringify([state.lang, alerts]);
  if ($("alert-list").dataset.key === key) return; // unchanged: a screen reader must not repeat it
  $("alert-list").dataset.key = key;
  $("alert-list").replaceChildren(
    ...alerts.map((a) => {
      const item = document.createElement("li");
      const what = document.createElement("span");
      what.textContent = (t.alertTypes[a.type] ?? a.type) + (a.p == null ? "" : t.risk(number(a.p * 100, 0)));
      const at = document.createElement("time");
      at.className = "muted";
      at.dateTime = new Date(a.ts * 1000).toISOString();
      at.textContent = time(a.ts);
      item.append(what, at);
      return item;
    }),
  );
}

function renderPlayer(d) {
  $("replay").hidden = false;
  text("play", playing ? t.pause : t.play);
  text("moment-text", moment(d.prediction.made_at));
  $("moment").setAttribute("aria-label", t.moment);
  $("moment").setAttribute("aria-valuetext", moment(d.prediction.made_at));
}

function renderNext(d, stale) {
  const message = stale ? t.needFresh : d.prediction.ready ? "" : t.needHistory;
  text("next-message", message);
  $("next-message").hidden = !message;
  $("next-body").hidden = Boolean(message);
  if (message) return;

  const q = state.quantity;
  const lines = nextSeries(q, d.recent, d.prediction, d.forecast);
  const from = d.prediction.made_at - 6 * HOUR;
  const to = d.prediction.made_at + 3 * HOUR;
  const series = [
    { name: "Open-Meteo", kind: "public", points: lines.public },
    { name: d.replay ? t.replayMeasured : t.measured, kind: "measured", points: lines.measured },
    { name: t.ours, kind: "ours", points: lines.ours, dots: true, skipFirstDot: true },
  ];
  if (d.replay) {
    const happened = d.prediction.hours.map((h) => ({ x: h.valid_ts, y: h.actual[q] }));
    series.unshift({ name: t.actual, kind: "actual", points: [lines.measured.at(-1), ...happened] });
    const error = weekErrors(recording, q, 3);
    const show = (v) => `${number(v, 2)} ${units[q]}`;
    text("week-errors", t.weekErrors(show(error.ours), show(error.public)));
  }
  $("week-errors").hidden = $("actual-legend").hidden = !d.replay;
  text("model-note", d.replay ? t.replayModelNote : t.modelNote);
  nextChart.set({
    series, from, to, now: d.prediction.made_at,
    ticks: timeTicks(from, to, 2), tickLabel: time, title: time,
    minSpan: 3, maxGap: 1.5 * HOUR, near: 30 * 60,
    tick: (v) => number(v, v % 1 ? 1 : 0), format: withUnit(q),
    label: t.chart(t[q], time(from), time(to)),
  });

  $("next-hours").replaceChildren(
    ...d.prediction.hours.map((h) => {
      const cell = document.createElement("div");
      const line = (className, kind, name, value) => {
        const p = document.createElement("p");
        p.className = className;
        const key = document.createElement("i");
        key.className = `key ${kind}`;
        const label = document.createElement("span");
        label.className = "sr-only";
        label.textContent = `${name} : `;
        p.append(key, label, value);
        return p;
      };
      const title = document.createElement("h3");
      title.textContent = `+${h.horizon_h} h`;
      const at = document.createElement("span");
      at.className = "muted";
      at.textContent = ` ${time(h.valid_ts)}`;
      title.append(at);
      cell.append(
        title,
        line("big", "ours", t.ours, withUnit(q)(h[q])),
        line("", "public", "Open-Meteo", h.public ? withUnit(q)(h.public[q]) : t.unavailable),
        ...(h.actual ? [line("", "actual", t.actual, withUnit(q)(h.actual[q]))] : []),
      );
      return cell;
    }),
  );
}

function renderPast(d) {
  const { points, bucket_s: bucket, hours } = d.history;
  const to = points[points.length - 1]?.ts ?? d.at;
  const from = to - hours * HOUR;
  const wet = wetPeriods(points, bucket);
  const week = hours > 48;
  const narrow = $("chart-t").clientWidth < 480;
  const shared = {
    from, to, wet,
    ticks: week ? timeTicks(from, to, 24).filter((_, i) => !narrow || i % 2 === 0) : timeTicks(from, to, 6),
    tickLabel: week ? day : time,
    title: (x) => (week ? `${day(x)} ${time(x)}` : time(x)),
    maxGap: Math.max(20 * 60, 3 * bucket), near: Math.max(10 * 60, bucket),
    tick: (v) => number(v, v % 1 ? 1 : 0),
    onHover: (x) => Object.values(charts).forEach((c) => c.show(x)),
  };
  const span = [week ? `${day(from)} ${time(from)}` : time(from), week ? `${day(to)} ${time(to)}` : time(to)];
  const draw = (key, quantity, options) =>
    charts[key].set({
      ...shared, ...options,
      series: [{ name: t[quantity], kind: "measured", points: points.map((q) => ({ x: q.ts, y: q[key] })) }],
      format: withUnit(quantity), label: t.chart(t[quantity], ...span),
    });
  draw("t", "temperature", { minSpan: 4 });
  draw("h", "humidity", { minSpan: 20, limits: [0, 100] });
  draw("p", "pressure", { minSpan: 4 });
  const total = wet.reduce((s, [a, b]) => s + b - a, 0);
  const [some, none] = d.replay ? [t.replayWet, t.replayNoWet] : [t.wet, t.noWet];
  text("wet-note", total ? some(duration(total)) : none);
  if (document.querySelector("details").open) renderTable(points, week);
}

function renderTable(points, week) {
  const row = (cells, tag) => {
    const tr = document.createElement("tr");
    cells.forEach((c, i) => {
      const cell = document.createElement(i === 0 ? "th" : tag);
      cell.scope = tag === "th" ? "col" : "row";
      if (i > 0 && tag === "td") cell.removeAttribute("scope");
      cell.textContent = c;
      tr.append(cell);
    });
    return tr;
  };
  const head = document.createElement("thead");
  head.append(row([t.hour, t.temperatureUnit, t.humidityUnit, t.pressureUnit, t.rain], "th"));
  const body = document.createElement("tbody");
  for (const h of hourly(points)) {
    const when = week ? `${day(h.ts)} ${time(h.ts)}` : time(h.ts);
    body.append(row([when, number(h.t, 1), number(h.h, 0), number(h.p, 1), h.wet ? t.yes : t.no], "td"));
  }
  $("table").replaceChildren(head, body);
}

// ---------------------------------------------------------------- controls
function segmented(id, onChange) {
  const inputs = [...$(id).querySelectorAll("input")];
  const thumb = $(id).querySelector(".thumb");
  const go = animated(inputs.findIndex((i) => i.checked), (v) => {
    thumb.style.transform = `translateX(${v * 100}%)`;
  });
  inputs.forEach((input, i) =>
    input.addEventListener("change", () => {
      go(i);
      onChange(input.value);
    }),
  );
}

segmented("quantity", (value) => {
  state.quantity = value;
  render();
});
segmented("range", (value) => {
  state.hours = Number(value);
  refresh();
});
$("lang").addEventListener("click", () => {
  state.lang = state.lang === "fr" ? "en" : "fr";
  t = texts[state.lang];
  try {
    localStorage.setItem("nimbus-lang", state.lang);
  } catch {
    // not saved: the choice lasts until the page is closed
  }
  render();
});
document.querySelector("details").addEventListener("toggle", () => state.data && renderPast(state.data));

// ---------------------------------------------------------------- replay
function stopPlaying() {
  clearInterval(playing);
  playing = 0;
}

$("moment").addEventListener("input", () => {
  stopPlaying();
  loadReplay();
});
$("play").addEventListener("click", () => {
  const slider = $("moment");
  if (playing) {
    stopPlaying();
  } else {
    if (slider.value === slider.max) slider.value = 0;
    playing = setInterval(() => {
      slider.value = Number(slider.value) + 1;
      if (slider.value === slider.max) stopPlaying();
      loadReplay();
    }, STEP_MS);
  }
  loadReplay();
});

// In the laptop demo, the virtual board says when it has sent something: no need to wait
if (!replaying && "BroadcastChannel" in window) {
  let due = 0;
  new BroadcastChannel("nimbus").addEventListener("message", () => {
    due ||= setTimeout(() => {
      due = 0;
      refresh();
    }, 300);
  });
}

// Ask only while someone is looking
setInterval(() => document.hidden || refresh(), REFRESH_MS);
document.addEventListener("visibilitychange", () => document.hidden || refresh());

render();
refresh();
