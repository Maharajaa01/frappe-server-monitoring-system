// After `vite build`: copy the HTML entry to www/ and write the service worker with the
// list of built files and a build id (a new id is what makes browsers install an update).
import { readFileSync, writeFileSync, readdirSync, copyFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { join } from "node:path";

const out = "../server_monitoring/public/frontend";
const base = "/assets/server_monitoring/frontend/";
const walk = (dir, prefix = "") =>
	readdirSync(join(out, dir), { withFileTypes: true }).flatMap((entry) =>
		entry.isDirectory() ? walk(join(dir, entry.name), `${prefix}${entry.name}/`) : [`${prefix}${entry.name}`]
	);
// Latin fonts only in the precache: the other scripts' files load on demand if ever needed.
const files = walk("")
	.filter((f) => f !== "index.html" && (!/\.woff2?$/.test(f) || /latin-(400|500|600)-normal.*\.woff2$/.test(f)) && !/latin-ext/.test(f))
	.map((f) => base + f);
const id = createHash("sha1").update(files.join("|") + readFileSync(join(out, "index.html"))).digest("hex").slice(0, 12);
const sw = readFileSync("sw-template.js", "utf8").replace("__BUILD_ID__", id).replace("__PRECACHE__", JSON.stringify(files));
writeFileSync("../server_monitoring/www/monitor-sw.js", sw);
copyFileSync(join(out, "index.html"), "../server_monitoring/www/monitor.html");
console.log(`build ${id}: ${files.length} files precached`);
