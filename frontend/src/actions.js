import { call } from "./api";
import { toast } from "./store";

const TEXT = {
	clear_cache: {
		label: "Clear cache",
		confirm: (site) => `Clear the cache of ${site}?\n\nPeople stay signed in. The next few page loads on that site are slower while the cache refills.`,
		asked: "Cache clear requested. The agent runs it within about 20 seconds.",
	},
	restart_web: {
		label: "Restart",
		confirm: (site) =>
			`Restart the web workers?\n\nFrappe has no restart for a single site: ${site} shares its web workers with every other site on this server, so all of them are restarted.\n\nIt is a graceful restart. Requests in progress finish first, and pages may be slow for a few seconds afterwards.`,
		asked: "Restart requested. The agent runs it within about 20 seconds.",
	},
};
export const actionLabel = (action) => TEXT[action].label;

// Asks first, then records the request. Returns true if it was requested.
export async function requestAction(site, action) {
	if (!confirm(TEXT[action].confirm(site))) return false;
	try {
		await call("actions.request_action", { site, action }, true);
		toast(TEXT[action].asked);
		return true;
	} catch (e) {
		toast(action === "restart_web" ? "Not requested. A restart is already under way or was done in the last two minutes." : "Not requested. A cache clear is already under way for this site.");
		return false;
	}
}
