<script setup>
// Claude Code in an app's folder on this server, from the phone. The terminal itself runs
// on the server (it keeps going while the phone is locked); this page shows it and types
// into it. A separate terminal password guards it; the server asks again after a quiet spell.
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { call } from "../api";
import { toast } from "../store";
import { ago } from "../format";

const route = useRoute();
const router = useRouter();
const app = computed(() => String(route.query.app || ""));
const site = computed(() => String(route.query.site || ""));
const sessionId = computed(() => String(route.query.session || ""));

const status = ref(null);
const loadError = ref("");
async function loadStatus() {
	loadError.value = "";
	try {
		status.value = await call("terminal.get_status");
	} catch (e) {
		loadError.value = e.message;
	}
}
onMounted(loadStatus);

// ----- set up, unlock -----
const setup = reactive({ login: "", password: "", confirm: "", error: "", busy: false });
async function savePassword() {
	setup.error = "";
	if (setup.password !== setup.confirm) return (setup.error = "The two passwords are not the same.");
	setup.busy = true;
	try {
		await call("terminal.set_password", { login_password: setup.login, new_password: setup.password }, true);
		Object.assign(setup, { login: "", password: "", confirm: "" });
		toast("Terminal password saved.");
		await loadStatus();
	} catch (e) {
		setup.error = e.message;
	} finally {
		setup.busy = false;
	}
}
const unlockForm = reactive({ password: "", error: "", busy: false });
const locked = ref(false); // the server locked an open terminal after a quiet spell
async function unlock() {
	unlockForm.error = "";
	unlockForm.busy = true;
	try {
		await call("terminal.unlock", { password: unlockForm.password }, true);
		unlockForm.password = "";
		locked.value = false;
		await loadStatus();
		if (term) resume();
	} catch (e) {
		unlockForm.error = e.message;
	} finally {
		unlockForm.busy = false;
	}
}
async function lockNow() {
	stopLoop();
	await call("terminal.lock", {}, true).catch(() => {});
	await loadStatus();
	locked.value = true;
}

// ----- open a terminal -----
const opening = ref(false);
const openError = ref("");
async function open(mode) {
	opening.value = true;
	openError.value = "";
	try {
		const size = guessSize();
		const r = await call("terminal.open_terminal", { app: app.value, mode, ...size }, true);
		router.replace({ query: { app: app.value, site: site.value || undefined, session: r.session } });
	} catch (e) {
		if (e.status === 423) await loadStatus();
		openError.value = e.message;
	} finally {
		opening.value = false;
	}
}
function pickApp(name) {
	router.push({ query: { app: name } });
}
function attach(s) {
	router.push({ query: { app: s.app, session: s.session } });
}

// ----- the terminal -----
const termEl = ref(null);
const ended = ref(null); // { code } once the program has exited
const fontSize = ref(Number(localStorage.getItem("sm:termFont")) || (matchMedia("(max-width: 700px)").matches ? 12 : 14));
const touch = matchMedia("(pointer: coarse)").matches;
const typeDirect = ref(!touch); // on phones, type in the box below; tapping the terminal does not open the keyboard
let term = null, fit = null, offset = 0, loopId = 0, observer = null;

function bytes(b64) {
	const raw = atob(b64 || "");
	const out = new Uint8Array(raw.length);
	for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
	return out;
}
function guessSize() {
	const width = (termEl.value?.clientWidth || Math.min(window.innerWidth, 1100) - 40) - 8;
	const height = (termEl.value?.clientHeight || 420) - 8;
	return { cols: Math.max(20, Math.floor(width / (fontSize.value * 0.6))), rows: Math.max(8, Math.floor(height / (fontSize.value * 1.2))) };
}

// Input goes out in order, one request at a time, with keys typed meanwhile joined up.
let pending = "", sending = false;
function send(data) {
	pending += data;
	if (!sending) flush();
}
async function flush() {
	sending = true;
	while (pending && sessionId.value && !ended.value) {
		const data = pending;
		pending = "";
		try {
			await call("terminal.write", { session: sessionId.value, data }, true);
		} catch (e) {
			if (e.status === 423) {
				locked.value = true;
				stopLoop();
			} else toast(e.message || "Input was not sent.");
			pending = "";
			break;
		}
	}
	sending = false;
}

