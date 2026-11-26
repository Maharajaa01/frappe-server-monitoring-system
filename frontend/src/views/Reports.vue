<script setup>
import { ref, onMounted } from "vue";
import { call } from "../api";
import { store } from "../store";
import DataTable from "../components/DataTable.vue";

const today = new Date();
const iso = (d) => d.toISOString().slice(0, 10);
const reports = ref([]);
const report = ref("server_health");
const from = ref(iso(new Date(today - 30 * 86400000)));
const to = ref(iso(today));
const result = ref(null);
const error = ref("");
const busy = ref(false);

onMounted(async () => {
	try {
		reports.value = await call("analytics.list_reports");
		run();
	} catch (e) {
		error.value = e.message;
	}
});
async function run() {
	busy.value = true;
	error.value = "";
	try {
		result.value = await call("analytics.get_report", { report: report.value, from_date: from.value, to_date: to.value, server: store.server });
	} catch (e) {
		error.value = e.message === "network unreachable" ? "You are offline. Reports need a connection." : "The report could not be produced. Check the dates and try again.";
	} finally {
		busy.value = false;
	}
}
// CSV holds raw values (bytes as numbers) so a spreadsheet can calculate with them.
function exportCsv() {
	const r = result.value;
	const quote = (v) => {
		let text = v == null ? "" : String(v);
		if (/^[=+\-@]/.test(text) && isNaN(Number(text))) text = "'" + text; // spreadsheet formula injection
		return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
	};
	const lines = [r.columns.map((c) => quote(c.label + (c.kind === "bytes" ? " (bytes)" : c.kind === "duration" ? " (seconds)" : ""))).join(",")];
	for (const row of r.rows) lines.push(r.columns.map((c) => quote(row[c.key])).join(","));
	const link = document.createElement("a");
	link.href = URL.createObjectURL(new Blob(["﻿" + lines.join("\r\n")], { type: "text/csv" }));
	link.download = `${r.report}_${r.from_date}_${r.to_date}.csv`;
	link.click();
	URL.revokeObjectURL(link.href);
}
const print = () => window.print();
</script>

<template>
	<div class="head">
		<div><h1>Reports</h1><p class="sub">{{ result?.description || "Tables for a period you choose, to export or print." }}</p></div>
		<div class="tools">
			<select v-model="report" class="field" aria-label="Report" @change="run"><option v-for="r in reports" :key="r.key" :value="r.key">{{ r.title }}</option></select>
			<input v-model="from" type="date" class="field" aria-label="From" :max="to" />
			<input v-model="to" type="date" class="field" aria-label="To" :min="from" />
			<button class="btn primary" :disabled="busy" @click="run">{{ busy ? "Working…" : "Run report" }}</button>
			<button class="btn" :disabled="!result?.rows.length" @click="exportCsv">Export CSV</button>
			<button class="btn" :disabled="!result?.rows.length" @click="print">Print or save as PDF</button>
		</div>
	</div>
	<div v-if="error" class="notice">{{ error }}</div>
	<div v-if="busy && !result" class="skeleton tall"></div>
	<section v-if="result" class="panel">
		<header><h2>{{ result.title }}</h2><span class="aside">{{ result.from_date }} to {{ result.to_date }}, {{ result.rows.length }} rows, produced {{ result.generated_at }}</span></header>
		<div class="body flush"><DataTable :columns="result.columns" :rows="result.rows" sortable empty="No data in this period." /></div>
	</section>
</template>
