<script setup>
import { computed } from "vue";
import { call } from "../api";
import { useLive } from "../live";
import { toast } from "../store";
import { bytes, pct, ms, ago, stamp, num } from "../format";
import { siteParts } from "../cats";
import Readout from "../components/Readout.vue";
import ChartPanel from "../components/ChartPanel.vue";
import StackBar from "../components/StackBar.vue";
import DataTable from "../components/DataTable.vue";
import PageState from "../components/PageState.vue";
import SiteActions from "../components/SiteActions.vue";

const props = defineProps({ name: String });
const { data, error, loading, reload } = useLive(
	async () => {
		const [detail, health] = await Promise.all([call("dashboard.get_site_detail", { site: props.name }), call("health.get_site_health", { site: props.name })]);
		return { detail, health };
	},
	{ deps: () => [props.name] }
);
const s = computed(() => data.value?.detail.site);
const a = computed(() => data.value?.health.site);
const parts = computed(() => (s.value ? siteParts(s.value) : []));
const WHY = { dns: "The host name does not resolve", network: "No network response", tls: "TLS or certificate problem", application: "The application answered with an error" };
const availability = computed(() => {
	if (!a.value) return [];
	const h = data.value.health, up = (u) => (u.percent == null ? "–" : u.percent + "%");
	const state = a.value.site_status === "Online" ? { kind: "ok", text: "Online" } : a.value.site_status === "Offline" ? { kind: "bad", text: "Offline" } : { kind: "unknown", text: "Not checked" };
	const days = a.value.ssl_days_left;
	return [
		{ label: "Availability", pill: state, detail: a.value.site_status === "Offline" ? `${WHY[a.value.check_failure] || ""}${a.value.check_detail ? ": " + a.value.check_detail : ""}` : a.value.last_health_check ? `Checked ${ago(a.value.check_age)}` : "No check yet" },
		{ label: "Response time", value: ms(a.value.last_response_time), detail: a.value.http_status ? `HTTP ${a.value.http_status} from the ping endpoint` : "" },
		{ label: "Uptime, 24 hours", value: up(h.uptime["24h"]), detail: `${h.uptime["24h"].checks} checks. 7 days: ${up(h.uptime["7d"])}` },
		{ label: "Certificate", value: days == null ? "–" : Math.floor(days), unit: days == null ? "" : "days left", flag: days != null && days < h.settings.ssl_expiry_warning_days ? "Expiring" : "", flagKind: "warn", detail: a.value.ssl_expiry ? `Expires ${stamp(a.value.ssl_expiry)}` : "Not read" },
	];
});
const storage = computed(() => {
	if (!s.value) return [];
	const att = s.value.private_files_size == null ? null : s.value.private_files_size + (s.value.public_files_size || 0);
	return [
		{ label: "Total storage", value: bytes(s.value.total_site_storage), detail: "Site folder plus logical database" },
		{ label: "Database", value: bytes(s.value.database_size), detail: s.value.db_table_count != null ? `${num(s.value.db_table_count)} tables` : "" },
		{ label: "Attachments", value: bytes(att), detail: `Private ${bytes(s.value.private_files_size)}, public ${bytes(s.value.public_files_size)}` },
		{ label: "Backups", value: bytes(s.value.backup_size), detail: s.value.last_backup_time ? `${s.value.backup_file_count} files, newest ${ago(s.value.backup_age)}` : "No database backup found" },
	];
});
const responseHistory = computed(() => data.value.health.history);
const storageHistory = computed(() => {
	const h = data.value.detail.history;
	return h.points.length >= 2 ? { ...h, window: Math.max(86400, h.now - h.points[0].t), bucket: 1e9 } : null;
});
async function toggleCheck(event) {
	try {
		await call("health.set_site_check", { site: props.name, enabled: event.target.checked ? 1 : 0 }, true);
		toast("Saved. It takes effect at the agent's next check.");
	} catch {
		toast("The change could not be saved.");
	}
	reload();
}
async function rescan() {
	try {
		await call("dashboard.request_site_refresh", { site: props.name }, true);
		toast("Rescan requested. The agent picks it up within about a minute.");
		reload();
	} catch {
		toast("The rescan could not be requested.");
	}
}
const fileCols = [{ key: "path", label: "File", wrap: true }, { key: "size", label: "Size", kind: "bytes" }];
const tableCols = [{ key: "name", label: "Table", strong: true }, { key: "rows", label: "Rows, approx.", kind: "number" }, { key: "data", label: "Data", kind: "bytes" }, { key: "index", label: "Indexes", kind: "bytes" }];
</script>

