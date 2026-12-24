// Small SVG builder for the launch diagrams. No dependencies.
// Every diagram is a plain SVG with its own background, so it reads the same
// on light and dark pages and in places that cannot load web fonts.
// Text widths are estimated for a wide fallback font (DejaVu Sans), so labels
// still fit when Inter or Segoe UI is not installed.
import { writeFileSync } from 'node:fs';

export const C = {
  bg: '#ffffff', panel: '#f6f8fa', border: '#d0d7de', ink: '#0d1117', muted: '#57606a',
  blue: '#2563eb', blueSoft: '#eff4ff', blueLine: '#bfd3fb',
  green: '#1a7f4b', greenSoft: '#e9f6ef', greenLine: '#b5dfc7',
  red: '#c0392f', redSoft: '#fdeeed', redLine: '#f3c1bd',
  amber: '#9a6400', amberSoft: '#fff6e0', amberLine: '#ecd28f',
  purple: '#6f52c4', purpleSoft: '#f3effc', purpleLine: '#d3c6f1',
  teal: '#1f7a8c', tealSoft: '#e8f5f7', tealLine: '#b4dbe2',
  dark: '#0d1117', darkPanel: '#161b22', darkBorder: '#30363d', darkInk: '#f0f6fc', darkMuted: '#9da7b3',
};
export const TONES = {
  neutral: [C.panel, C.border, C.ink], blue: [C.blueSoft, C.blueLine, C.blue],
  green: [C.greenSoft, C.greenLine, C.green], red: [C.redSoft, C.redLine, C.red],
  amber: [C.amberSoft, C.amberLine, C.amber], purple: [C.purpleSoft, C.purpleLine, C.purple],
  teal: [C.tealSoft, C.tealLine, C.teal], white: ['#ffffff', C.border, C.ink],
};
const FONT = "Inter, 'Segoe UI', system-ui, -apple-system, Helvetica, Arial, 'DejaVu Sans', sans-serif";
const MONO = "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, 'DejaVu Sans Mono', monospace";
const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

// Width estimate in px for DejaVu Sans (the widest font in the stack).
export function textWidth(s, size, weight = 400, mono = false) {
  if (mono) return s.length * size * 0.62;
  let w = 0;
  for (const ch of String(s)) {
    if ('iljI.,:;|!\'`'.includes(ch)) w += 0.34;
    else if ('ftr()[]/- '.includes(ch)) w += 0.42;
    else if ('mwMW@'.includes(ch)) w += 0.95;
    else if (ch >= 'A' && ch <= 'Z') w += 0.72;
    else if (ch >= '0' && ch <= '9') w += 0.64;
    else w += 0.6;
  }
  return w * size * (weight >= 600 ? 1.08 : 1);
}
export function wrap(s, size, maxW, weight = 400, mono = false) {
  const out = [];
  for (const para of String(s).split('\n')) {
    let line = '';
    for (const word of para.split(' ')) {
      const t = line ? line + ' ' + word : word;
      if (line && textWidth(t, size, weight, mono) > maxW) { out.push(line); line = word; } else line = t;
    }
    out.push(line);
  }
  return out;
}

