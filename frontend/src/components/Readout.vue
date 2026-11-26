<script setup>
// A row of figures. items: [{ label, value, unit, detail, percent, flag, flagKind, pill: {kind, text} }]
import { level } from "../format";
import Pill from "./Pill.vue";
defineProps({ items: { type: Array, required: true } });
</script>

<template>
	<div class="readout">
		<div v-for="item in items" :key="item.label" class="cell">
			<div class="label">{{ item.label }}</div>
			<div class="value">
				<Pill v-if="item.pill" :kind="item.pill.kind">{{ item.pill.text }}</Pill>
				<template v-else>{{ item.value }}<small v-if="item.unit">{{ item.unit }}</small></template>
				<span v-if="item.flag" class="flag" :class="item.flagKind">▲ {{ item.flag }}</span>
			</div>
			<div v-if="item.percent != null" class="meter" :class="level(item.percent)"><i :style="{ width: Math.min(100, item.percent) + '%' }"></i></div>
			<div v-if="item.detail" class="detail">{{ item.detail }}</div>
		</div>
	</div>
</template>
