<script setup>
import LineChart from "./LineChart.vue";
defineProps({ title: String, series: Array, history: Object, fmt: Function, max: Number, binary: Boolean, note: String });
</script>

<template>
	<section class="panel">
		<header>
			<h2>{{ title }}</h2>
			<!-- A single series needs no legend: the title names it. -->
			<div v-if="series.length > 1" class="legend">
				<span v-for="s in series" :key="s.key"><i class="key" :style="{ background: s.color }"></i>{{ s.name }}</span>
			</div>
		</header>
		<div class="body">
			<LineChart :points="history.points" :series="series" :fmt="fmt" :max="max" :binary="binary" :now="history.now" :window="history.window" :bucket="history.bucket" :offset="history.tz_offset" :label="title" />
			<p v-if="note" class="note">{{ note }}</p>
		</div>
	</section>
</template>
