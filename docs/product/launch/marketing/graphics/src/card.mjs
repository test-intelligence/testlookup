// Shared builder for the 1200 x 630 social cards. No dependencies.
// Colours are the app's default dark theme ("signal" in frontend/src/index.css).
// The wordmark is embedded as outlined paths from docs/product/brand/, never as live text.
// Text widths are estimated for DejaVu Sans, the widest font in the stack, so
// every line still fits where Inter is not installed.
import { readFileSync, writeFileSync } from 'node:fs';
import { textWidth, wrap } from '../../../diagrams/src/lib.mjs';

const W = 1200;
const H = 630;
const M = 64; // outer margin
const PAD = 28; // padding inside the panel

// frontend/src/index.css, [data-theme="signal"]
export const T = {
  bg: '#101318', card: '#181d25', raised: '#1e242e', border: '#262d38', borderLight: '#333c49',
  text: '#e8ebef', secondary: '#b9bfc9', muted: '#7f8794',
  accent: '#3b82f6', accentInk: '#6ba3f8',
  passed: '#34a06b', failed: '#d1554e', skipped: '#bfa14a', flaky: '#9d85d6', unknown: '#8a919c',
};
// The three type sizes of a card. Labels are 20 px so they still read in a 600 px link preview.
const SIZE = { headline: 60, support: 24, label: 20 };

const SANS = "Inter, 'Segoe UI', system-ui, 'DejaVu Sans', sans-serif";
const MONO = "'JetBrains Mono', ui-monospace, 'DejaVu Sans Mono', monospace";
const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const hex = (n) => Math.round(n).toString(16).padStart(2, '0');

// Solid colour of `top` at `pct` percent over `base` (the app derives its tints with color-mix).
function mix(top, base, pct) {
  const ch = (c, i) => parseInt(c.slice(1 + i * 2, 3 + i * 2), 16);
  return '#' + [0, 1, 2].map((i) => hex(ch(top, i) * pct / 100 + ch(base, i) * (1 - pct / 100))).join('');
}
// Tint percent of each hue, as index.css sets --status-passed-bg, --status-failed-bg, --status-flaky-bg and --ui-info-bg.
const TINT = { passed: 16, failed: 15, flaky: 14, accent: 15 };
// Fill, border and text colour of a chip or a selected row: the tint above, a 40% border, 75% hue for the text.
export function tone(name) {
  if (name === 'neutral') return { hue: T.unknown, fill: T.raised, stroke: T.borderLight, ink: T.secondary };
  const hue = T[name];
  return { hue, fill: mix(hue, T.card, TINT[name]), stroke: mix(hue, T.card, 40), ink: mix(hue, T.text, 75) };
}

