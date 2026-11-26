<script setup>
// 100% bar. parts: [{ label, value, color }]. Every part is also listed in a table or legend nearby.
import { computed } from "vue";
import { bytes, pct } from "../format";
const props = defineProps({ parts: Array, total: Number });
const shown = computed(() => props.parts.filter((p) => p.value > 0));
</script>

<template>
	<div v-if="shown.length && total" class="stack" role="img" aria-label="Storage breakdown">
		<span v-for="p in shown" :key="p.label" :style="{ flex: `${p.value} 0 2px`, background: p.color }" :title="`${p.label}: ${bytes(p.value)} (${pct((p.value / total) * 100)})`"></span>
	</div>
	<p v-else class="note">Not measured yet.</p>
</template>
