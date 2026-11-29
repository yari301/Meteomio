/* Mappa Leaflet: radar (DPC, RainViewer) e satellite (EUMETSAT) come loop di frame leggeri.
   Un solo livello per frame, creato solo quando serve; nessun frame inventato: se i tile non si
   caricano lo si dice. Sul telefono la mappa si muove con DUE dita, così la pagina scorre normalmente. */
const MapView = (() => {
  const BASE = {
    url: 'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png',
    attr: '© OpenStreetMap contributors © CARTO',     // solo testo: i link stanno nel piè di pagina (tap target da 44 px)
  };
  const MAX_FRAMES = { wms_radar: 12, xyz: 12, wms_sat: 6 };

  let map = null, marker = null, base = null;
  let modes = [], mode = null, frames = [], layers = {}, idx = 0;
  let timer = null, playing = false, ui = {}, errs = 0, loads = 0;

  function init(opts) {
    ui = opts;                                // { el, play, slider, time, note, modesEl, onNote }
    if (typeof L === 'undefined') { ui.note('Libreria mappa non caricata.'); return false; }
    map = L.map(ui.el, { zoomControl: true, attributionControl: true, dragging: !L.Browser.mobile, minZoom: 4, maxZoom: 11, worldCopyJump: false, tap: false, attributionControl: false });
    L.control.attribution({ prefix: false }).addTo(map);
    base = L.tileLayer(BASE.url, { subdomains: 'abcd', maxZoom: 19, attribution: BASE.attr, detectRetina: true }).addTo(map);
    map.setView([45.62, 9.21], 8);
    ui.play.addEventListener('click', () => (playing ? stop() : play()));
    ui.slider.addEventListener('input', () => { stop(); show(parseInt(ui.slider.value, 10)); });
    return true;
  }

  function setPlace(lat, lon, label) {
    if (!map) return;
    map.setView([lat, lon], map.getZoom() || 8);
    if (marker) marker.remove();
    marker = L.circleMarker([lat, lon], { radius: 6, color: '#fff', weight: 2, fillColor: '#4aa3ff', fillOpacity: 1, pane: 'markerPane' }).addTo(map);
    if (label) marker.bindTooltip(label, { direction: 'top' });
    setTimeout(() => map.invalidateSize(), 50);
  }

  function normFrames(m) {
    if (m.kind === 'xyz') return (m.frames || []).map(f => ({ ts: f.t, key: f.path }));
    return (m.frames || []).map(s => ({ ts: Fmt.isoTs(s), key: s })).filter(f => f.ts != null);
  }

  function makeLayer(f) {
    const common = { opacity: 0, zIndex: 5, attribution: mode.attribution || '' };
    let lyr;
    if (mode.kind === 'xyz') {
      lyr = L.tileLayer(mode.host + f.key + '/256/{z}/{x}/{y}/2/1_1.png', { ...common, maxNativeZoom: mode.maxZoom || 7, maxZoom: 11, tileSize: 256 });
    } else {
      const o = { ...common, layers: mode.layer, format: 'image/png', transparent: true, version: mode.version, time: f.key, styles: '' };
      if (mode.tiled) o.tiled = true;
      lyr = L.tileLayer.wms(mode.wms, o);
    }
    const my = mode;
    lyr.on('tileload', () => { if (my === mode) loads++; });
    lyr.on('tileerror', () => { if (my === mode) errs++; });
    lyr.addTo(map);
    return lyr;
  }

  function show(i) {
    if (!frames.length) return;
    idx = Math.max(0, Math.min(frames.length - 1, i));
    for (const k of [idx, Math.min(frames.length - 1, idx + 1)]) {      // il frame corrente + il prossimo (precarico)
      if (!layers[k]) layers[k] = makeLayer(frames[k]);
    }
    for (const k in layers) layers[k].setOpacity(parseInt(k, 10) === idx ? (mode.opacity ?? 0.75) : 0);
    ui.slider.value = idx;
    const f = frames[idx];
    ui.time.textContent = Fmt.hm(f.ts);
    const last = frames[frames.length - 1].ts;
    ui.onNote && ui.onNote({ frameTs: f.ts, lastTs: last, idx, n: frames.length });
  }

  function clearLayers() {
    for (const k in layers) { try { layers[k].remove(); } catch (e) { /* già rimosso */ } }
    layers = {};
  }

  function play() {
    if (frames.length < 2) return;
    playing = true; ui.play.textContent = '❚❚'; ui.play.setAttribute('aria-label', 'Pausa');
    const step = () => {
      if (!playing) return;
      const next = idx + 1 >= frames.length ? 0 : idx + 1;
      show(next);
      timer = setTimeout(step, next === frames.length - 1 ? 1600 : (mode.kind === 'wms_sat' ? 800 : 550));
    };
    timer = setTimeout(step, 300);
  }
  function stop() {
    playing = false; clearTimeout(timer);
    if (ui.play) { ui.play.textContent = '▶'; ui.play.setAttribute('aria-label', 'Riproduci'); }
  }

  function tileHealth() {
    if (loads === 0 && errs >= 2) return `Il livello "${mode.label}" non carica i tile (${errs} errori): server non raggiungibile o parametri non accettati.`;
    if (errs > 0 && loads > 0) return `${errs} tile non caricati su ${errs + loads}.`;
    return null;
  }

  function select(id) {
    const m = modes.find(x => x.id === id);
    if (!m || m.disabled) return;
    stop(); clearLayers(); errs = 0; loads = 0;
    mode = m; frames = normFrames(m).slice(-(MAX_FRAMES[m.kind] || 12));
    ui.slider.max = Math.max(0, frames.length - 1);
    ui.slider.disabled = frames.length < 2; ui.play.disabled = frames.length < 2;
    for (const b of ui.modesEl.querySelectorAll('button')) b.setAttribute('aria-selected', b.dataset.id === id ? 'true' : 'false');
    if (!frames.length) { ui.time.textContent = '—'; ui.onNote && ui.onNote({ empty: true, mode: m }); return; }
    show(frames.length - 1);
    setTimeout(() => { const h = tileHealth(); ui.onNote && ui.onNote({ health: h }); }, 6000);
  }

  function setModes(list, preferId) {
    modes = list;
    stop(); clearLayers(); mode = null; frames = [];
    ui.modesEl.textContent = '';
    list.forEach(m => {
      const b = document.createElement('button');
      b.type = 'button'; b.dataset.id = m.id; b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', 'false');
      b.textContent = m.label + (m.disabled ? ' (n.d.)' : '');
      if (m.disabled) { b.disabled = true; b.title = m.reason || 'non disponibile'; }
      b.addEventListener('click', () => select(m.id));
      ui.modesEl.appendChild(b);
    });
    const first = list.find(m => m.id === preferId && !m.disabled) || list.find(m => !m.disabled);
    if (first) select(first.id);
    else { ui.time.textContent = '—'; ui.slider.max = 0; ui.slider.disabled = true; ui.play.disabled = true; ui.onNote && ui.onNote({ none: true }); }
  }

  const health = () => tileHealth();
  const current = () => mode;
  return { init, setPlace, setModes, select, play, stop, health, current, invalidate: () => map && map.invalidateSize() };
})();
