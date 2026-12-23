// Pure functions between the API's JSON and the page. No DOM here: tested with `node --test`.

export const HOUR = 3600;

// hPa per 3 h: least-squares slope over the last 3 h, as on the station. null without enough data.
export function pressureTrend(points) {
  if (!points.length) return null;
  const end = points[points.length - 1].ts;
  const window = points.filter((q) => q.ts >= end - 3 * HOUR && q.p != null);
  if (window.length < 3 || end - window[0].ts < 45 * 60) return null;
  const mx = window.reduce((s, q) => s + q.ts, 0) / window.length;
  const my = window.reduce((s, q) => s + q.p, 0) / window.length;
  let xy = 0;
  let xx = 0;
  for (const q of window) {
    xy += (q.ts - mx) * (q.p - my);
    xx += (q.ts - mx) ** 2;
  }
  return (xy / xx) * 3 * HOUR;
}

export function trendArrow(trend) {
  if (trend == null) return "";
  if (trend <= -1.6) return "↓";
  if (trend <= -0.5) return "↘";
  if (trend < 0.5) return "→";
  return trend < 1.6 ? "↗" : "↑";
}

// Cuts a line where readings are missing, so an outage shows as a hole, not as a straight line.
export function segments(points, maxGap) {
  const out = [];
  for (const q of points) {
    const current = out[out.length - 1];
    if (current && q.x - current[current.length - 1].x <= maxGap) current.push(q);
    else out.push([q]);
  }
  return out;
}

// Periods with a wet rain plate, as [start, end].
export function wetPeriods(points, bucket) {
  const out = [];
  for (const q of points) {
    if (!q.rain_wet) continue;
    const last = out[out.length - 1];
    // Readings can be further apart than one bucket (every 5 min by default)
    if (last && q.ts - last[1] <= Math.max(bucket, 600)) last[1] = q.ts + bucket;
    else out.push([q.ts, q.ts + bucket]);
  }
  return out;
}

// A y axis that never magnifies noise: at least `minSpan` tall, with round ticks.
export function niceScale(values, minSpan, limits = [-Infinity, Infinity]) {
  let lo = Math.min(...values);
  let hi = Math.max(...values);
  const missing = minSpan - (hi - lo);
  if (missing > 0) {
    lo -= missing / 2;
    hi += missing / 2;
  }
  const raw = (hi - lo) / 3;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].find((m) => m * power >= raw) * power;
  lo = Math.max(limits[0], Math.floor(lo / step) * step);
  hi = Math.min(limits[1], Math.ceil(hi / step) * step);
  const ticks = [];
  for (let i = Math.ceil(lo / step - 1e-9); i * step <= hi + step * 1e-9; i++) ticks.push(+(i * step).toFixed(6));
  return { lo, hi, ticks };
}

// Local round hours between two unix times, `every` hours apart.
export function timeTicks(from, to, every) {
  const d = new Date(from * 1000);
  d.setMinutes(0, 0, 0);
  const out = [];
  while (d.getTime() / 1000 <= to) {
    if (d.getTime() / 1000 >= from && d.getHours() % every === 0) out.push(d.getTime() / 1000);
    d.setHours(d.getHours() + 1);
  }
  return out;
}

export function nearest(points, x) {
  let best = null;
  for (const q of points) if (!best || Math.abs(q.x - x) < Math.abs(best.x - x)) best = q;
  return best;
}

// Averages per local hour, newest first, for the table.
export function hourly(points) {
  const groups = new Map();
  for (const q of points) {
    const d = new Date(q.ts * 1000);
    d.setMinutes(0, 0, 0);
    const key = d.getTime() / 1000;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(q);
  }
  const mean = (list, k) => list.reduce((s, q) => s + q[k], 0) / list.length;
  return [...groups]
    .map(([ts, list]) => ({
      ts,
      t: mean(list, "t"),
      h: mean(list, "h"),
      p: mean(list, "p"),
      wet: list.some((q) => q.rain_wet),
    }))
    .reverse();
}

// The three lines of the "next 3 hours" chart, for "temperature" or "pressure".
export function nextSeries(quantity, history, prediction, forecast) {
  const start = prediction.made_at;
  const last = prediction.hours[prediction.hours.length - 1];
  const measured = history.points
    .filter((q) => q.ts >= start - 6 * HOUR)
    .map((q) => ({ x: q.ts, y: q[quantity === "temperature" ? "t" : "p"] }));
  const now = measured[measured.length - 1];
  const ours = prediction.hours.map((h) => ({ x: h.valid_ts, y: h[quantity] }));
  const field = quantity === "temperature" ? "temperature" : "surface_pressure";
  const said = (forecast?.hours ?? [])
    .filter((h) => h.valid_ts < last.valid_ts && h[field] != null)
    .map((h) => ({ x: h.valid_ts, y: h[field] }));
  if (last.public) said.push({ x: last.valid_ts, y: last.public[quantity] });
  return { measured, ours: now ? [now, ...ours] : ours, public: said };
}