export class Diagram {
  constructor(w, h, { title, desc }) { this.w = w; this.h = h; this.title = title; this.desc = desc; this.parts = []; this.problems = []; }
  raw(s) { this.parts.push(s); return this; }
  text(x, y, s, { size = 14, weight = 400, fill = C.ink, anchor = 'start', mono = false, maxW, italic = false } = {}) {
    if (maxW && textWidth(s, size, weight, mono) > maxW) this.problems.push(`text too wide (${Math.round(textWidth(s, size, weight, mono))} > ${maxW}): ${s}`);
    this.parts.push(`<text x="${x}" y="${y}" font-family="${mono ? MONO : FONT}" font-size="${size}" font-weight="${weight}" fill="${fill}" text-anchor="${anchor}"${italic ? ' font-style="italic"' : ''}>${esc(s)}</text>`);
    return this;
  }
  // Heading block at the top of a diagram.
  heading(title, sub) {
    this.text(40, 52, title, { size: 24, weight: 700, maxW: this.w - 80 });
    if (sub) this.text(40, 80, sub, { size: 15, fill: C.muted, maxW: this.w - 80 });
    return this;
  }
  // A labelled box. Lines wrap inside; the box reports overflow instead of clipping silently.
  box(x, y, w, h, title, lines = [], { tone = 'neutral', badge, mono = false, titleSize = 15, lineSize = 12.5, align = 'left', r = 10 } = {}) {
    const [fill, stroke, accent] = TONES[tone];
    this.parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${fill}" stroke="${stroke}" stroke-width="1.5"/>`);
    const pad = 14; const innerW = w - pad * 2;
    const tx = align === 'center' ? x + w / 2 : x + pad; const anchor = align === 'center' ? 'middle' : 'start';
    let cy = y + pad + titleSize;
    if (badge) {
      const bw = textWidth(badge, 11, 700) + 16;
      this.parts.push(`<rect x="${x + w - bw - 10}" y="${y + 9}" width="${bw}" height="20" rx="10" fill="${accent}"/>`);
      this.text(x + w - bw / 2 - 10, y + 23, badge, { size: 11, weight: 700, fill: '#ffffff', anchor: 'middle' });
    }
    const titleMax = badge ? innerW - textWidth(badge, 11, 700) - 22 : innerW;
    for (const tl of wrap(title, titleSize, titleMax, 700)) {
      this.text(tx, cy, tl, { size: titleSize, weight: 700, fill: tone === 'neutral' || tone === 'white' ? C.ink : accent, anchor, maxW: innerW });
      cy += titleSize + 4;
    }
    cy += 3;
    for (const l of [].concat(lines)) {
      for (const wl of wrap(l, lineSize, innerW, 400, mono)) {
        this.text(tx, cy, wl, { size: lineSize, fill: C.muted, anchor, mono, maxW: innerW + 1 });
        cy += lineSize + 5;
      }
    }
    if (cy - (lineSize + 5) > y + h - 6) this.problems.push(`box overflow by ${Math.round(cy - (lineSize + 5) - (y + h - 6))}px: ${title}`);
    return this;
  }
  // Group frame with a small caption on its top edge.
  frame(x, y, w, h, label, { tone = 'white', dashed = false } = {}) {
    const [fill, stroke, accent] = TONES[tone];
    this.parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="14" fill="${tone === 'white' ? 'none' : fill}" stroke="${stroke}" stroke-width="1.5"${dashed ? ' stroke-dasharray="6 5"' : ''}/>`);
    if (label) {
      const lw = textWidth(label.toUpperCase(), 11, 700) + 18 + label.length * 0.8;
      this.parts.push(`<rect x="${x + 16}" y="${y - 10}" width="${lw}" height="20" rx="4" fill="${C.bg}"/>`);
      this.parts.push(`<text x="${x + 25}" y="${y + 4}" font-family="${FONT}" font-size="11" font-weight="700" letter-spacing="0.8" fill="${tone === 'white' ? C.muted : accent}">${esc(label.toUpperCase())}</text>`);
    }
    return this;
  }
  // Arrow through points [[x,y],...]; right-angle paths read best.
  arrow(pts, { label, color = C.muted, dashed = false, labelAt, both = false, labelBg = C.bg } = {}) {
    const d = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0]} ${p[1]}`).join(' ');
    const id = color === C.muted ? 'ah' : 'ah-' + color.slice(1);
    this.markers = this.markers || new Set(); this.markers.add(color);
    this.parts.push(`<path d="${d}" fill="none" stroke="${color}" stroke-width="1.75"${dashed ? ' stroke-dasharray="5 4"' : ''} marker-end="url(#${id})"${both ? ` marker-start="url(#${id}-s)"` : ''} stroke-linejoin="round"/>`);
    if (label) {
      const [lx, ly] = labelAt || [(pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2];
      const lw = textWidth(label, 11.5, 600) + 12;
      this.parts.push(`<rect x="${lx - lw / 2}" y="${ly - 10}" width="${lw}" height="19" rx="4" fill="${labelBg}"/>`);
      this.text(lx, ly + 4, label, { size: 11.5, weight: 600, fill: color === C.muted ? C.muted : color, anchor: 'middle' });
    }
    return this;
  }
  pill(x, y, s, { tone = 'neutral', size = 12, mono = false } = {}) {
    const [fill, stroke, accent] = TONES[tone];
    const w = textWidth(s, size, 600, mono) + 22;
    this.parts.push(`<rect x="${x}" y="${y}" width="${w}" height="${size + 14}" rx="${(size + 14) / 2}" fill="${fill}" stroke="${stroke}" stroke-width="1.25"/>`);
    this.text(x + w / 2, y + size + 5.5, s, { size, weight: 600, fill: tone === 'neutral' ? C.ink : accent, anchor: 'middle', mono });
    return w;
  }
  // Numbered step marker.
  step(x, y, n, { color = C.blue } = {}) {
    this.parts.push(`<circle cx="${x}" cy="${y}" r="13" fill="${color}"/>`);
    this.text(x, y + 5, String(n), { size: 13.5, weight: 700, fill: '#ffffff', anchor: 'middle' });
    return this;
  }
  footer(s) { this.text(40, this.h - 22, s, { size: 11.5, fill: C.muted, maxW: this.w - 80 }); return this; }
  svg() {
    const markers = [...(this.markers || [])].map((c) => {
      const id = c === C.muted ? 'ah' : 'ah-' + c.slice(1);
      return `<marker id="${id}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7.5" markerHeight="7.5" orient="auto"><path d="M0 0L10 5L0 10z" fill="${c}"/></marker><marker id="${id}-s" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7.5" markerHeight="7.5" orient="auto"><path d="M10 0L0 5L10 10z" fill="${c}"/></marker>`;
    }).join('');
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${this.w} ${this.h}" width="${this.w}" height="${this.h}" role="img" aria-labelledby="t d"><title id="t">${esc(this.title)}</title><desc id="d">${esc(this.desc)}</desc><defs>${markers}</defs><rect width="${this.w}" height="${this.h}" rx="16" fill="${C.bg}"/><rect x="0.75" y="0.75" width="${this.w - 1.5}" height="${this.h - 1.5}" rx="16" fill="none" stroke="${C.border}" stroke-width="1.5"/>${this.parts.join('')}</svg>\n`;
  }
  save(path) {
    if (this.problems.length) { console.error(`${path}:\n  ` + this.problems.join('\n  ')); process.exitCode = 1; }
    writeFileSync(path, this.svg()); console.log('wrote', path);
  }
}
