import { createApp } from "vue";
import "@fontsource/ibm-plex-sans/latin-400.css";
import "@fontsource/ibm-plex-sans/latin-500.css";
import "@fontsource/ibm-plex-sans/latin-600.css";
import "@fontsource/ibm-plex-sans-condensed/latin-500.css";
import "@fontsource/ibm-plex-sans-condensed/latin-600.css";
import "./styles.css";
import App from "./App.vue";
import { router } from "./router";
import { store, applyTheme } from "./store";

applyTheme();
createApp(App).use(router).mount("#app");

addEventListener("online", () => (store.offline = !store.boot));
addEventListener("offline", () => (store.offline = true));

// Service worker: app shell only (see sw-template.js). A new version is installed in the
// background and takes over when the person presses "Reload", never in the middle of a session.
if ("serviceWorker" in navigator && location.protocol === "https:") {
	navigator.serviceWorker
		.register("/monitor-sw.js", { scope: "/monitor" })
		.then((registration) => {
			const waiting = () => registration.waiting && navigator.serviceWorker.controller && (store.updateReady = true);
			waiting();
			registration.addEventListener("updatefound", () => registration.installing?.addEventListener("statechange", waiting));
			setInterval(() => registration.update().catch(() => {}), 30 * 60 * 1000);
			store.applyUpdate = () => registration.waiting?.postMessage("skip-waiting");
		})
		.catch(() => {});
	let reloaded = false;
	navigator.serviceWorker.addEventListener("controllerchange", () => {
		if (store.updateReady && !reloaded) {
			reloaded = true;
			location.reload();
		}
	});
}
// Install prompt (Chromium). Kept until the person asks for it in Settings.
addEventListener("beforeinstallprompt", (event) => {
	event.preventDefault();
	store.installPrompt = event;
});
