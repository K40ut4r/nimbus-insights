// A small SVG line chart: crosshair and tooltip under the pointer, arrow keys for the keyboard.
import { nearest, niceScale, segments } from "./data.js";

const NS = "http://www.w3.org/2000/svg";
const PAD = { top: 10, right: 12, bottom: 24, left: 44 };

function svg(name, attributes, parent) {
  const el = document.createElementNS(NS, name);
  for (const [k, v] of Object.entries(attributes)) el.setAttribute(k, v);
  parent?.append(el);
  return el;
}

// options: series [{name, kind, points: [{x, y}]}], from, to, ticks, tickLabel(x), wet [[a, b]],
//          minSpan, limits, maxGap, format(y), title(x), label, now, onHover(x or null)
export class LineChart {
  constructor(root) {
    this.root = root;
    this.svg = svg("svg", { role: "img", tabindex: "0" }, root);
    this.tip = document.createElement("div");
    this.tip.className = "tip";
    this.tip.hidden = true;
    root.append(this.tip);
    this.hovered = null;

    // Instant 1:1 tracking. `touch-action: pan-y` in the CSS keeps vertical scrolling working.
    const track = (e) => {
      const px = e.clientX - this.svg.getBoundingClientRect().left;
      this.point(this.o.from + ((px - PAD.left) / this.plotWidth) * (this.o.to - this.o.from));
    };
    this.svg.addEventListener("pointerdown", track);
    this.svg.addEventListener("pointermove", track);
    for (const type of ["pointerleave", "pointercancel", "blur"]) {
      this.svg.addEventListener(type, () => this.point(null));
    }
    this.svg.addEventListener("keydown", (e) => this.key(e));
    new ResizeObserver(() => this.o && this.draw()).observe(root);
  }

  set(options) {
    this.o = options;
    this.draw();
  }

  get xs() {
    return [...new Set(this.o.series.flatMap((s) => s.points.map((q) => q.x)))].sort((a, b) => a - b);
  }

  key(e) {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (e.key === "Escape") this.point(null);
    if (!step || !this.o) return;
    e.preventDefault();
    const xs = this.xs;
    if (!xs.length) return;
    const at = this.hovered == null ? (step > 0 ? -1 : xs.length) : xs.indexOf(this.hovered);
    this.point(xs[Math.max(0, Math.min(xs.length - 1, at + step))]);
  }

  point(x) {
    if (!this.o) return;
    this.show(x);
    this.o.onHover?.(this.hovered);
  }

  draw() {
    const o = this.o;
    const width = this.root.clientWidth;
    const height = this.root.clientHeight;
    if (!width) return;
    this.plotWidth = width - PAD.left - PAD.right;
    const plotHeight = height - PAD.top - PAD.bottom;
    const values = o.series.flatMap((s) => s.points.map((q) => q.y));
    const scale = niceScale(values.length ? values : [0], o.minSpan, o.limits);
    const X = (x) => PAD.left + ((x - o.from) / (o.to - o.from)) * this.plotWidth;
    const Y = (y) => PAD.top + (1 - (y - scale.lo) / (scale.hi - scale.lo)) * plotHeight;
    this.X = X;
    this.Y = Y;

    this.svg.replaceChildren();
    this.svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    this.svg.setAttribute("aria-label", o.label);
    for (const [a, b] of o.wet ?? []) {
      const left = X(Math.max(a, o.from));
      const w = Math.max(2, X(Math.min(b, o.to)) - left);
      svg("rect", { class: "wet", x: left, y: PAD.top, width: w, height: plotHeight }, this.svg);
    }
    for (const t of scale.ticks) {
      svg("line", { class: "grid", x1: PAD.left, x2: width - PAD.right, y1: Y(t), y2: Y(t) }, this.svg);
      svg("text", { x: PAD.left - 8, y: Y(t) + 4, "text-anchor": "end" }, this.svg).textContent = o.tick(t);
    }
    for (const x of o.ticks) {
      const el = svg("text", { x: X(x), y: height - 6, "text-anchor": "middle" }, this.svg);
      el.textContent = o.tickLabel(x);
    }
    if (o.now) {
      svg("line", { class: "now", x1: X(o.now), x2: X(o.now), y1: PAD.top, y2: PAD.top + plotHeight }, this.svg);
    }
    for (const s of o.series) {
      for (const part of segments(s.points, o.maxGap)) {
        const d = part.map((q, i) => `${i ? "L" : "M"}${X(q.x).toFixed(1)} ${Y(q.y).toFixed(1)}`).join("");
        if (part.length > 1) svg("path", { class: `line ${s.kind}`, d }, this.svg);
        else svg("circle", { class: `dot ${s.kind}`, cx: X(part[0].x), cy: Y(part[0].y), r: 2 }, this.svg);
      }
      if (s.dots) {
        for (const q of s.points.slice(s.skipFirstDot ? 1 : 0)) {
          svg("circle", { class: `dot ${s.kind}`, cx: X(q.x), cy: Y(q.y), r: 4 }, this.svg);
        }
      }
    }
    this.cursor = svg("g", { class: "cursor", visibility: "hidden" }, this.svg);
    this.show(this.hovered);
  }

  // Also called from the other charts, so one crosshair crosses all of them.
  show(x) {
    const xs = this.xs;
    if (x == null || !xs.length || !this.cursor) {
      this.hovered = null;
      this.tip.hidden = true;
      this.cursor?.setAttribute("visibility", "hidden");
      return;
    }
    const at = nearest(xs.map((v) => ({ x: v })), x).x;
    this.hovered = at;
    const found = this.o.series
      .map((s) => ({ s, q: nearest(s.points, at) }))
      .filter(({ q }) => q && Math.abs(q.x - at) <= this.o.near);
    this.cursor.replaceChildren();
    this.cursor.setAttribute("visibility", "visible");
    const bottom = this.root.clientHeight - PAD.bottom;
    svg("line", { x1: this.X(at), x2: this.X(at), y1: PAD.top, y2: bottom }, this.cursor);
    this.tip.replaceChildren();
    const time = document.createElement("div");
    time.className = "muted";
    time.textContent = this.o.title(at);
    this.tip.append(time);
    for (const { s, q } of found) {
      svg("circle", { class: `dot ${s.kind}`, cx: this.X(q.x), cy: this.Y(q.y), r: 4 }, this.cursor);
      const row = document.createElement("div");
      if (this.o.series.length > 1) {
        const key = document.createElement("i");
        key.className = `key ${s.kind}`;
        row.append(key, `${s.name} `);
      }
      const value = document.createElement("b");
      value.textContent = this.o.format(q.y);
      row.append(value);
      this.tip.append(row);
    }
    this.tip.hidden = false;
    const half = this.tip.offsetWidth / 2;
    const left = Math.max(half, Math.min(this.root.clientWidth - half, this.X(at)));
    this.tip.style.transform = `translate(${left - half}px, -100%)`;
  }
}
