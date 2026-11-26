<script setup>
import { computed } from "vue";
import { useRouter } from "vue-router";
import { call } from "../api";
import { useLive } from "../live";
import { store, toast } from "../store";
import { bytes, pct, ago } from "../format";
import { CATS, siteParts } from "../cats";
import Readout from "../components/Readout.vue";
import StackBar from "../components/StackBar.vue";
import DataTable from "../components/DataTable.vue";
import PageState from "../components/PageState.vue";
import NoServer from "../components/NoServer.vue";

const router = useRouter();
const { data, error, loading, reload } = useLive(() => call("dashboard.get_storage", { server: store.server }), { deps: () => [store.server] });
const sv = computed(() => data.value?.server);
const scan = computed(() => sv.value?.scan);
const figures = computed(() => {
	const d = sv.value.disk, t = data.value.totals, b = scan.value.bench;
	return [
		...(d ? [{ label: "Server disk", value: pct(d.percent), percent: d.percent, detail: `${bytes(d.free)} free of ${bytes(d.total)}` }] : []),
		{ label: "Bench folder", value: bytes(b.total), detail: b.name || "" },
		{ label: "Databases", value: bytes(t.database), detail: `Logical size, ${data.value.sites.length} sites` },
		{ label: "Attachments", value: bytes(t.attachments), detail: "Private and public files" },
		{ label: "Backups", value: bytes(t.backups), detail: "Inside site folders" },
		{ label: "Temporary files", value: bytes(scan.value.tmp.size), detail: scan.value.tmp.complete ? "/tmp" : "/tmp, readable part only" },
	];
});
const benchParts = computed(() => {
	const top = scan.value.bench.top;
	const parts = top.slice(0, 5).map((t, i) => ({ label: t.name, value: t.size, color: `var(--s${i + 1})` }));
	const rest = top.slice(5).reduce((sum, t) => sum + t.size, 0);
	if (rest) parts.push({ label: "Everything else", value: rest, color: "var(--unknown)" });
	return parts;
});
const ranked = computed(() => [...data.value.sites].sort((a, b) => (b.total_site_storage || 0) - (a.total_site_storage || 0)));
const widest = computed(() => Math.max(1, ...data.value.sites.map((s) => s.total_site_storage || 0)));
async function rescan() {
	try {
		await call("dashboard.request_storage_scan", { server: store.server }, true);
		toast("Rescan requested. The agent picks it up within about a minute.");
		reload();
	} catch {
		toast("The rescan could not be requested.");
	}
}
const sizeCols = (label, key) => [{ key, label, wrap: true }, { key: "size", label: "Size", kind: "bytes" }];
</script>

<template>
	<div class="head">
		<div>
			<h1>Storage</h1>
			<p v-if="sv" class="sub">{{ sv.storage_scan_requested ? "Rescan pending." : scan ? `Scanned ${ago(sv.scan_age)}, took ${scan.duration} seconds${scan.complete ? "" : "; some folders could not be read"}.` : "Not scanned yet." }}</p>
		</div>
		<div class="tools"><button class="btn" :disabled="!sv || !!sv.storage_scan_requested" @click="rescan">Rescan storage</button><button class="btn" @click="reload(false)">Refresh</button></div>
	</div>
	<PageState :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<template v-if="data">
		<NoServer v-if="!sv" />
		<div v-else-if="!scan" class="panel"><div class="state"><strong>No storage scan received yet</strong>The agent scans on its own schedule. Choose Rescan storage to ask for one now.</div></div>
		<template v-else>
			<Readout :items="figures" />
			<section class="panel">
				<header><h2>Bench folder by top-level directory</h2><div class="legend"><span v-for="p in benchParts" :key="p.label"><i class="key" :style="{ background: p.color, height: '10px' }"></i>{{ p.label }} {{ bytes(p.value) }}</span></div></header>
				<div class="body"><StackBar :parts="benchParts" :total="scan.bench.total" /><p class="note">Databases are stored by MariaDB outside the bench folder and are not part of this bar.</p></div>
			</section>
			<section class="panel">
				<header><h2>Storage by site</h2><div class="legend"><span v-for="c in CATS" :key="c.key"><i class="key" :style="{ background: c.color, height: '10px' }"></i>{{ c.label }}</span></div></header>
				<div class="body">
					<div v-for="s in ranked" :key="s.name" style="padding: 8px 0; cursor: pointer" tabindex="0" role="link" @click="router.push({ path: '/site', query: { name: s.name } })" @keydown.enter="router.push({ path: '/site', query: { name: s.name } })">
						<div style="display: flex; justify-content: space-between; gap: 12px; margin-bottom: 4px"><span style="overflow-wrap: anywhere">{{ s.site_name }}</span><strong>{{ bytes(s.total_site_storage) }}</strong></div>
						<div :style="{ width: Math.max(2, ((s.total_site_storage || 0) / widest) * 100) + '%' }"><StackBar :parts="siteParts(s)" :total="s.total_site_storage" /></div>
					</div>
					<p v-if="!ranked.length" class="note">No sites.</p>
				</div>
			</section>
			<div class="cols">
				<section class="panel"><header><h2>Application directories</h2></header><div class="body flush"><DataTable :columns="sizeCols('App', 'name')" :rows="scan.bench.apps" /></div></section>
				<section class="panel"><header><h2>Largest folders</h2><span class="aside">Four levels deep, relative to the bench</span></header><div class="body flush"><DataTable :columns="sizeCols('Folder', 'path')" :rows="scan.bench.largest_folders" /></div></section>
			</div>
			<section class="panel"><header><h2>Largest files</h2><span class="aside">Over 20 MB, relative to the bench</span></header><div class="body flush"><DataTable :columns="sizeCols('File', 'path')" :rows="scan.bench.largest_files" empty="No file over 20 MB." /></div></section>
		</template>
	</template>
</template>
