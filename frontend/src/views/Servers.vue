<script setup>
import { useRouter } from "vue-router";
import { call } from "../api";
import { useLive } from "../live";
import { reactive, ref } from "vue";
import { store, toast } from "../store";
import { duration, ago } from "../format";
import Pill from "../components/Pill.vue";
import PageState from "../components/PageState.vue";
import NoServer from "../components/NoServer.vue";

const router = useRouter();
const { data, error, loading, reload } = useLive(() => call("dashboard.get_servers"));
const kind = { Online: "ok", Offline: "bad", "Never Connected": "unknown" };
// Add or edit, in place. Hardware details are filled in by the agent, not typed here.
const editing = ref(null); // null | "new" | server name
const draft = reactive({ server_name: "", description: "", enabled: true });
const formError = ref("");
function startNew() {
	Object.assign(draft, { server_name: "", description: "", enabled: true });
	formError.value = "";
	editing.value = "new";
}
function startEdit(server) {
	Object.assign(draft, { server_name: server.server_name, description: server.description || "", enabled: !!server.enabled });
	formError.value = "";
	editing.value = server.name;
}
async function save() {
	formError.value = "";
	try {
		const result = await call("admin.save_server", { name: editing.value === "new" ? undefined : editing.value, server_name: draft.server_name, description: draft.description, enabled: draft.enabled ? 1 : 0 }, true);
		toast(result.created ? "Server added. Create its agent secret in Settings." : "Server saved");
		editing.value = null;
		reload();
	} catch (e) {
		formError.value = editing.value === "new" ? "The server was not added. Use a name that is not taken, made of letters, digits, spaces, dots, dashes or underscores." : "The server was not saved.";
	}
}
function open(server) {
	store.server = server.name;
	router.push("/");
}
</script>

<template>
	<div class="head">
		<div><h1>Servers</h1><p v-if="data" class="sub">{{ data.length }} registered. One agent runs on each.</p></div>
		<div class="tools"><button class="btn primary" @click="startNew">Add a server</button><button class="btn" @click="reload(false)">Refresh</button></div>
	</div>
	<PageState :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<template v-if="data">
		<section v-if="editing" class="panel">
			<header><h2>{{ editing === "new" ? "Add a server" : "Edit " + draft.server_name }}</h2></header>
			<form class="body" @submit.prevent="save">
				<div class="form">
					<label v-if="editing === 'new'">Name<input v-model="draft.server_name" type="text" required maxlength="100" placeholder="for example vps-2" /><span class="help">Usually the host name. It cannot be changed later.</span></label>
					<label style="grid-column: 1 / -1">Description<textarea v-model="draft.description" rows="2" maxlength="500"></textarea></label>
					<label v-if="editing !== 'new'" class="inline"><input v-model="draft.enabled" type="checkbox" /> Monitor this server</label>
				</div>
				<p v-if="formError" style="color: var(--bad); margin-top: 10px">{{ formError }}</p>
				<p v-if="editing === 'new'" class="note">Adding a server also creates its agent record. Next, create the agent's secret in Settings and install the agent on that machine.</p>
				<p style="margin-top: 12px; display: flex; gap: 8px"><button type="submit" class="btn primary">{{ editing === "new" ? "Add server" : "Save" }}</button><button type="button" class="btn" @click="editing = null">Cancel</button></p>
			</form>
		</section>
		<NoServer v-if="!data.length && !editing" />
		<div class="cols">
			<section v-for="s in data" :key="s.name" class="panel">
				<header><h2 style="font-size: 16px">{{ s.server_name }}</h2><Pill :kind="kind[s.live_status]">{{ s.live_status }}</Pill></header>
				<div class="body">
					<dl class="kv">
						<dt>Hostname</dt><dd>{{ s.hostname || "–" }}</dd>
						<dt>IP address</dt><dd>{{ s.ip_address || "–" }}</dd>
						<dt>Operating system</dt><dd>{{ [s.operating_system, s.os_version].filter(Boolean).join(" ") || "–" }}</dd>
						<dt>Kernel</dt><dd>{{ s.kernel || "–" }}</dd>
						<dt>CPU</dt><dd>{{ s.cpu_model ? `${s.cpu_model}, ${s.cpu_cores} cores` : "–" }}</dd>
						<dt>RAM</dt><dd>{{ s.total_ram_gb ? s.total_ram_gb.toFixed(1) + " GiB" : "–" }}</dd>
						<dt>Disk</dt><dd>{{ s.total_disk_gb ? s.total_disk_gb.toFixed(0) + " GiB" : "–" }}</dd>
						<dt>Uptime</dt><dd>{{ s.uptime_seconds ? duration(s.uptime_seconds + (s.sample_age || 0)) : "–" }}</dd>
						<dt v-if="s.description">Description</dt><dd v-if="s.description">{{ s.description }}</dd>
						<dt v-if="!s.enabled">Monitoring</dt><dd v-if="!s.enabled">Switched off; reports are discarded</dd>
						<dt>Agent</dt><dd>{{ s.agent_version ? "version " + s.agent_version : "–" }}, last heard {{ ago(s.heartbeat_age) }}</dd>
					</dl>
					<p style="margin-top: 14px; display: flex; gap: 8px; flex-wrap: wrap">
						<button class="btn primary" @click="open(s)">View this server</button>
						<button class="btn" @click="startEdit(s)">Edit</button>
					</p>
				</div>
			</section>
		</div>
	</template>
</template>
