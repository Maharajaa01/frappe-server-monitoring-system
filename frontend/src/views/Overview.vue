<script setup>
import { computed } from "vue";
import { call } from "../api";
import { useLive } from "../live";
import { store, saveSnapshot, loadSnapshot } from "../store";
import { bytes, rate, pct, duration, ago, stamp } from "../format";
import Readout from "../components/Readout.vue";
import ChartPanel from "../components/ChartPanel.vue";
import RangePicker from "../components/RangePicker.vue";
import PageState from "../components/PageState.vue";
import NoServer from "../components/NoServer.vue";

const { data, error, loading, loadedAt, reload } = useLive(
	async () => {
		const [overview, history] = await Promise.all([
			call("dashboard.get_overview", { server: store.server }),
			call("dashboard.get_history", { server: store.server, range: store.range }),
		]);
		saveSnapshot(overview);
		return { overview, history };
	},
	{ deps: () => [store.range, store.server] }
);
// Offline with nothing loaded: fall back to the last overview kept on this device, clearly dated.
const saved = computed(() => (!data.value && error.value?.offline ? loadSnapshot() : null));
const overview = computed(() => data.value?.overview || saved.value?.data);
const server = computed(() => overview.value?.server);
const snap = computed(() => overview.value?.snapshot);
const sites = computed(() => overview.value?.sites);
const age = computed(() => (server.value?.sample_age == null ? null : server.value.sample_age + (saved.value ? (Date.now() - saved.value.at) / 1000 : (Date.now() - loadedAt.value) / 1000)));

const system = computed(() => {
	const n = snap.value, s = server.value;
	if (!n) return [];
	const disk = n.disks.find((d) => d.mount === "/") || n.disks[0] || {};
	const T = overview.value.settings;
	const flag = (p, warn, bad) => (p >= bad ? { flag: "Critical" } : p >= warn ? { flag: "High", flagKind: "warn" } : {});
	return [
		{ label: "CPU", value: pct(n.cpu.percent), percent: n.cpu.percent, detail: `Load ${n.cpu.load.map((v) => (v == null ? "–" : v.toFixed(2))).join(", ")} on ${s.cpu_cores || "?"} cores`, ...flag(n.cpu.percent, T.cpu_warning_percent ?? 90, 101) },
		{ label: "RAM", value: pct(n.memory.percent), percent: n.memory.percent, detail: `${bytes(n.memory.used)} of ${bytes(n.memory.total)}`, ...flag(n.memory.percent, T.ram_warning_percent ?? 85, 101) },
		{ label: "Swap", value: n.swap.total ? pct(n.swap.percent) : "None", percent: n.swap.total ? n.swap.percent : null, detail: n.swap.total ? `${bytes(n.swap.used)} of ${bytes(n.swap.total)}` : "No swap configured" },
		{ label: "Disk", value: pct(disk.percent), percent: disk.percent, detail: `${bytes(disk.free)} free of ${bytes(disk.total)}`, ...flag(disk.percent, T.disk_warning_percent ?? 80, T.disk_critical_percent ?? 90) },
		{ label: "Uptime", value: duration(n.uptime), detail: s.boot_time ? `Since ${stamp(s.boot_time)}` : "" },
		{ label: "Processes", value: n.processes.count ?? "–", detail: n.processes.top_cpu[0] ? `Busiest: ${n.processes.top_cpu[0].name}` : "" },
	];
});
const estate = computed(() => {
	const st = sites.value;
	if (!st?.count) return [];
	return [
		{ label: "Sites online", value: st.online ?? st.count, unit: `of ${st.count}`, flag: st.offline ? `${st.offline} offline` : "", detail: st.unchecked ? `${st.unchecked} not checked` : "Each site checked over HTTP" },
		{ label: "Databases", value: bytes(st.database), detail: "Logical size, all sites" },
		{ label: "Attachments", value: bytes(st.attachments), detail: "Private and public files" },
		{ label: "Backups", value: bytes(st.backups), detail: `Storage scanned ${ago(st.scan_age)}` },
	];
});
const C = ["var(--s1)", "var(--s2)"];
const charts = [
	{ title: "CPU usage", max: 100, fmt: pct, series: [{ key: "cpu", name: "CPU", color: C[0] }] },
	{ title: "Memory usage", max: 100, fmt: pct, series: [{ key: "mem", name: "RAM", color: C[0] }, { key: "swap", name: "Swap", color: C[1] }] },
	{ title: "Disk used, root filesystem", binary: true, fmt: bytes, series: [{ key: "disk_used", name: "Used", color: C[0] }] },
	{ title: "Network throughput", binary: true, fmt: rate, series: [{ key: "net_recv", name: "Received", color: C[0] }, { key: "net_sent", name: "Sent", color: C[1] }] },
];
</script>

<template>
	<div class="head">
		<div>
			<h1>{{ server?.server_name || "Overview" }}</h1>
			<p v-if="server" class="sub">{{ server.hostname }}{{ server.ip_address ? ", " + server.ip_address : "" }}. Last sample {{ ago(age) }}.</p>
		</div>
		<div class="tools"><RangePicker @refresh="reload(false)" /></div>
	</div>
	<div v-if="saved" class="notice">
		<strong>Offline snapshot from {{ new Date(saved.at).toLocaleString() }}.</strong> These figures were current then and are not live.
	</div>
	<PageState v-else :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<template v-if="overview">
		<NoServer v-if="!server" />
		<template v-else>
			<div v-if="!saved && server.live_status === 'Offline'" class="notice">
				<strong>The agent has stopped reporting.</strong> No report for {{ duration(server.heartbeat_age) }}; the figures below are the last ones received.
			</div>
			<div v-else-if="server.live_status === 'Never Connected'" class="notice warn"><strong>The agent has not reported yet.</strong> Start it on the server; see Settings.</div>
			<Readout v-if="system.length" :items="system" />
			<div v-else class="panel"><div class="state"><strong>No data received yet</strong>Figures and charts fill in after the agent's first report.</div></div>
			<Readout v-if="estate.length" :items="estate" />
			<div v-if="data" class="cols">
				<ChartPanel v-for="c in charts" :key="c.title" v-bind="c" :history="data.history" />
			</div>
		</template>
	</template>
</template>