<template>
	<div class="head">
		<div>
			<h1>{{ name }}</h1>
			<p class="sub"><RouterLink to="/sites">All sites</RouterLink><template v-if="s">, on {{ s.server }}. {{ s.refresh_requested ? "Rescan pending." : "Storage scanned " + ago(s.scan_age) + "." }}</template></p>
		</div>
		<div class="tools">
			<button class="btn" :disabled="!s || !!s.refresh_requested || !!s.removed" @click="rescan">Rescan this site</button>
			<button class="btn" @click="reload(false)">Refresh</button>
		</div>
	</div>
	<PageState :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<template v-if="data">
		<div v-if="s.removed" class="notice warn"><strong>This site was not found in the last full scan.</strong> The figures are from its last scan.</div>
		<div v-if="s.database_status && s.database_status !== 'OK'" class="notice"><strong>The database could not be measured: {{ s.database_status }}.</strong> Its size and the total are left blank rather than guessed.</div>
		<Readout :items="availability" />
		<div class="cols">
			<ChartPanel title="Response time, last 24 hours" :series="[{ key: 'response', name: 'Response', color: 'var(--s1)' }]" :history="responseHistory" :fmt="ms" />
			<section class="panel">
				<header><h2>Checks</h2></header>
				<div class="body">
					<label class="check"><input type="checkbox" :checked="!!a.availability_check_enabled" @change="toggleCheck" /> Check this site over HTTP</label>
					<dl class="kv" style="margin-top: 8px">
						<dt>Database</dt><dd>{{ a.database_status || "–" }}{{ a.db_connect_ms != null ? ", connects in " + ms(a.db_connect_ms) : "" }}</dd>
						<dt>Scheduler</dt><dd>{{ a.scheduler_enabled ? "Enabled" : "Disabled" }}{{ a.last_scheduler_run ? ", last job " + ago(a.scheduler_age) : "" }}</dd>
						<dt>Maintenance mode</dt><dd>{{ a.maintenance_mode ? "On" : "Off" }}</dd>
						<dt>Last success</dt><dd>{{ stamp(a.last_successful_check) }}</dd>
						<dt>Failed checks, 24 h</dt><dd>{{ data.health.failures.length || "None" }}</dd>
					</dl>
					<p class="note">Checks run on the same server as the site. They prove the site and its certificate work, not that it can be reached from elsewhere.</p>
				</div>
			</section>
		</div>
		<SiteActions v-if="!s.removed" :site="name" :server="s.server" @changed="reload()" />
		<Readout :items="storage" />
		<section class="panel">
			<header><h2>Where the space goes</h2></header>
			<div class="body">
				<StackBar :parts="parts" :total="s.total_site_storage" />
				<div class="scroll" style="margin: 10px -16px 0">
					<table class="grid">
						<thead><tr><th>Category</th><th class="num">Size</th><th class="num">Share</th></tr></thead>
						<tbody>
							<tr v-for="p in parts" :key="p.label"><td><i class="key" :style="{ background: p.color }"></i>{{ p.label }}</td><td class="num">{{ p.known ? bytes(p.value) : "–" }}</td><td class="num">{{ p.known && s.total_site_storage ? pct((p.value / s.total_site_storage) * 100) : "–" }}</td></tr>
						</tbody>
					</table>
				</div>
			</div>
		</section>
		<div class="cols">
			<section class="panel">
				<header><h2>Database</h2><span class="aside">{{ s.database_name }}</span></header>
				<div class="body">
					<dl class="kv">
						<dt>Data</dt><dd>{{ bytes(s.db_data_length) }}</dd><dt>Indexes</dt><dd>{{ bytes(s.db_index_length) }}</dd>
						<dt>Logical size</dt><dd>{{ bytes(s.database_size) }}</dd><dt>Free inside tables</dt><dd>{{ bytes(s.db_data_free) }}</dd>
						<dt>Size on disk</dt><dd>{{ s.db_physical_size == null ? "Not available" : bytes(s.db_physical_size) }}</dd>
					</dl>
					<p class="note">Logical size is data plus indexes as MariaDB estimates them. Space on disk is usually larger because tablespaces keep freed pages.{{ s.db_physical_size == null ? " The on-disk figure needs read access to the MariaDB data folder, which the agent does not have." : "" }}</p>
				</div>
			</section>
			<section class="panel">
				<header><h2>Installed applications</h2></header>
				<div class="body flush">
					<DataTable :columns="[{ key: 'app', label: 'App', strong: true }, { key: 'version', label: 'Version', num: true }, { key: 'claude', label: '' }]" :rows="s.installed_applications" empty="Not read yet.">
						<template #claude="{ row }"><RouterLink class="btn" :to="{ path: '/terminal', query: { app: row.app, site: name } }" :aria-label="'Ask Claude about ' + row.app">Ask Claude</RouterLink></template>
					</DataTable>
				</div>
			</section>
		</div>
		<div class="cols">
			<ChartPanel v-if="storageHistory" title="Storage over time" :series="[{ key: 'total', name: 'Total', color: 'var(--s1)' }, { key: 'db', name: 'Database', color: 'var(--s2)' }]" :history="storageHistory" :fmt="bytes" binary />
			<section v-else class="panel"><header><h2>Storage over time</h2></header><div class="state">Growth needs at least two scans.</div></section>
			<section class="panel"><header><h2>Largest files in this site</h2><span class="aside">Over 20 MB</span></header><div class="body flush"><DataTable :columns="fileCols" :rows="s.largest_files" empty="No file over 20 MB." /></div></section>
		</div>
	</template>
</template>
