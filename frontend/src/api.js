import { store, clearSnapshot } from "./store";

export class OfflineError extends Error {}
export class ApiError extends Error {
	constructor(message, status = 0) {
		super(message);
		this.status = status;
	}
}

const PREFIX = "/api/method/server_monitoring.api.";

// method: "dashboard.get_overview". Reads are GET, changes are POST with the CSRF token.
export async function call(method, args = {}, post = false) {
	if (!store.boot) throw new OfflineError("no session");
	const clean = Object.fromEntries(Object.entries(args).filter(([, v]) => v !== undefined && v !== null));
	let url = PREFIX + method;
	const options = { credentials: "same-origin", headers: { Accept: "application/json", "X-Frappe-CSRF-Token": window.csrf_token } };
	if (post) {
		options.method = "POST";
		options.headers["Content-Type"] = "application/json";
		options.body = JSON.stringify(clean);
	} else if (Object.keys(clean).length) {
		url += "?" + new URLSearchParams(clean);
	}
	let response;
	try {
		response = await fetch(url, options);
	} catch {
		store.offline = true;
		throw new OfflineError("network unreachable");
	}
	store.offline = false;
	if (response.status === 401 || response.status === 403) {
		// Signed out or no longer allowed: drop what is stored on the device and sign in again.
		clearSnapshot();
		const body = await response.text();
		if (response.status === 401 || /session|login|Guest/i.test(body)) location.href = "/login?redirect-to=" + encodeURIComponent(location.pathname);
		throw new ApiError("You do not have access to this.");
	}
	if (!response.ok) throw new ApiError((await serverMessage(response)) || `The server answered with an error (${response.status}).`, response.status);
	return (await response.json()).message;
}

// The message Frappe attaches to a refusal (frappe.throw), as plain text, if there is one.
async function serverMessage(response) {
	try {
		const body = await response.json();
		const first = JSON.parse(JSON.parse(body._server_messages || "[]")[0] || "null");
		const text = first?.message || "";
		// DOMParser documents are inert (no scripts, no image loads); used only to strip markup.
		return (new DOMParser().parseFromString(text, "text/html").body.textContent || "").trim().slice(0, 300);
	} catch {
		return "";
	}
}
