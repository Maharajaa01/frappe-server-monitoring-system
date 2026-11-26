<script setup>
// Create sites, get apps from GitHub, follow what the agent is doing. Nothing here runs on
// the web server: each request is handed to the agent, which runs one at a time.
import { computed, onUnmounted, reactive, ref, watch } from "vue";
import { call } from "../api";
import { useLive } from "../live";
import { store, toast } from "../store";
import { ago, duration } from "../format";
import Pill from "../components/Pill.vue";
import PageState from "../components/PageState.vue";
import NoServer from "../components/NoServer.vue";

const { data, error, loading, reload } = useLive(() => call("bench.get_bench", { server: store.server }), { deps: () => [store.server] });
const b = computed(() => data.value);
const KIND = { Succeeded: "ok", Failed: "bad", Expired: "bad", Requested: "unknown", Running: "warn" };
const WORD = { Succeeded: "Done", Failed: "Failed", Expired: "Stopped", Requested: "Waiting for the agent", Running: "Running" };
const TITLE = { new_site: "New site", get_app: "Get app", install_app: "Install app" };
const active = (r) => ["Requested", "Running"].includes(r.status);
const inProgress = computed(() => b.value?.operations?.find(active));
const extraApps = computed(() => (b.value?.apps || []).filter((a) => a.name !== "frappe"));

// ----- the operation being looked at: the running one, or one picked from the list -----
const picked = ref(null);
const op = ref(null);
let timer;
async function loadOp() {
	const name = picked.value || inProgress.value?.name;
	if (!name) return (op.value = null);
	try {
		const fresh = await call("bench.get_operation", { name });
		const wasActive = op.value && op.value.name === fresh.name && active(op.value);
		op.value = fresh;
		if (wasActive && !active(fresh)) {
			toast(fresh.status === "Succeeded" ? `${TITLE[fresh.kind]} finished.` : `${TITLE[fresh.kind]} did not finish: ${fresh.detail || fresh.status}`);
			reload();
		}
	} catch {}
}
watch(() => [picked.value, inProgress.value?.name], loadOp, { immediate: true });
timer = setInterval(() => !document.hidden && op.value && active(op.value) && loadOp(), 3000);
onUnmounted(() => clearInterval(timer));
const logEl = ref(null);
watch(() => op.value?.log, () => requestAnimationFrame(() => logEl.value && (logEl.value.scrollTop = logEl.value.scrollHeight)));
function pick(row) {
	picked.value = row.name;
	requestAnimationFrame(() => document.getElementById("operation")?.scrollIntoView({ behavior: "smooth", block: "start" }));
}

// ----- new site -----
const site = reactive({ name: "", password: "", confirm: "", apps: [] });
const siteError = ref("");
async function createSite() {
	siteError.value = "";
	if (site.password !== site.confirm) return (siteError.value = "The two passwords are not the same.");
	const appsText = site.apps.length ? `\n\nApps: frappe, ${site.apps.join(", ")}` : "\n\nOnly frappe will be installed.";
	if (!confirm(`Create ${site.name}?${appsText}\n\nIt takes a few minutes. Other sites keep running, but the server is busier while it runs.`)) return;
	try {
		const r = await call("bench.request_new_site", { server: b.value.server, site_name: site.name, admin_password: site.password, apps: JSON.stringify(site.apps) }, true);
		Object.assign(site, { name: "", password: "", confirm: "", apps: [] });
		picked.value = r.name;
		toast("Site creation requested. The agent starts it within about 20 seconds.");
		reload();
	} catch (e) {
		siteError.value = e.message;
	}
}

// ----- get app -----
const repo = reactive({ url: "", branch: "" });
const repoError = ref("");
async function getApp() {
	repoError.value = "";
	if (!confirm(`Get ${repo.url} (${repo.branch}) and add it to this bench?\n\nIts Python packages go into the environment every site shares. If it would change a package the sites already use, the agent refuses it.\n\nThe app is not installed on any site yet.`)) return;
	try {
		const r = await call("bench.request_get_app", { server: b.value.server, repo: repo.url, branch: repo.branch }, true);
		Object.assign(repo, { url: "", branch: "" });
		picked.value = r.name;
		toast("Requested. The agent starts within about 20 seconds.");
		reload();
	} catch (e) {
		repoError.value = e.message;
	}
}

// After an app is added, the web workers need a reload before any site can use it.
async function restart() {
	if (!confirm("Restart the web workers?\n\nEvery site on this server shares them. It is a graceful restart: requests in progress finish first, and pages may be slow for a few seconds.")) return;
	try {
		await call("actions.request_action", { action: "restart_web", server: b.value.server }, true);
		toast("Restart requested. The agent runs it within about 20 seconds.");
		reload();
	} catch (e) {
		toast(e.message || "Not requested.");
	}
}

