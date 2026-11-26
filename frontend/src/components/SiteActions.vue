<script setup>
// Clear cache, Restart and Install an app for one site, with the log of what was asked and what happened.
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { call } from "../api";
import { requestAction } from "../actions";
import { ago, duration } from "../format";
import { toast } from "../store";
import Pill from "./Pill.vue";

const props = defineProps({ site: String, server: String });
const emit = defineEmits(["changed"]);
const rows = ref([]);
const bench = ref(null);
let timer;
async function load() {
	const before = rows.value.find((r) => r.action === "Install App" && ["Requested", "Running"].includes(r.status));
	try {
		rows.value = await call("actions.get_actions", { site: props.site, limit: 8 });
	} catch {}
	// When an install finishes, the agent rescans so the installed-apps list catches up.
	if (before && !rows.value.some((r) => r.name === before.name && ["Requested", "Running"].includes(r.status))) {
		loadBench();
		emit("changed");
	}
}
async function loadBench() {
	try {
		bench.value = await call("bench.get_bench", { server: props.server });
	} catch {
		bench.value = null;
	}
}
const installable = computed(() => {
	const here = bench.value?.sites.find((x) => x.name === props.site)?.apps || [];
	return (bench.value?.apps || []).map((a) => a.name).filter((n) => n !== "frappe" && !here.includes(n));
});
const benchBusy = computed(() => bench.value?.operations.some((r) => ["Requested", "Running"].includes(r.status)));
const chosen = ref("");
async function install() {
	if (!chosen.value) return;
	if (!confirm(`Install ${chosen.value} on ${props.site}?\n\nThe agent first backs up the site's database, then installs the app. The site stays up, but it can be slow while the app's tables are created. Uninstalling later deletes the app's data.`)) return;
	try {
		await call("bench.request_install_app", { site: props.site, app: chosen.value }, true);
		toast("Install requested. Follow it on Sites and apps.");
		chosen.value = "";
		load();
		loadBench();
	} catch (e) {
		toast(e.message || "Not requested.");
	}
}
const LABEL = { "Clear Cache": "Clear cache", "Restart Web Workers": "Restart", "Install App": "Install app", "New Site": "Created" };
const busy = (action) => rows.value.some((r) => r.action === action && ["Requested", "Running"].includes(r.status));
async function run(action) {
	if (await requestAction(props.site, action)) load();
}
onMounted(() => {
	load();
	loadBench();
	// Follow a request to its result; otherwise a slow refresh is enough.
	timer = setInterval(() => {
		if (!document.hidden && rows.value.some((r) => ["Requested", "Running"].includes(r.status))) load();
	}, 4000);
});
onUnmounted(() => clearInterval(timer));
watch(() => props.site, () => (load(), loadBench()));
const KIND = { Succeeded: "ok", Failed: "bad", Expired: "bad", Requested: "unknown", Running: "warn" };
const WORD = { Succeeded: "Done", Failed: "Failed", Expired: "Not run", Requested: "Waiting for the agent", Running: "Running" };
</script>

<template>
	<section class="panel">
		<header><h2>Actions</h2><span class="aside">Run by the agent on the server. Every request is logged.</span></header>
		<div class="body">
			<p style="display: flex; gap: 8px; flex-wrap: wrap">
				<button class="btn" :disabled="busy('Clear Cache')" @click="run('clear_cache')">{{ busy("Clear Cache") ? "Clearing cache…" : "Clear cache" }}</button>
				<button class="btn" :disabled="busy('Restart Web Workers')" @click="run('restart_web')">{{ busy("Restart Web Workers") ? "Restarting…" : "Restart" }}</button>
			</p>
			<p class="note">Clear cache affects this site only. Restart gracefully restarts the web workers, which every site on this server shares.</p>
			<form v-if="bench?.bench_ops" class="form" style="margin-top: 14px; grid-template-columns: 1fr" @submit.prevent="install">
				<label>Install an app
					<span style="display: flex; gap: 8px; flex-wrap: wrap">
						<select v-model="chosen" :disabled="!installable.length || benchBusy || !bench.agent_live" style="flex: 1 1 200px">
							<option value="">{{ installable.length ? "Choose an app" : "Every app on the bench is installed" }}</option>
							<option v-for="a in installable" :key="a" :value="a">{{ a }}</option>
						</select>
						<button type="submit" class="btn" :disabled="!chosen || benchBusy || !bench.agent_live">Install</button>
					</span>
					<span class="help">{{ benchBusy ? "Another site or app request is running on this server; wait for it to finish." : "Apps that are on this bench. To add one from GitHub, use Sites and apps." }} <RouterLink to="/bench">Sites and apps</RouterLink></span>
				</label>
			</form>
		</div>
		<div v-if="rows.length" class="body flush scroll">
			<table class="grid">
				<thead><tr><th>Action</th><th>Result</th><th>Asked by</th><th class="num">When</th><th class="num">Took</th></tr></thead>
				<tbody>
					<tr v-for="r in rows" :key="r.name">
						<td class="strong">{{ LABEL[r.action] || r.action }}<template v-if="r.action === 'Install App'"> {{ r.target }}</template></td>
						<td class="wrap"><Pill :kind="KIND[r.status]">{{ WORD[r.status] }}</Pill><span v-if="r.detail" class="note" style="margin: 0 0 0 8px">{{ r.detail }}</span></td>
						<td>{{ r.requested_by }}</td>
						<td class="num">{{ ago(r.age) }}</td>
						<td class="num">{{ r.took == null ? "–" : duration(r.took) }}</td>
					</tr>
				</tbody>
			</table>
		</div>
	</section>
</template>
