<script setup>
import { computed, ref } from "vue";
import { useRouter } from "vue-router";
import { call } from "../api";
import { useLive } from "../live";
import { toast } from "../store";
import { ms, ago } from "../format";
import { requestAction } from "../actions";
import DataTable from "../components/DataTable.vue";
import Pill from "../components/Pill.vue";
import PageState from "../components/PageState.vue";

const router = useRouter();
const search = ref("");
const showRemoved = ref(false);
const { data, error, loading, reload } = useLive(() => call("dashboard.get_sites", { include_removed: showRemoved.value ? 1 : 0 }), { deps: () => [showRemoved.value] });
const rows = computed(() => {
	const q = search.value.trim().toLowerCase();
	return (data.value?.sites || [])
		.filter((s) => !q || s.site_name.toLowerCase().includes(q) || (s.database_name || "").toLowerCase().includes(q))
		.map((s) => ({ ...s, attachments: s.private_files_size == null ? null : s.private_files_size + (s.public_files_size || 0), response: s.site_status === "Online" ? s.last_response_time : null }));
});
const columns = [
	{ key: "site_name", label: "Site", strong: true }, { key: "site_status", label: "Status" }, { key: "response", label: "Response", kind: "ms" },
	{ key: "total_site_storage", label: "Total", kind: "bytes" }, { key: "database_size", label: "Database", kind: "bytes" }, { key: "attachments", label: "Attachments", kind: "bytes" },
	{ key: "backup_size", label: "Backups", kind: "bytes" }, { key: "backup_age", label: "Last backup", kind: "ago" }, { key: "frappe_version", label: "Frappe" }, { key: "scan_age", label: "Scanned", kind: "ago" }, { key: "do", label: "Actions", num: false },
];
const status = (s) => (s.site_status === "Online" ? ["ok", "Online"] : s.site_status === "Offline" ? ["bad", `Offline${s.check_failure ? ", " + s.check_failure : ""}`] : ["unknown", "Not checked"]);
async function rescan() {
	try {
		await call("dashboard.request_storage_scan", {}, true);
		toast("Rescan requested. The agent picks it up within about a minute.");
	} catch (e) {
		toast("The rescan could not be requested.");
	}
}
</script>

<template>
	<div class="head">
		<div><h1>Sites</h1><p v-if="data" class="sub">{{ data.sites.filter((s) => !s.removed).length }} sites found on the server by the agent.</p></div>
		<div class="tools">
			<input v-model="search" type="search" class="field" placeholder="Search sites" aria-label="Search sites" />
			<label class="check"><input v-model="showRemoved" type="checkbox" /> Show removed</label>
			<button class="btn" @click="rescan">Rescan storage</button>
			<button class="btn" @click="reload(false)">Refresh</button>
		</div>
	</div>
	<PageState :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<template v-if="data">
		<section class="panel">
			<div class="body flush">
				<DataTable :columns="columns" :rows="rows" sortable clickable :initial-sort="{ key: 'total_site_storage', dir: -1 }" :empty="data.sites.length ? 'No site matches the search.' : 'Sites appear after the agent\'s first storage scan.'" @row="(row) => router.push({ path: '/site', query: { name: row.name } })">
					<template #site_name="{ row }">{{ row.site_name }} <span v-if="row.removed" class="flag warn">Removed</span><span v-if="row.database_status && row.database_status !== 'OK'" class="flag">▲ Database: {{ row.database_status }}</span></template>
					<template #site_status="{ row }"><Pill :kind="status(row)[0]">{{ status(row)[1] }}</Pill></template>
					<template #backup_age="{ row }">{{ row.backup_age == null ? "None found" : ago(row.backup_age) }}</template>
					<template #do="{ row }">
						<span v-if="!row.removed" style="display: inline-flex; gap: 6px" @click.stop @keydown.stop>
							<button class="btn" @click="requestAction(row.name, 'clear_cache')">Clear cache</button>
							<button class="btn" @click="requestAction(row.name, 'restart_web')">Restart</button>
						</span>
					</template>
					<template #scan_age="{ row }">{{ row.refresh_requested ? "Rescan pending" : ago(row.scan_age) }}</template>
				</DataTable>
			</div>
		</section>
		<p class="note">Total is the site folder on disk plus the logical database size. Backups live inside the site folder and are counted once. Clear cache and Restart are run by the agent; the result appears on the site's page.</p>
	</template>
</template>
