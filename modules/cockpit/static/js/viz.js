// ═══════════════════════════════════════════════════════════════════════════
// viz.js — small SVG charts for Home and Work (2026-12-04 redesign).
//
// Plain SVG strings, coloured ONLY through classes that read the tokens in
// tokens.css (.vz-bar, .vz-line, .vz-target …), so both themes work with no
// re-render and no colour literal lives here. Chart.js stays for the existing
// sections; these are the light charts the new pages need: a bar chart with a
// target line and an optional second series, a sparkline, and a bullet bar.
// ═══════════════════════════════════════════════════════════════════════════
"use strict";

import { esc } from "./ui.js";

export const money = {
  /** $12.6k / $940 / —$1.2k */
  k(n) {
    if (n == null || Number.isNaN(Number(n))) return "—";
    const v = Math.abs(n);
    const s = v >= 1000 ? (v / 1000).toFixed(1).replace(/\.0$/, "") + "k" : Math.round(v).toString();
    return (n < 0 ? "−$" : "$") + s;
  },
  /** $1,234 or $1,234.56 */
  usd(n, cents = false) {
    if (n == null || Number.isNaN(Number(n))) return "—";
    const v = Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: cents ? 2 : 0, maximumFractionDigits: cents ? 2 : 0 });
    return (n < 0 ? "−$" : "$") + v;
  },
};

/** a round axis top: four ticks on 1/2/3/4/5/6/8/10 × 10^k (and 1.5/2.5 for money) */
function niceMax(raw, intOnly) {
  if (!(raw > 0)) return 4;
  const step0 = (raw * 1.05) / 4, p = Math.pow(10, Math.floor(Math.log10(step0))), f = step0 / p;
  const cands = intOnly ? [1, 2, 3, 4, 5, 6, 8, 10] : [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];
  let step = cands.find((c) => f <= c + 1e-9) * p;
  if (intOnly) step = Math.max(1, Math.round(step));
  return step * 4;
}

/**
 * barChart({ data:[{l, v, tip}], w, h, target, line:[...], fmtV, curIdx, onBar })
 * → an <svg> string. `line` draws a second series (e.g. "left after costs").
 */
export function barChart({ data, w = 760, h = 230, target = null, line = null, curIdx = -1, fmtV = money.k, intOnly = false }) {
  const pad = { l: 46, r: 12, t: 18, b: 26 };
  const vals = data.map((d) => d.v || 0).concat(line ? line.filter((x) => x != null) : []);
  const max = niceMax(Math.max(target || 0, ...vals), intOnly);
  const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b, bw = iw / Math.max(1, data.length);
  const y = (v) => pad.t + ih - (Math.max(0, v) / max) * ih;
  let g = "";
  for (let i = 0; i <= 4; i++) {
    const v = (max / 4) * i;
    g += `<line class="vz-grid" x1="${pad.l}" x2="${w - pad.r}" y1="${y(v)}" y2="${y(v)}"/>`
      + `<text class="vz-axis" x="${pad.l - 8}" y="${y(v) + 4}" text-anchor="end">${esc(fmtV(v))}</text>`;
  }
  data.forEach((d, i) => {
    const v = d.v || 0, x = pad.l + i * bw + bw * 0.18, bh = Math.max(1, (Math.max(0, v) / max) * ih);
    g += `<rect class="vz-bar ${i === curIdx ? "cur" : ""} ${d.cls || ""}" x="${x}" y="${y(v)}" width="${bw * 0.64}" height="${bh}" rx="3" data-i="${i}">`
      + `<title>${esc(d.tip || (d.l + ": " + fmtV(v)))}</title></rect>`;
    if (d.l) g += `<text class="vz-axis" x="${x + bw * 0.32}" y="${h - 8}" text-anchor="middle">${esc(d.l)}</text>`;
  });
  if (target) {
    g += `<line class="vz-target" x1="${pad.l}" x2="${w - pad.r}" y1="${y(target)}" y2="${y(target)}"/>`
      + `<text class="vz-target-l" x="${w - pad.r}" y="${y(target) - 6}" text-anchor="end">target ${esc(fmtV(target))}</text>`;
  }
  if (line) {
    const pts = line.map((v, i) => (v == null ? null : [pad.l + i * bw + bw * 0.5, y(v)])).filter(Boolean);
    g += `<polyline class="vz-line" points="${pts.map((p) => p.join(",")).join(" ")}"/>`;
    pts.forEach((p) => { g += `<circle class="vz-dot" cx="${p[0]}" cy="${p[1]}" r="3"/>`; });
  }
  return `<svg class="vz" viewBox="0 0 ${w} ${h}" preserveAspectRatio="xMidYMid meet" role="img">${g}</svg>`;
}

/** sparkline over a series (nulls break the line) */
export function spark(vals, { w = 110, h = 26, tone = "" } = {}) {
  const nums = vals.filter((x) => x != null);
  if (!nums.length) return `<span class="vz-none">no data</span>`;
  const max = Math.max(...nums, 1), step = w / Math.max(1, vals.length - 1);
  const segs = [];
  let cur = [];
  vals.forEach((v, i) => {
    if (v == null) { if (cur.length) segs.push(cur); cur = []; return; }
    cur.push([i * step, h - 3 - (v / max) * (h - 6)]);
  });
  if (cur.length) segs.push(cur);
  const paths = segs.map((s) => `<polyline class="vz-spark ${tone}" points="${s.map((p) => p.join(",")).join(" ")}"/>`).join("");
  const last = segs.length ? segs[segs.length - 1].slice(-1)[0] : null;
  return `<svg class="vz-sparkline" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}">${paths}${last ? `<circle class="vz-spark-dot ${tone}" cx="${last[0]}" cy="${last[1]}" r="2.2"/>` : ""}</svg>`;
}
