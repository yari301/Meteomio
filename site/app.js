/* MeteoMio — frontend. Legge data/latest.json (scritto dal collector); se è vecchio o manca, chiede
   Open-Meteo direttamente dal browser e lo dichiara. Nessun dato inventato: dove manca, "non disponibile". */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const fin = Fmt.isNum;
  const nowSec = () => Date.now() / 1000;

  function h(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    if (attrs) for (const k in attrs) {
      const v = attrs[k];
      if (v == null || v === false) continue;
      if (k === 'class') e.className = v;
      else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v === true ? '' : v);
    }
    for (const c of kids.flat(Infinity)) {
      if (c == null || c === false) continue;
      e.appendChild(typeof c === 'object' ? c : document.createTextNode(String(c)));
    }
    return e;
  }
  const lsGet = k => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* storage non disponibile: pazienza */ } };

  const S = {
    doc: null, fromCache: false, loadErr: null, fetchedAt: 0,
    placeId: null, fb: {}, fbState: {}, fbPlaces: null,
    cmpWin: '24h', hoursN: 48, relBucket: 'mid', mapMode: null, showAllDiv: false,
  };

  /* ------------------------------------------------------------------ dati */
  const staleMin = () => (S.doc && S.doc.meta && S.doc.meta.stale_after_min) || 90;
  const docAgeMin = () => (S.doc ? (nowSec() - S.doc.meta.generated_ts) / 60 : Infinity);
  const isStale = () => docAgeMin() > staleMin();
  const placeList = () => (S.doc ? S.doc.places : (S.fbPlaces || []));

  function curPlace() {
    const list = placeList();
    if (!list.length) return null;
    const base = list.find(p => p.id === S.placeId) || list[0];
    S.placeId = base.id;
    // dati diretti dal browser solo se quelli del server mancano o sono vecchi
    if ((!S.doc || isStale()) && S.fb[base.id]) return S.fb[base.id];
    return base;
  }
  const srcLabel = (p, id) => (p && p.forecast_sources && p.forecast_sources[id]) || id;

  async function fetchJSON(url, ms) {
    const ctl = new AbortController();
    const to = setTimeout(() => ctl.abort(), ms || 15000);
    try {
      const r = await fetch(url, { cache: 'no-store', signal: ctl.signal });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return { json: await r.json(), fromCache: r.headers.get('x-meteomio-cache') === '1' };
    } finally { clearTimeout(to); }
  }

  async function load() {
    $('reloadBtn').disabled = true;
    try {
      const r = await fetchJSON('data/latest.json?t=' + Date.now());
      if (!r.json || !Array.isArray(r.json.places) || !r.json.meta) throw new Error('formato inatteso');
      S.doc = r.json; S.fromCache = r.fromCache; S.loadErr = null;
    } catch (e) {
      S.loadErr = 'latest.json non leggibile: ' + (e.name === 'AbortError' ? 'timeout' : e.message);
      if (!S.doc) S.fromCache = false;
    }
    S.fetchedAt = Date.now();
    if (!S.doc && !S.fbPlaces) {
      try { S.fbPlaces = (await fetchJSON('data/places.json')).json.places || []; } catch (e) { /* nessun elenco luoghi */ }
    }
    if (!S.placeId) S.placeId = lsGet('meteomio.place');
    renderAll();
    $('reloadBtn').disabled = false;
    if (!S.doc || isStale()) {
      const p = placeList().find(x => x.id === S.placeId) || placeList()[0];
      if (p) loadFallback(p);
    }
  }

  /* ------------------------------------------------------- Open-Meteo diretto */
  async function loadFallback(p) {
    S.fbState[p.id] = 'carico…'; banners();
    const q = {
      latitude: p.lat, longitude: p.lon,
      hourly: 'temperature_2m,precipitation,wind_speed_10m,wind_gusts_10m,cloud_cover,freezing_level_height,snowfall',
      minutely_15: 'precipitation',
      current: 'temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,wind_gusts_10m,surface_pressure,cloud_cover',
      timeformat: 'unixtime', wind_speed_unit: 'kmh', timezone: 'Europe/Rome', forecast_days: 7,
    };
    if (fin(p.elevation_m)) q.elevation = p.elevation_m;             // quota vera del luogo, non quella della griglia
    try {
      const r = await fetchJSON('https://api.open-meteo.com/v1/forecast?' + new URLSearchParams(q), 15000);
      const d = r.json;
      if (!d || !d.hourly || !Array.isArray(d.hourly.time)) throw new Error('risposta senza dati orari');
      const hr = d.hourly, col = k => ({ c: Array.isArray(hr[k]) ? hr[k] : [] });
      const hourly = { t: hr.time, n: hr.time.map(() => 1), temp: col('temperature_2m'), precip: col('precipitation'),
        wind: col('wind_speed_10m'), gust: col('wind_gusts_10m'), cloud: col('cloud_cover'), fzl: col('freezing_level_height'), snow: col('snowfall') };
      let minutely = null;
      if (d.minutely_15 && Array.isArray(d.minutely_15.time)) minutely = { t: d.minutely_15.time, c: d.minutely_15.precipitation || [], by_source: {} };
      const byDay = new Map();
      hr.time.forEach((t, i) => {
        const k = Fmt.dateKey(t);
        if (!byDay.has(k)) byDay.set(k, { start: t, idx: [] });
        byDay.get(k).idx.push(i);
      });
      const daily = [];
      for (const [date, g] of byDay) {
        const vals = key => g.idx.map(i => hourly[key].c[i]).filter(fin);
        const t = vals('temp'), pr = vals('precip'), gu = vals('gust');
        if (g.idx.length < 6 && daily.length) continue;
        daily.push({ date, start: g.start, n_sources: 1, rain: null, agreement: null, vars: {
          temp_min: { c: t.length ? Math.min(...t) : null }, temp_max: { c: t.length ? Math.max(...t) : null },
          precip_sum: { c: pr.length ? pr.reduce((a, b) => a + b, 0) : null }, gust_max: { c: gu.length ? Math.max(...gu) : null } } });
      }
      const cu = d.current || {};
      S.fb[p.id] = { id: p.id, label: p.label, lat: p.lat, lon: p.lon, elevation_m: p.elevation_m, fallback: true, fetchedAt: nowSec(),
        observed: null, forecast_sources: { open_meteo: 'Open-Meteo (modello automatico)' },
        obs_sources: { model_current: { t: cu.time, temp: cu.temperature_2m, humidity: cu.relative_humidity_2m, wind: cu.wind_speed_10m,
          gust: cu.wind_gusts_10m, pres: cu.surface_pressure, kind: 'model_analysis' } },
        consensus: { start: hr.time[0], windows: {}, daily, hourly, minutely, sources: ['open_meteo'], divergences: [] } };
      S.fbState[p.id] = 'ok';
    } catch (e) {
      S.fbState[p.id] = 'errore: ' + (e.name === 'AbortError' ? 'timeout' : e.message);
      delete S.fb[p.id];
    }
    renderAll();
  }

  /* ----------------------------------------------------------------- banner */
  function banners() {
    const box = $('banners'); box.textContent = '';
    const d = S.doc, add = (cls, ...kids) => box.appendChild(h('div', { class: 'banner ' + cls }, ...kids));
    if (d && d.meta.synthetic) add('synth', 'DATI SINTETICI DI PROVA — NON È METEO REALE. Servono solo a collaudare l\'app.');
    if (!d) {
      add('red', h('b', null, 'Nessun dato dal server. '), S.loadErr || '', ' Non invento valori: finché non arriva un dato vero vedrai "non disponibile".');
    } else {
      if (S.fromCache) add('amber', h('b', null, 'Offline: '), 'mostro gli ultimi dati salvati sul telefono, generati alle ', Fmt.hm(d.meta.generated_ts), ' (', Fmt.ago(d.meta.generated_ts), ').');
      else if (S.loadErr) add('amber', S.loadErr + ' — mostro i dati già caricati.');
      if (isStale()) add('red', h('b', null, 'Dati del server vecchi di ' + Fmt.dur(docAgeMin() * 60) + '. '),
        'Il collector non gira o è in ritardo (soglia ' + staleMin() + ' min). Vedi "Stato del sistema".');
      const bad = d.status.filter(s => !s.ok && s.role !== 'map');
      if (bad.length) add('amber', (bad.length === 1 ? '1 fonte' : bad.length + ' fonti') + ' su ' + d.status.filter(s => s.role !== 'map').length + ' non disponibile nell\'ultimo ciclo: ',
        bad.map(s => s.label || s.id).join(', ') + '.');
    }
    if (!d || isStale()) {
      const p = placeList().find(x => x.id === S.placeId) || placeList()[0];
      const st = p && S.fbState[p.id];
      if (st === 'ok') add('blue', h('b', null, 'Open-Meteo diretto dal browser. '), 'Una sola fonte, nessun consenso, nessuna valutazione AI, nessun confronto tra modelli.');
      else if (st === 'carico…') add('blue', 'Provo a leggere Open-Meteo direttamente dal browser…');
      else if (st) add('red', h('b', null, 'Open-Meteo diretto non disponibile: '), st.replace(/^errore: /, ''));
    }
  }

  /* ------------------------------------------------------------ utilità ago */
  function agoSpan(ts, pre, oldMin) {
    const old = oldMin && (nowSec() - ts) / 60 > oldMin;
    return h('span', { class: 'ago' + (old ? ' old' : ''), 'data-ts': ts, 'data-pre': pre || '', 'data-old': oldMin || '' }, (pre || '') + Fmt.ago(ts));
  }
  function tickAges() {
    document.querySelectorAll('.ago').forEach(e => {
      const ts = parseFloat(e.dataset.ts);
      e.textContent = (e.dataset.pre || '') + Fmt.ago(ts);
      if (e.dataset.old) e.classList.toggle('old', (nowSec() - ts) / 60 > parseFloat(e.dataset.old));
    });
    if (S.doc) banners();
  }

  /* --------------------------------------------------------------- 1. ADESSO */
  const WX = { RA: 'pioggia', DZ: 'pioviggine', SN: 'neve', SG: 'neve granulare', GR: 'grandine', GS: 'graupel', TS: 'temporale', SH: 'rovescio',
    FG: 'nebbia', BR: 'foschia', HZ: 'foschia secca', FZ: 'congelante', PL: 'ghiaccio', UP: 'precipitazione', FU: 'fumo', VA: 'cenere' };
  function decodeWx(s) {
    if (!s) return null;
    return String(s).split(/\s+/).filter(Boolean).map(tok => {
      let suf = '';
      if (tok[0] === '-') { suf = ' debole'; tok = tok.slice(1); } else if (tok[0] === '+') { suf = ' forte'; tok = tok.slice(1); }
      const w = []; for (let i = 0; i < tok.length; i += 2) w.push(WX[tok.slice(i, i + 2)] || tok.slice(i, i + 2));
      return w.join(' ') + suf;
    }).join(', ');
  }

  function rainSummary(p) {
    const c = p.consensus; if (!c || !c.windows) return null;
    const out = [];
    for (const [k, lab] of [['3h', 'Prossime 3 h'], ['24h', 'Prossime 24 h']]) {
      const w = c.windows[k]; if (!w || !w.rain) continue;
      const r = w.rain, ps = w.vars && w.vars.precip_sum;
      let t = `${lab}: pioggia (≥${r.threshold_mm} mm) prevista da ${r.yes.length} ${r.yes.length === 1 ? 'fonte' : 'fonti'} su ${r.n}`;
      if (ps && fin(ps.c)) t += `, totale mediano ${Fmt.num(ps.c, 1)} mm`;
      if (r.divergent) t += ' — fonti discordi';
      out.push(t + '.');
    }
    const w24 = c.windows['24h'];
    if (w24 && w24.vars && w24.vars.temp_min && w24.vars.temp_max) {
      out.push(`Temperatura 24 h: ${Fmt.num(w24.vars.temp_min.c, 0)}…${Fmt.num(w24.vars.temp_max.c, 0)} °C, raffica max ${Fmt.num(w24.vars.gust_max && w24.vars.gust_max.c, 0)} km/h.`);
    }
    return out.length ? out : null;
  }

  function aiBlock(p) {
    const ai = S.doc && S.doc.ai;
    if (p.fallback) return h('div', { class: 'verdict' }, h('span', { class: 'muted' }, 'Valutazione AI non calcolata: sto mostrando dati diretti dal browser.'));
    if (!ai) return h('div', { class: 'verdict' }, h('span', { class: 'muted' }, 'Valutazione AI non disponibile.'));
    if (ai.place && ai.place !== p.id) {
      const ap = S.doc.places.find(x => x.id === ai.place);
      return h('div', { class: 'verdict' }, h('span', { class: 'muted' }, 'La valutazione AI è calcolata solo per ' + (ap ? ap.label : ai.place) + '. Qui valgono i numeri delle fonti.'));
    }
    if (ai.status === 'ok' && ai.result) {
      const r = ai.result, v = r.verdetto || {};
      const gen = Fmt.isoTs(ai.generated);
      const conf = fin(r.confidenza) ? Math.max(0, Math.min(100, r.confidenza)) : null;
      const prob = (k) => (r.probabilita && r.probabilita[k]) || {};
      const cell = x => h('span', { class: 'v' }, fin(x) ? x + '%' : '—');
      const more = h('details', null, h('summary', null, 'Altri orizzonti, probabilità e note'),
        h('div', { class: 'row' }, h('b', null, '72h'), v['72h'] || '—'),
        h('div', { class: 'row' }, h('b', null, '7g'), v['7d'] || '—'),
        h('div', { class: 'probs' }, h('span'), ...['3h', '24h', '72h', '7g'].map(x => h('span', { class: 'hd' }, x)),
          ...[['pioggia', 'Pioggia'], ['temporale', 'Temporale'], ['neve', 'Neve']].flatMap(([k, lab]) =>
            [h('span', { class: 'nm' }, lab), cell(prob(k)['3h']), cell(prob(k)['24h']), cell(prob(k)['72h']), cell(prob(k)['7d'])])),
        r.fonte_piu_credibile ? h('p', { class: 'src-line' }, h('b', null, 'Fonte più credibile: '), srcLabel(p, r.fonte_piu_credibile.id), ' — ', r.fonte_piu_credibile.motivo) : null,
        (r.avvisi && r.avvisi.length) ? h('ul', { class: 'divs' }, r.avvisi.map(a => h('li', null, a))) : null,
        (ai.crosscheck && ai.crosscheck.length) ? h('div', null, h('p', { class: 'small', style: 'color:var(--amber)' }, 'Controllo automatico AI ↔ fonti:'),
          h('ul', { class: 'divs' }, ai.crosscheck.map(a => h('li', null, a)))) : null);
      return h('div', { class: 'verdict' },
        h('div', { class: 'row' }, h('b', null, '3h'), v['3h'] || '—'),
        h('div', { class: 'row' }, h('b', null, '24h'), v['24h'] || '—'),
        h('div', { class: 'conf' }, r.incerto ? h('span', { class: 'tag warn' }, 'incerto') : null, 'Confidenza ' + (conf == null ? '—' : conf + '/100'),
          h('div', { class: 'bar' }, h('i', { style: 'width:' + (conf || 0) + '%' }))),
        h('p', { class: 'small muted' }, 'AI: ' + (ai.provider || '?') + (ai.model ? ' · ' + ai.model : ''), gen ? [' · generato ', Fmt.hm(gen), ' (', Fmt.ago(gen), ')'] : '',
          ai.reused ? ' · verdetto riusato' : ''),
        more);
    }
    const reason = { non_disponibile: 'nessun provider AI ha risposto', output_non_valido: 'la risposta AI non ha superato i controlli ed è stata scartata (niente numeri inventati)',
      disattivata: 'AI disattivata in config', non_eseguita: 'nessuna previsione da valutare' }[ai.status] || ai.status;
    const last = ai.last_ok ? Fmt.isoTs(ai.last_ok) : null;
    return h('div', { class: 'verdict' }, h('b', null, 'Valutazione AI non disponibile'), h('span', { class: 'muted' }, ' — ' + reason + '.'),
      last ? h('p', { class: 'small muted' }, 'Ultimo verdetto valido: ', Fmt.hm(last), ' (', Fmt.ago(last), '), non mostrato perché vecchio.') : null,
      (ai.attempts && ai.attempts.length) ? h('details', null, h('summary', null, 'Tentativi'), h('ul', { class: 'divs' }, ai.attempts.map(a => h('li', { class: 's1' }, a.provider + ': ' + a.esito)))) : null,
      (ai.errors && ai.errors.length && ai.status === 'output_non_valido') ? h('ul', { class: 'divs' }, ai.errors.map(a => h('li', { class: 's1' }, a))) : null);
  }

  function sNow() {
    const sec = $('sec-now'); sec.textContent = '';
    const p = curPlace();
    if (!p) { sec.append(h('p', { class: 'muted' }, 'Nessun luogo disponibile.')); return; }
    const d = S.doc;
    const upTs = p.fallback ? p.fetchedAt : (d ? d.meta.generated_ts : null);
    sec.append(h('div', { class: 'now-head' }, h('span', { class: 'place-name' }, p.label + (fin(p.elevation_m) ? ' · ' + p.elevation_m + ' m' : '')),
      upTs ? h('span', { class: 'upd' }, p.fallback ? 'letto ' : 'aggiornato ', agoSpan(upTs, '', 60)) : h('span', { class: 'upd old' }, 'mai aggiornato')));
    const o = p.observed, mc = p.obs_sources && p.obs_sources.model_current;
    const src = (o && fin(o.temp)) ? o : mc;
    const isObs = !!(o && fin(o.temp));
    const kvs = [];
    if (src) {
      kvs.push(['Vento', fin(src.wind) ? Fmt.num(src.wind, 0) + ' km/h' + (fin(src.gust) ? ` (raff. ${Fmt.num(src.gust, 0)})` : '') : '—']);
      kvs.push(['Pressione', fin(src.pres) ? Fmt.num(src.pres, 0) + ' hPa' : '—']);
      if (isObs) {
        kvs.push(['Piove ora', o.raining === true ? 'sì' : o.raining === false ? 'no' : '—']);
        const wx = decodeWx(o.wx); if (wx) kvs.push(['Fenomeno', wx]);
      } else if (fin(src.humidity)) kvs.push(['Umidità', Fmt.num(src.humidity, 0) + ' %']);
    }
    const tags = [];
    if (isObs) {
      tags.push(h('span', { class: 'tag ok' }, 'osservato' + (o.stations && o.stations.length ? ' · ' + o.stations.join(' · ') : '')));
      if (o.t) tags.push(h('span', { class: 'tag' + ((nowSec() - o.t) / 60 > 90 ? ' bad' : '') }, agoSpan(o.t, '', 90)));
    } else if (src) {
      tags.push(h('span', { class: 'tag warn' }, 'stima del modello, NON è un\'osservazione'));
      if (src.t) tags.push(h('span', { class: 'tag' }, agoSpan(src.t)));
    } else tags.push(h('span', { class: 'tag bad' }, 'nessuna osservazione né stima disponibile'));
    sec.append(h('div', { class: 'now-main' },
      h('div', { class: 'temp-big mono' }, src && fin(src.temp) ? Fmt.num(src.temp, 1) : '—', h('small', null, '°C')),
      h('div', { class: 'kv' }, kvs.flat().map(x => h('span', null, x)))));
    sec.append(h('div', null, tags));
    if (isObs && mc && fin(mc.temp)) sec.append(h('p', { class: 'small muted' }, `Modello (stima) alla stessa ora: ${Fmt.num(mc.temp, 1)} °C — scarto ${Fmt.num(mc.temp - o.temp, 1)} °C.`));
    if (!isObs && d) {
      const obsBad = d.status.filter(s => s.role === 'obs' && s.id !== 'om_current' && !s.ok);
      obsBad.forEach(s => sec.append(h('p', { class: 'small muted' }, `${s.label || s.id}: non disponibile` + (s.last_ok ? ` · ultimo dato buono ${Fmt.hm(Fmt.isoTs(s.last_ok))} (${Fmt.ago(Fmt.isoTs(s.last_ok))})` : ' · mai riuscita'))));
    }
    sec.append(aiBlock(p));
    const rs = rainSummary(p);
    if (rs) sec.append(h('div', { class: 'calc' }, h('p', { class: 'small muted' }, 'Sintesi calcolata dalle fonti (senza AI):'), rs.map(t => h('p', { class: 'small' }, t))));
  }

  /* ------------------------------------------------------------ 2. PROSSIME ORE */
  const lohi = (m, key) => {                      // min/max tra le fonti per ogni istante
    const ids = Object.keys(m.by_source || {}); if (!ids.length) return {};
    const lo = [], hi = [];
    for (let i = 0; i < m.t.length; i++) {
      const v = ids.map(s => m.by_source[s][i]).filter(fin);
      lo.push(v.length ? Math.min(...v) : null); hi.push(v.length ? Math.max(...v) : null);
    }
    return { lo, hi };
  };
  const firstIdx = (t, from) => { for (let i = 0; i < t.length; i++) if (t[i] >= from) return i; return -1; };

  function sHours() {
    const sec = $('sec-hours'); sec.textContent = '';
    const p = curPlace(); const c = p && p.consensus;
    sec.append(h('h2', null, 'Prossime ore'));
    if (!c) { sec.append(h('p', { class: 'muted' }, 'Previsioni non disponibili per questo luogo.')); return; }
    const now = nowSec();

    // --- pioggia a 15 minuti
    const m = c.minutely;
    sec.append(h('h3', null, 'Pioggia, prossime 3 ore (passi da 15 min)'));
    const i0m = m ? firstIdx(m.t, now - 900) : -1;
    const nm = m && i0m >= 0 ? Math.min(12, m.t.length - i0m) : 0;
    if (nm < 4) {
      sec.append(h('p', { class: 'muted small' }, 'Non disponibile: nessun modello a 15 minuti (ICON-D2, AROME) ha dati aggiornati per questo luogo.'));
    } else {
      const ro = h('div', { class: 'readout' }), host = h('div', { class: 'chart-wrap' });
      const ids = Object.keys(m.by_source || {});
      const lh = lohi(m);
      const wet = []; for (let k = 0; k < nm; k++) if (fin(m.c[i0m + k]) && m.c[i0m + k] >= 0.1) wet.push(k);
      const nSrcWet = ids.filter(s => m.by_source[s].slice(i0m, i0m + nm).some(v => fin(v) && v >= 0.1)).length;
      sec.append(h('p', { class: 'small' }, wet.length
        ? `Consenso: pioggia (≥0.1 mm/15′) dalle ${Fmt.hm(m.t[i0m + wet[0]])}` + (m.t[i0m + wet[0]] > now ? ` (tra ${Fmt.dur(m.t[i0m + wet[0]] - now)})` : ' (in corso)') + '.'
        : 'Consenso: nessuna pioggia (≥0.1 mm/15′) nelle prossime 3 ore.',
        ids.length ? ` ${nSrcWet} ${nSrcWet === 1 ? 'fonte' : 'fonti'} su ${ids.length} a 15′ la prevede${nSrcWet === 1 ? '' : 'no'}.` : ''));
      sec.append(ro, host);
      Charts.timeChart(host, { t: m.t, i0: i0m, n: nm, label: 'Pioggia ogni 15 minuti',
        panels: [{ type: 'bars', h: 70, c: m.c, lo: lh.lo, hi: lh.hi, minMax: 0.5, color: v => Charts.rainColor(v * 4), yfmt: v => String(Math.round(v * 100) / 100) }],
        xLabel: (k, ts) => (k % 4 === 0 ? Fmt.hm(ts) : null),
        onIndex: (k, i) => {
          ro.textContent = '';
          ro.append(h('b', null, Fmt.hm(m.t[i])), ` · consenso ${Fmt.num(m.c[i], 2)} mm/15′`,
            ids.length ? ' · ' + ids.map(s => `${srcLabel(p, s)} ${Fmt.num(m.by_source[s][i], 2)}`).join(', ') : '');
        } });
      sec.append(h('p', { class: 'legend' }, h('span', null, h('i', { style: 'background:#3d95f0' }), 'barre = consenso (mm ogni 15 min)'), h('span', null, h('i', { style: 'background:#e6edf5;width:2px' }), 'baffo = min–max tra le fonti')));
    }

    // --- orario
    sec.append(h('h3', null, 'Andamento'));
    sec.append(h('div', { class: 'seg', role: 'tablist' }, [[24, '24 h'], [48, '48 h'], [72, '72 h'], [168, '7 giorni']].map(([n, lab]) =>
      h('button', { type: 'button', role: 'tab', 'aria-selected': S.hoursN === n ? 'true' : 'false', onclick: () => { S.hoursN = n; sHours(); } }, lab))));
    const hr = c.hourly;
    const i0 = hr ? firstIdx(hr.t, now - 3599) : -1;
    const n = hr && i0 >= 0 ? Math.min(S.hoursN, hr.t.length - i0) : 0;
    if (n < 6) { sec.append(h('p', { class: 'muted small' }, 'Dati orari non disponibili o scaduti.')); return; }
    const ro = h('div', { class: 'readout' }), host = h('div', { class: 'chart-wrap' });
    sec.append(ro, host);
    const g = (o, i) => (o && o.c && fin(o.c[i])) ? o : null;
    Charts.timeChart(host, { t: hr.t, i0, n, label: 'Temperatura, pioggia e vento', dayLines: true,
      panels: [
        { type: 'line', h: 100, title: 'Temperatura °C', yfmt: v => Math.round(v) + '°', series: [{ c: hr.temp.c, lo: hr.temp.lo, hi: hr.temp.hi, color: '#ffb84a' }] },
        { type: 'bars', h: 46, title: 'Pioggia mm/h', c: hr.precip.c, lo: hr.precip.lo, hi: hr.precip.hi, minMax: 2, color: v => Charts.rainColor(v) },
        { type: 'line', h: 64, title: 'Vento (blu) e raffiche (rosso) km/h', min: 0, yfmt: v => Math.round(v),
          series: [{ c: hr.gust.c, lo: hr.gust.lo, hi: hr.gust.hi, color: '#ff7a7a', width: 1.4 }, { c: hr.wind.c, lo: hr.wind.lo, hi: hr.wind.hi, color: '#4aa3ff' }] }],
      xLabel: (k, ts) => { const hh = Fmt.hour(ts); if (hh === 0) return Fmt.wd(ts); return (n <= 72 && hh % 6 === 0) ? String(hh).padStart(2, '0') : null; },
      onIndex: (k, i) => {
        const r = (o, d, u) => { if (!o || !fin(o.c[i])) return '—'; let s = Fmt.num(o.c[i], d) + u; if (fin(o.lo && o.lo[i]) && fin(o.hi && o.hi[i]) && o.hi[i] - o.lo[i] > 0.05) s += ` (${Fmt.num(o.lo[i], d)}–${Fmt.num(o.hi[i], d)})`; return s; };
        ro.textContent = '';
        ro.append(h('b', null, Fmt.wdhm(hr.t[i])), ` · ${r(hr.temp, 1, '°')} · pioggia ${r(hr.precip, 1, ' mm')} · vento ${r(hr.wind, 0, '')}, raffica ${r(hr.gust, 0, ' km/h')} · nuvole ${Fmt.num(hr.cloud && hr.cloud.c[i], 0, '%')} · ${hr.n ? hr.n[i] : '?'} ${hr.n && hr.n[i] === 1 ? 'fonte' : 'fonti'}`);
      } });
    sec.append(h('p', { class: 'legend' }, h('span', null, 'banda / baffi = min–max tra le fonti'), h('span', null, 'tocca e trascina per i valori')));
  }

  /* ----------------------------------------------------------------- 7 GIORNI */
  function sDays() {
    const sec = $('sec-days'); sec.textContent = '';
    const p = curPlace(); const c = p && p.consensus;
    sec.append(h('h2', null, 'Prossimi 7 giorni'));
    if (!c || !c.daily || !c.daily.length) { sec.append(h('p', { class: 'muted' }, 'Non disponibile.')); return; }
    const mins = c.daily.map(d => d.vars.temp_min && d.vars.temp_min.c).filter(fin), maxs = c.daily.map(d => d.vars.temp_max && d.vars.temp_max.c).filter(fin);
    const gmin = Math.min(...mins), gmax = Math.max(...maxs), span = Math.max(1, gmax - gmin);
    const today = Fmt.dateKey(nowSec());
    c.daily.forEach(d => {
      const v = d.vars || {}, tmin = v.temp_min && v.temp_min.c, tmax = v.temp_max && v.temp_max.c, pr = v.precip_sum && v.precip_sum.c, gu = v.gust_max && v.gust_max.c;
      const divT = (v.temp_max && v.temp_max.divergent) || (v.temp_min && v.temp_min.divergent);
      const warn = [divT ? 'temperature discordi' : null, d.rain && d.rain.divergent ? 'pioggia: fonti discordi' : null, v.gust_max && v.gust_max.divergent ? 'raffiche discordi' : null].filter(Boolean);
      const left = fin(tmin) ? ((tmin - gmin) / span) * 100 : 0, width = fin(tmin) && fin(tmax) ? Math.max(4, ((tmax - tmin) / span) * 100) : 0;
      sec.append(h('div', { class: 'day' },
        h('div', { class: 'dn' }, Fmt.dateKey(d.start) === today ? 'Oggi' : Fmt.wd(d.start), h('small', null, Fmt.dm(d.start))),
        h('div', null, h('div', { class: 'tt mono' }, h('span', null, Fmt.num(tmin, 0, '°')), h('span', null, Fmt.num(tmax, 0, '°'))),
          h('div', { class: 'range' }, width ? h('i', { style: `left:${left}%;width:${width}%` }) : null)),
        h('div', { class: 'rr mono' }, h('div', { class: 'rn' }, fin(pr) ? Fmt.num(pr, pr < 10 ? 1 : 0, ' mm') : '—'),
          d.rain ? h('div', { class: 'muted small' }, `pioggia ${d.rain.yes.length}/${d.rain.n}`) : null),
        h('div', { class: 'ex' }, `raffica max ${Fmt.num(gu, 0)} km/h` + (d.n_sources ? ` · ${d.n_sources} ${d.n_sources === 1 ? 'fonte' : 'fonti'}` : ''),
          warn.length ? h('span', { class: 'warn-ic' }, ' ⚠ ' + warn.join(', ')) : null)));
    });
  }

  /* ------------------------------------------------------------- 3. CONFRONTO */
  const WINS = [['3h', '3 ore'], ['24h', '24 ore'], ['72h', '72 ore'], ['7d', '7 giorni']];
  function sCompare() {
    const sec = $('sec-compare'); sec.textContent = '';
    const p = curPlace(); const c = p && p.consensus;
    sec.append(h('h2', null, 'Confronto tra le fonti'));
    if (!c) { sec.append(h('p', { class: 'muted' }, 'Non disponibile.')); return; }
    if (p.fallback || !c.windows || !Object.keys(c.windows).length) {
      sec.append(h('p', { class: 'muted' }, 'Con un\'unica fonte diretta non c\'è nulla da confrontare: serve il dato del collector.')); return;
    }
    sec.append(h('div', { class: 'seg', role: 'tablist' }, WINS.map(([k, lab]) => h('button', { type: 'button', role: 'tab', 'aria-selected': S.cmpWin === k ? 'true' : 'false',
      onclick: () => { S.cmpWin = k; sCompare(); } }, lab))));
    const w = c.windows[S.cmpWin];
    if (!w) { sec.append(h('p', { class: 'muted' }, 'Finestra non disponibile.')); return; }
    const V = w.vars || {}, r = w.rain;
    const outlier = (blk, sid) => blk && blk.divergent && blk.by_source && fin(blk.by_source[sid]) && Math.abs(blk.by_source[sid] - blk.c) >= 0.5 * blk.spread - 1e-9;
    const cons = ['temp_mean', 'precip_sum', 'gust_max'].map(k => V[k]);
    const rows = [h('tr', { class: 'cons' }, h('td', null, 'Consenso'),
      h('td', { class: 'mono' }, cons[0] ? Fmt.num(cons[0].c, 1, '°') : '—'),
      h('td', { class: 'mono' }, cons[1] ? Fmt.num(cons[1].c, 1, ' mm') + (r ? ` · ${r.yes.length}/${r.n} sì` : '') : '—'),
      h('td', { class: 'mono' }, cons[2] ? Fmt.num(cons[2].c, 0) : '—'))];
    const minority = r && r.divergent ? (r.yes.length <= r.no.length ? 'yes' : 'no') : null;
    const known = new Set(c.sources || []);
    (c.sources || []).forEach(sid => {
      const t = V.temp_mean && V.temp_mean.by_source && V.temp_mean.by_source[sid], pr = V.precip_sum && V.precip_sum.by_source && V.precip_sum.by_source[sid], gu = V.gust_max && V.gust_max.by_source && V.gust_max.by_source[sid];
      const inRain = r ? (r.yes.includes(sid) ? 'yes' : r.no.includes(sid) ? 'no' : r.borderline.includes(sid) ? 'b' : null) : null;
      if (![t, pr, gu].some(fin)) { rows.push(h('tr', null, h('td', null, srcLabel(p, sid)), h('td', { class: 'na', colspan: 3 }, 'non copre questa finestra'))); return; }
      rows.push(h('tr', null, h('td', null, srcLabel(p, sid)),
        h('td', { class: 'mono' + (outlier(V.temp_mean, sid) ? ' div' : '') }, Fmt.num(t, 1, '°')),
        h('td', { class: 'mono ' + (inRain === 'yes' ? 'yes' : '') + (minority && inRain === minority ? ' div' : '') }, Fmt.num(pr, 1, ' mm') + (inRain === 'yes' ? ' ☂' : inRain === 'b' ? ' ~' : '')),
        h('td', { class: 'mono' + (outlier(V.gust_max, sid) ? ' div' : '') }, Fmt.num(gu, 0))));
    });
    if (S.doc) S.doc.status.filter(s => s.role === 'forecast' && !s.ok && !known.has(s.id)).forEach(s => {
      const lo = s.last_ok ? Fmt.isoTs(s.last_ok) : null;
      rows.push(h('tr', null, h('td', null, s.label || s.id), h('td', { class: 'na', colspan: 3 }, 'non disponibile' + (lo ? ` · ultimo dato buono ${Fmt.hm(lo)} (${Fmt.ago(lo)})` : ' · mai riuscita'))));
    });
    sec.append(h('div', { class: 'tbl-scroll' }, h('table', null, h('thead', null, h('tr', null, h('th', null, 'Fonte'), h('th', null, 'T media'), h('th', null, 'Pioggia'), h('th', null, 'Raff. km/h'))), h('tbody', null, rows))));
    sec.append(h('p', { class: 'small muted' }, 'Ambra = lontano dal consenso su una variabile discordante. ☂ = supera ' + (r ? r.threshold_mm : '—') + ' mm. ',
      fin(w.agreement) ? `Accordo complessivo ${Math.round(w.agreement * 100)}%.` : ''));
    const divs = (c.divergences || []).slice().sort((a, b) => b.severity - a.severity);
    if (divs.length) {
      const shown = S.showAllDiv ? divs : divs.slice(0, 5);
      const ids = Object.keys(p.forecast_sources || {}).sort((a, b) => b.length - a.length);
      const pretty = t => ids.reduce((acc, id) => acc.split(id).join(srcLabel(p, id)), t);       // id tecnici -> nomi leggibili
      sec.append(h('h3', null, 'Divergenze segnalate'), h('ul', { class: 'divs' }, shown.map(d => h('li', { class: 's' + d.severity }, pretty(d.text)))));
      if (divs.length > 5) sec.append(h('button', { type: 'button', class: 'link', onclick: () => { S.showAllDiv = !S.showAllDiv; sCompare(); } }, S.showAllDiv ? 'Mostra meno' : `Mostra tutte (${divs.length})`));
    } else sec.append(h('p', { class: 'small muted' }, 'Nessuna divergenza rilevante tra le fonti.'));
  }

  /* ----------------------------------------------------------------- 4. MAPPA */
  function sMap() {
    const d = S.doc, p = curPlace(), note = $('mapNote');
    if (p) MapView.setPlace(p.lat, p.lon, p.label);
    const maps = d && !isStale() ? d.maps : (d ? d.maps : null);
    const st = id => d && d.status.find(s => s.id === id);
    const reason = id => { const s = st(id); return s ? (s.error || 'non disponibile') + (s.last_ok ? ' · ultimo ok ' + Fmt.hm(Fmt.isoTs(s.last_ok)) : '') : 'nessun dato'; };
    const modes = [];
    const dpc = maps && maps.dpc_radar;
    if (dpc && dpc.layers && dpc.layers.length) dpc.layers.forEach(l => modes.push({ id: 'dpc:' + l.name, label: 'Radar ' + (l.label || l.name), kind: 'wms_radar', wms: dpc.wms, version: dpc.version, layer: l.name, frames: l.frames, tiled: true, opacity: 0.75, attribution: dpc.attribution }));
    else modes.push({ id: 'dpc', label: 'Radar DPC', disabled: true, reason: reason('dpc_radar') });
    const rv = maps && maps.rainviewer;
    if (rv && rv.past && rv.past.length) modes.push({ id: 'rv', label: 'RainViewer', kind: 'xyz', host: rv.host, frames: rv.past.concat(rv.nowcast || []), maxZoom: rv.max_zoom, opacity: 0.75, attribution: rv.attribution });
    else modes.push({ id: 'rv', label: 'RainViewer', disabled: true, reason: reason('rainviewer') });
    const eu = maps && maps.eumetsat;
    if (eu && eu.layers && eu.layers.length) eu.layers.forEach(l => modes.push({ id: 'sat:' + l.name, label: 'Sat ' + (l.label || l.name), kind: 'wms_sat', wms: eu.wms, version: eu.version, layer: l.name, frames: l.frames, opacity: 0.9, attribution: eu.attribution }));
    else modes.push({ id: 'sat', label: 'Satellite', disabled: true, reason: reason('eumetsat') });
    S.mapNotes = { dpc: dpc && dpc.attribution, rv: rv && rv.attribution, eu: eu && eu.attribution, un: modes.filter(m => m.disabled).map(m => `${m.label}: ${m.reason}`) };
    MapView.setModes(modes, S.mapMode);
    if (!note.textContent) note.textContent = '';
  }
  function mapNote(info) {
    const note = $('mapNote'); if (!note) return;
    const un = (S.mapNotes && S.mapNotes.un) || [];
    const parts = [];
    const m = MapView.current();
    if (info && info.empty) parts.push('Nessun frame disponibile per questo livello.');
    if (info && info.none) parts.push('Nessun livello mappa disponibile.');
    if (info && info.lastTs) {
      S.mapMode = m && m.id;
      const age = (nowSec() - info.lastTs) / 60;
      parts.push(`Frame ${Fmt.hm(info.frameTs)}${info.idx === info.n - 1 ? ' (ultimo)' : ''}; ultimo frame ${Fmt.hm(info.lastTs)}, ${Fmt.ago(info.lastTs)}` + (age > 40 ? ' — ATTENZIONE: frame vecchio' : '') + '.');
      note.dataset.old = age > 40 ? '1' : '';
    }
    const hl = MapView.health(); if (hl) parts.push(hl);
    if (un.length) parts.push('Non disponibili: ' + un.join('; ') + '.');
    parts.push('Mappa: due dita per spostarla.');
    note.textContent = parts.join(' ');
    note.style.color = (note.dataset.old === '1' || (hl && /non carica/.test(hl))) ? 'var(--amber)' : '';
  }

  /* --------------------------------------------------------------- 5. MONTAGNA */
  function sMountain() {
    const sec = $('sec-mountain'); sec.textContent = '';
    const p = curPlace(); const c = p && p.consensus;
    sec.append(h('h2', null, 'Montagna'));
    if (!c) { sec.append(h('p', { class: 'muted' }, 'Non disponibile.')); return; }
    const now = nowSec(), hr = c.hourly, i0 = hr ? firstIdx(hr.t, now - 3599) : -1;
    const el = p.elevation_m, W = c.windows || {};
    const fz = hr && i0 >= 0 && hr.fzl ? hr.fzl.c[i0] : null;
    const v = (k, w) => W[w] && W[w].vars && W[w].vars[k];
    const kv = [['Quota del luogo', fin(el) ? el + ' m' : '—'],
      ['Zero termico ora', fin(fz) ? `${Fmt.num(fz, 0)} m` + (fin(el) ? ` (${fz >= el ? '+' : '−'}${Fmt.num(Math.abs(fz - el), 0)} m rispetto alla quota)` : '') : 'non disponibile'],
      ['Neve prevista 24 h', v('snow_sum', '24h') ? Fmt.num(v('snow_sum', '24h').c, 1, ' cm') + (v('snow_sum', '24h').spread > 0.5 ? ` (${Fmt.num(v('snow_sum', '24h').lo, 1)}–${Fmt.num(v('snow_sum', '24h').hi, 1)})` : '') : '—'],
      ['Neve prevista 72 h', v('snow_sum', '72h') ? Fmt.num(v('snow_sum', '72h').c, 1, ' cm') : '—'],
      ['Raffica max 24 h', v('gust_max', '24h') ? Fmt.num(v('gust_max', '24h').c, 0, ' km/h') : '—'],
      ['Temp. min 24 h', v('temp_min', '24h') ? Fmt.num(v('temp_min', '24h').c, 1, ' °C') : '—']];
    sec.append(h('div', { class: 'kv' }, kv.flat().map(x => h('span', null, x))));
    const n = hr && i0 >= 0 ? Math.min(72, hr.t.length - i0) : 0;
    if (n >= 6) {
      const ro = h('div', { class: 'readout' }), host = h('div', { class: 'chart-wrap' });
      sec.append(ro, host);
      Charts.timeChart(host, { t: hr.t, i0, n, dayLines: true, label: 'Zero termico, neve e raffiche',
        panels: [
          { type: 'line', h: 90, title: 'Zero termico m (tratteggio = quota del luogo)', yfmt: x => Math.round(x), includeH: true, hlines: fin(el) ? [{ v: el, label: el + ' m' }] : [],
            series: [{ c: hr.fzl.c, lo: hr.fzl.lo, hi: hr.fzl.hi, color: '#7cc0ff' }] },
          { type: 'bars', h: 40, title: 'Neve cm/h', c: hr.snow.c, lo: hr.snow.lo, hi: hr.snow.hi, minMax: 1, color: () => '#d7ecff' },
          { type: 'line', h: 56, title: 'Raffiche km/h', min: 0, yfmt: x => Math.round(x), series: [{ c: hr.gust.c, lo: hr.gust.lo, hi: hr.gust.hi, color: '#ff7a7a' }] }],
        xLabel: (k, ts) => { const hh = Fmt.hour(ts); return hh === 0 ? Fmt.wd(ts) : (hh % 12 === 0 ? String(hh).padStart(2, '0') : null); },
        onIndex: (k, i) => {
          ro.textContent = '';
          ro.append(h('b', null, Fmt.wdhm(hr.t[i])), ` · zero termico ${Fmt.num(hr.fzl.c[i], 0, ' m')} · neve ${Fmt.num(hr.snow.c[i], 1, ' cm/h')} · raffica ${Fmt.num(hr.gust.c[i], 0, ' km/h')}`);
        } });
    } else sec.append(h('p', { class: 'muted small' }, 'Serie orarie non disponibili.'));
    if (!p.fallback && S.doc && S.doc.places.length > 1) {
      sec.append(h('h3', null, 'Tutti i luoghi'));
      const rows = S.doc.places.map(pl => {
        const cc = pl.consensus, w = cc && cc.windows, hh = cc && cc.hourly, ii = hh ? firstIdx(hh.t, now - 3599) : -1;
        const f = hh && ii >= 0 && hh.fzl ? hh.fzl.c[ii] : null;
        return h('tr', null, h('td', null, pl.label), h('td', { class: 'mono' }, fin(pl.elevation_m) ? pl.elevation_m + ' m' : '—'), h('td', { class: 'mono' }, Fmt.num(f, 0, ' m')),
          h('td', { class: 'mono' }, w && w['24h'] && w['24h'].vars.snow_sum ? Fmt.num(w['24h'].vars.snow_sum.c, 1, ' cm') : '—'),
          h('td', { class: 'mono' }, w && w['24h'] && w['24h'].vars.gust_max ? Fmt.num(w['24h'].vars.gust_max.c, 0) : '—'));
      });
      sec.append(h('div', { class: 'tbl-scroll' }, h('table', null, h('thead', null, h('tr', null, ['Luogo', 'Quota', 'Zero term.', 'Neve 24h', 'Raff.'].map(x => h('th', null, x)))), h('tbody', null, rows))));
    }
  }

  /* ------------------------------------------------------------ 6. AFFIDABILITÀ */
  function sReliab() {
    const sec = $('sec-reliab'); sec.textContent = '';
    sec.append(h('h2', null, 'Affidabilità delle fonti'));
    const rel = S.doc && S.doc.reliability;
    if (!rel || !rel.length) {
      sec.append(h('p', { class: 'muted' }, 'Non ancora calcolabile: il collector confronta le previsioni con le osservazioni reali (METAR/ARPA) e servono circa 30 giorni di storico. Finché non ci sono abbastanza campioni, tutte le fonti pesano uguale nel consenso.'));
      return;
    }
    const B = [['short', 'fino a 6 h'], ['mid', 'fino a 24 h'], ['long', '24–72 h']];
    sec.append(h('div', { class: 'seg', role: 'tablist' }, B.map(([k, lab]) => h('button', { type: 'button', role: 'tab', 'aria-selected': S.relBucket === k ? 'true' : 'false', onclick: () => { S.relBucket = k; sReliab(); } }, lab))));
    const p = curPlace();
    const rows = rel.filter(r => r.buckets[S.relBucket]).map(r => {
      const b = r.buckets[S.relBucket], rb = b.rain && b.rain.bal_acc;
      const org = { live: 'dallo storico', bootstrap: 'da dati storici esterni', equal: 'uguale (pochi dati)' }[b.weight_origin] || b.weight_origin;
      return h('tr', null, h('td', null, srcLabel(p, r.id)), h('td', { class: 'mono' }, Fmt.num(b.mae_temp, 1)), h('td', { class: 'mono' }, Fmt.num(b.bias_temp, 1)), h('td', { class: 'mono' }, Fmt.num(b.mae_wind, 1)),
        h('td', { class: 'mono' }, fin(rb) ? Math.round(rb * 100) + '%' : '—'), h('td', { class: 'mono' }, b.n), h('td', { class: 'mono' }, Fmt.num(b.weight, 2) + ' ', h('span', { class: 'muted small' }, '(' + org + ')')));
    });
    sec.append(h('div', { class: 'tbl-scroll' }, h('table', null, h('thead', null, h('tr', null, ['Fonte', 'Err. T °C', 'Bias T', 'Err. vento', 'Pioggia s/n', 'Campioni', 'Peso'].map(x => h('th', null, x)))), h('tbody', null, rows.length ? rows : h('tr', null, h('td', { colspan: 7, class: 'na' }, 'Nessun dato per questo orizzonte.'))))));
    sec.append(h('p', { class: 'small muted' }, 'Ultimi 30 giorni, contro osservazioni METAR/ARPA. "Pioggia s/n" = accuratezza bilanciata (METAR istantaneo contro pioggia oraria prevista: misura grossolana). Orizzonti oltre 72 h non verificati.'));
  }

  /* --------------------------------------------------------------- 7. STATO */
  function sStatus() {
    const sec = $('sec-status'); sec.textContent = '';
    sec.append(h('h2', null, 'Stato del sistema'));
    const d = S.doc;
    if (!d) { sec.append(h('p', { class: 'muted' }, 'Nessun dato dal server: ' + (S.loadErr || 'sconosciuto') + '.')); return; }
    const lbl = { forecast: 'previsione', obs: 'osservazione', map: 'mappa' };
    d.status.forEach(s => {
      const lo = s.last_ok ? Fmt.isoTs(s.last_ok) : null, le = s.last_error ? Fmt.isoTs(s.last_error) : null;
      sec.append(h('div', { class: 'st' }, h('span', { class: 'dot ' + (s.ok ? (s.partial ? 'part' : '') : 'bad') }),
        h('span', null, (s.label || s.id) + ' ', h('span', { class: 'muted small' }, lbl[s.role] || s.role)),
        h('span', { class: 'muted small mono' }, s.ok ? (fin(s.took_ms) ? s.took_ms + ' ms' : '') : 'ERRORE'),
        h('span', { class: 'sub' }, [lo ? `ultimo ok ${Fmt.hm(lo)} (${Fmt.ago(lo)})` : 'mai riuscita',
          (!s.ok && s.error) ? ` · ${s.error_kind || 'errore'}: ${String(s.error).slice(0, 140)}` : (le ? ` · ultimo errore ${Fmt.hm(le)}` : ''),
          s.fail_streak ? ` · ${s.fail_streak} ${s.fail_streak === 1 ? 'ciclo fallito' : 'cicli falliti'} di fila` : ''].join(''))));
    });
    const ai = d.ai || {};
    sec.append(h('div', { class: 'st' }, h('span', { class: 'dot ' + (ai.status === 'ok' ? '' : 'bad') }), h('span', null, 'AI ', h('span', { class: 'muted small' }, 'interpretazione')),
      h('span', { class: 'muted small mono' }, ai.status === 'ok' ? (fin(ai.took_ms) ? ai.took_ms + ' ms' : '') : String(ai.status || '—')),
      h('span', { class: 'sub' }, [ai.provider ? `${ai.provider}${ai.model ? ' · ' + ai.model : ''}` : 'nessun provider', ai.generated ? ` · generato ${Fmt.hm(Fmt.isoTs(ai.generated))}` : '',
        ai.used_images ? ' · con immagini' : ' · senza immagini'].join(''))));
    sec.append(h('p', { class: 'small muted', style: 'margin-top:10px' }, `File dati generato ${Fmt.hm(d.meta.generated_ts)} (${Fmt.ago(d.meta.generated_ts)}), schema ${d.meta.schema}. `,
      S.fromCache ? 'Letto dalla cache del telefono (offline). ' : '', 'La pagina rilegge i dati ogni 5 minuti.'));
  }

  function foot() {
    const f = $('foot'); f.textContent = '';
    const a = S.doc ? S.doc.attribution : [];
    f.append('Fonti dati: ' + a.concat(['mappa base © OpenStreetMap, © CARTO']).join(' · ') + '. ',
      'Uso personale; non è un servizio meteo ufficiale e non va usato per decisioni di sicurezza. Per allerte e pericoli reali consulta i bollettini ufficiali. ',
      h('div', null, h('a', { class: 'blk', href: 'https://www.openstreetmap.org/copyright', target: '_blank', rel: 'noopener' }, 'Copyright OpenStreetMap'),
        h('a', { class: 'blk', href: 'https://carto.com/attributions', target: '_blank', rel: 'noopener' }, 'Attribuzioni CARTO')));
  }

  /* ------------------------------------------------------------------- insieme */
  function placeSelect() {
    const sel = $('placeSel'), list = placeList();
    sel.textContent = '';
    list.forEach(p => sel.appendChild(h('option', { value: p.id, selected: p.id === S.placeId }, p.label)));
    sel.hidden = list.length < 2;
  }
  function renderAll() {
    placeSelect(); banners(); sNow(); sHours(); sDays(); sCompare(); sMap(); sMountain(); sReliab(); sStatus(); foot();
  }

  function registerSW() {
    if (!('serviceWorker' in navigator)) return;
    if (!(location.protocol === 'https:' || location.hostname === 'localhost' || location.hostname === '127.0.0.1')) return;
    navigator.serviceWorker.register('sw.js').catch(() => { /* senza SW l'app funziona, solo non offline */ });
  }

  function boot() {
    registerSW();
    MapView.init({ el: 'map', play: $('mapPlay'), slider: $('mapSlider'), time: $('mapTime'), modesEl: $('mapModes'), note: t => { $('mapNote').textContent = t; }, onNote: mapNote });
    $('reloadBtn').addEventListener('click', () => { load(); });
    $('placeSel').addEventListener('change', e => {
      S.placeId = e.target.value; lsSet('meteomio.place', S.placeId);
      renderAll();
      const p = placeList().find(x => x.id === S.placeId);
      if (p && (!S.doc || isStale()) && !S.fb[p.id]) loadFallback(p);
    });
    document.addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() - S.fetchedAt > 120000) load(); });
    window.addEventListener('online', () => load());
    setInterval(() => { if (!document.hidden) load(); }, 5 * 60 * 1000);
    setInterval(tickAges, 30000);
    load();
  }
  document.addEventListener('DOMContentLoaded', boot);
})();