function stopLoop() {
	loopId++;
}
async function loop() {
	const id = ++loopId;
	let failures = 0;
	while (id === loopId && term) {
		try {
			const r = await call("terminal.read", { session: sessionId.value, offset, wait: 20 }, true);
			if (id !== loopId) return;
			failures = 0;
			if (r.offset > offset && r.base > offset) term.write("\r\n\x1b[33m[earlier output was dropped]\x1b[0m\r\n");
			const data = bytes(r.data);
			if (data.length) term.write(data);
			offset = r.offset;
			if (r.exited) {
				ended.value = { code: r.code };
				return;
			}
		} catch (e) {
			if (id !== loopId) return;
			if (e.status === 423) return void (locked.value = true);
			if (e.status === 404 || /closed/i.test(e.message)) return void (ended.value = { code: null, gone: true });
			failures++;
			await new Promise((ok) => setTimeout(ok, Math.min(30000, 1000 * 2 ** failures)));
		}
	}
}
function resume() {
	if (document.hidden || !term || ended.value || locked.value) return;
	loop();
	sendSize();
}
let sizeTimer;
function sendSize() {
	clearTimeout(sizeTimer);
	sizeTimer = setTimeout(() => {
		if (term && sessionId.value && !ended.value && !locked.value) call("terminal.resize", { session: sessionId.value, cols: term.cols, rows: term.rows }, true).catch(() => {});
	}, 250);
}
function onVisibility() {
	if (document.hidden) stopLoop();
	else resume();
}

let mountId = 0;
async function mountTerminal() {
	disposeTerminal();
	const id = ++mountId;
	ended.value = null;
	offset = 0; // replay what the server kept, so a reopened terminal looks as it did
	await nextTick();
	const [{ Terminal }, { FitAddon }] = await Promise.all([import("@xterm/xterm"), import("@xterm/addon-fit"), import("@xterm/xterm/css/xterm.css")]);
	if (id !== mountId || !termEl.value) return; // a newer mount (or an unmount) came first
	term = new Terminal({
		fontSize: fontSize.value,
		fontFamily: 'ui-monospace, SFMono-Regular, "Cascadia Mono", Menlo, Consolas, monospace',
		cursorBlink: true,
		scrollback: 5000,
		allowProposedApi: false,
		theme: { background: "#0b121b", foreground: "#e4eaf2", cursor: "#e4eaf2", selectionBackground: "#3a4a60" },
	});
	fit = new FitAddon();
	term.loadAddon(fit);
	term.open(termEl.value);
	applyInputMode();
	fit.fit();
	term.onData((d) => send(d));
	term.onResize(sendSize);
	observer = new ResizeObserver(() => fit && fit.fit());
	observer.observe(termEl.value);
	resume();
}
function disposeTerminal() {
	mountId++;
	stopLoop();
	observer?.disconnect();
	observer = null;
	term?.dispose();
	term = fit = null;
}
function applyInputMode() {
	if (term?.textarea) term.textarea.setAttribute("inputmode", typeDirect.value ? "text" : "none");
}
watch(typeDirect, () => {
	applyInputMode();
	if (typeDirect.value) term?.focus();
});
watch(fontSize, (size) => {
	localStorage.setItem("sm:termFont", String(size));
	if (term) {
		term.options.fontSize = size;
		fit.fit();
	}
});

const showTerminal = computed(() => !!(status.value?.unlocked || locked.value) && !!sessionId.value);
// One watcher: opening a terminal changes both at once, and each must not mount its own.
watch([showTerminal, sessionId], ([on]) => (on ? mountTerminal() : disposeTerminal()), { flush: "post" });
onMounted(() => document.addEventListener("visibilitychange", onVisibility));
onUnmounted(() => {
	document.removeEventListener("visibilitychange", onVisibility);
	disposeTerminal();
});

