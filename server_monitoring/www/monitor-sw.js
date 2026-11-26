// Server Monitor service worker. Served from /monitor-sw.js so its scope can be /monitor.
//
// What it caches: the app shell (built JS, CSS, fonts, icons) and one token-free copy of
// the HTML shell. What it never touches: anything under /api. Monitoring data is live
// operational data and is never stored in a service-worker cache.
const BUILD = "9b1b7baf76e1";
const CACHE = `server-monitor-${BUILD}`;
const SHELL = "/assets/server_monitoring/frontend/index.html"; // raw build output: no session, no CSRF token
const PRECACHE = ["/assets/server_monitoring/frontend/assets/Alerts-CZ0oj7QT.js","/assets/server_monitoring/frontend/assets/Backups-DyIL8n_D.js","/assets/server_monitoring/frontend/assets/Bench-CCXx-mWw.js","/assets/server_monitoring/frontend/assets/ChartPanel-bbZOxOlr.js","/assets/server_monitoring/frontend/assets/DataTable-Bgankwml.js","/assets/server_monitoring/frontend/assets/Database-BreHmRbc.js","/assets/server_monitoring/frontend/assets/Growth-BzMYLyst.js","/assets/server_monitoring/frontend/assets/NoServer-DQfFokPO.js","/assets/server_monitoring/frontend/assets/Overview-BSYBnA0I.js","/assets/server_monitoring/frontend/assets/PageState-CWgpVSd7.js","/assets/server_monitoring/frontend/assets/Performance-B-hgPXd4.js","/assets/server_monitoring/frontend/assets/Pill-C1jY-_Bx.js","/assets/server_monitoring/frontend/assets/Pwa-CW9iNlRu.js","/assets/server_monitoring/frontend/assets/RangePicker-BE6-mI8Z.js","/assets/server_monitoring/frontend/assets/Readout-BVbbJlWm.js","/assets/server_monitoring/frontend/assets/Reports-Cl8nLsrp.js","/assets/server_monitoring/frontend/assets/Servers-z60U_BTA.js","/assets/server_monitoring/frontend/assets/Services-Cv32CmYr.js","/assets/server_monitoring/frontend/assets/Settings-BwHB7hS2.js","/assets/server_monitoring/frontend/assets/SiteDetail-C4zOuXxm.js","/assets/server_monitoring/frontend/assets/Sites-COMb82Na.js","/assets/server_monitoring/frontend/assets/StackBar-CL5aA1eD.js","/assets/server_monitoring/frontend/assets/Storage-DD8C4aQl.js","/assets/server_monitoring/frontend/assets/actions-CIk0Sxl6.js","/assets/server_monitoring/frontend/assets/cats-DP7LGPsr.js","/assets/server_monitoring/frontend/assets/format-D5CryijQ.js","/assets/server_monitoring/frontend/assets/ibm-plex-sans-condensed-latin-500-normal-BqaLkUoX.woff2","/assets/server_monitoring/frontend/assets/ibm-plex-sans-condensed-latin-600-normal-CRd5VyFf.woff2","/assets/server_monitoring/frontend/assets/ibm-plex-sans-latin-400-normal-CDDApCn2.woff2","/assets/server_monitoring/frontend/assets/ibm-plex-sans-latin-500-normal-6ng42L7E.woff2","/assets/server_monitoring/frontend/assets/ibm-plex-sans-latin-600-normal-CuJfVYMP.woff2","/assets/server_monitoring/frontend/assets/index-B_Lz57wh.js","/assets/server_monitoring/frontend/assets/index-Bn1KCGf0.css","/assets/server_monitoring/frontend/icons/icon-192.png","/assets/server_monitoring/frontend/icons/icon-512.png","/assets/server_monitoring/frontend/icons/icon-maskable-512.png","/assets/server_monitoring/frontend/manifest.json"];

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
