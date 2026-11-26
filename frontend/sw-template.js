// Server Monitor service worker. Served from /monitor-sw.js so its scope can be /monitor.
//
// What it caches: the app shell (built JS, CSS, fonts, icons) and one token-free copy of
// the HTML shell. What it never touches: anything under /api. Monitoring data is live
// operational data and is never stored in a service-worker cache.
const BUILD = "__BUILD_ID__";
const CACHE = `server-monitor-${BUILD}`;
const SHELL = "/assets/server_monitoring/frontend/index.html"; // raw build output: no session, no CSRF token
const PRECACHE = __PRECACHE__;

self.addEventListener("install", (event) => {
	event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll([SHELL, ...PRECACHE])));
	// No skipWaiting here: a new version waits until the person chooses to reload.
});

self.addEventListener("activate", (event) => {
	event.waitUntil(
		caches
			.keys()
			.then((keys) => Promise.all(keys.filter((k) => k.startsWith("server-monitor-") && k !== CACHE).map((k) => caches.delete(k))))
			.then(() => self.clients.claim())
	);
});

self.addEventListener("message", (event) => {
	if (event.data === "skip-waiting") self.skipWaiting();
});

self.addEventListener("fetch", (event) => {
	const request = event.request;
	if (request.method !== "GET") return;
	const url = new URL(request.url);
	if (url.origin !== self.location.origin) return;
	if (url.pathname.startsWith("/api/")) return; // straight to the network, always

	if (request.mode === "navigate" && (url.pathname === "/monitor" || url.pathname.startsWith("/monitor/"))) {
		// Network first so the page always carries a fresh session; the cached shell only when offline.
		event.respondWith(fetch(request).catch(() => caches.match(SHELL)));
		return;
	}
	if (url.pathname.startsWith("/assets/server_monitoring/frontend/")) {
		// File names are content-hashed, so a cached copy is always the right one.
		event.respondWith(caches.match(request).then((hit) => hit || fetch(request)));
	}
});