// ----- keys and the compose box -----
const KEYS = [
	{ label: "Esc", seq: "\x1b", title: "Escape: stop Claude, close a menu" },
	{ label: "Tab", seq: "\t" },
	{ label: "⇧Tab", seq: "\x1b[Z", title: "Shift+Tab: switch the permission mode" },
	{ label: "↑", seq: "\x1b[A", title: "Up" },
	{ label: "↓", seq: "\x1b[B", title: "Down" },
	{ label: "←", seq: "\x1b[D", title: "Left" },
	{ label: "→", seq: "\x1b[C", title: "Right" },
	{ label: "1", seq: "1" },
	{ label: "2", seq: "2" },
	{ label: "3", seq: "3" },
	{ label: "⏎", seq: "\r", title: "Enter" },
	{ label: "^C", seq: "\x03", title: "Ctrl+C" },
];
const prompt = ref("");
function key(k) {
	send(k.seq);
}
function sendPrompt() {
	const text = prompt.value;
	if (!text.trim() || !term) return;
	term.paste(text); // bracketed paste when the program asks for it, so line breaks stay inside the prompt
	setTimeout(() => send("\r"), 150);
	prompt.value = "";
}
function onPromptKey(e) {
	if (e.key === "Enter" && !e.shiftKey && !touch) {
		e.preventDefault();
		sendPrompt();
	}
}

async function closeTerminal() {
	if (!confirm(`Close this Claude terminal for ${app.value}?\n\nIf Claude is working, it stops.`)) return;
	try {
		await call("terminal.close_terminal", { session: sessionId.value }, true);
	} catch {}
	router.replace({ query: { app: app.value } });
	loadStatus();
}
function leave() {
	router.push({ query: { app: app.value } });
	loadStatus();
}
async function restartWeb() {
	if (!confirm("Restart the web workers?\n\nNeeded after Claude changes Python code. Every site on this server shares them; requests in progress finish first.")) return;
	try {
		await call("actions.request_action", { action: "restart_web", server: status.value.server }, true);
		toast("Restart requested. The agent runs it within about 20 seconds.");
	} catch (e) {
		toast(e.message || "Not requested.");
	}
}
const openSessions = computed(() => (status.value?.sessions || []).filter((s) => s.running));
const appSessions = computed(() => openSessions.value.filter((s) => s.app === app.value));
const startedAgo = (s) => ago(Date.now() / 1000 - s.started);
</script>

