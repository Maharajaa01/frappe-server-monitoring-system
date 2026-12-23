<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { call } from "../api";
import { store, toggleTheme, toast } from "../store";
import { ago } from "../format";
import Pill from "../components/Pill.vue";

const form = ref(null); // { sections, modified, modified_by }
const values = reactive({});
const original = ref("{}");
const agents = ref([]);
const error = ref("");
const saveError = ref("");
const saving = ref(false);
const issued = ref(null); // a freshly generated secret, shown once

async function load() {
	error.value = "";
	try {
		const [f, a] = await Promise.all([call("admin.get_settings_form"), call("admin.get_agents")]);
		form.value = f;
		for (const section of f.sections) for (const field of section.fields) values[field.name] = field.type === "Check" ? !!field.value : field.value;
		original.value = JSON.stringify(values);
		agents.value = a;
	} catch (e) {
		error.value = e.message === "network unreachable" || e.message === "no session" ? "You are offline. Settings need a connection." : e.message;
	}
}
onMounted(load);
const dirty = computed(() => JSON.stringify(values) !== original.value);
async function save() {
	saving.value = true;
	saveError.value = "";
	try {
		const payload = Object.fromEntries(Object.entries(values).map(([k, v]) => [k, typeof v === "boolean" ? (v ? 1 : 0) : v]));
		const result = await call("admin.save_settings", { values: payload }, true);
		if (store.status) store.status.settings = result.settings;
		toast("Settings saved");
		await load();
	} catch (e) {
		// The server's validation message is the useful part; fetch it rather than show a status code.
		saveError.value = "The settings were not saved. Check the values: intervals have minimums and the critical disk threshold must be above the warning one.";
	} finally {
		saving.value = false;
	}
}
function discard() {
	Object.assign(values, JSON.parse(original.value));
	saveError.value = "";
}
const KIND = { Online: "ok", Offline: "bad", Disabled: "unknown", "Never connected": "unknown" };
async function toggleAgent(agent, event) {
	try {
		await call("admin.set_agent_enabled", { name: agent.name, enabled: event.target.checked ? 1 : 0 }, true);
		toast(event.target.checked ? "Agent enabled" : "Agent disabled. Its reports are now refused.");
	} catch {
		toast("The change could not be saved.");
	}
	agents.value = await call("admin.get_agents");
}
async function newSecret(agent) {
	const warning = agent.has_secret
		? `Replace the secret of the agent on ${agent.server}?\n\nThe running agent stops being accepted until its config file has the new secret.`
		: `Create a secret for the agent on ${agent.server}?`;
	if (!confirm(warning)) return;
	try {
		issued.value = { ...(await call("admin.generate_agent_secret", { name: agent.name }, true)), server: agent.server };
		agents.value = await call("admin.get_agents");
	} catch {
		toast("The secret could not be generated.");
	}
}
const configText = computed(() => (issued.value ? JSON.stringify({ url: issued.value.url, agent_id: issued.value.agent_id, secret: issued.value.secret, sample_interval: 60 }, null, 1) : ""));
async function copy() {
	try {
		await navigator.clipboard.writeText(configText.value);
		toast("Copied");
	} catch {
		toast("Select the text and copy it by hand.");
	}
}
// Claude terminal: only switching it off lives here; it is set up on its own page.
const terminal = ref(null);
const termLogin = ref("");
const termError = ref("");
async function loadTerminal() {
	try {
		terminal.value = await call("terminal.get_status");
	} catch {
		terminal.value = null;
	}
}
onMounted(loadTerminal);
async function disableTerminal() {
	termError.value = "";
	if (!confirm("Turn off the Claude terminal?\n\nThe terminal password is removed and every open terminal stops. Set a new password on the Claude terminal page to turn it on again.")) return;
	try {
		await call("terminal.disable", { login_password: termLogin.value }, true);
		termLogin.value = "";
		toast("Claude terminal turned off.");
		loadTerminal();
	} catch (e) {
		termError.value = e.message;
	}
}

const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
const installed = ref(false);
async function install() {
	store.installPrompt.prompt();
	if ((await store.installPrompt.userChoice).outcome === "accepted") installed.value = true;
	store.installPrompt = null;
}
</script>

