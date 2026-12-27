// Text measuring for the social cards. No dependencies.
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
