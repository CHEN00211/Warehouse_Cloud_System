var CACHE_NAME = "warehouse-pwa-v2";
var STATIC_ASSETS = [
  "/",
  "/index.html",
  "/styles.css",
  "/i18n.js",
  "/app.js",
  "/manifest.json",
  "/icon.svg"
];

self.addEventListener("install", function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function (cache) {
      return cache.addAll(STATIC_ASSETS);
    })
  );
  self.skipWaiting();
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(
        keys.map(function (key) {
          if (key !== CACHE_NAME) return caches.delete(key);
        })
      );
    })
  );
  self.clients.claim();
});

self.addEventListener("fetch", function (event) {
  var req = event.request;
  if (req.method !== "GET") return;
  if (req.url.indexOf("/api/") !== -1) return;

  event.respondWith(
    fetch(req)
      .then(function (networkResp) {
        if (networkResp && networkResp.status === 200 && req.url.indexOf(self.location.origin) === 0) {
          var clone = networkResp.clone();
          caches.open(CACHE_NAME).then(function (cache) {
            cache.put(req, clone);
          });
        }
        return networkResp;
      })
      .catch(function () {
        return caches.match(req);
      })
  );
});