<template>
	<div class="head">
		<div>
			<h1>Settings</h1>
			<p v-if="form" class="sub">Last changed {{ form.modified ? String(form.modified).slice(0, 16) : "never" }}{{ form.modified_by ? " by " + form.modified_by : "" }}. Every change is kept in the version history.</p>
		</div>
	</div>
	<div v-if="error" class="notice">{{ error }} <button class="btn" style="margin-left: 8px" @click="load">Try again</button></div>
	<div v-if="!form && !error" class="skeleton tall"></div>

	<form v-if="form" @submit.prevent="save">
		<section v-for="section in form.sections" :key="section.title" class="panel">
			<header><h2>{{ section.title }}</h2></header>
			<div class="body form">
				<template v-for="field in section.fields" :key="field.name">
					<label v-if="field.type === 'Check'" class="inline"><input v-model="values[field.name]" type="checkbox" /> {{ field.label }}</label>
					<label v-else :style="field.type === 'Small Text' ? 'grid-column: 1 / -1' : ''">
						{{ field.label }}
						<textarea v-if="field.type === 'Small Text'" v-model="values[field.name]" rows="2"></textarea>
						<input v-else v-model.number="values[field.name]" type="number" min="0" :step="field.type === 'Float' ? '0.1' : '1'" inputmode="decimal" />
						<span v-if="field.help" class="help">{{ field.help }}</span>
					</label>
				</template>
			</div>
		</section>
		<div v-if="dirty || saveError" class="savebar">
			<span v-if="saveError" style="color: var(--bad); flex: 1 1 260px">{{ saveError }}</span>
			<span v-else style="flex: 1 1 200px">You have unsaved changes.</span>
			<button type="button" class="btn" @click="discard">Discard</button>
			<button type="submit" class="btn primary" :disabled="saving || !dirty">{{ saving ? "Saving…" : "Save settings" }}</button>
		</div>
	</form>

	<section v-if="form" class="panel">
		<header><h2>Agents</h2><span class="aside">One per server. Add a server on the Servers page to get an agent.</span></header>
		<div class="body flush scroll">
			<table class="grid">
				<thead><tr><th>Server</th><th>State</th><th>Agent ID</th><th>Version</th><th class="num">Last heard</th><th class="num">Buffered</th><th>Accept reports</th><th></th></tr></thead>
				<tbody>
					<tr v-for="a in agents" :key="a.name">
						<td class="strong">{{ a.server }}</td>
						<td><Pill :kind="KIND[a.state]">{{ a.state }}</Pill></td>
						<td>{{ a.name }}</td>
						<td>{{ a.agent_version || "–" }}</td>
						<td class="num">{{ ago(a.heartbeat_age) }}</td>
						<td class="num">{{ a.spool_backlog || 0 }}</td>
						<td><label class="check"><input type="checkbox" :checked="!!a.enabled" :aria-label="'Accept reports from ' + a.server" @change="toggleAgent(a, $event)" /> {{ a.enabled ? "Yes" : "No" }}</label></td>
						<td style="text-align: right"><button class="btn" @click="newSecret(a)">{{ a.has_secret ? "Replace secret" : "Create secret" }}</button></td>
					</tr>
					<tr v-if="!agents.length"><td colspan="8" class="state">No agents yet.</td></tr>
				</tbody>
			</table>
		</div>
		<div v-if="issued" class="body">
			<div class="notice info" style="margin: 0">
				<strong>New secret for {{ issued.server }}. Copy it now: it is not shown again.</strong>
				<p style="margin: 6px 0">Save this as <code>~/.config/server-monitor/agent.json</code> on that server, readable only by the agent's user (<code>chmod 600</code>), then restart the agent.</p>
				<pre class="secret">{{ configText }}</pre>
				<p style="margin-top: 8px; display: flex; gap: 8px"><button class="btn primary" @click="copy">Copy</button><button class="btn" @click="issued = null">I have saved it</button></p>
			</div>
		</div>
	</section>

	<section v-if="terminal" class="panel">
		<header><h2>Claude terminal</h2><span class="aside">{{ terminal.password_set ? "On" : "Off" }}</span></header>
		<div class="body">
			<template v-if="terminal.password_set">
				<p>The terminal is on and protected by its own password. Turning it off removes that password and stops every open terminal.</p>
				<form class="form" style="margin-top: 12px" @submit.prevent="disableTerminal">
					<label>Your login password<input v-model="termLogin" type="password" required autocomplete="current-password" /><span class="help">The password you sign in to this site with.</span></label>
				</form>
				<p v-if="termError" style="color: var(--bad); margin-top: 10px">{{ termError }}</p>
				<p style="margin-top: 12px"><button class="btn" style="color: var(--bad)" :disabled="!termLogin" @click="disableTerminal">Turn off the terminal</button></p>
			</template>
			<p v-else>Off. <RouterLink to="/terminal">Set a terminal password</RouterLink> to use Claude Code from this app.</p>
			<p class="note">Every unlock, failed password, opened and closed terminal is written to <code>logs/server_monitoring.terminal.log</code> on the server.</p>
		</div>
	</section>

	<section class="panel">
		<header><h2>This app</h2></header>
		<div class="body">
			<dl class="kv">
				<dt>Signed in as</dt><dd>{{ store.boot?.user || "–" }}</dd>
				<dt>Theme</dt><dd>{{ store.theme === "dark" ? "Dark" : "Light" }}</dd>
				<dt>Installed</dt><dd>{{ standalone || installed ? "Yes, running as an app" : "No, running in the browser" }}</dd>
			</dl>
			<p style="margin-top: 14px; display: flex; gap: 8px; flex-wrap: wrap">
				<button class="btn" @click="toggleTheme">{{ store.theme === "dark" ? "Use light theme" : "Use dark theme" }}</button>
				<button v-if="store.installPrompt" class="btn primary" @click="install">Install app</button>
			</p>
			<p v-if="!standalone && !store.installPrompt && !installed" class="note">To install on iPhone or iPad, open the Share menu and choose Add to Home Screen. In Chrome or Edge, use Install in the address bar or menu.</p>
			<p class="note">Offline, the app opens and shows the last overview it received, with its time. No other monitoring data is kept on this device.</p>
		</div>
	</section>
</template>