const goLive = computed(() => (op.value?.kind === "new_site" && op.value.status === "Succeeded" ? op.value : null));
const goLiveCommands = computed(() =>
	goLive.value
		? `cd ~/dreamtech-bench
cp config/nginx.conf config/nginx.conf.bak-$(date +%F)
sudo -H bench setup lets-encrypt ${goLive.value.target}`
		: ""
);
const configSnippet = `"allow_actions": true,
"allow_bench_changes": true,
"db_root_password": "<MariaDB root password>",
"github_owners": ["your-github-org", "frappe"]`;
</script>

<template>
	<div class="head">
		<div>
			<h1>Sites and apps</h1>
			<p class="sub" v-if="b?.server">On {{ b.server }}. The agent on the server does the work, one request at a time.</p>
		</div>
		<div class="tools"><button class="btn" @click="reload(false)">Refresh</button></div>
	</div>
	<PageState :loading="loading" :error="error" :has-data="!!data" @retry="reload(true)" />
	<NoServer v-if="b && !b.server" />
	<template v-else-if="b">
		<div v-if="!b.agent_live" class="notice">
			<strong>The agent is not collecting requests.</strong>
			{{ b.info_age == null ? "It has never reported what it can do. It needs the current agent version with actions allowed in its config." : `It last reported ${ago(b.info_age)}.` }}
		</div>
		<section v-else-if="!b.bench_ops" class="panel">
			<header><h2>Switched off on this server</h2></header>
			<div class="body">
				<p>Creating sites and adding apps changes the server, so the agent only does it when its own config file allows it. The website cannot switch this on. On the server, add these keys to <code>~/.config/server-monitor/agent.json</code>, then restart the agent:</p>
				<pre class="cmd">{{ configSnippet }}</pre>
				<p class="note">The password stays in that file (readable only by its owner) and is never sent to this website. <code>github_owners</code> lists the GitHub users and organisations whose repositories may be fetched. Leave out <code>db_root_password</code> to allow apps but not new sites.</p>
			</div>
		</section>

		<section v-if="op" id="operation" class="panel">
			<header>
				<h2>{{ TITLE[op.kind] }}: {{ op.target }}<template v-if="op.branch"> ({{ op.branch }})</template></h2>
				<Pill :kind="KIND[op.status]">{{ WORD[op.status] }}</Pill>
			</header>
			<div class="body">
				<p class="note" style="margin-top: 0">
					Asked by {{ op.requested_by }} {{ ago(op.age) }}<template v-if="op.took != null">, took {{ duration(op.took) }}</template><template v-if="op.site && op.kind === 'install_app'">, on {{ op.site }}</template>.
					<template v-if="op.detail"> {{ op.detail }}.</template>
					<template v-if="op.status === 'Running' && op.progress_age != null && op.progress_age > 60"> No new output for {{ duration(op.progress_age) }}; some steps (dependency resolution, asset builds) are quiet for a while.</template>
				</p>
				<pre v-if="op.log" ref="logEl" class="log" aria-live="polite">{{ op.log }}</pre>
				<p v-else class="note">{{ op.status === "Requested" ? "Waiting for the agent to pick it up." : "No output yet." }}</p>
				<p v-if="picked && !active(op)" style="margin-top: 10px"><button class="btn" @click="picked = null">Close</button></p>
			</div>
		</section>

		<section v-if="goLive" class="panel">
			<header><h2>Put {{ goLive.target }} online</h2></header>
			<div class="body">
				<p>The site exists on the server. Reaching it by its name needs two things the agent cannot do without administrator rights:</p>
				<ol style="margin: 8px 0 0 18px; display: grid; gap: 8px">
					<li>At your DNS provider, add an <strong>A record</strong> for <code>{{ goLive.target }}</code> pointing to <code>{{ goLive.ip_address || "this server's IP address" }}</code>. Wait until it resolves.</li>
					<li>
						Over SSH, as the bench user, issue the certificate. This also rewrites the nginx config and reloads nginx:
						<pre class="cmd">{{ goLiveCommands }}</pre>
					</li>
				</ol>
				<p class="note"><strong>bench rebuilds <code>config/nginx.conf</code> from the site folders.</strong> A server block added to it by hand, for a host name with no site folder, is dropped; the copy made by the second line keeps it.</p>
			</div>
		</section>

		<div v-if="b.restart_needed" class="notice warn">
			<strong>{{ b.restart_needed }} is on the bench but the web workers have not loaded it yet.</strong>
			<template v-if="b.restart_pending"> A restart has been requested.</template>
			<template v-else> Restart them before installing it on a site.<button class="btn" style="margin-left: 8px" @click="restart">Restart web workers</button></template>
		</div>

		<div v-if="b.bench_ops" class="cols">
			<section class="panel">
				<header><h2>New site</h2></header>
				<form class="body" @submit.prevent="createSite">
					<p v-if="!b.site_creation" class="note" style="margin-top: 0">Needs <code>db_root_password</code> in the agent's config file on this server.</p>
					<fieldset :disabled="!b.site_creation || !!inProgress" style="border: 0; padding: 0; margin: 0; min-width: 0">
						<div class="form">
							<label>Site name<input v-model.trim="site.name" type="text" required maxlength="190" placeholder="erp.example.com" autocapitalize="off" spellcheck="false" /><span class="help">The full host name people will use.</span></label>
							<label>Administrator password<input v-model="site.password" type="password" required minlength="8" maxlength="128" autocomplete="new-password" /><span class="help">For the site's Administrator user. Not kept here after the agent collects it.</span></label>
							<label>Repeat the password<input v-model="site.confirm" type="password" required minlength="8" maxlength="128" autocomplete="new-password" /></label>
						</div>
						<p style="margin: 14px 0 6px; font-size: 13px; font-weight: 500">Apps to install</p>
						<div class="applist">
							<label class="check"><input type="checkbox" checked disabled /> frappe</label>
							<label v-for="a in extraApps" :key="a.name" class="check"><input v-model="site.apps" type="checkbox" :value="a.name" /> {{ a.name }}</label>
						</div>
						<p class="note">An app's own requirements (erpnext for hrms, for example) are installed first automatically.</p>
						<p v-if="siteError" style="color: var(--bad); margin-top: 10px">{{ siteError }}</p>
						<p style="margin-top: 12px"><button type="submit" class="btn primary">Create site</button></p>
					</fieldset>
				</form>
			</section>

			<section class="panel">
				<header><h2>Get app from GitHub</h2></header>
				<form class="body" @submit.prevent="getApp">
					<fieldset :disabled="!!inProgress" style="border: 0; padding: 0; margin: 0; min-width: 0">
						<div class="form">
							<label>Repository<input v-model.trim="repo.url" type="text" required maxlength="200" placeholder="https://github.com/owner/repo" autocapitalize="off" spellcheck="false" /><span class="help">For a private repository use git@github.com:owner/repo.git; this server's SSH key must have access.</span></label>
							<label>Branch<input v-model.trim="repo.branch" type="text" required maxlength="100" placeholder="version-15" autocapitalize="off" spellcheck="false" /><span class="help">Use the branch that matches this bench's Frappe version.</span></label>
						</div>
						<p class="note">Allowed owners on this server: {{ b.github_owners.length ? b.github_owners.join(", ") : "none (set github_owners in the agent's config)" }}. Before installing, the agent checks that it is a Frappe app, that the apps it needs are here, and that it would not change any Python package the sites already use.</p>
						<p v-if="repoError" style="color: var(--bad); margin-top: 10px">{{ repoError }}</p>
						<p style="margin-top: 12px"><button type="submit" class="btn primary" :disabled="!b.github_owners.length">Get app</button></p>
					</fieldset>
				</form>
			</section>
		</div>
		<p v-if="b.bench_ops && inProgress" class="note" style="margin: -6px 0 16px">A request is in progress. New ones can be made when it finishes.</p>

		<div class="cols">
			<section class="panel">
				<header><h2>Apps on this bench</h2><span class="aside">{{ b.apps.length }}</span></header>
				<div class="body flush scroll">
					<table class="grid">
						<thead><tr><th>App</th><th>Branch</th><th class="num">Version</th><th class="num">Sites</th></tr></thead>
						<tbody>
							<tr v-for="a in b.apps" :key="a.name"><td class="strong">{{ a.name }}</td><td>{{ a.branch || "–" }}</td><td class="num">{{ a.version || "–" }}</td><td class="num">{{ b.sites.filter((s) => s.apps.includes(a.name)).length }}</td></tr>
							<tr v-if="!b.apps.length"><td colspan="4" class="state">Not reported yet.</td></tr>
						</tbody>
					</table>
				</div>
				<div class="body"><p class="note" style="margin-top: 0">To install an app on an existing site, open the site and use Install an app.</p></div>
			</section>
			<section class="panel">
				<header><h2>Recent requests</h2></header>
				<div class="body flush scroll">
					<table class="grid">
						<thead><tr><th>Request</th><th>Result</th><th class="num">When</th><th class="num">Took</th></tr></thead>
						<tbody>
							<tr v-for="r in b.operations" :key="r.name" class="link" tabindex="0" @click="pick(r)" @keydown.enter="pick(r)">
								<td class="wrap"><span class="strong">{{ TITLE[r.kind] }}</span> {{ r.target }}<template v-if="r.kind === 'install_app'"> on {{ r.site }}</template><br /><span class="note" style="margin: 0">{{ r.requested_by }}</span></td>
								<td class="wrap"><Pill :kind="KIND[r.status]">{{ WORD[r.status] }}</Pill></td>
								<td class="num">{{ ago(r.age) }}</td>
								<td class="num">{{ r.took == null ? "–" : duration(r.took) }}</td>
							</tr>
							<tr v-if="!b.operations.length"><td colspan="4" class="state">Nothing requested yet.</td></tr>
						</tbody>
					</table>
				</div>
			</section>
		</div>
	</template>
</template>
