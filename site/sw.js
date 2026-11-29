/* Service worker: la pagina funziona offline con l'ultimo dato salvato.
   - guscio dell'app (html/css/js/icone/Leaflet): rete prima, cache se offline
   - data/*.json: rete prima, cache se offline (risposta marcata con x-meteomio-cache: 1, così l'app lo dichiara)
   - tile delle mappe e API esterne: non toccati (nessuna cache), quindi offline la mappa resta vuota */
const VERSION = 'meteomio-v1';
const DATA_CACHE = VERSION + '-data';
const SHELL = [
  './', 'index.html', 'style.css', 'fmt.js', 'charts.js', 'map.js', 'app.js', 'manifest.webmanifest',
  'icons/icon-192.png', 'icons/icon-512.png', 'icons/apple-touch-icon.png',
  'vendor/leaflet/leaflet.js', 'vendor/leaflet/leaflet.css',
  'vendor/leaflet/images/layers.png', 'vendor/leaflet/images/layers-2x.png',
  'vendor/leaflet/images/marker-icon.png', 'vendor/leaflet/images/marker-icon-2x.png', 'vendor/leaflet/images/marker-shadow.png',
];
const NET_TIMEOUT_MS = 6000;

const DATA_URLS = ['data/latest.json', 'data/places.json'];

self.addEventListener('install', e => {
  e.waitUntil((async () => {
    const c = await caches.open(VERSION);
    await Promise.all(SHELL.map(u => c.add(u).catch(() => null)));
    // la prima visita non passa dal service worker: salvo subito anche i dati, così il primo "offline" funziona
    const d = await caches.open(DATA_CACHE);
    await Promise.all(DATA_URLS.map(async u => {
      try {
        const r = await fetch(u, { cache: 'no-store' });
        if (r.ok) await d.put(new Request(new URL(u, self.location).href), r);
      } catch (err) { /* nessun dato ancora: pazienza */ }
    }));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== VERSION && k !== DATA_CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});

function withTimeout(p, ms) {
  return new Promise((res, rej) => { const t = setTimeout(() => rej(new Error('timeout')), ms); p.then(v => { clearTimeout(t); res(v); }, e => { clearTimeout(t); rej(e); }); });
}

async function marked(resp) {
  const h = new Headers(resp.headers); h.set('x-meteomio-cache', '1');
  return new Response(await resp.blob(), { status: resp.status, statusText: resp.statusText, headers: h });
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;               // tile, Open-Meteo, ecc.: gestione normale del browser
  const isData = url.pathname.includes('/data/');
  e.respondWith((async () => {
    const cacheName = isData ? DATA_CACHE : VERSION;
    const key = isData ? new Request(url.origin + url.pathname) : req;   // il parametro ?t= non crea voci diverse
    try {
      const net = await withTimeout(fetch(req, isData ? { cache: 'no-store' } : undefined), isData ? 15000 : NET_TIMEOUT_MS);
      if (net && net.ok) { const c = await caches.open(cacheName); c.put(key, net.clone()); }
      return net;
    } catch (err) {
      const hit = await caches.match(key, { ignoreSearch: !isData && req.mode === 'navigate' });
      if (hit) return isData ? marked(hit) : hit;
      if (req.mode === 'navigate') { const idx = await caches.match('index.html'); if (idx) return idx; }
      return new Response('offline', { status: 503, statusText: 'offline' });
    }
  })());
});
