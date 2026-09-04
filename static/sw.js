/* Baubegleiter Service Worker — App-Shell + Fotos offline verfügbar machen.
   Hinweis: braucht Secure Context (localhost/HTTPS). Auf http://<LAN-IP> ist
   navigator.serviceWorker nicht vorhanden — die App läuft dann normal weiter. */
const V = "baubegleiter-v2";
const IMG = V + "-img";
const CORE = [
  "/static/style.css",
  "/static/manifest.json",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/offline",
  "/login"
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(V).then((c) => c.addAll(CORE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((ks) => Promise.all(ks.filter((k) => k !== V && k !== IMG).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

function trimImgCache(c) {
  c.keys().then((ks) => {
    if (ks.length > 200) c.delete(ks[0]).then(() => trimImgCache(c));
  });
}

self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;

  // Fotos: Cache-first (Baustelle ohne Empfang), max. 200 Einträge
  if (u.pathname.startsWith("/uploads/")) {
    e.respondWith(
      caches.open(IMG).then((c) =>
        c.match(e.request).then((hit) => {
          const net = fetch(e.request)
            .then((r) => { if (r.ok) { c.put(e.request, r.clone()); trimImgCache(c); } return r; })
            .catch(() => hit);
          return hit || net;
        })
      )
    );
    return;
  }

  // Seiten: Network-first, Fallback Cache, dann Offline-Seite
  if (e.request.mode === "navigate") {
    e.respondWith(
      fetch(e.request)
        .then((r) => { const cp = r.clone(); caches.open(V).then((c) => c.put(e.request, cp)); return r; })
        .catch(() => caches.match(e.request).then((h) => h || caches.match("/offline")))
    );
    return;
  }

  // Statik: Cache-first
  e.respondWith(
    caches.match(e.request).then(
      (h) =>
        h ||
        fetch(e.request)
          .then((r) => {
            if (r.ok && u.pathname.startsWith("/static/")) {
              const cp = r.clone();
              caches.open(V).then((c) => c.put(e.request, cp));
            }
            return r;
          })
          .catch(() => caches.match("/offline"))
    )
  );
});
