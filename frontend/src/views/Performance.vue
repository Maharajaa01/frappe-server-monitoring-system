<script setup>
import { computed } from "vue";
import { call } from "../api";
import { useLive } from "../live";
import { store } from "../store";
import { bytes, rate, pct, level } from "../format";
import Readout from "../components/Readout.vue";
import ChartPanel from "../components/ChartPanel.vue";
import DataTable from "../components/DataTable.vue";
import RangePicker from "../components/RangePicker.vue";
import PageState from "../components/PageState.vue";
import NoServer from "../components/NoServer.vue";

const { data, error, loading, reload } = useLive(
	async () => {
		const [overview, history] = await Promise.all([
			call("dashboard.get_overview", { server: store.server }),
			call("dashboard.get_history", { server: store.server, range: store.range }),
		]);
		return { overview, history };
	},
	{ deps: () => [store.range, store.server] }
);
const n = computed(() => data.value?.overview.snapshot);
const live = computed(() =>
	n.value
		? [
				{ label: "Disk read", value: rate(n.value.disk_io.read_bps), detail: `Write ${rate(n.value.disk_io.write_bps)}` },
				{ label: "Disk I/O utilisation", value: pct(n.value.disk_io.busy_percent), percent: n.value.disk_io.busy_percent },
				{ label: "Network in", value: rate(n.value.network.recv_bps), detail: `Out ${rate(n.value.network.sent_bps)}` },
				{ label: "RAM available", value: bytes(n.value.memory.available), detail: `of ${bytes(n.value.memory.total)}` },
		  ]
		: []
);
const C = ["var(--s1)", "var(--s2)", "var(--s3)"];
const load = (v) => v.toFixed(2);
const charts = [
	{ title: "Load average", fmt: load, series: [{ key: "load_1", name: "1 min", color: C[0] }, { key: "load_5", name: "5 min", color: C[1] }, { key: "load_15", name: "15 min", color: C[2] }] },
	{ title: "CPU usage", max: 100, fmt: pct, series: [{ key: "cpu", name: "Average", color: C[0] }, { key: "cpu_max", name: "Peak", color: C[1] }] },
	{ title: "Disk read and write", binary: true, fmt: rate, series: [{ key: "disk_read", name: "Read", color: C[0] }, { key: "disk_write", name: "Write", color: C[1] }] },
	{ title: "Disk I/O utilisation", max: 100, fmt: pct, series: [{ key: "disk_busy", name: "Busy", color: C[0] }] },
	{ title: "Network throughput", binary: true, fmt: rate, series: [{ key: "net_recv", name: "Received", color: C[0] }, { key: "net_sent", name: "Sent", color: C[1] }] },
	{ title: "Memory usage", max: 100, fmt: pct, series: [{ key: "mem", name: "RAM", color: C[0] }, { key: "swap", name: "Swap", color: C[1] }] },
];
const procCols = [
	{ key: "name", label: "Process", strong: true }, { key: "user", label: "User" }, { key: "pid", label: "PID", num: true },
	{ key: "cpu", label: "CPU", kind: "percent" }, { key: "rss", label: "Memory", kind: "bytes" }, { key: "mem", label: "of RAM", kind: "percent" },
];
const diskCols = [
	{ key: "mount", label: "Mount", strong: true }, { key: "device", label: "Device" }, { key: "fstype", label: "Type" },
	{ key: "total", label: "Size", kind: "bytes" }, { key: "used", label: "Used", kind: "bytes" }, { key: "free", label: "Free", kind: "bytes" }, { key: "percent", label: "Use", kind: "percent" },
];
</script>

<template>
	<div class="head">
		<div><h1>Performance</h1><p v-if="data?.overview.server" class="sub">{{ data.overview.server.server_name }}</p></div>
		<div class="tools"><RangePicker @refresh="reload(false)" /></div>
	</div>
	<PageState :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<template v-if="data">
		<NoServer v-if="!data.overview.server" />
		<template v-else>
			<Readout v-if="live.length" :items="live" />
			<section v-if="n" class="panel">
				<header><h2>CPU cores</h2></header>
				<div class="body" style="display: grid; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); gap: 10px 18px">
					<div v-for="(v, i) in n.cpu.per_cpu" :key="i">
						<span class="note">Core {{ i }}</span> <strong>{{ pct(v) }}</strong>
						<div class="meter" :class="level(v)"><i :style="{ width: (v || 0) + '%' }"></i></div>
					</div>
				</div>
			</section>
			<div class="cols"><ChartPanel v-for="c in charts" :key="c.title" v-bind="c" :history="data.history" /></div>
			<div v-if="n" class="cols">
				<section class="panel"><header><h2>Top processes by CPU</h2><span class="aside">CPU is a share of one core</span></header><div class="body flush"><DataTable :columns="procCols" :rows="n.processes.top_cpu" /></div></section>
				<section class="panel"><header><h2>Top processes by memory</h2></header><div class="body flush"><DataTable :columns="procCols" :rows="n.processes.top_mem" /></div></section>
			</div>
			<section v-if="n" class="panel"><header><h2>Filesystems</h2></header><div class="body flush"><DataTable :columns="diskCols" :rows="n.disks" /></div></section>
		</template>
	</template>
</template>
