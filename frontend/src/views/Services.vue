<script setup>
import { computed } from "vue";
import { call } from "../api";
import { useLive } from "../live";
import { store } from "../store";
import { bytes, pct, num, duration, ago } from "../format";
import Readout from "../components/Readout.vue";
import ChartPanel from "../components/ChartPanel.vue";
import DataTable from "../components/DataTable.vue";
import Pill from "../components/Pill.vue";
import RangePicker from "../components/RangePicker.vue";
import PageState from "../components/PageState.vue";
import NoServer from "../components/NoServer.vue";

const { data, error, loading, reload } = useLive(() => call("health.get_services", { server: store.server, range: store.range }), { deps: () => [store.range, store.server] });
const n = computed(() => data.value?.snapshot);
const jobs = computed(() => n.value.jobs);
const sum = (key) => jobs.value.queues.reduce((total, q) => total + q[key], 0);
const figures = computed(() => {
	const j = jobs.value, v = (x) => (j.ok ? num(x) : "–");
	const longest = j.long_running.length ? Math.max(...j.long_running.map((l) => l.running_for)) : null;
	return [
		{ label: "Pending jobs", value: v(sum("pending")), detail: `Waiting in ${j.queues.length} queues` },
		{ label: "Running jobs", value: v(sum("started")), detail: longest ? `Longest has run ${duration(longest)}` : "" },
		{ label: "Failed jobs", value: v(sum("failed")), detail: "Held by the queue until they expire" },
		{ label: "Workers", value: v(j.workers.length), detail: j.ok ? `${j.workers.filter((w) => w.state === "busy").length} busy` : "", flag: j.ok && !j.workers.length ? "None running" : "" },
		{ label: "Scheduler", pill: n.value.scheduler_running ? { kind: "ok", text: "Running" } : { kind: "bad", text: "Stopped" }, detail: "The process that queues scheduled jobs" },
	];
});
const C = ["var(--s1)", "var(--s2)"];
const charts = [
	{ title: "Background jobs", fmt: num, series: [{ key: "pending", name: "Pending", color: C[0] }, { key: "started", name: "Running", color: C[1] }] },
	{ title: "Redis memory", binary: true, fmt: bytes, series: [{ key: "cache_memory", name: "Cache", color: C[0] }, { key: "queue_memory", name: "Queue", color: C[1] }] },
	{ title: "Failed jobs held", fmt: num, series: [{ key: "failed", name: "Failed", color: C[0] }] },
	{ title: "Workers", fmt: num, series: [{ key: "workers", name: "Running", color: C[0] }, { key: "busy", name: "Busy", color: C[1] }] },
];
const queueCols = [{ key: "name", label: "Queue", strong: true }, { key: "pending", label: "Pending", kind: "number" }, { key: "started", label: "Running", kind: "number" }, { key: "failed", label: "Failed", kind: "number" }];
const workerCols = [{ key: "name", label: "Worker", strong: true }, { key: "state", label: "State" }, { key: "queues", label: "Queues" }, { key: "pid", label: "PID", num: true }, { key: "heartbeat_age", label: "Heartbeat", kind: "ago" }];
const runningCols = [{ key: "site", label: "Site" }, { key: "queue", label: "Queue" }, { key: "worker", label: "Worker" }, { key: "running_for", label: "Running for", kind: "duration" }];
const siteCols = [{ key: "site_name", label: "Site", strong: true }, { key: "state", label: "Scheduler" }, { key: "scheduler_age", label: "Last scheduled job", kind: "ago" }];
</script>

<template>
	<div class="head">
		<div><h1>Redis and workers</h1><p v-if="data?.server" class="sub">{{ data.server.last_services_check ? "Checked " + ago(data.server.check_age) + "." : "" }}</p></div>
		<div class="tools"><RangePicker @refresh="reload(false)" /></div>
	</div>
	<PageState :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<template v-if="data">
		<NoServer v-if="!data.server" />
		<div v-else-if="!n" class="notice warn"><strong>No service check received yet.</strong> The agent reports within a couple of minutes of starting.</div>
		<template v-else>
			<div v-if="data.server.stale" class="notice"><strong>These are not live values.</strong> The last service check arrived {{ ago(data.server.check_age) }}.</div>
			<div v-if="!jobs.ok" class="notice"><strong>The job queue could not be read.</strong> {{ jobs.error }}</div>
			<Readout :items="figures" />
			<div class="cols">
				<section v-for="r in n.redis" :key="r.role" class="panel">
					<header><h2 style="font-size: 15px">Redis, {{ r.role }}</h2><Pill :kind="r.ok ? 'ok' : 'bad'">{{ r.ok ? "Up" : "Down" }}</Pill></header>
					<div class="body">
						<dl v-if="r.ok" class="kv">
							<dt>Address</dt><dd>{{ r.address }}</dd>
							<dt>Memory</dt><dd>{{ bytes(r.used_memory) }}{{ r.max_memory ? ` of ${bytes(r.max_memory)} (${pct((r.used_memory / r.max_memory) * 100)})` : ", no limit set" }}</dd>
							<dt>Clients</dt><dd>{{ num(r.clients) }}</dd><dt>Commands a second</dt><dd>{{ num(r.ops_per_sec) }}</dd>
							<dt>Evicted keys</dt><dd>{{ num(r.evicted_keys) }}</dd><dt>Uptime</dt><dd>{{ duration(r.uptime) }}</dd>
							<dt>Version</dt><dd>{{ r.version }}</dd><dt>Last save to disk</dt><dd>{{ r.last_save_ok ? "Succeeded" : "Failed" }}</dd>
						</dl>
						<p v-else class="note">{{ r.address }}: {{ r.error }}</p>
					</div>
				</section>
			</div>
			<div class="cols"><ChartPanel v-for="c in charts" :key="c.title" v-bind="c" :history="data.history" /></div>
			<div class="cols">
				<section class="panel"><header><h2>Queues</h2></header><div class="body flush"><DataTable :columns="queueCols" :rows="jobs.queues" empty="No queues found." /></div></section>
				<section class="panel"><header><h2>Workers</h2></header><div class="body flush"><DataTable :columns="workerCols" :rows="jobs.workers.map((w) => ({ ...w, queues: w.queues.join(', ') }))" empty="No workers are running." /></div></section>
				<section class="panel"><header><h2>Jobs running now</h2><span class="aside">Timing only. Job arguments are never read.</span></header><div class="body flush"><DataTable :columns="runningCols" :rows="jobs.long_running" empty="No job is running right now." /></div></section>
				<section class="panel"><header><h2>Scheduler by site</h2></header><div class="body flush"><DataTable :columns="siteCols" :rows="data.sites.map((s) => ({ ...s, state: s.maintenance_mode ? 'Maintenance mode' : s.scheduler_enabled ? 'Enabled' : 'Disabled' }))" /></div></section>
			</div>
		</template>
	</template>
</template>
