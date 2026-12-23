// Replay mode: the page reads a recorded week instead of the API. Pure functions, no DOM.
import { HOUR } from "./data.js";

const DRY_BELOW_MM = 0.1;

// On GitHub Pages there is no API. On the Pi, add ?replay to the address.
export function isReplay(location) {
  return location.hostname.endsWith(".github.io") || new URLSearchParams(location.search).has("replay");
}

// What the API would have answered at the recording's step `index`, plus what happened next.
export function viewAt(recording, index, hours) {
  const prediction = recording.predictions[index];
  const now = prediction.made_at;
  const byTime = new Map(recording.hours.map((h) => [h.ts, h]));
  const point = (h) => ({ ts: h.ts, t: h.t, h: h.h, p: h.p, rain_wet: h.rain_mm >= DRY_BELOW_MM });
  const past = (n) => ({
    hours: n,
    bucket_s: HOUR,
    points: recording.hours.filter((h) => h.ts <= now && h.ts >= now - n * HOUR).map(point),
  });
  return {
    replay: true,
    now: {
      station: recording.place,
      age_s: 0,
      status: null,
      reading: { ...point(byTime.get(now)), light: null },
    },
    history: past(hours),
    recent: past(6),
    prediction: {
      ready: true,
      made_at: now,
      hours: prediction.hours.map((h) => {
        const then = byTime.get(h.valid_ts);
        return { ...h, public: then.public, actual: { temperature: then.t, pressure: then.p } };
      }),
    },
    forecast: {
      hours: recording.hours
        .filter((h) => h.ts >= now)
        .slice(0, 4)
        .map((h) => ({ valid_ts: h.ts, temperature: h.public.temperature, surface_pressure: h.public.pressure })),
    },
  };
}

// Mean absolute error over the whole recorded week, `horizon` hours ahead.
export function weekErrors(recording, quantity, horizon) {
  const byTime = new Map(recording.hours.map((h) => [h.ts, h]));
  let ours = 0;
  let said = 0;
  for (const p of recording.predictions) {
    const hour = p.hours.find((h) => h.horizon_h === horizon);
    const then = byTime.get(hour.valid_ts);
    const actual = quantity === "temperature" ? then.t : then.p;
    ours += Math.abs(hour[quantity] - actual);
    said += Math.abs(then.public[quantity] - actual);
  }
  const n = recording.predictions.length;
  return { ours: ours / n, public: said / n };
}
