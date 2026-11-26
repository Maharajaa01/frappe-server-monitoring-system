<script setup>
import { computed } from "vue";
import { call } from "../api";
import { useLive } from "../live";
import { store } from "../store";
import { bytes, ago, clock } from "../format";
import DataTable from "../components/DataTable.vue";
import Pill from "../components/Pill.vue";
import PageState from "../components/PageState.vue";
import NoServer from "../components/NoServer.vue";

const { data, error, loading, reload } = useLive(() => call("health.get_backups", { server: store.server }), { deps: () => [store.server] });
const sites = computed(() => data.value?.sites || []);
const bad = computed(() => sites.value.filter((s) => s.status !== "OK"));
const noFiles = computed(() => sites.value.filter((s) => s.last_backup_time && !s.last_files_backup_time));
const cols = [
	{ key: "site_name", label: "Site", strong: true }, { key: "status", label: "Status" }, { key: "backup_age", label: "Database backup", kind: "ago" }, { key: "latest_backup_size", label: "Size", kind: "bytes" },
	{ key: "files_backup_age", label: "Files backup", kind: "ago" }, { key: "backup_interval_hours", label: "Typical interval", num: true }, { key: "backup_file_count", label: "Files kept", kind: "number" }, { key: "backup_size", label: "Folder size", kind: "bytes" },
];
const fileCols = [{ key: "name", label: "File", wrap: true }, { key: "kind", label: "Kind" }, { key: "size", label: "Size", kind: "bytes" }, { key: "mtime", label: "Created", num: true }];
</script>

<template>
	<div class="head">
		<div><h1>Backups</h1><p v-if="data?.sites" class="sub">{{ sites.length - bad.length }} of {{ sites.length }} sites have a recent, valid database backup on the server.</p></div>
		<div class="tools"><button class="btn" @click="reload(false)">Refresh</button></div>
	</div>
	<PageState :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<template v-if="data">
		<NoServer v-if="!data.server" />
		<template v-else>
			<div v-if="bad.length" class="notice"><strong>{{ bad.length }} {{ bad.length === 1 ? "site needs" : "sites need" }} attention:</strong> {{ bad.map((s) => `${s.site_name} (${s.status.toLowerCase()})`).join(", ") }}.</div>
			<div v-if="noFiles.length" class="notice warn"><strong>{{ noFiles.length === sites.length ? "No site has" : noFiles.length + " sites have no" }} files backup.</strong> Databases are backed up; attachments are not.</div>
			<section class="panel">
				<div class="body flush">
					<DataTable :columns="cols" :rows="sites">
						<template #site_name="{ row }">{{ row.site_name }}<div v-if="row.reason" class="note" style="margin: 0; font-weight: 400">{{ row.reason }}</div></template>
						<template #status="{ row }"><Pill :kind="row.status === 'OK' ? 'ok' : row.status === 'Stale' ? 'warn' : 'bad'">{{ row.status === "OK" ? "Recent" : row.status }}</Pill></template>
						<template #backup_age="{ row }">{{ row.last_backup_time ? ago(row.backup_age) : "None" }}</template>
						<template #files_backup_age="{ row }">{{ row.last_files_backup_time ? ago(row.files_backup_age) : "None" }}</template>
						<template #backup_interval_hours="{ value }">{{ value ? value + " h" : "–" }}</template>
					</DataTable>
				</div>
			</section>
			<p class="note" style="margin: -6px 0 16px">A database backup counts as stale after {{ data.settings.backup_max_age_hours }} hours. Suspect means the newest file is under 1 KB or is not a valid gzip file. Only backups on this server are visible; off-site copies are not.</p>
			<section v-for="s in sites" :key="s.name" class="panel">
				<header><h2>{{ s.site_name }}</h2><span class="aside">Newest files. Names and sizes only.</span></header>
				<div class="body flush">
					<DataTable :columns="fileCols" :rows="s.backup_files" empty="No backup files.">
						<template #mtime="{ value }">{{ value ? clock(value, data.tz_offset, "both") : "–" }}</template>
					</DataTable>
				</div>
			</section>
		</template>
	</template>
</template>
