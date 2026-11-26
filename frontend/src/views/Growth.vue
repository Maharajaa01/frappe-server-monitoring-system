<script setup>
import { computed } from "vue";
import { call } from "../api";
import { useLive } from "../live";
import { store } from "../store";
import { bytes, signedBytes, stamp } from "../format";
import ChartPanel from "../components/ChartPanel.vue";
import DataTable from "../components/DataTable.vue";
import PageState from "../components/PageState.vue";
import NoServer from "../components/NoServer.vue";

const { data, error, loading, reload } = useLive(() => call("analytics.get_growth", { server: store.server }), { deps: () => [store.server], live: false });
const est = computed(() => data.value?.estimate);
// Day strings are site-local dates; place each at site midnight on the chart's time axis.
const dayT = (day) => Date.parse(day + "T00:00:00Z") / 1000 - data.value.tz_offset;
const diskHistory = computed(() => {
	const points = data.value.daily.map((d) => ({ t: dayT(d.day), used: d.used }));
	if (points.length < 2) return null;
	return { points, now: points[points.length - 1].t, window: Math.max(3 * 86400, points[points.length - 1].t - points[0].t), bucket: 1e9, tz_offset: data.value.tz_offset };
});
const siteCols = [
	{ key: "site", label: "Site", strong: true }, { key: "total", label: "Total now", kind: "bytes" }, { key: "database", label: "Database", kind: "bytes" },
	{ key: "change_1d", num: true, label: "1 day" }, { key: "change_7d", num: true, label: "7 days" }, { key: "change_30d", num: true, label: "30 days" }, { key: "days_of_data", label: "Days of history", kind: "number" },
];
const monthly = computed(() => data.value.sites.flatMap((s) => s.monthly.map((m, i) => ({ site: s.site, month: m.month, total: m.total, db: m.db, change: i ? m.total - s.monthly[i - 1].total : null }))));
const daily = computed(() => [...data.value.daily].reverse().slice(0, 31));
</script>

<template>
	<div class="head">
		<div><h1>Growth and capacity</h1><p class="sub">How fast storage is filling, by day and by month.</p></div>
		<div class="tools"><button class="btn" @click="reload(false)">Refresh</button></div>
	</div>
	<PageState :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<template v-if="data">
		<NoServer v-if="!data.server" />
		<template v-else>
			<section class="panel">
				<header><h2>When the disk may fill</h2><span class="aside">An estimate, not a guaranteed date</span></header>
				<div class="body">
					<p v-if="est.state === 'insufficient'" style="font: 600 20px/1.3 var(--figure)">Not enough history yet. {{ est.days_of_data }} of the {{ est.days_needed }} days needed.</p>
					<p v-else-if="est.state === 'stable'" style="font: 600 20px/1.3 var(--figure)">Disk use is not growing. No fill date can be projected.</p>
					<p v-else style="font: 600 20px/1.3 var(--figure)">
						At the recent rate of {{ bytes(est.bytes_per_day) }} a day, the disk would be full
						{{ est.date ? "around " + stamp(est.date) : "in more than ten years" }}<template v-if="est.date">, about {{ Math.round(est.days_left) }} days from now</template>.
					</p>
					<p class="note">
						Projected with a straight line through the daily peak of disk use over the last {{ est.days_of_data }} days ({{ bytes(data.disk_total) }} disk).
						Real growth is rarely steady: a backup run, a log burst or a clean-up moves the date. Treat it as a planning aid.
					</p>
				</div>
			</section>
			<ChartPanel v-if="diskHistory" title="Disk used, daily peak" :series="[{ key: 'used', name: 'Used', color: 'var(--s1)' }]" :history="diskHistory" :fmt="bytes" binary />
			<section class="panel">
				<header><h2>Growth by site</h2><span class="aside">Change in total storage. A dash means the history does not reach that far.</span></header>
				<div class="body flush">
					<DataTable :columns="siteCols" :rows="data.sites" sortable empty="No storage scans yet.">
						<template #change_1d="{ value }">{{ signedBytes(value) }}</template>
						<template #change_7d="{ value }">{{ signedBytes(value) }}</template>
						<template #change_30d="{ value }">{{ signedBytes(value) }}</template>
					</DataTable>
				</div>
			</section>
			<div class="cols">
				<section class="panel">
					<header><h2>Server disk by day</h2></header>
					<div class="body flush"><DataTable :columns="[{ key: 'day', label: 'Day' }, { key: 'used', label: 'Used', kind: 'bytes' }, { key: 'change', label: 'Change', num: true }]" :rows="daily"><template #change="{ value }">{{ signedBytes(value) }}</template></DataTable></div>
				</section>
				<section class="panel">
					<header><h2>Sites by month</h2><span class="aside">Size at the end of each month</span></header>
					<div class="body flush"><DataTable :columns="[{ key: 'month', label: 'Month' }, { key: 'site', label: 'Site' }, { key: 'total', label: 'Total', kind: 'bytes' }, { key: 'db', label: 'Database', kind: 'bytes' }, { key: 'change', label: 'Change', num: true }]" :rows="monthly"><template #change="{ value }">{{ signedBytes(value) }}</template></DataTable></div>
				</section>
			</div>
		</template>
	</template>
</template>
