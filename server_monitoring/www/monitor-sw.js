// Server Monitor service worker. Served from /monitor-sw.js so its scope can be /monitor.
//
// What it caches: the app shell (built JS, CSS, fonts, icons) and one token-free copy of
// the HTML shell. What it never touches: anything under /api. Monitoring data is live
// operational data and is never stored in a service-worker cache.
const BUILD = "959ad30c6c94";
const CACHE = `server-monitor-${BUILD}`;
const SHELL = "/assets/server_monitoring/frontend/index.html"; // raw build output: no session, no CSRF token
const PRECACHE = ["/assets/server_monitoring/frontend/assets/Alerts-BL3dpOZS.js","/assets/server_monitoring/frontend/assets/Backups-uh9s8gG-.js","/assets/server_monitoring/frontend/assets/Bench-BlhL13ZU.js","/assets/server_monitoring/frontend/assets/ChartPanel-Ck7GWmVU.js","/assets/server_monitoring/frontend/assets/DataTable-BKaLiWnF.js","/assets/server_monitoring/frontend/assets/Database-Dskg9idP.js","/assets/server_monitoring/frontend/assets/Growth-C-1nmaNl.js","/assets/server_monitoring/frontend/assets/NoServer-ut2k91Rt.js","/assets/server_monitoring/frontend/assets/Overview-D2ATlFUP.js","/assets/server_monitoring/frontend/assets/PageState-DK-oxhJZ.js","/assets/server_monitoring/frontend/assets/Performance-B9K_4zqR.js","/assets/server_monitoring/frontend/assets/Pill-BAhXlReg.js","/assets/server_monitoring/frontend/assets/Pwa-Cryg6G5s.js","/assets/server_monitoring/frontend/assets/RangePicker-qYMM6rYK.js","/assets/server_monitoring/frontend/assets/Readout-BXV-_Dwx.js","/assets/server_monitoring/frontend/assets/Reports-lDvhatAY.js","/assets/server_monitoring/frontend/assets/Servers-CtkMjQKx.js","/assets/server_monitoring/frontend/assets/Services-CunubOph.js","/assets/server_monitoring/frontend/assets/Settings-FoOoEQg9.js","/assets/server_monitoring/frontend/assets/SiteDetail-CaVTGtBa.js","/assets/server_monitoring/frontend/assets/Sites-BfF1uL6Q.js","/assets/server_monitoring/frontend/assets/StackBar-DOnqPAVh.js","/assets/server_monitoring/frontend/assets/Storage-ByXir94X.js","/assets/server_monitoring/frontend/assets/Terminal-B7pryvA0.js","/assets/server_monitoring/frontend/assets/Terminal-epUa_ZYK.css","/assets/server_monitoring/frontend/assets/_commonjsHelpers-CqkleIqs.js","/assets/server_monitoring/frontend/assets/_plugin-vue_export-helper-DlAUqK2U.js","/assets/server_monitoring/frontend/assets/actions-VZp5G4Tc.js","/assets/server_monitoring/frontend/assets/addon-fit-BwprjgOP.js","/assets/server_monitoring/frontend/assets/cats-DP7LGPsr.js","/assets/server_monitoring/frontend/assets/format-D5CryijQ.js","/assets/server_monitoring/frontend/assets/ibm-plex-sans-condensed-latin-500-normal-BqaLkUoX.woff2","/assets/server_monitoring/frontend/assets/ibm-plex-sans-condensed-latin-600-normal-CRd5VyFf.woff2","/assets/server_monitoring/frontend/assets/ibm-plex-sans-latin-400-normal-CDDApCn2.woff2","/assets/server_monitoring/frontend/assets/ibm-plex-sans-latin-500-normal-6ng42L7E.woff2","/assets/server_monitoring/frontend/assets/ibm-plex-sans-latin-600-normal-CuJfVYMP.woff2","/assets/server_monitoring/frontend/assets/index-Bn1KCGf0.css","/assets/server_monitoring/frontend/assets/index-JQf_fAWQ.js","/assets/server_monitoring/frontend/assets/xterm-DHmpfFul.js","/assets/server_monitoring/frontend/assets/xterm-LZoznX6r.css","/assets/server_monitoring/frontend/icons/icon-192.png","/assets/server_monitoring/frontend/icons/icon-512.png","/assets/server_monitoring/frontend/icons/icon-maskable-512.png","/assets/server_monitoring/frontend/manifest.json"];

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
