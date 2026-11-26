const UNITS = ["B", "KB", "MB", "GB", "TB", "PB"];
export function bytes(n, suffix = "") {
	if (n == null) return "–";
	const sign = n < 0 ? "−" : "";
	n = Math.abs(n);
	let i = 0;
	while (n >= 1024 && i < UNITS.length - 1) {
		n /= 1024;
		i++;
	}
	return `${sign}${n >= 100 || i === 0 ? Math.round(n) : n.toFixed(1)} ${UNITS[i]}${suffix}`;
}
export const rate = (n) => bytes(n, "/s");
export const signedBytes = (n) => (n == null ? "–" : n > 0 ? `+${bytes(n)}` : bytes(n));
export const pct = (n) => (n == null ? "–" : `${Number(n).toFixed(n >= 10 || n === 0 ? 0 : 1)}%`);
export const num = (n) => (n == null ? "–" : Number(n).toLocaleString());
export const ms = (n) => (n == null ? "–" : n >= 1000 ? `${(n / 1000).toFixed(2)} s` : `${Math.round(n)} ms`);
export function duration(sec) {
	if (sec == null) return "–";
	sec = Math.max(0, Math.round(sec));
	const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
	if (d) return `${d}d ${h}h`;
	if (h) return `${h}h ${m}m`;
	if (m) return `${m}m`;
	return `${sec}s`;
}
export const ago = (sec) => (sec == null ? "never" : sec < 5 ? "just now" : `${duration(sec)} ago`);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const p2 = (n) => String(n).padStart(2, "0");
// Server epoch + the site's timezone offset, read with UTC getters, gives site wall-clock time.
export function clock(t, offset, mode) {
	const d = new Date((t + offset) * 1000);
	const hm = `${p2(d.getUTCHours())}:${p2(d.getUTCMinutes())}`;
	const dm = `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
	return mode === "date" ? dm : mode === "both" ? `${dm} ${hm}` : hm;
}
// "2026-11-12 00:16:02" (site time, as the API sends it) -> "12 Nov 2026, 00:16"
export function stamp(value) {
	if (!value) return "–";
	const [date, time = ""] = String(value).split(" ");
	const [y, m, d] = date.split("-");
	return `${Number(d)} ${MONTHS[Number(m) - 1]} ${y}${time ? ", " + time.slice(0, 5) : ""}`;
}
export const level = (p, warn = 80, bad = 90) => (p == null ? "" : p >= bad ? "bad" : p >= warn ? "warn" : "");
export function cell(value, kind) {
	if (kind === "bytes") return bytes(value);
	if (kind === "percent") return pct(value);
	if (kind === "number") return num(value);
	if (kind === "ms") return ms(value);
	if (kind === "duration") return duration(value);
	if (kind === "datetime") return stamp(value);
	if (kind === "ago") return ago(value);
	return value == null || value === "" ? "–" : String(value);
}
