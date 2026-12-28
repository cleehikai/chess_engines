/* Keeps the whole app on the phone, so it opens with no network, and adds the
 * two headers a browser wants before it lets the engine share memory.
 * `build.py` fills in the version and the file list. */
const CACHE = "variant-puzzles-84f51acc3db2";
const FILES = ["./", "analysis.js", "app.js", "board.js", "engine/fsf_14.js", "engine/fsf_14.wasm", "engine/LICENSE.txt", "engine.js", "glicko.js", "icon-180.png", "icon-192.png", "icon-512.png", "index.html", "manifest.webmanifest", "pieces/bB.svg", "pieces/bK.svg", "pieces/bN.svg", "pieces/bP.svg", "pieces/bQ.svg", "pieces/bR.svg", "pieces/wB.svg", "pieces/wK.svg", "pieces/wN.svg", "pieces/wP.svg", "pieces/wQ.svg", "pieces/wR.svg", "progress.js", "puzzles.json", "rules.js", "style.css", "vendor/chessops.js"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE)
    .then((cache) => cache.addAll(FILES.map((f) => new Request(f, { cache: "reload" }))))
    .then(() => self.skipWaiting()));
});
self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys
      .filter((k) => k.startsWith("variant-puzzles-") && k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
function isolated(response) {
  if (response.type === "opaque" || response.redirected) return response;
  const headers = new Headers(response.headers);
  headers.set("Cross-Origin-Opener-Policy", "same-origin");
  headers.set("Cross-Origin-Embedder-Policy", "require-corp");
  return new Response(response.body, {
    status: response.status, statusText: response.statusText, headers,
  });
}
self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  event.respondWith(caches.open(CACHE)
    .then((cache) => cache.match(event.request, { ignoreSearch: true }))
    .then((hit) => hit || fetch(event.request)).then(isolated));
});
