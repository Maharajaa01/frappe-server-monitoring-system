import { reactive } from "vue";

// Frappe renders the boot data into the page. The offline shell is the unrendered
// template, so parsing fails there and the app knows it has no session.
let boot = null;
try {
	const parsed = JSON.parse(document.getElementById("sm-boot").textContent);
	if (parsed && parsed.user) boot = parsed;
} catch {}
const savedTheme = (() => {
	try {
		return localStorage.getItem("sm:theme");
	} catch {
		return null;
	}
})();

export const store = reactive({
	boot, // null when the service worker served the cached shell (no session)
	server: null, // selected server name; null = the first one
	range: "6h",
	status: null, // status-rail data
	statusAt: 0,
	offline: !boot || !navigator.onLine,
	theme: savedTheme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
	updateReady: false,
	toast: "",
});

export function applyTheme() {
	document.documentElement.dataset.theme = store.theme;
	document.querySelector('meta[name="theme-color"]').content = store.theme === "dark" ? "#080e16" : "#101a27";
}
export function toggleTheme() {
	store.theme = store.theme === "dark" ? "light" : "dark";
	try {
		localStorage.setItem("sm:theme", store.theme);
	} catch {}
	applyTheme();
}
let toastTimer;
export function toast(message) {
	store.toast = message;
	clearTimeout(toastTimer);
	toastTimer = setTimeout(() => (store.toast = ""), 4500);
}

// The one piece of monitoring data kept on the device: the last overview, so that an
// offline launch can show something, clearly dated. It is cleared when the session ends.
const KEY = "sm:last-overview";
export function saveSnapshot(data) {
	try {
		localStorage.setItem(KEY, JSON.stringify({ at: Date.now(), data }));
	} catch {}
}
export function loadSnapshot() {
	try {
		return JSON.parse(localStorage.getItem(KEY) || "null");
	} catch {
		return null;
	}
}
export function clearSnapshot() {
	try {
		localStorage.removeItem(KEY);
	} catch {}
}
