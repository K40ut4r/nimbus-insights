import assert from "node:assert/strict";
import { test } from "node:test";
import * as data from "../../dashboard/data.js";
import { ago, duration, texts } from "../../dashboard/i18n.js";
import { isReplay, viewAt, weekErrors } from "../../dashboard/replay.js";
import { animated, Spring } from "../../dashboard/spring.js";

const { HOUR } = data;
const T0 = 1_798_000_000 - (1_798_000_000 % HOUR);
const line = (n, step, p) => Array.from({ length: n }, (_, i) => ({ ts: T0 + i * step, p: p(i * step) }));

test("pressure trend is the slope per 3 h", () => {
  const trend = data.pressureTrend(line(37, 300, (s) => 1010 - (0.5 * s) / HOUR));
  assert.ok(Math.abs(trend + 1.5) < 1e-6);
});

test("pressure trend needs 45 minutes", () => {
  assert.equal(data.pressureTrend([]), null);
  assert.equal(data.pressureTrend(line(8, 300, () => 1010)), null);
  assert.notEqual(data.pressureTrend(line(10, 300, () => 1010)), null);
});

test("trend arrows", () => {
  assert.deepEqual([-2, -1, 0, 1, 2, null].map(data.trendArrow), ["↓", "↘", "→", "↗", "↑", ""]);
});

test("a gap cuts the line", () => {
  const parts = data.segments([0, 1, 2, 9, 10].map((x) => ({ x, y: 0 })), 2);
  assert.deepEqual(parts.map((p) => p.length), [3, 2]);
});

test("wet periods merge neighbours", () => {
  const p = [1, 1, 0, 0, 0, 1].map((rain_wet, i) => ({ ts: i * 300, rain_wet }));
  assert.deepEqual(data.wetPeriods(p, 144), [[0, 444], [1500, 1644]]);
});

test("the y axis doesn't magnify noise and respects its limits", () => {
  const flat = data.niceScale([20, 20.1], 4);
  assert.ok(flat.hi - flat.lo >= 4);
  const h = data.niceScale([95, 100], 20, [0, 100]);
  assert.equal(h.hi, 100);
  assert.ok(h.ticks.every((v) => v >= h.lo && v <= 100));
  const cold = data.niceScale([-3.2, 4.1], 4);
  assert.ok(cold.lo <= -3.2 && cold.hi >= 4.1 && cold.ticks.includes(0));
});

test("time ticks are round local hours", () => {
  const ticks = data.timeTicks(T0 - 24 * HOUR, T0, 6);
  assert.equal(ticks.length >= 4 && ticks.length <= 5, true);
  assert.ok(ticks.every((x) => new Date(x * 1000).getHours() % 6 === 0 && new Date(x * 1000).getMinutes() === 0));
});

test("hourly averages, newest first", () => {
  const row = (ts, t, rain_wet) => ({ ts, t, h: 50, p: 1000, rain_wet });
  const rows = data.hourly([row(T0, 10, false), row(T0 + 600, 12, true), row(T0 + HOUR, 20, false)]);
  assert.deepEqual(rows.map((r) => [r.t, r.wet]), [[20, false], [11, true]]);
});

test("next hours: our line starts at the last measurement, the public one ends at +3 h", () => {
  const history = { points: [-7, -1, 0].map((h) => ({ ts: T0 + h * HOUR, t: 10 + h, p: 1000 })) };
  const hours = [1, 2, 3].map((h) => ({ valid_ts: T0 + h * HOUR, temperature: 10 + h, public: { temperature: 9 } }));
  const forecast = { hours: [0, 1, 2, 3, 4].map((h) => ({ valid_ts: T0 + h * HOUR + 600, temperature: 8 })) };
  const s = data.nextSeries("temperature", history, { made_at: T0, hours }, forecast);
  assert.equal(s.measured.length, 2);
  assert.deepEqual(s.ours[0], { x: T0, y: 10 });
  assert.equal(s.ours.length, 4);
  assert.deepEqual(s.public.at(-1), { x: T0 + 3 * HOUR, y: 9 });
});

test("next hours without a public forecast", () => {
  const p = { made_at: T0, hours: [{ valid_ts: T0 + HOUR, temperature: 11, public: null }] };
  assert.deepEqual(data.nextSeries("temperature", { points: [] }, p, null).public, []);
});

test("the spring arrives without overshooting, at any frame rate", () => {
  for (const dt of [1 / 30, 1 / 120]) {
    const s = new Spring(0);
    s.target = 1;
    for (let time = 0; time < 1; time += dt) {
      s.step(dt);
      assert.ok(s.value <= 1);
    }
    assert.equal(s.value, 1);
  }
});

test("a redirected spring keeps its position and velocity", () => {
  const s = new Spring(0);
  s.target = 1;
  s.step(0.05);
  const { value, velocity } = s;
  s.target = 0;
  s.step(0.0001);
  assert.ok(Math.abs(s.value - value) < 0.01 && Math.abs(s.velocity - velocity) < 0.1 * velocity);
});

test("with reduced motion, the value jumps without any frame", () => {
  globalThis.matchMedia = () => ({ matches: true });
  globalThis.cancelAnimationFrame = () => {};
  globalThis.requestAnimationFrame = () => assert.fail("no animation expected");
  const drawn = [];
  animated(0, (v) => drawn.push(v))(1);
  assert.deepEqual(drawn, [0, 1]);
});

test("both languages have the same texts", () => {
  assert.deepEqual(Object.keys(texts.fr).sort(), Object.keys(texts.en).sort());
});

test("durations and ages", () => {
  assert.deepEqual([1200, 3600, 5700].map(duration), ["20 min", "1 h", "1 h 35"]);
  assert.match(ago(120, "en"), /2 min/);
  assert.match(ago(3 * HOUR, "fr"), /3\s*h/);
});

const recorded = () => ({
  place: "Here",
  hours: Array.from({ length: 12 }, (_, i) => ({
    ts: T0 + i * HOUR, t: i, h: 50, p: 1000 + i, rain_mm: i === 5 ? 0.4 : 0,
    public: { temperature: i + 2, pressure: 1000 + i },
  })),
  predictions: [7, 8].map((i) => ({
    made_at: T0 + i * HOUR,
    hours: [1, 2, 3].map((h) => ({
      horizon_h: h, valid_ts: T0 + (i + h) * HOUR, temperature: i + h + 0.5, pressure: 1001 + i + h,
    })),
  })),
});

test("replay is for GitHub Pages or ?replay", () => {
  const at = (hostname, search = "") => isReplay({ hostname, search });
  assert.deepEqual([at("k40ut4r.github.io"), at("localhost", "?replay"), at("localhost")], [true, true, false]);
});

test("replay shows the past, and what happened next only as such", () => {
  const v = viewAt(recorded(), 0, 24);
  assert.equal(v.history.points.at(-1).ts, v.prediction.made_at);
  assert.equal(v.recent.points.length, 7);
  assert.equal(v.now.reading.t, 7);
  assert.ok(v.history.points[5].rain_wet && !v.now.reading.rain_wet);
  assert.deepEqual(v.prediction.hours[2].actual, { temperature: 10, pressure: 1010 });
  assert.equal(v.forecast.hours.length, 4);
});

test("errors over the replayed week", () => {
  assert.deepEqual(weekErrors(recorded(), "temperature", 3), { ours: 0.5, public: 2 });
  assert.deepEqual(weekErrors(recorded(), "pressure", 3), { ours: 1, public: 0 });
});
