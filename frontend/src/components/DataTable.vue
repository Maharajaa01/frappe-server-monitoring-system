<script setup>
// columns: [{ key, label, kind, num, wrap, strong }]. Optional sorting and row clicks.
import { computed, ref } from "vue";
import { cell } from "../format";

const props = defineProps({
	columns: { type: Array, required: true },
	rows: { type: Array, required: true },
	sortable: Boolean,
	initialSort: Object, // { key, dir }
	clickable: Boolean,
	empty: { type: String, default: "Nothing to list." },
});
defineEmits(["row"]);
const sort = ref(props.initialSort || null);
const isNum = (c) => c.num ?? ["bytes", "percent", "number", "ms", "duration", "ago"].includes(c.kind);
const sorted = computed(() => {
	if (!sort.value) return props.rows;
	const { key, dir } = sort.value;
	return [...props.rows].sort((a, b) => {
		const x = a[key], y = b[key];
		if (x == null) return 1; // unmeasured values go last in either direction
		if (y == null) return -1;
		return (typeof x === "string" ? x.localeCompare(y) : x - y) * dir;
	});
});
function toggle(c) {
	sort.value = { key: c.key, dir: sort.value?.key === c.key ? -sort.value.dir : isNum(c) ? -1 : 1 };
}
</script>

<template>
	<div class="scroll">
		<table class="grid">
			<thead>
				<tr>
					<th v-for="c in columns" :key="c.key" :class="{ num: isNum(c) }" :aria-sort="sort?.key === c.key ? (sort.dir > 0 ? 'ascending' : 'descending') : undefined">
						<button v-if="sortable" @click="toggle(c)">{{ c.label }}{{ sort?.key === c.key ? (sort.dir > 0 ? " ▲" : " ▼") : "" }}</button>
						<template v-else>{{ c.label }}</template>
					</th>
				</tr>
			</thead>
			<tbody>
				<tr v-for="(row, i) in sorted" :key="row.name || row.key || i" :class="{ link: clickable }" :tabindex="clickable ? 0 : undefined" @click="clickable && $emit('row', row)" @keydown.enter="clickable && $emit('row', row)">
					<td v-for="c in columns" :key="c.key" :class="{ num: isNum(c), wrap: c.wrap, strong: c.strong }">
						<slot :name="c.key" :row="row" :value="row[c.key]">{{ cell(row[c.key], c.kind) }}</slot>
					</td>
				</tr>
				<tr v-if="!sorted.length">
					<td :colspan="columns.length" class="state">{{ empty }}</td>
				</tr>
			</tbody>
		</table>
	</div>
</template>