// The outlined wordmark, `height` px tall. Its size and the left edge of its ink are read from the brand file.
// `at: 'ink'` puts the left edge of the bracket on x; `at: 'center'` centres the mark on x.
export function wordmark(variant, x, y, height, at = 'ink') {
  const src = readFileSync(new URL(`../../../../brand/wordmark-${variant}.svg`, import.meta.url), 'utf8');
  const [, boxW, boxH] = src.match(/viewBox="0 0 ([\d.]+) ([\d.]+)"/).map(Number);
  const paths = src.match(/<path [^>]*\/>/g);
  const inkLeft = Number(paths[0].match(/ d="M([\d.]+)/)[1]);
  const s = height / boxH;
  const left = at === 'center' ? x - boxW * s / 2 : x - inkLeft * s;
  return `<g transform="translate(${left.toFixed(2)} ${y}) scale(${s.toFixed(4)})" aria-label="TestLookup">${paths.join('')}</g>`;
}

export class Card {
  constructor({ title, desc }) { this.title = title; this.desc = desc; this.parts = []; this.problems = []; }
  raw(s) { this.parts.push(s); return this; }
  rect(x, y, w, h, { fill = 'none', stroke, r = 0 } = {}) {
    this.parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${fill}"${stroke ? ` stroke="${stroke}" stroke-width="1.5"` : ''}/>`);
    return this;
  }
  line(x1, y1, x2, y2) {
    this.parts.push(`<path d="M${x1} ${y1}L${x2} ${y2}" stroke="${T.border}" stroke-width="1.5" fill="none"/>`);
    return this;
  }
  dot(cx, cy, r, fill) { this.parts.push(`<circle cx="${cx}" cy="${cy}" r="${r}" fill="${fill}"/>`); return this; }
  // One line of text. `maxW` is checked against the wide-font estimate.
  text(x, y, s, { size = SIZE.label, weight = 400, fill = T.text, anchor = 'start', mono = false, maxW } = {}) {
    const w = textWidth(s, size, weight, mono);
    if (maxW && w > maxW) this.problems.push(`text too wide (${Math.round(w)} > ${maxW}): ${s}`);
    this.parts.push(`<text x="${x}" y="${y}" font-family="${mono ? MONO : SANS}" font-size="${size}" font-weight="${weight}" fill="${fill}" text-anchor="${anchor}">${esc(s)}</text>`);
    return this;
  }
  // Width of a label in the widest font, for laying out a row.
  width(s, weight = 400) { return Math.ceil(textWidth(s, SIZE.label, weight)); }
  // A status chip, 38 px tall, sized to its label. Returns its width. `align: 'right'` treats x as the right edge.
  chip(x, y, label, { kind = 'neutral', align = 'left' } = {}) {
    const c = tone(kind);
    const w = this.width(label, 600) + 32;
    const left = align === 'right' ? x - w : x;
    this.rect(left, y, w, 38, { fill: c.fill, stroke: c.stroke, r: 19 });
    this.text(left + w / 2, y + 26, label, { weight: 600, fill: c.ink, anchor: 'middle' });
    return w;
  }
  // Background, wordmark, headline, supporting line and footer.
  // Returns the panel on the right: its box, and the left edge, right edge and width of its content.
  frame({ headline, accent, support }) {
    const colW = 600; const p = { x: 696, y: 100, w: W - M - 696, h: 430 };
    // A soft accent glow behind the panel, as stacked ellipses: a real gradient is dithered and triples the PNG size.
    const cx = p.x + p.w / 2; const cy = p.y + p.h / 2;
    const glow = [...Array(14).keys()].map((k) => `<ellipse cx="${cx}" cy="${cy}" rx="${560 - k * 36}" ry="${450 - k * 29}" fill="${T.accent}" fill-opacity="0.011"/>`).join('');
    this.parts.unshift(`<rect width="${W}" height="${H}" fill="${T.bg}"/>`, glow);
    this.raw(wordmark('dark', M, 48, 44));
    const supportLines = wrap(support, SIZE.support, colW);
    if (supportLines.length > 2) this.problems.push(`supporting line wraps to ${supportLines.length} lines: ${support}`);
    if (headline.join(' ').split(' ').length > 9) this.problems.push(`headline is over 9 words: ${headline.join(' ')}`);
    const lh = 70; const gap = 58; const slh = 34;
    const blockH = headline.length * lh + gap + (supportLines.length - 1) * slh;
    let y = p.y + (p.h - blockH) / 2 + SIZE.headline - 10;
    for (const l of headline) {
      const w = textWidth(l, SIZE.headline, 700);
      if (w > colW) this.problems.push(`headline too wide (${Math.round(w)} > ${colW}): ${l}`);
      const i = accent ? l.indexOf(accent) : -1;
      const body = i < 0 ? esc(l) : `${esc(l.slice(0, i))}<tspan fill="${T.accentInk}">${esc(accent)}</tspan>${esc(l.slice(i + accent.length))}`;
      this.raw(`<text x="${M}" y="${y}" font-family="${SANS}" font-size="${SIZE.headline}" font-weight="700" fill="${T.text}" letter-spacing="-1">${body}</text>`);
      y += lh;
    }
    y += gap - lh;
    for (const l of supportLines) { this.text(M, y, l, { size: SIZE.support, fill: T.secondary, maxW: colW }); y += slh; }
    this.text(M, H - 50, 'github.com/test-intelligence/testlookup', { fill: T.secondary, maxW: colW });
    this.rect(p.x, p.y, p.w, p.h, { fill: T.card, stroke: T.border, r: 16 });
    return { ...p, left: p.x + PAD, right: p.x + p.w - PAD, inner: p.w - PAD * 2 };
  }
  // Panel heading with an optional column heading on the right and a rule under both. Returns the y where content starts.
  panelTitle(p, label, column) {
    const colW = column ? this.width(column) + 16 : 0;
    this.text(p.left, p.y + 46, label, { weight: 600, fill: T.secondary, maxW: p.inner - colW });
    if (column) this.text(p.right, p.y + 46, column, { fill: T.muted, anchor: 'end' });
    this.line(p.x, p.y + 72, p.x + p.w, p.y + 72);
    return p.y + 72;
  }
  save(name) {
    const path = new URL(`../${name}.svg`, import.meta.url).pathname;
    if (this.problems.length) { console.error(`${name}:\n  ` + this.problems.join('\n  ')); process.exitCode = 1; }
    writeFileSync(path, `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-labelledby="t d"><title id="t">${esc(this.title)}</title><desc id="d">${esc(this.desc)}</desc>${this.parts.join('')}</svg>\n`);
    console.log('wrote', path);
  }
}
