<script setup>
import { computed } from "vue";
import { call } from "../api";
import { useLive } from "../live";
import { store } from "../store";
import { bytes, pct, num, ms, duration, ago } from "../format";
import Readout from "../components/Readout.vue";
import StackBar from "../components/StackBar.vue";
import DataTable from "../components/DataTable.vue";
import Pill from "../components/Pill.vue";
import PageState from "../components/PageState.vue";
import NoServer from "../components/NoServer.vue";

const { data, error, loading, reload } = useLive(() => call("health.get_database", { server: store.server }), { deps: () => [store.server] });
const figures = computed(() => {
	const d = data.value.database;
	if (!d) return [];
	const used = d.pool_pages_total ? ((d.pool_pages_total - d.pool_pages_free) / d.pool_pages_total) * 100 : null;
	return [
		{ label: "Connections", value: num(d.connections), unit: `of ${num(d.max_connections)}`, percent: d.max_connections ? (d.connections / d.max_connections) * 100 : null, detail: `Peak ${num(d.max_used_connections)}, running now ${num(d.running)}` },
		{ label: "InnoDB buffer pool", value: pct(used), detail: `${bytes(d.buffer_pool_size)} configured` },
		{ label: "Slow queries", value: num(d.slow_queries), detail: `Over ${d.long_query_time ?? "?"} s, since MariaDB started. Slow log ${d.slow_query_log || "?"}` },
		{ label: "Lock waits", value: num(d.row_lock_waits), detail: `${num(d.deadlocks)} deadlocks, ${num(d.aborted_connects)} aborted connects` },
		{ label: "MariaDB uptime", value: duration(d.uptime), detail: d.version || "" },
	];
});
const parts = (s) => [{ label: "Data", value: s.db_data_length || 0, color: "var(--s1)" }, { label: "Indexes", value: s.db_index_length || 0, color: "var(--s2)" }];
const cols = [{ key: "name", label: "Largest tables", strong: true }, { key: "rows", label: "Rows, approx.", kind: "number" }, { key: "data", label: "Data", kind: "bytes" }, { key: "index", label: "Indexes", kind: "bytes" }, { key: "total", label: "Total", kind: "bytes" }, { key: "share", label: "Share", kind: "percent" }];
const tables = (s) => s.largest_tables.slice(0, 10).map((t) => ({ ...t, total: t.data + t.index, share: s.database_size ? ((t.data + t.index) / s.database_size) * 100 : null }));
</script>

<template>
	<div class="head">
		<div><h1>Database</h1><p v-if="data?.server" class="sub">{{ data.server.last_services_check ? "Server status checked " + ago(data.server.check_age) + "." : "" }}</p></div>
		<div class="tools"><button class="btn" @click="reload(false)">Refresh</button></div>
	</div>
	<PageState :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<template v-if="data">
		<NoServer v-if="!data.server" />
		<template v-else>
			<div v-if="data.server.stale" class="notice"><strong>These are not live values.</strong> The last service check arrived {{ ago(data.server.check_age) }}.</div>
			<Readout v-if="figures.length" :items="figures" />
			<p v-if="figures.length" class="note" style="margin: -8px 0 16px">A full buffer pool is normal for InnoDB. Counters are totals since the database server started; individual slow statements are not collected.</p>
			<section v-for="s in data.sites" :key="s.name" class="panel">
				<header>
					<h2 style="font-size: 15px"><RouterLink :to="{ path: '/site', query: { name: s.name } }">{{ s.site_name }}</RouterLink></h2>
					<Pill :kind="s.database_status === 'OK' ? 'ok' : 'bad'">{{ s.database_status === "OK" ? "Connected" + (s.db_connect_ms != null ? " in " + ms(s.db_connect_ms) : "") : s.database_status || "Unknown" }}</Pill>
				</header>
				<div class="body">
					<p class="note" style="margin: 0 0 8px">{{ bytes(s.database_size) }} logical in {{ num(s.db_table_count) }} tables, {{ bytes(s.db_data_free) }} free inside tables. Sizes scanned {{ ago(s.scan_age) }}.</p>
					<StackBar :parts="parts(s)" :total="s.database_size" />
					<div class="legend" style="margin-top: 6px"><span v-for="p in parts(s)" :key="p.label"><i class="key" :style="{ background: p.color, height: '10px' }"></i>{{ p.label }} {{ bytes(p.value) }}</span></div>
				</div>
				<div class="body flush"><DataTable :columns="cols" :rows="tables(s)" empty="Table sizes arrive with the next storage scan." /></div>
			</section>
		</template>
	</template>
</template>