<template>
	<div v-if="!showTerminal" class="head">
		<div>
			<h1>{{ app ? `Claude: ${app}` : "Claude terminal" }}</h1>
			<p class="sub">
				<template v-if="site"><RouterLink :to="{ path: '/site', query: { name: site } }">{{ site }}</RouterLink>. </template>
				Claude Code on this server, in the app's folder, as it runs over SSH.
			</p>
		</div>
		<div v-if="status?.unlocked" class="tools"><button class="btn" @click="lockNow">Lock</button></div>
	</div>

	<div v-if="loadError" class="notice">{{ loadError }} <button class="btn" style="margin-left: 8px" @click="loadStatus">Try again</button></div>
	<div v-else-if="!status" class="skeleton tall"></div>

	<!-- first use: choose a terminal password -->
	<section v-else-if="!status.password_set" class="panel">
		<header><h2>Set a terminal password</h2></header>
		<form class="body" @submit.prevent="savePassword">
			<p style="margin-bottom: 12px">The terminal can change code and run commands on this server, so it has its own password, asked again after {{ status.unlock_minutes }} minutes without typing. Use one you do not use anywhere else. Only a hash of it is stored.</p>
			<div class="form">
				<label>Your login password<input v-model="setup.login" type="password" required autocomplete="current-password" /><span class="help">The password you sign in to this site with, to confirm it is you.</span></label>
				<label>Terminal password<input v-model="setup.password" type="password" required minlength="10" maxlength="128" autocomplete="new-password" /><span class="help">At least 10 characters.</span></label>
				<label>Repeat the terminal password<input v-model="setup.confirm" type="password" required minlength="10" maxlength="128" autocomplete="new-password" /></label>
			</div>
			<p v-if="setup.error" class="err">{{ setup.error }}</p>
			<p style="margin-top: 12px"><button type="submit" class="btn primary" :disabled="setup.busy">Save password</button></p>
		</form>
	</section>

	<!-- locked -->
	<section v-else-if="!status.unlocked && !showTerminal" class="panel narrow">
		<header><h2>Enter the terminal password</h2></header>
		<form class="body" @submit.prevent="unlock">
			<div class="form">
				<label>Terminal password<input v-model="unlockForm.password" type="password" required autocomplete="current-password" autofocus /></label>
			</div>
			<p v-if="unlockForm.error" class="err">{{ unlockForm.error }}</p>
			<p v-else-if="status.locked_out" class="err">Too many wrong passwords. Try again in {{ Math.ceil(status.locked_out / 60) }} minutes.</p>
			<p style="margin-top: 12px"><button type="submit" class="btn primary" :disabled="unlockForm.busy">Unlock</button></p>
			<p class="note">Forgot it? Ask Claude on a computer, or remove it as Administrator under Settings, then set a new one here.</p>
		</form>
	</section>

	<!-- unlocked, no terminal on screen: choose the app, then how to start -->
	<template v-else-if="!sessionId">
		<section v-if="!app" class="panel">
			<header><h2>Choose an app</h2><span class="aside">Folders in apps/ on this bench</span></header>
			<div class="body flush">
				<ul class="picker">
					<li v-for="a in status.apps" :key="a"><button @click="pickApp(a)"><span class="strong">{{ a }}</span><span class="aside">{{ openSessions.filter((s) => s.app === a).length ? "Terminal open" : "" }}</span><span aria-hidden="true">›</span></button></li>
				</ul>
			</div>
		</section>
		<section v-else class="panel">
			<header><h2>Open Claude in {{ app }}</h2></header>
			<div class="body">
				<p>Claude starts in <code>apps/{{ app }}</code> of this bench. What you type there changes this app's code for <strong>every site on the bench that has it installed</strong>, not only {{ site || "one site" }}. Claude asks before it edits files or runs commands, exactly as in a terminal.</p>
				<p v-if="openError" class="err">{{ openError }}</p>
				<p style="margin-top: 14px; display: flex; gap: 8px; flex-wrap: wrap">
					<button class="btn primary" :disabled="opening" @click="open('claude')">New conversation</button>
					<button class="btn" :disabled="opening" @click="open('continue')">Continue the last conversation</button>
					<RouterLink class="btn" :to="{ query: {} }">Another app</RouterLink>
				</p>
			</div>
		</section>
		<section v-if="openSessions.length" class="panel">
			<header><h2>Open terminals</h2><span class="aside">They keep running when you leave this page</span></header>
			<div class="body flush">
				<ul class="picker">
					<li v-for="s in openSessions" :key="s.session"><button @click="attach(s)"><span class="strong">{{ s.app }}</span><span class="aside">{{ s.mode === "continue" ? "Continued" : "New" }}, started {{ startedAgo(s) }}</span><span aria-hidden="true">›</span></button></li>
				</ul>
			</div>
		</section>
		<p v-if="app && appSessions.length" class="note">A terminal for {{ app }} is already open. Reopen it above, or start another.</p>
	</template>

	<!-- the terminal -->
	<div v-if="showTerminal" class="term-page">
		<div class="term-bar">
			<button class="btn" title="Back" aria-label="Back" @click="leave">‹</button>
			<strong class="term-title">Claude: {{ app }}</strong>
			<button class="btn" aria-label="Smaller text" @click="fontSize = Math.max(9, fontSize - 1)">A−</button>
			<button class="btn" aria-label="Larger text" @click="fontSize = Math.min(22, fontSize + 1)">A+</button>
			<button class="btn" :class="{ primary: typeDirect }" :aria-pressed="typeDirect" title="Type straight into the terminal" @click="typeDirect = !typeDirect">⌨</button>
			<button class="btn" @click="restartWeb">Restart web</button>
			<button class="btn" @click="lockNow">Lock</button>
			<button class="btn danger" @click="closeTerminal">Close</button>
		</div>
		<div class="term-wrap">
			<div ref="termEl" class="term" @click="typeDirect && term?.focus()"></div>
			<div v-if="locked" class="term-over">
				<form class="panel narrow" @submit.prevent="unlock">
					<header><h2>Locked after {{ status?.unlock_minutes || 15 }} minutes without typing</h2></header>
					<div class="body">
						<p class="note" style="margin-top: 0">The terminal kept running. Enter the terminal password to see it again.</p>
						<div class="form" style="margin-top: 10px"><label>Terminal password<input v-model="unlockForm.password" type="password" required autocomplete="current-password" /></label></div>
						<p v-if="unlockForm.error" class="err">{{ unlockForm.error }}</p>
						<p style="margin-top: 12px"><button type="submit" class="btn primary" :disabled="unlockForm.busy">Unlock</button></p>
					</div>
				</form>
			</div>
			<div v-else-if="ended" class="term-over bottom">
				<div class="panel narrow">
					<div class="body">
						<p>{{ ended.gone ? "This terminal is closed." : `Claude has exited${ended.code ? " (code " + ended.code + ")" : ""}.` }}</p>
						<p style="margin-top: 10px; display: flex; gap: 8px; flex-wrap: wrap">
							<button class="btn primary" @click="open('continue')">Continue the conversation</button>
							<button class="btn" @click="open('claude')">New conversation</button>
							<button class="btn" @click="leave">Back</button>
						</p>
					</div>
				</div>
			</div>
		</div>
		<div class="keys" role="toolbar" aria-label="Terminal keys">
			<button v-for="k in KEYS" :key="k.label" type="button" :title="k.title || k.label" :disabled="!!ended || locked" @click="key(k)">{{ k.label }}</button>
		</div>
		<form class="compose" @submit.prevent="sendPrompt">
			<textarea v-model="prompt" rows="2" placeholder="Message Claude… (Send adds Enter)" :disabled="!!ended || locked" autocapitalize="sentences" @keydown="onPromptKey"></textarea>
			<button type="submit" class="btn primary" :disabled="!prompt.trim() || !!ended || locked">Send</button>
		</form>
	</div>
