<script setup>
import { ref } from "vue";
import { call } from "../api";
import { useLive } from "../live";
import { toast } from "../store";
import { ago, duration, stamp } from "../format";
import Pill from "../components/Pill.vue";
import PageState from "../components/PageState.vue";

const tab = ref("active");
const limit = ref(50);
const { data, error, loading, reload } = useLive(() => call("alerts.get_alerts", { status: tab.value, limit: limit.value }), { deps: () => [tab.value, limit.value] });
const KIND = { Critical: "bad", Warning: "warn", Information: "unknown" };
async function act(method, alert, done) {
	try {
		await call("alerts." + method, { name: alert.name }, true);
		toast(done);
	} catch (e) {
		toast(e.message || "That did not work.");
	}
	reload();
}
</script>

<template>
	<div class="head">
		<div>
			<h1>Alerts</h1>
			<p v-if="data" class="sub">{{ data.counts.critical }} critical, {{ data.counts.warning }} warning, {{ data.counts.information }} for information. Checked every two minutes.</p>
		</div>
		<div class="tools">
			<div class="seg" role="group" aria-label="Which alerts">
				<button :class="{ on: tab === 'active' }" @click="(tab = 'active'), (limit = 50)">Active</button>
				<button :class="{ on: tab === 'history' }" @click="(tab = 'history'), (limit = 50)">History</button>
			</div>
			<button class="btn" @click="reload(false)">Refresh</button>
		</div>
	</div>
	<PageState :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<template v-if="data">
		<div v-if="!data.alerts.length" class="panel">
			<div class="state"><strong>{{ tab === "active" ? "Nothing needs attention" : "No resolved alerts yet" }}</strong>{{ tab === "active" ? "Alerts appear here when a threshold is crossed, a site goes offline or a backup is missed." : "Alerts move here once their problem clears or someone resolves them." }}</div>
		</div>
		<section v-else class="panel">
			<div class="body flush scroll">
				<table class="grid">
					<thead><tr><th>Level</th><th>Alert</th><th>Site</th><th class="num">{{ tab === "active" ? "Raised" : "Lasted" }}</th><th class="num">Seen</th><th>{{ tab === "active" ? "" : "Resolved" }}</th></tr></thead>
					<tbody>
						<tr v-for="a in data.alerts" :key="a.name">
							<td><Pill :kind="KIND[a.level]">{{ a.level }}</Pill></td>
							<td class="wrap"><span class="strong">{{ a.title }}</span><div v-if="a.message" class="note" style="margin: 0">{{ a.message }}</div><div v-if="a.status === 'Acknowledged'" class="note" style="margin: 0">Acknowledged by {{ a.acknowledged_by }}</div></td>
							<td><RouterLink v-if="a.site" :to="{ path: '/site', query: { name: a.site } }">{{ a.site }}</RouterLink><template v-else>{{ a.server || "–" }}</template></td>
							<td class="num" :title="stamp(a.first_detected)">{{ tab === "active" ? ago(a.age) : duration(a.duration) }}</td>
							<td class="num">{{ a.occurrences }} ×</td>
							<td v-if="tab === 'active'" style="text-align: right">
								<button v-if="a.status === 'Open'" class="btn" @click="act('acknowledge', a, 'Acknowledged')">Acknowledge</button>
								<button class="btn" style="margin-left: 6px" @click="act('resolve', a, 'Resolved')">Resolve</button>
							</td>
							<td v-else>{{ stamp(a.resolved_at) }}, {{ a.resolved_by === "auto" ? "cleared by itself" : "by " + a.resolved_by }}</td>
						</tr>
					</tbody>
				</table>
			</div>
		</section>
		<p v-if="data.has_more"><button class="btn" @click="limit += 50">Show 50 more</button></p>
		<p class="note">Acknowledge marks an alert as seen; it stays active and clears by itself when the problem ends. One alert is kept per problem, however long it lasts. Thresholds are in Settings.</p>
	</template>
</template>
