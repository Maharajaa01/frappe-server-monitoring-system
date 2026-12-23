import { createRouter, createWebHistory } from "vue-router";

const view = (name) => () => import(`./views/${name}.vue`);
export const NAV = [
	{ group: "Monitor" },
	{ path: "/", label: "Overview", view: "Overview", tab: true, icon: "M3 12h4l3-8 4 16 3-8h4" },
	{ path: "/servers", label: "Servers", view: "Servers", icon: "M4 5h16v5H4zM4 14h16v5H4zM7 7.5h.01M7 16.5h.01" },
	{ path: "/sites", label: "Sites", view: "Sites", tab: true, icon: "M12 3a9 9 0 100 18 9 9 0 000-18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18" },
	{ path: "/alerts", label: "Alerts", view: "Alerts", tab: true, icon: "M6 16V11a6 6 0 1112 0v5l2 2H4zM10 20a2 2 0 004 0" },
	{ group: "Analyse" },
	{ path: "/storage", label: "Storage", view: "Storage", tab: true, icon: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" },
	{ path: "/growth", label: "Growth and capacity", view: "Growth" },
	{ path: "/database", label: "Database", view: "Database" },
	{ path: "/performance", label: "Performance", view: "Performance" },
	{ path: "/services", label: "Redis and workers", view: "Services" },
	{ path: "/backups", label: "Backups", view: "Backups" },
	{ group: "Manage" },
	{ path: "/bench", label: "Sites and apps", view: "Bench" },
	{ path: "/terminal", label: "Claude terminal", view: "Terminal" },
	{ path: "/reports", label: "Reports", view: "Reports" },
	{ path: "/pwa", label: "PWA monitoring", view: "Pwa" },
	{ path: "/settings", label: "Settings", view: "Settings" },
];

export const router = createRouter({
	history: createWebHistory("/monitor"),
	routes: [
		...NAV.filter((n) => n.path).map((n) => ({ path: n.path, component: view(n.view), meta: { title: n.label } })),
		// The site name travels as a query parameter: as the last path segment its ".com" makes
		// Frappe treat the URL as a static file and answer 404 on a direct visit.
		{ path: "/site", component: view("SiteDetail"), props: (route) => ({ name: String(route.query.name || "") }), meta: { title: "Site" } },
		{ path: "/:rest(.*)*", redirect: "/" },
	],
	scrollBehavior: () => ({ top: 0 }),
});
router.afterEach((to) => (document.title = `${to.meta.title || "Server Monitor"} · Server Monitor`));
