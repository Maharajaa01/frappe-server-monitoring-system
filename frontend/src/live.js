import { ref, onMounted, onUnmounted, watch } from "vue";
import { store } from "./store";
import { OfflineError } from "./api";

// Loads with `loader`, then re-reads on the dashboard refresh interval while the tab is
// visible. Re-reading only fetches stored rows; it never makes the agent collect anything.
export function useLive(loader, { deps = () => [], live = true } = {}) {
	const data = ref(null);
	const error = ref(null); // { offline: bool, message }
	const loading = ref(true);
	const loadedAt = ref(0);
	let timer, busy = false, alive = true;

	async function reload(showLoading = false) {
		if (busy) return;
		busy = true;
		if (showLoading) loading.value = true;
		try {
			const result = await loader();
			if (!alive) return;
			data.value = result;
			error.value = null;
			loadedAt.value = Date.now();
		} catch (e) {
			if (alive) error.value = { offline: e instanceof OfflineError, message: e.message };
		} finally {
			busy = false;
			loading.value = false;
		}
	}
	function tick() {
		const every = store.status?.settings?.dashboard_refresh_seconds ?? 30;
		if (!live || !every || document.hidden) return;
		if (Date.now() - loadedAt.value >= every * 1000) reload();
	}
	onMounted(() => {
		reload(true);
		timer = setInterval(tick, 2000);
	});
	onUnmounted(() => {
		alive = false;
		clearInterval(timer);
	});
	watch(deps, () => reload(true));
	return { data, error, loading, loadedAt, reload };
}
