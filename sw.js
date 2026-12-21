/* The Q Collective: works with no internet once it has been opened on a device (Dec 20, 2026).
   Built by maveriQ B Jackson, founder of The Q Collective.
   - Every page and its scripts and styles are kept, from the site's own file list (integrity.json), so the list
     never goes stale. The scores, bills and timelines in data/ are kept too, one copy each (the pages ask for them
     with a fresh ?v= every time, so the address without it is the one kept).
   - Network first, always: with a connection you see the newest version and the newest scores, never an old copy.
     The saved copy is only used when there's no connection.
   - PDFs, audio and anything on another site are left alone, except the fonts, which are kept once loaded. */
const C = 'q-site-v2', FONTS = 'q-fonts-v1';
const OWN_FONTS = ['/fonts/q-fonts.css', '/fonts/public-sans-latin-wght-normal.woff2', '/fonts/public-sans-latin-wght-italic.woff2',
  '/fonts/source-serif-4-latin-opsz-normal.woff2', '/fonts/source-serif-4-latin-opsz-italic.woff2', '/fonts/dm-sans-latin-opsz-normal.woff2',
  '/fonts/dm-sans-latin-opsz-italic.woff2', '/fonts/dm-mono-latin-400-normal.woff2', '/fonts/dm-mono-latin-500-normal.woff2',
  '/fonts/playfair-display-latin-wght-normal.woff2', '/fonts/playfair-display-latin-wght-italic.woff2'];
const DATA = ['/data/CO.json', '/data/CO_bills.json', '/data/timeline.json', '/data/transition_2027.json', '/data/executive.json', '/data/judicial.json',
  '/data/health.json', '/data/index.json', '/data/work.json', '/data/corrections.json', '/data/past_officials.json'];
const KEEP = /^\/([^/]+\.(html|js|css|svg|webmanifest)|fonts\/[\w.-]+\.(woff2|css))$/; // pages, scripts, styles and (since Dec 21) our own typefaces

self.addEventListener('install', (e) => {
  e.waitUntil((async () => {
    const c = await caches.open(C);
    let list = ['/', '/index.html', '/offline.html'];
    try {
      const j = await (await fetch('/integrity.json', { cache: 'reload' })).json();
      list = list.concat(Object.keys(j.files || {}).filter((p) => KEEP.test(p) && p !== '/sw.js'));
    } catch (err) { /* the essentials above are still kept */ }
    await Promise.all([...new Set(list.concat(OWN_FONTS, DATA))].map((u) => c.add(new Request(u, { cache: 'reload' })).catch(() => {})));
    self.skipWaiting();
  })());
});
self.addEventListener('activate', (e) => e.waitUntil(caches.keys()
  .then((k) => Promise.all(k.filter((x) => x.startsWith('q-') && x !== C && x !== FONTS).map((x) => caches.delete(x))))
  .then(() => self.clients.claim())));

self.addEventListener('fetch', (e) => {
  const r = e.request; if (r.method !== 'GET') return;
  const u = new URL(r.url);
  if (u.hostname === 'fonts.googleapis.com' || u.hostname === 'fonts.gstatic.com') {
    e.respondWith(caches.open(FONTS).then((c) => c.match(r).then((hit) => hit || fetch(r).then((res) => { if (res.ok || res.type === 'opaque') c.put(r, res.clone()); return res; }))));
    return;
  }
  if (u.origin !== location.origin || r.headers.has('range') || /\.(pdf|mp3|m4a|wav|mp4)$/i.test(u.pathname)) return;
  const nav = r.mode === 'navigate', key = nav || u.pathname.startsWith('/data/') ? u.pathname : r;
  e.respondWith(fetch(r).then((res) => {
    if (res.ok && res.type === 'basic') { const cp = res.clone(); caches.open(C).then((c) => c.put(key, cp)); }
    return res;
  }).catch(() => caches.open(C).then(async (c) => {
    const hit = (await c.match(key)) || (await c.match(r, { ignoreSearch: true }))
      || (nav && u.pathname.endsWith('/') ? await c.match(u.pathname + 'index.html') : null)
      || (nav && !/\.\w+$/.test(u.pathname) ? await c.match(u.pathname + '.html') : null);
    return hit || (nav ? c.match('/offline.html') : Response.error());
  })));
});
