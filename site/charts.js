/* Grafici SVG senza librerie. Un solo `timeChart` con pannelli impilati (linee con banda min-max, barre)
   e un cursore che si trascina col dito. I valori null creano interruzioni: non si interpola nulla. */
const Charts = (() => {
  const NS = 'http://www.w3.org/2000/svg';
  const fin = v => typeof v === 'number' && isFinite(v);

  function el(tag, attrs, parent) {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }

  function niceScale(lo, hi, ticks) {
    if (!(hi > lo)) { lo -= 1; hi += 1; }
    const raw = (hi - lo) / (ticks || 3);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
    return { min: Math.floor(lo / step + 1e-9) * step, max: Math.ceil(hi / step - 1e-9) * step, step };
  }

  const defFmt = v => String(Math.round(v * 10) / 10);

  function segments(xs, ys) {                // spezzoni contigui di punti finiti
    const segs = []; let cur = [];
    for (let i = 0; i < xs.length; i++) {
      if (fin(ys[i])) cur.push([xs[i], ys[i]]);
      else if (cur.length) { segs.push(cur); cur = []; }
    }
    if (cur.length) segs.push(cur);
    return segs;
  }

  function rainColor(mmPerHour) {
    return mmPerHour < 0.5 ? '#7cc0ff' : mmPerHour < 2.5 ? '#3d95f0' : mmPerHour < 7.5 ? '#2465d6' : '#8a56ee';
  }

  /* cfg: { t[], i0, n, step(s), panels[], xLabel(k, ts), dayLines, onIndex(k, i), label } */
  function timeChart(host, cfg) {
    host.textContent = '';
    const W = 340, L = 36, R = 8, TOP = 8, GAP = 14, BOT = 20;
    const n = cfg.n, i0 = cfg.i0, t = cfg.t;
    const plotW = W - L - R, slot = plotW / n;
    const TITLE_H = 13;
    const H = TOP + cfg.panels.reduce((s, p) => s + p.h + (p.title ? TITLE_H : 0), 0) + GAP * (cfg.panels.length - 1) + BOT;
    const svg = el('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': cfg.label || 'grafico' }, host);
    svg.style.touchAction = 'pan-y';
    const cx = k => L + (k + 0.5) * slot;
    const xs = Array.from({ length: n }, (_, k) => cx(k));
    const get = (arr, k) => (arr && fin(arr[i0 + k])) ? arr[i0 + k] : null;

    // linee dei giorni (solo grafici orari)
    const dayKs = [];
    if (cfg.dayLines) {
      for (let k = 1; k < n; k++) if (Fmt.hour(t[i0 + k]) === 0) dayKs.push(k);
    }

    let y0 = TOP;
    cfg.panels.forEach(p => {
      if (p.title) { const tt = el('text', { x: L, y: y0 + 9 }, svg); tt.textContent = p.title; y0 += TITLE_H; }
      const yb = y0 + p.h;
      const fmt = p.yfmt || defFmt;
      if (p.type === 'bars') {
        let mx = p.minMax || 1;
        for (let k = 0; k < n; k++) for (const a of [p.c, p.hi]) { const v = get(a, k); if (v != null && v > mx) mx = v; }
        const sc = niceScale(0, mx, 2);
        const y = v => yb - (v / sc.max) * p.h;
        for (let v = 0; v <= sc.max + 1e-9; v += sc.step) {
          el('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), class: v === 0 ? 'axis' : 'grid' }, svg);
          const tx = el('text', { x: L - 4, y: y(v) + 3.5, 'text-anchor': 'end' }, svg); tx.textContent = fmt(v);
        }
        const any = Array.from({ length: n }, (_, k) => get(p.c, k)).some(v => v != null);
        for (let k = 0; k < n; k++) {
          const v = get(p.c, k);
          if (v == null) { el('rect', { x: L + k * slot + 1, y: yb - 1.5, width: Math.max(1, slot - 2), height: 1.5, fill: '#5b6b7d' }, svg); continue; }
          if (v <= 0) continue;
          const h = Math.max(1, (v / sc.max) * p.h);
          el('rect', { x: L + k * slot + 0.8, y: yb - h, width: Math.max(1, slot - 1.6), height: h, rx: slot > 5 ? 1.5 : 0, fill: p.color ? p.color(v) : '#4aa3ff' }, svg);
        }
        if (p.hi && p.lo) {
          for (let k = 0; k < n; k++) {
            const a = get(p.lo, k), b = get(p.hi, k);
            if (a != null && b != null && b - a > 1e-9) el('line', { x1: cx(k), x2: cx(k), y1: y(a), y2: y(b), stroke: '#e6edf5', 'stroke-opacity': .55, 'stroke-width': 1 }, svg);
          }
        }
        if (!any) { const tx = el('text', { x: (L + W - R) / 2, y: y0 + p.h / 2, 'text-anchor': 'middle' }, svg); tx.textContent = 'non disponibile'; }
      } else {
        const vals = [];
        p.series.forEach(s => { for (let k = 0; k < n; k++) for (const a of [s.c, s.lo, s.hi]) { const v = get(a, k); if (v != null) vals.push(v); } });
        (p.hlines || []).forEach(hl => { if (p.includeH && fin(hl.v)) vals.push(hl.v); });
        if (p.min != null) vals.push(p.min);
        if (!vals.length) {
          el('line', { x1: L, x2: W - R, y1: yb, y2: yb, class: 'axis' }, svg);
          const tx = el('text', { x: (L + W - R) / 2, y: y0 + p.h / 2, 'text-anchor': 'middle' }, svg); tx.textContent = 'non disponibile';
        } else {
          const sc = niceScale(Math.min(...vals), Math.max(...vals), p.ticks || 3);
          const y = v => yb - ((v - sc.min) / (sc.max - sc.min)) * p.h;
          for (let v = sc.min; v <= sc.max + 1e-9; v += sc.step) {
            el('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), class: 'grid' }, svg);
            const tx = el('text', { x: L - 4, y: y(v) + 3.5, 'text-anchor': 'end' }, svg); tx.textContent = fmt(v);
          }
          p.series.forEach(s => {
            const cArr = Array.from({ length: n }, (_, k) => get(s.c, k));
            if (s.lo && s.hi) {
              const lo = Array.from({ length: n }, (_, k) => get(s.lo, k));
              const hi = Array.from({ length: n }, (_, k) => get(s.hi, k));
              const both = hi.map((v, k) => (v != null && lo[k] != null) ? 1 : null);
              segments(xs, both).forEach(seg => {
                const idx = seg.map(pt => xs.indexOf(pt[0]));
                const up = idx.map(k => `${xs[k].toFixed(1)},${y(hi[k]).toFixed(1)}`);
                const dn = idx.slice().reverse().map(k => `${xs[k].toFixed(1)},${y(lo[k]).toFixed(1)}`);
                el('polygon', { points: up.concat(dn).join(' '), fill: s.color, 'fill-opacity': .16 }, svg);
              });
            }
            segments(xs, cArr).forEach(seg => {
              if (seg.length === 1) { el('circle', { cx: seg[0][0], cy: y(seg[0][1]), r: 1.6, fill: s.color }, svg); return; }
              el('polyline', { points: seg.map(pt => `${pt[0].toFixed(1)},${y(pt[1]).toFixed(1)}`).join(' '), fill: 'none', stroke: s.color, 'stroke-width': s.width || 1.8, 'stroke-linejoin': 'round', 'stroke-dasharray': s.dash || '' }, svg);
            });
          });
          (p.hlines || []).forEach(hl => {
            if (!fin(hl.v) || hl.v < sc.min || hl.v > sc.max) return;
            el('line', { x1: L, x2: W - R, y1: y(hl.v), y2: y(hl.v), stroke: hl.color || '#ffb84a', 'stroke-dasharray': '4 3', 'stroke-width': 1.2 }, svg);
            if (hl.label) { const tx = el('text', { x: W - R - 2, y: y(hl.v) - 3, 'text-anchor': 'end' }, svg); tx.style.fill = hl.color || '#ffb84a'; tx.textContent = hl.label; }
          });
        }
      }
      y0 = yb + GAP;
    });

    const yEnd = H - BOT;
    dayKs.forEach(k => el('line', { x1: L + k * slot, x2: L + k * slot, y1: TOP, y2: yEnd, class: 'grid', 'stroke-dasharray': '2 3' }, svg));
    for (let k = 0; k < n; k++) {
      const s = cfg.xLabel ? cfg.xLabel(k, t[i0 + k]) : null;
      if (s) { const tx = el('text', { x: cx(k), y: H - 5, 'text-anchor': 'middle' }, svg); tx.textContent = s; }
    }

    const cursor = el('line', { class: 'cursor', y1: TOP, y2: yEnd, x1: cx(0), x2: cx(0) }, svg);
    function setIdx(k) {
      k = Math.max(0, Math.min(n - 1, k));
      cursor.setAttribute('x1', cx(k)); cursor.setAttribute('x2', cx(k));
      if (cfg.onIndex) cfg.onIndex(k, i0 + k);
    }
    function fromEvent(ev) {
      const r = svg.getBoundingClientRect();
      const xv = ((ev.clientX - r.left) / r.width) * W;
      setIdx(Math.floor((xv - L) / slot));
    }
    svg.addEventListener('pointerdown', fromEvent);
    svg.addEventListener('pointermove', fromEvent);
    setIdx(cfg.startIdx || 0);
    return { setIdx };
  }

  return { timeChart, rainColor, niceScale };
})();