</template>

<style scoped>
.err { color: var(--bad); margin-top: 10px; }
.narrow { max-width: 520px; }
.picker { list-style: none; margin: 0; padding: 0; }
.picker li + li { border-top: 1px solid var(--line); }
.picker button { all: unset; box-sizing: border-box; display: flex; align-items: center; gap: 10px; width: 100%; min-height: 48px; padding: 8px 16px; cursor: pointer; }
.picker button:hover, .picker button:focus-visible { background: var(--sunken); }
.picker .strong { font-weight: 600; flex: 1 1 auto; }
.picker .aside { color: var(--muted); font-size: 12.5px; }
.btn.danger { color: var(--bad); }

.term-page { display: flex; flex-direction: column; gap: 8px; height: calc(100dvh - 150px); min-height: 380px; }
.term-bar { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.term-title { flex: 1 1 120px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 15px; }
.term-wrap { position: relative; flex: 1 1 auto; min-height: 200px; background: #0b121b; border-radius: var(--radius); border: 1px solid var(--line); overflow: hidden; }
.term { position: absolute; inset: 4px; }
.term-over { position: absolute; inset: 0; display: grid; place-items: center; padding: 12px; background: rgb(11 18 27 / 0.75); }
.term-over.bottom { place-items: end center; background: transparent; }
.term-over .panel { margin: 0; width: 100%; }
.keys { display: flex; gap: 4px; overflow-x: auto; scrollbar-width: none; }
.keys button { flex: 0 0 auto; min-width: 40px; min-height: 38px; padding: 0 10px; border: 1px solid var(--line); border-radius: 5px; background: var(--surface); color: var(--ink); font: 500 13px/1 ui-monospace, SFMono-Regular, Menlo, monospace; cursor: pointer; }
.keys button:active { background: var(--sunken); }
.keys button:disabled { opacity: 0.5; }
.compose { display: flex; gap: 6px; align-items: stretch; }
.compose textarea { flex: 1 1 auto; min-height: 44px; max-height: 30dvh; resize: vertical; border: 1px solid var(--line); border-radius: 5px; padding: 8px 10px; background: var(--surface); color: var(--ink); font: inherit; }
.compose textarea:focus { border-color: var(--accent); outline: none; }
.compose .btn { min-width: 64px; justify-content: center; }
@media (max-width: 900px) {
	.term-page { height: calc(100dvh - 190px); }
}
</style>
