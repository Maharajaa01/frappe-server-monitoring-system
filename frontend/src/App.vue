<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { NAV } from "./router";
import { store, toggleTheme } from "./store";
import { call } from "./api";

const route = useRoute();
const sheet = ref(false);
watch(() => route.fullPath, () => (sheet.value = false));

// Status rail: re-read on the dashboard interval, and never shown as current when it is not.
async function loadStatus() {
	try {
		store.status = await call("summary.get_status", { server: store.server });
		store.statusAt = Date.now();
	} catch {
		/* the rail shows its own stale state below */
	}
}
let timer;
onMounted(() => {
	loadStatus();
	timer = setInterval(() => {
		const every = store.status?.settings?.dashboard_refresh_seconds ?? 30;
		if (!document.hidden && every && Date.now() - store.statusAt >= every * 1000) loadStatus();
	}, 3000);
});
onUnmounted(() => clearInterval(timer));
watch(() => store.server, loadStatus);

const stale = computed(() => store.offline || (store.statusAt && Date.now() - store.statusAt > 120000));
const lamps = computed(() => (store.status?.items || []).map((item) => (stale.value ? { ...item, state: "unknown" } : item)));
const alertCount = computed(() => {
	const a = store.status?.alerts;
	return a ? { n: a.critical + a.warning + a.information, warn: !a.critical } : { n: 0 };
});
const tabs = NAV.filter((n) => n.tab);
const LOGO = "/assets/server_monitoring/images/logo.svg"; // served by nginx, not bundled
</script>

<template>
	<div class="shell">
		<aside class="rail">
			<RouterLink to="/" class="brand"><img :src="LOGO" alt="" />Server Monitor</RouterLink>
			<nav aria-label="Sections">
				<template v-for="n in NAV" :key="n.path || n.group">
					<div v-if="n.group" class="group">{{ n.group }}</div>
					<RouterLink v-else :to="n.path" class="item" :class="{ 'router-link-active': n.path === '/sites' && route.path === '/site' }" :exact-active-class="n.path === '/' ? 'router-link-active' : ''" :active-class="n.path === '/' ? '' : 'router-link-active'">
						{{ n.label }}
						<span v-if="n.path === '/alerts' && alertCount.n" class="count" :class="{ warn: alertCount.warn }">{{ alertCount.n }}</span>
					</RouterLink>
				</template>
			</nav>
			<div class="foot">
				<button @click="toggleTheme">{{ store.theme === "dark" ? "Use light theme" : "Use dark theme" }}</button>
				<a href="/app" style="color: inherit">Back to the desk</a>
				<span v-if="store.boot">{{ store.boot.user }}</span>
			</div>
		</aside>

		<div class="main">
			<div class="topbar"><img :src="LOGO" alt="" />Server Monitor<span class="where">{{ store.status?.server?.server_name }}</span></div>
			<div v-if="lamps.length" class="status-rail" aria-label="Health at a glance">
				<RouterLink v-for="lamp in lamps" :key="lamp.key" :to="lamp.route" class="lamp" :class="lamp.state">
					<i class="glyph"></i><span class="name">{{ lamp.label }}</span><span class="text">{{ stale ? "Not current" : lamp.text }}</span>
				</RouterLink>
			</div>
			<main class="page">
				<div v-if="store.offline" class="notice">
					<strong>You are offline.</strong> Nothing on this screen is live. {{ store.boot ? "Pages reload by themselves when the connection returns." : "Reconnect and reopen the app to sign in again." }}
				</div>
				<RouterView />
			</main>
		</div>

		<nav class="tabs" aria-label="Main sections">
			<RouterLink v-for="t in tabs" :key="t.path" :to="t.path" :exact-active-class="t.path === '/' ? 'router-link-active' : ''" :active-class="t.path === '/' ? '' : 'router-link-active'">
				<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="t.icon" /></svg>
				{{ t.label }}
				<span v-if="t.path === '/alerts' && alertCount.n" class="count">{{ alertCount.n }}</span>
			</RouterLink>
			<button :class="{ on: sheet }" @click="sheet = !sheet" :aria-expanded="sheet">
				<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16" /></svg>
				More
			</button>
		</nav>
		<div v-if="sheet" class="sheet" @click.self="sheet = false">
			<div class="card">
				<RouterLink v-for="n in NAV.filter((n) => n.path)" :key="n.path" :to="n.path" :exact-active-class="'router-link-active'" active-class="">{{ n.label }}</RouterLink>
				<button @click="toggleTheme">{{ store.theme === "dark" ? "Light theme" : "Dark theme" }}</button>
				<a href="/app">Back to the desk</a>
			</div>
		</div>

		<div v-if="store.updateReady" class="toast" role="status">A new version is ready.<button @click="store.applyUpdate?.()">Reload</button></div>
		<div v-else-if="store.toast" class="toast" role="status">{{ store.toast }}</div>
	</div>
</template>
