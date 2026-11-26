<script setup>
import { store } from "../store";
defineEmits(["refresh"]);
const RANGES = ["1h", "6h", "24h", "7d", "30d"];
</script>

<template>
	<div class="seg" role="group" aria-label="Time range">
		<button v-for="r in RANGES" :key="r" :class="{ on: store.range === r }" :aria-pressed="store.range === r" @click="store.range = r">{{ r }}</button>
	</div>
	<button class="btn" @click="$emit('refresh')">Refresh</button>
</template>
